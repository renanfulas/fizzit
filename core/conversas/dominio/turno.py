"""Tipos do turno: limites, reivindicação e turno registrado (ADR-02, ADR-89). Regra pura."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.entrada.api import Envelope, RefConversa

MAXIMO_DO_LOTE = 1000


class ReivindicacaoDeOutraConta(Exception):
    """A reivindicação não é da conta da transação recebida. Nada mudou."""


@dataclass(frozen=True)
class LimitesDoTurno:
    """`reivindicacao`: prazo da reivindicação lógica; `lote`: máximo de envelopes agrupados num
    turno; `candidatas`: conversas pendentes examinadas por `reivindicar`."""

    reivindicacao: timedelta
    lote: int
    candidatas: int = 100

    def __post_init__(self) -> None:
        if not isinstance(self.reivindicacao, timedelta) or self.reivindicacao <= timedelta(0):
            raise ValueError("reivindicacao precisa ser uma duração positiva")
        for nome in ("lote", "candidatas"):
            valor = getattr(self, nome)
            if isinstance(valor, bool) or not isinstance(valor, int):
                raise ValueError(f"{nome} precisa ser inteiro")
            if not 1 <= valor <= MAXIMO_DO_LOTE:
                raise ValueError(f"{nome} precisa estar entre 1 e {MAXIMO_DO_LOTE}")


@dataclass(frozen=True, repr=False)
class Reivindicacao:
    """A conversa reivindicada por um worker, com os envelopes do turno na ordem de chegada.

    `conversa_id` é o id da conversa no core (estável para a mesma `RefConversa`), usado pelo
    controle bot/humano de `core.envio`. `geracao` cresce a cada reivindicação da conversa.
    `repr` sem os envelopes.
    """

    conta: str
    conversa_id: uuid.UUID
    conversa: RefConversa
    geracao: int
    envelopes: tuple[Envelope, ...]

    def __repr__(self) -> str:
        return (
            f"Reivindicacao(conversa_id={self.conversa_id}, geracao={self.geracao}, "
            f"envelopes={len(self.envelopes)})"
        )

    __str__ = __repr__


@dataclass(frozen=True)
class TurnoRegistrado:
    """Turno registrado com os envelopes que consumiu, na ordem de chegada."""

    turno_id: uuid.UUID
    conversa_id: uuid.UUID
    envelopes: tuple[uuid.UUID, ...]
