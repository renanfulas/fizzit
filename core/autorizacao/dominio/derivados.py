"""Crachás da agência e canal da equipe: derivados, nunca gravados (ADR-47, ADR-56). Regra pura.

A relação vigente com a conta vem do plano de controle (ADR-81) e é entregue por quem chama; aqui
só se calcula. Relação revogada ou vencida não gera crachá: revogar tira o acesso na hora. A
agência nunca recebe titular, que não é delegável.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from core.autorizacao.dominio.escopo import Escopo, EscopoInvalido, TipoDeEscopo
from core.autorizacao.dominio.matriz import Papel


@dataclass(frozen=True)
class Cracha:
    papel: Papel
    escopo: Escopo


@dataclass(frozen=True)
class RelacaoDaAgencia:
    """Relação vigente da agência com a conta, para uma pessoa; valida como o CHECK do banco."""

    pessoa_id: uuid.UUID
    papel: Papel
    escopo: Escopo
    revogada: bool = False
    vigente_ate: datetime | None = None

    def __post_init__(self) -> None:
        papel = Papel(self.papel)  # aceita a string; valor fora da matriz levanta ValueError
        if not isinstance(self.escopo, Escopo):
            raise EscopoInvalido("escopo precisa ser um Escopo")
        pessoa = (
            self.pessoa_id if isinstance(self.pessoa_id, uuid.UUID) else uuid.UUID(self.pessoa_id)
        )
        if papel is Papel.TITULAR:
            raise EscopoInvalido("titular não é delegável: a agência nunca o recebe")
        if papel is Papel.BOT and self.escopo.tipo is not TipoDeEscopo.LOJA:
            raise EscopoInvalido("bot só vale numa loja")
        object.__setattr__(self, "papel", papel)
        object.__setattr__(self, "pessoa_id", pessoa)


# Papéis que contam como equipe da loja; o bot não entra no canal da equipe.
PAPEIS_DA_EQUIPE = frozenset({Papel.TITULAR, Papel.GERENTE, Papel.ATENDENTE})


def crachas_da_agencia(
    relacoes: Iterable[RelacaoDaAgencia], agora: datetime, pessoa_id: uuid.UUID
) -> list[Cracha]:
    """Crachás derivados das relações vigentes da pessoa; `agora` precisa ter fuso (UTC).

    Relação de outra pessoa é ignorada.
    """
    if agora.tzinfo is None:
        raise ValueError("agora precisa ter fuso (UTC)")
    return [
        Cracha(r.papel, r.escopo)
        for r in relacoes
        if r.pessoa_id == pessoa_id
        and not r.revogada
        and (r.vigente_ate is None or r.vigente_ate > agora)
    ]


def participa_da_equipe(papeis_que_cobrem_a_loja: Iterable[Papel]) -> bool:
    """Participação no canal da equipe da loja: calculada dos crachás que cobrem a loja."""
    return any(p in PAPEIS_DA_EQUIPE for p in papeis_que_cobrem_a_loja)
