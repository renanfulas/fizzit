"""Apoio dos testes de recursos: loja com locais de estoque, itens e atalhos de reserva (ADR-83)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, Engine

from contracts.catalogo import AutorDaPublicacao
from contracts.conta import LojaRef
from contracts.pedido import ItemPedido, PedidoRef
from core.base.api import criar_engine, transacao
from core.organizacao import api as organizacao
from core.recursos import api

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
TABELAS = ("recursos_item", "recursos_ajuste", "recursos_reserva", "recursos_reserva_linha")
AUTOR = AutorDaPublicacao(tipo="pessoa", id="operador-1")
AGORA = datetime(2027, 1, 10, 15, 0, tzinfo=UTC)
PRAZO = AGORA + timedelta(minutes=10)
DEPOIS = PRAZO + timedelta(minutes=1)


@dataclass(frozen=True)
class Cena:
    """Uma loja da conta com os seus locais de estoque, em ordem de id."""

    engine: Engine
    conta: str
    loja: LojaRef
    locais: tuple[uuid.UUID, ...]

    def pedido(self) -> PedidoRef:
        return PedidoRef(tenant_id=self.conta, id=str(uuid.uuid4()))

    def controlar(self, item: str, controle: api.Controle, *, local: int = 0) -> api.Recurso:
        """Cadastra o item ou troca o controle dele, a partir da versão de agora."""
        with transacao(self.engine, self.conta) as tx:
            atual = api.ler_recurso(tx, self.locais[local], item)
            gravado = api.gravar_recurso(
                tx,
                self.locais[local],
                item,
                controle,
                esperada=None if atual is None else atual.versao,
                autor=AUTOR,
            )
        assert isinstance(gravado, api.Recurso)
        return gravado

    def quantidade(self, item: str, saldo: int, *, seguranca: int = 0, local: int = 0) -> None:
        self.controlar(item, api.PorQuantidade(saldo=saldo, seguranca=seguranca), local=local)

    def recurso(self, item: str, *, local: int = 0) -> api.Recurso:
        with transacao(self.engine, self.conta, somente_leitura=True) as tx:
            lido = api.ler_recurso(tx, self.locais[local], item)
        assert lido is not None
        return lido

    def reservar(
        self,
        pedido: PedidoRef,
        itens: Sequence[ItemPedido],
        *,
        revisao: int = 1,
        agora: datetime = AGORA,
        expira_em: datetime = PRAZO,
    ) -> api.ReservaAplicada | api.ReservaNegada:
        with transacao(self.engine, self.conta) as tx:
            return api.reservar(
                tx, self.loja, pedido, revisao, itens, expira_em=expira_em, agora=agora
            )

    def reservado(self, itens: Sequence[ItemPedido], *, expira_em: datetime = PRAZO) -> PedidoRef:
        """Pedido novo com a revisão 1 reservada."""
        pedido = self.pedido()
        assert isinstance(self.reservar(pedido, itens, expira_em=expira_em), api.ReservaAplicada)
        return pedido

    def liberar(
        self,
        pedido: PedidoRef,
        motivo: api.MotivoDaLiberacao = api.MotivoDaLiberacao.VENCIMENTO,
        *,
        revisao: int = 1,
        agora: datetime = DEPOIS,
    ) -> api.ReservaAplicada | api.ReservaNegada:
        with transacao(self.engine, self.conta) as tx:
            return api.liberar(tx, pedido, revisao, motivo, agora=agora)

    def cobrar(
        self,
        pedido: PedidoRef,
        cobranca: str = "cobranca-1",
        *,
        agora: datetime = AGORA,
        expira_em: datetime = PRAZO,
    ) -> api.ReservaAplicada | api.ReservaNegada:
        with transacao(self.engine, self.conta) as tx:
            return api.abrir_cobranca(tx, pedido, 1, cobranca, expira_em=expira_em, agora=agora)

    def encerrar(
        self, pedido: PedidoRef, desfecho: api.DesfechoDaCobranca, cobranca: str = "cobranca-1"
    ) -> api.ReservaAplicada | api.ReservaNegada:
        with transacao(self.engine, self.conta) as tx:
            return api.encerrar_cobranca(tx, pedido, 1, cobranca, desfecho)

    def consumir(self, pedido: PedidoRef) -> api.ReservaAplicada | api.ReservaNegada:
        with transacao(self.engine, self.conta) as tx:
            return api.consumir(tx, pedido, 1, agora=AGORA)

    def ler(self, pedido: PedidoRef, revisao: int = 1) -> api.Reserva:
        with transacao(self.engine, self.conta, somente_leitura=True) as tx:
            lida = api.ler_reserva(tx, pedido, revisao)
        assert lida is not None
        return lida


def um(item: str = "P", quantidade: int = 1) -> list[ItemPedido]:
    return [ItemPedido(item=item, quantidade=quantidade)]


def nova_loja(tx: Connection, conta: str, locais: Sequence[uuid.UUID]) -> LojaRef:
    empresa = organizacao.criar_empresa(tx, "Empresa XXXX")
    loja = organizacao.criar_loja(tx, empresa, "Loja", "America/Sao_Paulo")
    for local in locais:
        organizacao.ligar_local_estoque_a_loja(tx, local, loja)
    return LojaRef(tenant_id=conta, id=str(loja))


def nova_cena(engine: Engine, conta: str = A, *, locais: int = 1) -> Cena:
    with transacao(engine, conta) as tx:
        ids = tuple(sorted(organizacao.criar_local_estoque(tx, "Local") for _ in range(locais)))
        loja = nova_loja(tx, conta, ids)
    return Cena(engine, conta, loja, ids)


def outro_engine(engine: Engine) -> Engine:
    """Segunda conexão ao mesmo banco, para disputar a trava."""
    url = engine.url.render_as_string(hide_password=False)
    return criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)
