"""O pedido de verdade ligado à cobrança de verdade, com o provedor em memória.

`Cena` faz o papel do `bootstrap/`: adapta as portas dos dois módulos e abre as transações curtas.
O banco volta no tempo por `fotografar` e `restaurar`; o provedor não volta. Isso simula o estado
que um restore deixa, e não o ensaio de restore da instância gerenciada (ADR-101).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from contracts.conta import EmpresaRef, LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.pagamento import PagamentoFalso
from contracts.fakes.pedido import Roteiro
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    ComandoAplicado,
    ComandoDoPedido,
    ComandoNegado,
    EstadoDoPedido,
    OrigemDoComando,
    PedidoRef,
    RevisaoDoPedido,
    SituacaoDoPedido,
)
from core.base.api import transacao
from core.efeitos import api as efeitos
from core.kernel import api
from core.kernel.tests.apoio_pedido import KernelNoBanco, _Consulta, _Estado
from core.organizacao.api import empresa_da_loja
from core.pagamentos import api as pagamentos

EMAIL = "pagador-marcador@example.com"
E, A = EstadoDoPedido, AcaoDoPedido
POLITICA = pagamentos.PoliticaDePagamento(
    teto_de_estorno=Money(centavos=100_000, moeda=Moeda.BRL),
    prazo_sem_solucao=timedelta(minutes=10),
    prazo_do_preparo=timedelta(minutes=5),
    prazo_do_preparo_para_o_operador=timedelta(minutes=20),
    prazo_da_devolucao=timedelta(minutes=30),
    prazo_da_excecao=timedelta(hours=1),
    janela_do_pagamento_tardio=timedelta(days=2),
    intervalo_de_releitura=timedelta(minutes=15),
    limite_de_cancelamentos=3,
    limite_de_tentativas=3,
)
"""Do ensaio: não é sugestão para loja."""

_VOLTAM = ("kernel", "recursos", "pagamentos", "efeitos")
_FOTO = "teste_pagamentos_foto"


@dataclass
class _ComPagamentos(_Estado):
    destino: pagamentos.DestinoDaCobranca | None = None
    politica: pagamentos.PoliticaDePagamento | None = POLITICA

    def ler_cobrancas(self, tx: Connection, pedido: PedidoRef) -> api.CobrancasDoPedido:
        lidas = pagamentos.resumir_cobrancas(tx, pedido)
        return api.CobrancasDoPedido(
            emitidas=lidas.emitidas,
            pode_receber=lidas.pode_receber,
            leitura=api.LeituraDaCobrancaPaga(lidas.leitura.value),
        )

    def gravar_efeitos(
        self,
        tx: Connection,
        comando: ComandoDoPedido,
        antes: SituacaoDoPedido,
        depois: SituacaoDoPedido,
        revisao: RevisaoDoPedido,
    ) -> None:
        pagamentos.gravar_efeitos_do_pedido(
            tx,
            comando,
            antes,
            depois,
            revisao,
            ler_destino=lambda _tx, _loja: self.destino,
            ler_politica=self.ler_politica,
        )

    def ler_pagamento(
        self, tx: Connection, pedido: PedidoRef, agora: datetime
    ) -> api.PagamentoNaPagina | None:
        chave = self.chaves[pedido.tenant_id]
        lido = pagamentos.ler_pagamento_do_pedido(tx, chave, pedido, agora=agora)
        if lido is None:
            return None
        return api.PagamentoNaPagina(
            estado=api.EstadoDoPagamentoNaPagina(lido.estado.value),
            pix=lido.pix,
            expira_em=lido.expira_em,
        )

    def ler_politica(
        self, tx: Connection, empresa: EmpresaRef
    ) -> pagamentos.PoliticaDePagamento | None:
        return self.politica


class _DiarioVazio:
    """O diário de exclusões fora do banco, sem nenhuma entrada."""

    def __init__(self) -> None:
        self._geracao: UUID | None = None

    def acrescentar(self, conta: str, id: UUID, selado: bytes, *, geracao: UUID | None) -> int:
        raise AssertionError("o ensaio não exclui ninguém")

    def ler(self, conta: str, *, depois_de: int, limite: int) -> Sequence[efeitos.EntradaSelada]:
        return []

    def geracao(self, conta: str) -> UUID | None:
        return self._geracao

    def fechar(self, conta: str, *, ate: int, anterior: UUID | None, geracao: UUID) -> int:
        self._geracao = geracao
        return 0


@dataclass
class Cena:
    kernel: KernelNoBanco
    falso: PagamentoFalso
    destino: pagamentos.DestinoDaCobranca
    avisos: list[pagamentos.AvisoDaCobranca] = field(default_factory=list)
    falhas: list[tuple[str, str]] = field(default_factory=list)
    conexoes: dict[tuple[str, str], pagamentos.Conexao] = field(default_factory=dict)
    conectados: list[tuple[str, str]] = field(default_factory=list)
    transacoes: int = 0
    diario: _DiarioVazio = field(default_factory=_DiarioVazio)

    @classmethod
    def nova(cls, engine: Engine, **provedor: Any) -> Cena:
        kernel = KernelNoBanco(engine)
        with transacao(engine, kernel.conta) as tx:
            empresa = empresa_da_loja(tx, UUID(kernel.cenario.escopo.loja.id))
        ref = EmpresaRef(tenant_id=kernel.conta, id=str(empresa))
        destino = pagamentos.DestinoDaCobranca("provedor_falso", "recebedor-0001", ref)
        velho = kernel.estado
        estado = _ComPagamentos(
            **{campo.name: getattr(velho, campo.name) for campo in fields(velho)}, destino=destino
        )
        kernel.estado = estado
        kernel._comandos._estado = estado
        kernel.consulta = _Consulta(engine, estado)
        falso = PagamentoFalso(ref, agora=kernel.agora(), **provedor)
        cena = cls(kernel, falso, destino)
        cena.ligar(destino, falso)
        return cena

    @property
    def estado(self) -> _ComPagamentos:
        assert isinstance(self.kernel.estado, _ComPagamentos)
        return self.kernel.estado

    def ligar(self, destino: pagamentos.DestinoDaCobranca, falso: PagamentoFalso) -> None:
        self.conexoes[destino.provedor, destino.recebedor] = pagamentos.Conexao(
            falso.provedor, falso.consulta, falso.listagem
        )

    # --- Montagem --------------------------------------------------------------------------------

    @property
    def portas(self) -> pagamentos.PortasDaCobranca:
        chave = self.estado.chaves[self.kernel.conta]

        def travar(
            tx: Connection, loja: LojaRef, pedido: PedidoRef, comando: str
        ) -> SituacaoDoPedido | None:
            return api.travar_situacao_do_pedido(tx, loja, pedido, chave_de_comando=comando)

        def executar(
            tx: Connection, comando: ComandoDoPedido, agora: datetime
        ) -> ComandoAplicado | ComandoNegado:
            return api.executar_comando_do_pedido(
                tx, chave, comando, agora=agora, portas=self.estado.portas
            )

        def ler_inicio(tx: Connection, loja: LojaRef, pedido: PedidoRef) -> datetime | None:
            primeira = api.ler_revisao_do_pedido(tx, chave, loja, pedido, 1)
            return None if primeira is None else primeira.criada_em

        def ao_mudar(tx: Connection, pedido: PedidoRef, agora: datetime) -> None:
            api.atualizar_pagina(tx, chave, pedido, agora=agora, portas=self.estado.portas)

        return pagamentos.PortasDaCobranca(
            ler_inicio=ler_inicio,
            travar_pedido=travar,
            executar_comando=executar,
            ler_email=lambda tx, pedido: api.ler_email_do_pagador(tx, chave, pedido),
            apagar_email=api.apagar_email_do_pagador,
            recusar_email=api.registrar_email_recusado,
            ler_politica=self.estado.ler_politica,
            avisar=lambda tx, aviso: self.avisos.append(aviso),
            ao_mudar=ao_mudar,
        )

    @contextmanager
    def abrir(self) -> Iterator[Connection]:
        with transacao(self.kernel.engine, self.kernel.conta) as tx:
            self.transacoes += 1
            try:
                yield tx
            finally:
                self.transacoes -= 1

    def _conectar(self, destino: pagamentos.DestinoDaCobranca) -> pagamentos.Conexao:
        assert self.transacoes == 0, "chamada ao provedor com transação aberta"
        self.conectados.append((destino.provedor, destino.recebedor))
        return self.conexoes[destino.provedor, destino.recebedor]

    def vigia(self, pagina: int = 50) -> pagamentos.Vigia:
        return pagamentos.Vigia(
            abrir=self.abrir,
            chave=self.estado.chaves[self.kernel.conta],
            conectar=self._conectar,
            portas=self.portas,
            relogio=self.kernel.agora,
            em_voo=timedelta(minutes=1),
            pagina=pagina,
            ao_falhar=lambda etapa, erro: self.falhas.append((etapa, erro)),
        )

    def ciclos(self, vezes: int = 1) -> None:
        """Voltas da varredura. Nenhum teste passa com uma etapa que levantou."""
        for _ in range(vezes):
            self.vigia().ciclo()
        assert self.falhas == []

    # --- Pedido ----------------------------------------------------------------------------------

    def roteiro(self, numero: int = 1) -> Roteiro:
        return Roteiro(self.kernel, self.kernel.cenario, numero)

    def aceito(self, numero: int = 1, **mudancas: Any) -> Roteiro:
        r = self.roteiro(numero)
        self.kernel.comandos.revisar(r.pedir(**mudancas))
        aplicado(r.fazer(A.CONFIRMAR, origem=OrigemDoComando.LINK, pagador=Pagador(email=EMAIL)))
        aplicado(r.fazer(A.ACEITAR))
        return r

    def emitido(self, numero: int = 1) -> Roteiro:
        r = self.aceito(numero)
        self.ciclos()
        assert self.cobranca(r).situacao == "emitida"
        return r

    def pago(self, numero: int = 1) -> Roteiro:
        r = self.emitido(numero)
        self.falso.pagar(self.cobranca(r).id_externo)
        self.ciclos()
        assert r.atual().estado is E.PAGO
        return r

    def expirado(self, numero: int = 1, *, sem_recurso: bool = True) -> Roteiro:
        """Venceu sem pagamento, e a cobrança fechou no provedor. O estoque foi a zero depois."""
        r = self.emitido(numero)
        self.passar(timedelta(minutes=16))
        self.falso.vencer(self.cobranca(r).id_externo)
        self.ciclos()
        assert r.atual().estado is E.EXPIRADO
        if sem_recurso:
            self.kernel.recontar("P", 0)
        return r

    def passar(self, tempo: timedelta) -> None:
        self.kernel.ir_para(self.kernel.agora() + tempo)
        self.falso._estado.agora = self.kernel.agora()

    def politica(self, **mudancas: Any) -> None:
        self.estado.politica = replace(POLITICA, **mudancas)

    # --- Leituras --------------------------------------------------------------------------------

    def cobrancas(self, r: Roteiro) -> Sequence[Any]:
        return self._linhas("cobranca", "pedido_id = :p ORDER BY revisao, tentativa", r.pedido.id)

    def cobranca(self, r: Roteiro) -> Any:
        return self.cobrancas(r)[-1]

    def estornos(self) -> Sequence[Any]:
        return self._linhas("estorno", "true", "")

    def _linhas(self, tabela: str, filtro: str, pedido: str) -> Sequence[Any]:
        # O nome é montado aqui porque o dono da tabela é outro módulo: só o teste a olha.
        with transacao(self.kernel.engine, self.kernel.conta, somente_leitura=True) as tx:
            return tx.execute(
                text(
                    f"SELECT * FROM core.{pagamentos.__name__.split('.')[1]}_{tabela} "
                    f"WHERE tenant_id = :t AND (:p = :p) AND {filtro}"
                ),
                {"t": self.kernel.conta, "p": pedido},
            ).all()

    def excecoes(self) -> list[pagamentos.Excecao]:
        with self.abrir() as tx:
            return list(pagamentos.listar_excecoes(tx, limite=100))

    def motivos(self) -> list[str]:
        return sorted(x.motivo.value for x in self.excecoes())

    def alertas(self) -> list[str]:
        with self.abrir() as tx:
            return sorted(x.motivo for x in efeitos.listar_alertas_pendentes(tx, "pagamentos"))

    def assuntos(self) -> list[tuple[str, str]]:
        """Sem repetir: a outbox não manda duas vezes a mesma chave."""
        unicos = {aviso.chave: aviso for aviso in self.avisos}
        return sorted((x.publico.value, x.assunto.value) for x in unicos.values())

    def resolver(self, excecao: pagamentos.Excecao, decisao: pagamentos.DecisaoDaPessoa) -> bool:
        with self.abrir() as tx:
            return pagamentos.resolver_excecao(
                tx,
                excecao.id,
                pessoa="pessoa-0001",
                decisao=decisao,
                visto=excecao.visto,
                portas=self.portas,
                agora=self.kernel.agora(),
            )

    # --- Restauração -----------------------------------------------------------------------------

    def fotografar(self, admin: Engine) -> None:
        with admin.connect() as con:
            con.execute(text(f"DROP SCHEMA IF EXISTS {_FOTO} CASCADE"))
            con.execute(text(f"CREATE SCHEMA {_FOTO}"))
            for tabela in _tabelas(con):
                con.execute(text(f"CREATE TABLE {_FOTO}.{tabela} AS TABLE core.{tabela}"))

    def restaurar(self, admin: Engine) -> None:
        """Só as linhas desta conta voltam à foto."""
        with admin.connect() as con:
            con.execute(text("SET session_replication_role = replica"))
            try:
                for tabela in _tabelas(con):
                    conta = {"t": self.kernel.conta}
                    con.execute(text(f"DELETE FROM core.{tabela} WHERE tenant_id = :t"), conta)
                    con.execute(
                        text(
                            f"INSERT INTO core.{tabela} "
                            f"SELECT * FROM {_FOTO}.{tabela} WHERE tenant_id = :t"
                        ),
                        conta,
                    )
            finally:
                con.execute(text("SET session_replication_role = origin"))

    def iniciar_restauracao(
        self, desde: datetime, destinos: Sequence[pagamentos.DestinoDaCobranca] | None = None
    ) -> None:
        """Sem `destinos`, todos os que têm conexão."""
        ligados = [
            pagamentos.DestinoDaCobranca(*lugar, self.destino.empresa) for lugar in self.conexoes
        ]
        with self.abrir() as tx:
            efeitos.iniciar_restauracao(
                tx, agora=self.kernel.agora(), limites=self.kernel.despachante._limites
            )
            pagamentos.iniciar_restauracao(
                tx,
                ligados if destinos is None else destinos,
                desde=desde,
                agora=self.kernel.agora(),
            )

    def confirmar_recebedores(self) -> bool:
        """A pessoa confirma a lista como o módulo a mostra."""
        with self.abrir() as tx:
            lista = pagamentos.recebedores_a_confirmar(tx)
            if lista is None:
                return False
            return pagamentos.confirmar_recebedores(
                tx, lista.destinos, pessoa="pessoa-0001", agora=self.kernel.agora()
            )

    def liberar(self, *, confirma: bool = True) -> pagamentos.PendenciasDaRestauracao:
        """A parte de pagamentos e, se nada falta nela, a da conta."""
        with self.abrir() as tx:
            restauracao = efeitos.restauracao_em_curso(tx)
        recibo = efeitos.reaplicar_exclusoes(
            self.diario,
            self.estado.chaves[self.kernel.conta],
            lambda entrada: None,
            restauracao=lambda: restauracao,
        )
        with self.abrir() as tx:
            faltam = pagamentos.concluir_restauracao(tx, agora=self.kernel.agora())
            if not faltam.total:
                efeitos.concluir_restauracao(tx, recibo)
        if confirma and not faltam.total:
            self.confirmar_recebedores()
        return faltam


def _tabelas(con: Connection) -> list[str]:
    nomes = con.execute(
        text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'core'")
    ).scalars()
    return sorted(n for n in nomes if n.split("_")[0] in _VOLTAM)


def aplicado(saida: object) -> ComandoAplicado:
    assert isinstance(saida, ComandoAplicado), saida
    return saida
