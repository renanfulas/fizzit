"""Crachás da agência e canal da equipe: derivados, nunca gravados (ADR-47, ADR-56). Regra pura.

A relação vigente com a conta vem do plano de controle (ADR-81) e é entregue por quem chama; aqui
só se calcula. Relação revogada ou vencida não gera crachá: revogar tira o acesso na hora. A
agência nunca recebe titular, que não é delegável.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from core.autorizacao.dominio.escopo import Escopo
from core.autorizacao.dominio.matriz import Papel


@dataclass(frozen=True)
class Cracha:
    papel: Papel
    escopo: Escopo


@dataclass(frozen=True)
class RelacaoDaAgencia:
    papel: Papel
    escopo: Escopo
    revogada: bool = False
    vigente_ate: datetime | None = None


# Papéis que contam como equipe da loja; o bot não entra no canal da equipe.
PAPEIS_DA_EQUIPE = frozenset({Papel.TITULAR, Papel.GERENTE, Papel.ATENDENTE})


def crachas_da_agencia(relacoes: Iterable[RelacaoDaAgencia], agora: datetime) -> list[Cracha]:
    """Crachás derivados das relações vigentes; `agora` precisa ter fuso (UTC)."""
    if agora.tzinfo is None:
        raise ValueError("agora precisa ter fuso (UTC)")
    return [
        Cracha(r.papel, r.escopo)
        for r in relacoes
        if not r.revogada
        and r.papel is not Papel.TITULAR
        and (r.vigente_ate is None or r.vigente_ate > agora)
    ]


def participa_da_equipe(papeis_que_cobrem_a_loja: Iterable[Papel]) -> bool:
    """Participação no canal da equipe da loja: calculada dos crachás que cobrem a loja."""
    return any(p in PAPEIS_DA_EQUIPE for p in papeis_que_cobrem_a_loja)
