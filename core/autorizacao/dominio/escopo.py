"""Escopo do crachá e herança para baixo (ADR-21). Regra pura.

O crachá vale para o escopo e para tudo abaixo dele: conta cobre tudo; empresa cobre as suas
lojas; marca cobre as lojas em que está ligada; loja cobre só a si.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum


class TipoDeEscopo(StrEnum):
    CONTA = "conta"
    EMPRESA = "empresa"
    MARCA = "marca"
    LOJA = "loja"


class EscopoInvalido(ValueError):
    """Escopo de conta com id, ou de empresa, marca ou loja sem id."""


@dataclass(frozen=True)
class Escopo:
    tipo: TipoDeEscopo
    id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if (self.tipo is TipoDeEscopo.CONTA) != (self.id is None):
            raise EscopoInvalido("conta não tem id; empresa, marca e loja exigem id")

    @classmethod
    def conta(cls) -> Escopo:
        return cls(TipoDeEscopo.CONTA)

    @classmethod
    def empresa(cls, ident: uuid.UUID) -> Escopo:
        return cls(TipoDeEscopo.EMPRESA, ident)

    @classmethod
    def marca(cls, ident: uuid.UUID) -> Escopo:
        return cls(TipoDeEscopo.MARCA, ident)

    @classmethod
    def loja(cls, ident: uuid.UUID) -> Escopo:
        return cls(TipoDeEscopo.LOJA, ident)


@dataclass(frozen=True)
class Hierarquia:
    """O que a organização diz sobre a loja alvo; vem do banco, nunca de quem chama."""

    empresa_id: uuid.UUID
    marcas: frozenset[uuid.UUID] = field(default_factory=frozenset)


def cobre(cracha: Escopo, alvo: Escopo, hierarquia: Hierarquia | None = None) -> bool:
    """O escopo do crachá cobre o alvo? Loja alvo exige a hierarquia dela; sem ela, só conta cobre.

    Alvo de empresa ou marca é coberto pela conta ou pelo mesmo escopo; alvo de conta, só por
    crachá de conta.
    """
    if cracha.tipo is TipoDeEscopo.CONTA:
        return True
    if alvo.tipo is TipoDeEscopo.CONTA:
        return False
    if cracha.tipo is alvo.tipo:
        return cracha.id == alvo.id
    if alvo.tipo is not TipoDeEscopo.LOJA or hierarquia is None:
        return False
    if cracha.tipo is TipoDeEscopo.EMPRESA:
        return cracha.id == hierarquia.empresa_id
    if cracha.tipo is TipoDeEscopo.MARCA:
        return cracha.id in hierarquia.marcas
    return False
