"""O kernel do pedido contra Postgres, com as portas e os ganchos do ensaio (ADR-83).

`KernelNoBanco` é o papel do `bootstrap/`: abre uma transação curta por chamada e liga ao kernel o
catálogo, a reserva e a outbox de verdade. Pagamentos ainda não existe no core: o que ele saberá das
cobranças fica em memória aqui, e o que ele chamará é chamado.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text

from contracts.canal import DeliveryStatus
from contracts.catalogo import (
    AutorDaPublicacao,
    Disponibilidade,
    EscopoDoCatalogo,
    ItensConsultados,
)
from contracts.conta import LojaRef, MarcaRef, verificador_do_id_de_conta
from contracts.dinheiro import Moeda, Money
from contracts.fakes.catalogo import carga_ficticia, item_ficticio
from contracts.fakes.pedido import CenarioDePedido, EnvioDoDestino
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    ComandosDoPedido,
    ConsultaDePedido,
    MotivoDaNegativa,
    OrigemDoValor,
    PedidoDeRevisao,
    PedidoRef,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
    TaxaDePreco,
    TipoDeAtor,
    TipoDeOrigem,
    TipoDeTaxa,
)
from contracts.status_de_entrega import StatusLido
from core.base.api import (
    ChaveDaConta,
    chave_da_conta,
    criar_chave_da_conta,
    transacao,
)
from core.catalogo import api as catalogo
from core.efeitos import api as efeitos
from core.kernel import api
from core.organizacao import api as organizacao
from core.recursos import api as recursos

AUTOR = AutorDaPublicacao(tipo="pessoa", id="operador-teste")
INICIO = datetime(2027, 1, 15, 12, tzinfo=UTC)
ESTOQUE = 1000
_ACAO = "enviar_mensagem"
_INTENCAO = "intencao-"
_LEITURA = {
    MotivoDaNegativa.COBRANCA_DEVOLVIDA: api.LeituraDaCobrancaPaga.DEVOLVIDA,
    MotivoDaNegativa.COBRANCA_CONTESTADA: api.LeituraDaCobrancaPaga.CONTESTADA,
    MotivoDaNegativa.COBRANCA_SEM_LEITURA: api.LeituraDaCobrancaPaga.SEM_LEITURA,
}


class _Cofre:
    def __init__(self) -> None:
        self._guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self._guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        return self._guardadas.setdefault(conta, embrulhada) is embrulhada

    def apagar(self, conta: str) -> None:
        self._guardadas.pop(conta, None)


def nova_chave(conta: str) -> ChaveDaConta:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, conta)
    return chave_da_conta(cofre, mestra, conta)


def nova_conta() -> str:
    corpo = "".join(secrets.choice("0123456789abcdefghjkmnpqrstvwxyz") for _ in range(16))
    return f"conta-{corpo}{verificador_do_id_de_conta(corpo)}"


class _Canal:
    """Provedor de envio e leitor de status: cada operação tem o fim que o ensaio pediu."""

    def __init__(self) -> None:
        self.fins: dict[UUID, EnvioDoDestino] = {}
        self.falhou: set[UUID] = set()

    def executar(self, efeito: efeitos.Efeito) -> str:
        fim = self.fins.pop(efeito.operacao_id, None)
        if fim is EnvioDoDestino.RECUSADO:
            raise efeitos.EfeitoRecusado("destino_invalido", definitivo=True)
        if fim is EnvioDoDestino.DESCONHECIDO:
            raise efeitos.EfeitoDesconhecido("tempo esgotado")
        return "externo-0001"

    def reconciliar(self, efeito: efeitos.Efeito) -> efeitos.Reconciliado:
        return efeitos.Reconciliado(situacao=efeitos.Reconciliacao.NAO_EFETIVADO)

    def ler_status(self, efeito: efeitos.Efeito, id_externo: str) -> StatusLido:
        if efeito.operacao_id in self.falhou:
            return StatusLido(status=DeliveryStatus.FALHOU, codigo_erro="131026")
        return StatusLido(status=DeliveryStatus.ENVIADA)

    def conferir(self, tx: Connection, conferencia: efeitos.Conferencia) -> str | None:
        return None


@dataclass
class _Estado:
    chaves: dict[str, ChaveDaConta]
    taxas: dict[str, Money]
    agora: datetime
    relogio_do_envio: datetime = INICIO
    configurada: bool = True
    aberta: bool = True
    exige_email: bool = False
    # Desligada, só o kernel serializa duas confirmações; a trava do catálogo não o ajuda.
    trava_o_catalogo: bool = False
    falhar_efeitos: bool = False
    abre_cobranca: bool = True
    limites: tuple[int, int, int] = (10, 10, 10)
    vencimento_minimo: timedelta = timedelta(minutes=2)
    esgotados: set[str] = field(default_factory=set)
    revogados: set[AtorDoComando] = field(default_factory=set)
    cobrancas: dict[tuple[str, str], tuple[PedidoRef, int]] = field(default_factory=dict)
    leituras: dict[PedidoRef, api.LeituraDaCobrancaPaga] = field(default_factory=dict)
    efeitos: list[tuple[AcaoDoPedido, SituacaoDoPedido]] = field(default_factory=list)

    def ler_venda(
        self,
        tx: Connection,
        escopo: EscopoDoCatalogo,
        ids: tuple[str, ...],
        destino: str | None,
        agora: datetime,
    ) -> api.DadosDaVenda | None:
        if not self.configurada:
            return None
        consulta = catalogo.obter(tx, escopo, ids, travar=self.trava_o_catalogo)
        if isinstance(consulta, ItensConsultados):
            itens = tuple(
                item.model_copy(update={"disponibilidade": Disponibilidade.ESGOTADO})
                if item.id in self.esgotados
                else item
                for item in consulta.itens
            )
            consulta = consulta.model_copy(update={"itens": itens})
        taxa = None
        if destino in self.taxas:
            taxa = TaxaDePreco(
                tipo=TipoDeTaxa.ENTREGA,
                nome="Entrega",
                valor=self.taxas[destino],
                origem=OrigemDoValor(tipo=TipoDeOrigem.TABELA_DE_TAXA, id="zona-1", versao="1"),
            )
        por_cliente, por_loja, correcoes = self.limites
        return api.DadosDaVenda(
            catalogo=consulta,
            versao_da_configuracao="venda-1",
            validade_da_revisao=timedelta(minutes=30),
            espera_do_aceite=timedelta(minutes=10),
            espera_do_pagamento=timedelta(minutes=15),
            vencimento_minimo=self.vencimento_minimo,
            limite_por_cliente=por_cliente,
            limite_por_loja=por_loja,
            limite_de_correcoes=correcoes,
            exige_email=self.exige_email,
            loja_aberta=self.aberta,
            taxa_de_entrega=taxa,
            destino_atendido=destino in self.taxas,
        )

    def ler_cobrancas(self, tx: Connection, pedido: PedidoRef) -> api.CobrancasDoPedido:
        emitidas = {
            cobranca: revisao
            for (_, cobranca), (dono, revisao) in self.cobrancas.items()
            if dono == pedido
        }
        return api.CobrancasDoPedido(
            emitidas=emitidas,
            pode_receber=bool(emitidas) and pedido not in self.leituras,
            leitura=self.leituras.get(pedido, api.LeituraDaCobrancaPaga.SEM_LEITURA),
        )

    def autorizar(
        self, tx: Connection, ator: AtorDoComando, loja: LojaRef, acao: AcaoDoPedido | None
    ) -> bool:
        return ator not in self.revogados

    def gravar_efeitos(
        self,
        tx: Connection,
        comando: ComandoDoPedido,
        antes: SituacaoDoPedido,
        depois: SituacaoDoPedido,
        revisao: RevisaoDoPedido,
    ) -> None:
        if self.falhar_efeitos:
            raise RuntimeError("não gravou a intenção")
        self.efeitos.append((comando.acao, depois))
        cobra = comando.acao in (AcaoDoPedido.ACEITAR, AcaoDoPedido.CORRIGIR_EMAIL)
        if cobra and self.abre_cobranca:
            assert depois.prazo is not None
            aberta = recursos.abrir_cobranca(
                tx,
                depois.pedido,
                depois.revisao,
                f"{_INTENCAO}{depois.pedido.id}-{depois.versao}",
                expira_em=depois.prazo,
                agora=depois.atualizado_em,
            )
            assert isinstance(aberta, recursos.ReservaAplicada)
        if comando.acao is AcaoDoPedido.REGISTRAR_PAGAMENTO:
            self.leituras[comando.pedido] = api.LeituraDaCobrancaPaga.PAGA

    def ler_pagamento(
        self, tx: Connection, pedido: PedidoRef, agora: datetime
    ) -> api.PagamentoNaPagina | None:
        return None

    @property
    def portas(self) -> api.PortasDoPedido:
        return api.PortasDoPedido(
            ler_venda=self.ler_venda,
            ler_cobrancas=self.ler_cobrancas,
            autorizar=self.autorizar,
            gravar_efeitos=self.gravar_efeitos,
            ler_pagamento=self.ler_pagamento,
        )


def _fechar_intencao(tx: Connection, pedido: PedidoRef, revisao: int) -> None:
    """Pagamentos provou que a intenção vigente não virou cobrança no provedor."""
    reserva = recursos.ler_reserva(tx, pedido, revisao)
    if (
        reserva is not None
        and reserva.cobranca is recursos.SituacaoDaCobranca.ABERTA
        and reserva.cobranca_id is not None
        and reserva.cobranca_id.startswith(_INTENCAO)
    ):
        fechada = recursos.encerrar_cobranca(
            tx, pedido, revisao, reserva.cobranca_id, recursos.DesfechoDaCobranca.FECHADA
        )
        assert isinstance(fechada, recursos.ReservaAplicada)


class _Comandos:
    def __init__(self, engine: Engine, estado: _Estado) -> None:
        self._engine, self._estado = engine, estado

    def revisar(self, pedido: PedidoDeRevisao) -> RevisaoCriada | ComandoNegado:
        conta, e = pedido.pedido.tenant_id, self._estado
        with transacao(self._engine, conta) as tx:
            return api.revisar_pedido(tx, e.chaves[conta], pedido, agora=e.agora, portas=e.portas)

    def executar(self, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        if comando.acao is AcaoDoPedido.EXPIRAR and not self._emitida(comando.pedido):
            # Quem expira consulta o provedor antes (ADR-51).
            with transacao(self._engine, comando.pedido.tenant_id) as tx:
                _fechar_intencao(tx, comando.pedido, comando.revisao)
        with transacao(self._engine, comando.pedido.tenant_id) as tx:
            return self.na(tx, comando)

    def _emitida(self, pedido: PedidoRef) -> bool:
        return any(dono == pedido for dono, _ in self._estado.cobrancas.values())

    def na(self, tx: Connection, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        e = self._estado
        return api.executar_comando_do_pedido(
            tx, e.chaves[comando.pedido.tenant_id], comando, agora=e.agora, portas=e.portas
        )


class _Consulta:
    def __init__(self, engine: Engine, estado: _Estado) -> None:
        self._engine, self._estado = engine, estado

    def situacao(self, loja: LojaRef, pedido: PedidoRef) -> SituacaoDoPedido | None:
        with transacao(self._engine, loja.tenant_id, somente_leitura=True) as tx:
            return api.ler_situacao_do_pedido(tx, loja, pedido)

    def revisao(
        self, loja: LojaRef, pedido: PedidoRef, numero: int | None = None
    ) -> RevisaoDoPedido | None:
        chave = self._estado.chaves[loja.tenant_id]
        with transacao(self._engine, loja.tenant_id, somente_leitura=True) as tx:
            return api.ler_revisao_do_pedido(tx, chave, loja, pedido, numero)


class KernelNoBanco:
    """`ImplementacaoDoLink` sobre `core.kernel.api`, com o cenário cadastrado em contas novas."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        conta, outra = nova_conta(), nova_conta()
        self.locais: dict[LojaRef, UUID] = {}
        itens = (
            item_ficticio(grupo="Torta", variacao="Pequena"),
            item_ficticio("S", "Suco", 750),
        )
        escopo, vizinha = self._cadastrar(conta, itens, lojas=2)
        [alheia] = self._cadastrar(outra, itens, lojas=1)
        self.cenario = CenarioDePedido(
            escopo=escopo,
            outra_loja=vizinha,
            outra_conta=alheia,
            itens=itens,
            destino="endereco-0001",
            taxa=Money(centavos=600, moeda=Moeda.BRL),
            cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id=str(uuid4())),
            outro_cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id=str(uuid4())),
            equipe=AtorDoComando(tipo=TipoDeAtor.EQUIPE, id="pessoa-0001"),
            rotina=AtorDoComando(tipo=TipoDeAtor.ROTINA, id="rotina-prazos"),
            inicio=INICIO,
        )
        self.estado = _Estado(
            chaves={c: nova_chave(c) for c in (conta, outra)},
            taxas={self.cenario.destino: self.cenario.taxa},
            agora=INICIO,
        )
        self.canal = _Canal()
        self.despachante = efeitos.Despachante(
            provedor=self.canal,
            conferente=self.canal,
            chaves=lambda conta: self.estado.chaves[conta],
            alertar=lambda alerta: None,
            relogio=lambda: self.estado.relogio_do_envio,
            leitor_de_status=self.canal,
            limites=efeitos.LimitesDoDespacho(
                em_voo=timedelta(seconds=60),
                espera=timedelta(seconds=10),
                prazo_de_reconciliacao=timedelta(hours=1),
                lote=50,
                acompanhamento=efeitos.LimitesDoAcompanhamento(
                    acoes=frozenset({_ACAO}),
                    intervalos=(timedelta(seconds=10),),
                    prazo=timedelta(days=1),
                ),
            ),
        )
        self._comandos = _Comandos(engine, self.estado)
        self.comandos: ComandosDoPedido = self._comandos
        self.consulta: ConsultaDePedido = _Consulta(engine, self.estado)

    @property
    def conta(self) -> str:
        return self.cenario.escopo.tenant_id

    @property
    def local(self) -> UUID:
        return self.locais[self.cenario.escopo.loja]

    def _cadastrar(self, conta: str, itens: Any, *, lojas: int) -> list[EscopoDoCatalogo]:
        escopos = []
        with transacao(self.engine, conta) as tx:
            marca = organizacao.criar_marca(tx, "Marca")
            empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
            for _ in range(lojas):
                loja = organizacao.criar_loja(tx, empresa, "Loja", "UTC")
                local = organizacao.criar_local_estoque(tx, "Local")
                organizacao.ligar_local_estoque_a_loja(tx, local, loja)
                organizacao.ligar_marca_a_loja(tx, loja, marca)
                escopo = EscopoDoCatalogo(
                    marca=MarcaRef(tenant_id=conta, id=str(marca)),
                    loja=LojaRef(tenant_id=conta, id=str(loja)),
                )
                catalogo.publicar(tx, carga_ficticia(escopo, *itens), esperada=None, autor=AUTOR)
                for item in itens:
                    recursos.gravar_recurso(
                        tx,
                        local,
                        item.id,
                        recursos.PorQuantidade(ESTOQUE, 0),
                        esperada=None,
                        autor=AUTOR,
                    )
                self.locais[escopo.loja] = local
                escopos.append(escopo)
        return escopos

    # --- Ganchos do contrato ---------------------------------------------------------------------

    def agora(self) -> datetime:
        return self.estado.agora

    def ir_para(self, instante: datetime) -> None:
        self.estado.agora = instante

    def esgotar(self, item: str) -> None:
        self.estado.esgotados.add(item)

    def revogar(self, ator: AtorDoComando) -> None:
        self.estado.revogados.add(ator)

    def despublicar_configuracao(self) -> None:
        self.estado.configurada = False

    def limitar(self, *, cliente: int = 10, loja: int = 10, correcoes: int = 10) -> None:
        self.estado.limites = (cliente, loja, correcoes)

    def exigir_email(self) -> None:
        self.estado.exige_email = True

    def emitir_cobranca(self, cobranca: str, pedido: PedidoRef, revisao: int) -> None:
        """O que pagamentos fará na transação em que a cobrança nasce.

        O id da cobrança é o do contrato, e não o da intenção: uma dá lugar à outra na reserva.
        """
        self.estado.cobrancas.setdefault((pedido.tenant_id, cobranca), (pedido, revisao))
        with transacao(self.engine, pedido.tenant_id) as tx:
            _fechar_intencao(tx, pedido, revisao)
            reserva = recursos.ler_reserva(tx, pedido, revisao)
            if reserva is not None and reserva.estado is recursos.EstadoDaReserva.ATIVA:
                aberta = recursos.abrir_cobranca(
                    tx,
                    pedido,
                    revisao,
                    cobranca,
                    expira_em=self.agora() + timedelta(minutes=15),
                    agora=self.agora(),
                )
                assert isinstance(aberta, recursos.ReservaAplicada)
            api.apagar_email_do_pagador(tx, pedido)

    def recusar_email(self, pedido: PedidoRef) -> None:
        with transacao(self.engine, pedido.tenant_id) as tx:
            atual = api.ler_situacao_do_pedido(tx, self.cenario.escopo.loja, pedido)
            assert atual is not None
            assert api.registrar_email_recusado(tx, pedido, atual.revisao)
            _fechar_intencao(tx, pedido, atual.revisao)

    def ler_cobranca(self, pedido: PedidoRef, impede: MotivoDaNegativa | None) -> None:
        self.estado.leituras[pedido] = (
            api.LeituraDaCobrancaPaga.PAGA if impede is None else _LEITURA[impede]
        )

    def email_gravado(self, pedido: PedidoRef) -> str | None:
        with transacao(self.engine, pedido.tenant_id, somente_leitura=True) as tx:
            lido = api.ler_email_do_pagador(tx, self.estado.chaves[pedido.tenant_id], pedido)
        return None if lido is None else lido.email

    def mostrar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> None:
        self.enviar_destino(pedido, revisao, envio)

    def enviar_destino(
        self, pedido: PedidoRef, revisao: int, envio: EnvioDoDestino = EnvioDoDestino.EFETIVADO
    ) -> UUID | None:
        """Põe a mensagem na outbox, liga-a à revisão e a despacha até o fim pedido."""
        with transacao(self.engine, pedido.tenant_id) as tx:
            cliente = tx.execute(
                text("SELECT cliente_id FROM core.kernel_pedido WHERE pedido_id = :p"),
                {"p": pedido.id},
            ).scalar_one()
        if envio is EnvioDoDestino.OUTRA_CONVERSA:
            [outro] = {self.cenario.cliente.id, self.cenario.outro_cliente.id} - {cliente}
            with pytest.raises(ValueError, match="não é para o cliente"):
                self._enfileirar(pedido, revisao, outro)
            return None
        operacao = self._enfileirar(pedido, revisao, cliente)
        if envio is not EnvioDoDestino.EFETIVADO:
            self.canal.fins[operacao] = envio
        esperado = {
            EnvioDoDestino.EFETIVADO: efeitos.EstadoDaOperacao.ACEITA,
            EnvioDoDestino.RECUSADO: efeitos.EstadoDaOperacao.FALHOU,
            EnvioDoDestino.DESCONHECIDO: efeitos.EstadoDaOperacao.DESCONHECIDA,
            EnvioDoDestino.ENFILEIRADO: efeitos.EstadoDaOperacao.PENDENTE,
        }[envio]
        for _ in range(20):
            if self.estado_do_envio(pedido, operacao) is esperado:
                return operacao
            self._despachar(pedido.tenant_id)
        raise AssertionError(f"o envio não chegou a {esperado.value}")

    # --- Apoio dos ensaios -----------------------------------------------------------------------

    def _enfileirar(self, pedido: PedidoRef, revisao: int, cliente: str) -> UUID:
        with transacao(self.engine, pedido.tenant_id) as tx:
            registrada = efeitos.registrar_operacao(
                tx,
                self.estado.chaves[pedido.tenant_id],
                efeitos.PedidoDeOperacao(
                    origem=f"teste:destino:{uuid4()}",
                    acao=_ACAO,
                    classe=efeitos.ClasseDoEfeito.TRANSACIONAL,
                    agregado=efeitos.RefAgregado(tipo="pedido", id=uuid4()),
                    revisao=revisao,
                    versao=1,
                    precondicoes={},
                    versao_controle=None,
                    destinatario=UUID(cliente),
                    carga=b"Seu pedido vai para o endereco cadastrado",
                ),
            )
            api.registrar_envio_do_destino(tx, pedido, revisao, registrada.operacao_id)
        return registrada.operacao_id

    def estado_do_envio(self, pedido: PedidoRef, operacao: UUID) -> efeitos.EstadoDaOperacao:
        with transacao(self.engine, pedido.tenant_id, somente_leitura=True) as tx:
            lida = efeitos.situacao(tx, operacao)
        assert lida is not None
        return lida.estado

    def _despachar(self, conta: str) -> None:
        with transacao(self.engine, conta) as tx:
            tentativas = list(self.despachante.admitir(tx))
        for tentativa in tentativas:
            desfecho = self.despachante.executar(tentativa)
            with transacao(self.engine, conta) as tx:
                self.despachante.concluir(tx, tentativa, desfecho)
        self.estado.relogio_do_envio += timedelta(seconds=11)

    @contextmanager
    def falhar_na_entrega(self, operacao: UUID) -> Iterator[Connection]:
        """A transação em que o canal diz que recusou a mensagem que tinha aceitado."""
        self.canal.falhou.add(operacao)
        self.estado.relogio_do_envio += timedelta(seconds=11)
        with transacao(self.engine, self.conta) as tx:
            leituras = self.despachante.reservar_leituras_de_status(tx)
        lidos = [(leitura, self.despachante.ler_status(leitura)) for leitura in leituras]
        assert operacao in {leitura.operacao_id for leitura, _ in lidos}
        with transacao(self.engine, self.conta) as tx:
            for leitura, lido in lidos:
                self.despachante.concluir_leitura_de_status(tx, leitura, lido)
            yield tx

    def recontar(self, item: str, saldo: int) -> None:
        with transacao(self.engine, self.conta) as tx:
            atual = recursos.ler_recurso(tx, self.local, item)
            assert atual is not None
            gravado = recursos.gravar_recurso(
                tx,
                self.local,
                item,
                recursos.PorQuantidade(saldo, 0),
                esperada=atual.versao,
                autor=AUTOR,
            )
        assert isinstance(gravado, recursos.Recurso)

    def recurso(self, item: str) -> recursos.Recurso:
        with transacao(self.engine, self.conta, somente_leitura=True) as tx:
            lido = recursos.ler_recurso(tx, self.local, item)
        assert lido is not None
        return lido

    def reserva(self, pedido: PedidoRef, revisao: int = 1) -> recursos.Reserva | None:
        with transacao(self.engine, self.conta, somente_leitura=True) as tx:
            return recursos.ler_reserva(tx, pedido, revisao)

    def alertas(self) -> list[tuple[str, UUID | None]]:
        with transacao(self.engine, self.conta, somente_leitura=True) as tx:
            pendentes = efeitos.listar_alertas_pendentes(tx, "kernel")
        return [(alerta.motivo, alerta.referencia) for alerta in pendentes]

    def na(self, tx: Connection, comando: ComandoDoPedido) -> ComandoAplicado | ComandoNegado:
        """O comando numa transação que o ensaio controla."""
        return self._comandos.na(tx, comando)

    def com_outro_cliente(self) -> CenarioDePedido:
        c = self.cenario
        return replace(c, cliente=c.outro_cliente, outro_cliente=c.cliente)
