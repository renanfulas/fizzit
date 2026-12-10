"""Tipos do turno da conversa (C0.6; ADR-02, ADR-89). Regra pura, sem banco.

Nenhum `repr` daqui mostra envelope, texto ou remetente.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # só tipos: o domínio não carrega a api da entrada (que fala com o banco)
    from core.entrada.api import Envelope, RefConversa

VARREDURA_PADRAO = 100
"""Quantas conversas com pendência a reivindicação olha por chamada, das mais antigas."""


@dataclass(frozen=True)
class LimitesDoTurno:
    """`reivindicacao`: prazo da reivindicação do turno; `lote`: máximo de envelopes agrupados
    num turno (mensagens rápidas); `varredura`: conversas com pendência examinadas por chamada."""

    reivindicacao: timedelta
    lote: int
    varredura: int = VARREDURA_PADRAO

    def __post_init__(self) -> None:
        if not isinstance(self.reivindicacao, timedelta) or self.reivindicacao <= timedelta(0):
            raise ValueError("reivindicacao precisa ser uma duração positiva")
        for nome in ("lote", "varredura"):
            valor = getattr(self, nome)
            if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
                raise ValueError(f"{nome} precisa ser inteiro positivo")


@dataclass(frozen=True, repr=False)
class Reivindicacao:
    """A conversa reivindicada por um worker, com a geração e os envelopes do turno.

    `conversa_id` é o id da conversa no core, estável para a mesma `RefConversa`; é ele que
    `core.envio` usa no controle bot/humano. `repr` sem os envelopes.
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
    """Turno registrado: os envelopes consumidos, na ordem de admissão."""

    turno_id: uuid.UUID
    conversa_id: uuid.UUID
    envelopes: tuple[uuid.UUID, ...]


class EnvelopeJaConsumido(Exception):
    """Um envelope da reivindicação já estava fora da fila: a transação é desfeita inteira."""
