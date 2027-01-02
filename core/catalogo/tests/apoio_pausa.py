"""As portas de disponibilidade sobre a `api` do catálogo, contra Postgres (C2.14; ADR-83).

`PausaNoBanco` faz o que o `bootstrap/` fará: uma transação curta por chamada, com a configuração
da loja e o relógio entregues de fora. `mostrar` passa a mensagem pela outbox de verdade: a lista
só conta como vista depois que o envio foi efetivado.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine

from contracts.canal import DeliveryStatus
from contracts.catalogo import (
    AutorDaPublicacao,
    Disponibilidade,
    EscopoDoCatalogo,
    ItemDeCatalogo,
    ItensConsultados,
)
from contracts.conta import LojaRef, MarcaRef, TenantContext, verificador_do_id_de_conta
from contracts.disponibilidade import (
    AlteracaoAplicada,
    AlteracaoNegada,
    AppDeVenda,
    ComandoDeDisponibilidade,
    PausasDaLoja,
    PedidoDeAlteracao,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    RevisaoProposta,
)
from contracts.fakes.catalogo import carga_ficticia
from contracts.fakes.disponibilidade import CenarioDeDisponibilidade, cenario_ficticio
from contracts.status_de_entrega import StatusLido
from core.autorizacao import api as autorizacao
from core.base.api import ChaveDaConta, chave_da_conta, criar_chave_da_conta, transacao
from core.catalogo import api as catalogo
from core.efeitos import api as efeitos
from core.organizacao import api as organizacao

AUTOR = AutorDaPublicacao(tipo="pessoa", id="pessoa-0001")
_ACAO = "enviar_mensagem"
_VALIDADE = timedelta(minutes=10)


class Envio(StrEnum):
    EFETIVADO = "efetivado"
    ENFILEIRADO = "enfileirado"
    RECUSADO = "recusado"
    DESCONHECIDO = "desconhecido"


def nova_conta() -> str:
    corpo = "".join(secrets.choice("0123456789abcdefghjkmnpqrstvwxyz") for _ in range(16))
    return f"conta-{corpo}{verificador_do_id_de_conta(corpo)}"


class _Cofre:
    def __init__(self) -> None:
        self._guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self._guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        return self._guardadas.setdefault(conta, embrulhada) is embrulhada

    def apagar(self, conta: str) -> None:
        self._guardadas.pop(conta, None)


def _chave_nova(conta: str) -> ChaveDaConta:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, conta)
    return chave_da_conta(cofre, mestra, conta)


class _Canal:
    """Provedor de envio: cada operação tem o fim que o ensaio pediu."""

    def __init__(self) -> None:
        self.fins: dict[UUID, Envio] = {}
        self.falhou: set[UUID] = set()

    def executar(self, efeito: efeitos.Efeito) -> str:
        fim = self.fins.pop(efeito.operacao_id, None)
        if fim is Envio.RECUSADO:
            raise efeitos.EfeitoRecusado("destino_invalido", definitivo=True)
        if fim is Envio.DESCONHECIDO:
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


class _Comandos:
    def __init__(self, ensaio: PausaNoBanco) -> None:
        self._ensaio = ensaio

    def propor(self, pedido: PedidoDeAlteracao) -> RevisaoProposta | AlteracaoNegada:
        e = self._ensaio
        with transacao(e.engine, pedido.escopo.tenant_id) as tx:
            return catalogo.propor_alteracao(tx, pedido, agora=e.agora, configuracao=e.configuracao)

    def confirmar(self, comando: ComandoDeDisponibilidade) -> AlteracaoAplicada | AlteracaoNegada:
        e = self._ensaio
        with transacao(e.engine, comando.escopo.tenant_id) as tx:
            return catalogo.confirmar_alteracao(tx, comando, agora=e.agora)


class _Consulta:
    def __init__(self, ensaio: PausaNoBanco) -> None:
        self._ensaio = ensaio

    def pausas(self, escopo: EscopoDoCatalogo) -> PausasDaLoja:
        with transacao(self._ensaio.engine, escopo.tenant_id, somente_leitura=True) as tx:
            return catalogo.pausas_da_loja(tx, escopo)

    def pendentes(self, conta: TenantContext, pessoa: str) -> Sequence[RevisaoDaAlteracao]:
        with transacao(self._ensaio.engine, conta.tenant_id, somente_leitura=True) as tx:
            return catalogo.listas_pendentes(tx, pessoa, agora=self._ensaio.agora)

    def ultima_aplicada(self, conta: TenantContext, pessoa: str) -> ReciboDaAlteracao | None:
        with transacao(self._ensaio.engine, conta.tenant_id, somente_leitura=True) as tx:
            return catalogo.ultima_alteracao_aplicada(tx, pessoa)


class PausaNoBanco:
    """`ImplementacaoDeDisponibilidade` dos casos de contrato, com contas e lojas novas."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.cenario = self._cadastrar()
        self.agora = self.cenario.inicio
        self._validade: timedelta | None = _VALIDADE
        self._apps: tuple[AppDeVenda, ...] = self.cenario.apps
        self.chaves = {c: _chave_nova(c) for c in self._contas}
        self.canal = _Canal()
        self._relogio_do_envio = self.cenario.inicio
        self.despachante = efeitos.Despachante(
            provedor=self.canal,
            conferente=self.canal,
            chaves=lambda conta: self.chaves[conta],
            alertar=lambda alerta: None,
            relogio=lambda: self._relogio_do_envio,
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
        self.comandos = _Comandos(self)
        self.consulta = _Consulta(self)

    # --- Cadastro --------------------------------------------------------------------------------

    def _cadastrar(self) -> CenarioDeDisponibilidade:
        base = cenario_ficticio()
        conta, outra = nova_conta(), nova_conta()
        self._contas = (conta, outra)
        gerente, outro, atendente, local, de_marca = (uuid4() for _ in range(5))
        self._pessoas = {conta: (gerente, outro, atendente), outra: (gerente, outro, atendente)}
        self._titular = {conta: uuid4(), outra: uuid4()}
        with transacao(self.engine, conta) as tx:
            marca, outra_marca = (organizacao.criar_marca(tx, "Marca") for _ in range(2))
            norte = _loja(tx, marca, outra_marca)
            sul, leste = _loja(tx, marca), _loja(tx, marca)
        with transacao(self.engine, outra) as tx:
            marca_alheia = organizacao.criar_marca(tx, "Marca")
            alheia = _loja(tx, marca_alheia)
        self._crachas: dict[tuple[str, UUID], list[UUID]] = {}
        for c in self._contas:
            with transacao(self.engine, c) as tx:
                autorizacao.criar_titular_da_conta(tx, self._titular[c])
                for pessoa, papel in zip(
                    self._pessoas[c], (_GERENTE, _GERENTE, _ATENDENTE), strict=True
                ):
                    self._conceder(tx, c, pessoa, papel, autorizacao.Escopo.conta())
        with transacao(self.engine, conta) as tx:
            self._conceder(tx, conta, local, _GERENTE, autorizacao.Escopo.loja(norte))
            self._conceder(tx, conta, de_marca, _GERENTE, autorizacao.Escopo.marca(marca))

        def escopo(c: str, m: UUID, loja: UUID) -> EscopoDoCatalogo:
            return EscopoDoCatalogo(
                marca=MarcaRef(tenant_id=c, id=str(m)), loja=LojaRef(tenant_id=c, id=str(loja))
            )

        cenario = CenarioDeDisponibilidade(
            escopo=escopo(conta, marca, norte),
            outra_loja=escopo(conta, marca, sul),
            outra_conta=escopo(outra, marca_alheia, alheia),
            outra_marca=escopo(conta, outra_marca, norte),
            sem_catalogo=escopo(conta, marca, leste),
            itens=base.itens,
            apps=base.apps,
            gerente=str(gerente),
            outro_gerente=str(outro),
            atendente=str(atendente),
            gerente_local=str(local),
            gerente_de_marca=str(de_marca),
            inicio=base.inicio,
        )
        for publicado in cenario.escopos:
            self._publicar(publicado, cenario.itens)
        return cenario

    def _conceder(
        self,
        tx: Connection,
        conta: str,
        pessoa: UUID,
        papel: autorizacao.Papel,
        escopo: autorizacao.Escopo,
    ) -> None:
        cracha = autorizacao.conceder_cracha(tx, self._titular[conta], pessoa, papel, escopo)
        self._crachas.setdefault((conta, pessoa), []).append(cracha)

    def _publicar(self, escopo: EscopoDoCatalogo, itens: Sequence[ItemDeCatalogo]) -> None:
        with transacao(self.engine, escopo.tenant_id) as tx:
            vigente = catalogo.versao_vigente(tx, escopo)
            catalogo.publicar(tx, carga_ficticia(escopo, *itens), esperada=vigente, autor=AUTOR)

    # --- Portas entregues à `api` ----------------------------------------------------------------

    def configuracao(
        self, tx: Connection, escopo: EscopoDoCatalogo
    ) -> catalogo.ConfiguracaoDaPausa | None:
        if self._validade is None:
            return None
        return catalogo.ConfiguracaoDaPausa(validade_da_lista=self._validade, apps=self._apps)

    # --- Ganchos do ensaio -----------------------------------------------------------------------

    def ir_para(self, instante: datetime) -> None:
        self.agora = instante

    def mostrar(self, revisao: RevisaoDaAlteracao) -> None:
        assert self.enviar(revisao)[1], "o envio efetivado não foi registrado"

    def enviar(
        self,
        revisao: RevisaoDaAlteracao,
        envio: Envio = Envio.EFETIVADO,
        *,
        como: RevisaoDaAlteracao | None = None,
    ) -> tuple[UUID, bool]:
        """Põe a lista na outbox, despacha até o fim pedido e tenta registrá-la como vista."""
        conta = revisao.escopo.tenant_id
        with transacao(self.engine, conta) as tx:
            operacao = efeitos.registrar_operacao(
                tx,
                self.chaves[conta],
                efeitos.PedidoDeOperacao(
                    origem=f"teste:lista:{uuid4()}",
                    acao=_ACAO,
                    classe=efeitos.ClasseDoEfeito.TRANSACIONAL,
                    agregado=catalogo.agregado_da_lista(
                        (como or revisao).escopo, (como or revisao).revisao
                    ),
                    revisao=(como or revisao).revisao,
                    versao=1,
                    precondicoes={},
                    versao_controle=None,
                    destinatario=UUID(revisao.pessoa),
                    carga=b"Confirme a lista de itens",
                ),
            ).operacao_id
        if envio is not Envio.EFETIVADO:
            self.canal.fins[operacao] = envio
        esperado = {
            Envio.EFETIVADO: efeitos.EstadoDaOperacao.ACEITA,
            Envio.RECUSADO: efeitos.EstadoDaOperacao.FALHOU,
            Envio.DESCONHECIDO: efeitos.EstadoDaOperacao.DESCONHECIDA,
            Envio.ENFILEIRADO: efeitos.EstadoDaOperacao.PENDENTE,
        }[envio]
        for _ in range(20):
            with transacao(self.engine, conta, somente_leitura=True) as tx:
                lida = efeitos.situacao(tx, operacao)
            assert lida is not None
            if lida.estado is esperado:
                break
            self._despachar(conta)
        else:
            raise AssertionError(f"o envio não chegou a {esperado.value}")
        with transacao(self.engine, conta) as tx:
            vista = catalogo.registrar_envio_da_lista(
                tx, revisao.escopo, revisao.revisao, operacao, agora=self.agora
            )
        return operacao, vista

    def falhar_na_entrega(self, operacao: UUID, conta: str) -> None:
        """O canal aceitou e depois diz que não entregou."""
        self.canal.falhou.add(operacao)
        self._relogio_do_envio += timedelta(seconds=11)
        with transacao(self.engine, conta) as tx:
            leituras = self.despachante.reservar_leituras_de_status(tx)
        lidos = [(leitura, self.despachante.ler_status(leitura)) for leitura in leituras]
        assert operacao in {leitura.operacao_id for leitura, _ in lidos}
        with transacao(self.engine, conta) as tx:
            for leitura, lido in lidos:
                self.despachante.concluir_leitura_de_status(tx, leitura, lido)

    def _despachar(self, conta: str) -> None:
        with transacao(self.engine, conta) as tx:
            tentativas = list(self.despachante.admitir(tx))
        for tentativa in tentativas:
            desfecho = self.despachante.executar(tentativa)
            with transacao(self.engine, conta) as tx:
                self.despachante.concluir(tx, tentativa, desfecho)
        self._relogio_do_envio += timedelta(seconds=11)

    def no_catalogo(self, escopo: EscopoDoCatalogo, item: str) -> Disponibilidade:
        with transacao(self.engine, escopo.tenant_id, somente_leitura=True) as tx:
            lidos = catalogo.obter(tx, escopo, [item])
        assert isinstance(lidos, ItensConsultados) and lidos.itens
        return lidos.itens[0].disponibilidade

    def rebaixar(self, pessoa: str) -> None:
        self.revogar(pessoa)
        for conta in self._contas:
            with transacao(self.engine, conta) as tx:
                self._conceder(tx, conta, UUID(pessoa), _ATENDENTE, autorizacao.Escopo.conta())

    def restringir_a_marca(self, pessoa: str, marca: MarcaRef) -> None:
        self.revogar(pessoa)
        conta = self._contas[0]
        with transacao(self.engine, conta) as tx:
            escopo = autorizacao.Escopo.marca(UUID(marca.id))
            self._conceder(tx, conta, UUID(pessoa), _GERENTE, escopo)

    def revogar(self, pessoa: str) -> None:
        for conta in self._contas:
            with transacao(self.engine, conta) as tx:
                for cracha in self._crachas.pop((conta, UUID(pessoa)), []):
                    autorizacao.revogar_cracha(tx, self._titular[conta], cracha)

    def retirar(self, item: str) -> None:
        self._republicar(tuple(i for i in self.cenario.itens if i.id != item))

    def esgotar(self, item: str) -> None:
        self._republicar(
            tuple(
                i.model_copy(update={"disponibilidade": Disponibilidade.ESGOTADO})
                if i.id == item
                else i
                for i in self.cenario.itens
            )
        )

    def publicar_de_novo(self) -> None:
        self._republicar(self.cenario.itens)

    def _republicar(self, itens: Sequence[ItemDeCatalogo]) -> None:
        for escopo in self.cenario.escopos:
            self._publicar(escopo, itens)

    def mudar_apps(self, apps: tuple[AppDeVenda, ...]) -> None:
        self._apps = apps

    def despublicar_configuracao(self) -> None:
        self._validade = None


_GERENTE, _ATENDENTE = autorizacao.Papel.GERENTE, autorizacao.Papel.ATENDENTE


def _loja(tx: Connection, *marcas: UUID) -> UUID:
    empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
    loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
    for marca in marcas:
        organizacao.ligar_marca_a_loja(tx, loja, marca)
    return loja
