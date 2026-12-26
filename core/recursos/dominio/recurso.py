"""Recurso de um local de estoque, seus modos de controle e a escolha do local (ADR-20)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from contracts.pedido import ItemPedido

LIMITE_DO_SALDO = 999_999_999


@dataclass(frozen=True, slots=True)
class PorQuantidade:
    """Unidades contadas no local, com as que ficam fora da venda por segurança."""

    saldo: int
    seguranca: int

    def __post_init__(self) -> None:
        if not (0 <= self.saldo <= LIMITE_DO_SALDO and 0 <= self.seguranca <= LIMITE_DO_SALDO):
            raise ValueError("saldo e estoque de segurança não podem ser negativos nem estourar")


@dataclass(frozen=True, slots=True)
class PorDisponibilidade:
    """Só disponível ou esgotado, sem contar unidades."""

    esgotado: bool


@dataclass(frozen=True, slots=True)
class SemControle:
    """O local sempre atende."""


type Controle = PorQuantidade | PorDisponibilidade | SemControle


@dataclass(frozen=True, slots=True)
class Recurso:
    """Um item num local de estoque.

    `reservado` é somado em todo modo, para que ligar a contagem não esqueça o que já foi prometido.
    `versao` muda quando muda o controle ou o saldo, não a cada reserva.
    """

    local: uuid.UUID
    item: str
    controle: Controle
    reservado: int
    versao: int

    @property
    def livre(self) -> int | None:
        """Unidades que ainda cabem em reserva nova; `None` se não há limite."""
        match self.controle:
            case PorQuantidade(saldo=saldo, seguranca=seguranca):
                return max(saldo - seguranca - self.reservado, 0)
            case PorDisponibilidade(esgotado=True):
                return 0
            case _:
                return None

    @property
    def falta(self) -> int:
        """Unidades já reservadas que a última contagem não cobre."""
        if isinstance(self.controle, PorQuantidade):
            return max(self.reservado - self.controle.saldo, 0)
        return 0

    def cobre(self, quantidade: int) -> bool:
        return self.livre is None or self.livre >= quantidade


@dataclass(frozen=True, slots=True)
class LinhaReservada:
    """Quanto de um item foi reservado e de que local sai."""

    item: str
    local: uuid.UUID
    quantidade: int


def alocar(
    itens: Sequence[ItemPedido], recursos: Iterable[Recurso]
) -> tuple[tuple[LinhaReservada, ...], tuple[str, ...]]:
    """Linhas reservadas, em ordem de item, e os itens que nenhum local cobre, na ordem pedida.

    Cada item sai inteiro do primeiro local, em ordem de id, que o cobre. Item sem recurso
    cadastrado nos locais da loja não é coberto: controle ausente nunca vira venda sem limite.
    """
    por_item: dict[str, list[Recurso]] = {}
    for recurso in sorted(recursos, key=lambda r: r.local):
        por_item.setdefault(recurso.item, []).append(recurso)
    linhas, faltam = [], []
    for pedido in itens:
        candidatos = por_item.get(pedido.item, [])
        achado = next((r for r in candidatos if r.cobre(pedido.quantidade)), None)
        if achado is None:
            faltam.append(pedido.item)
        else:
            linhas.append(LinhaReservada(pedido.item, achado.local, pedido.quantidade))
    return tuple(sorted(linhas, key=lambda linha: linha.item)), tuple(faltam)
