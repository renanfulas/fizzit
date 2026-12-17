"""Tipos do turno da conversa (C0.6; ADR-02, ADR-89). Regra pura, sem banco.

Nenhum `repr` daqui mostra envelope, texto ou remetente.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # só tipos: o domínio não carrega a api da entrada (que fala com o banco)
    from core.entrada.api import Envelope, RefConversa

VARREDURA_PADRAO = 100
"""Quantas conversas com pendência a reivindicação olha por chamada, das mais antigas."""

ESPERA_PADRAO = timedelta(minutes=1)
"""Recuo da conversa cuja leitura falhou ou que esgotou as tentativas."""

TENTATIVAS_PADRAO = 5
"""Reivindicações seguidas sem conclusão antes de a conversa parar com alerta (A2 do #69)."""

FALHAS_DE_LEITURA_PADRAO = 3
"""Falhas seguidas de decifragem de um envelope antes de ele sair da fila como ilegível."""

SEM_RESPOSTA_PADRAO = timedelta(minutes=5)
"""Idade do envelope pendente mais antigo acima da qual a conversa está sem resposta."""


@dataclass(frozen=True)
class LimitesDoTurno:
    """`reivindicacao`: prazo da reivindicação do turno; `lote`: máximo de envelopes agrupados
    num turno (mensagens rápidas); `varredura`: conversas com pendência examinadas por chamada;
    `espera`: recuo da conversa cuja leitura falhou ou que esgotou as tentativas; `tentativas`:
    teto de reivindicações seguidas sem conclusão (um turno que sempre cai na etapa 2);
    `sem_resposta`: idade do pendente mais antigo que `vigiar` alerta; `falhas_de_leitura`: falhas
    seguidas de decifragem antes de o envelope sair da fila como ilegível (M3)."""

    reivindicacao: timedelta
    lote: int
    varredura: int = VARREDURA_PADRAO
    espera: timedelta = ESPERA_PADRAO
    tentativas: int = TENTATIVAS_PADRAO
    sem_resposta: timedelta = SEM_RESPOSTA_PADRAO
    falhas_de_leitura: int = FALHAS_DE_LEITURA_PADRAO

    def __post_init__(self) -> None:
        for nome in ("reivindicacao", "espera", "sem_resposta"):
            valor = getattr(self, nome)
            if not isinstance(valor, timedelta) or valor <= timedelta(0):
                raise ValueError(f"{nome} precisa ser uma duração positiva")
        for nome in ("lote", "varredura", "tentativas", "falhas_de_leitura"):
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
    traceparent: str | None = None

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


class MotivoDoAlertaDoTurno(StrEnum):
    ENVELOPE_ILEGIVEL = "envelope_ilegivel"
    """Envelope da conversa que não decifra saiu da fila (marcado ilegível), ou a leitura da
    conversa falhou e ela recuou; a fila da conta segue. Cliente possivelmente sem resposta
    (critério 6)."""

    TENTATIVAS_ESGOTADAS = "tentativas_esgotadas"
    """A conversa foi reivindicada `LimitesDoTurno.tentativas` vezes sem concluir o turno: ela
    para (recuo a cada tentativa, com alerta) até o operador rearmá-la (`rearmar`)."""

    SEM_RESPOSTA = "sem_resposta"
    """O envelope pendente mais antigo da conversa passou de `LimitesDoTurno.sem_resposta`:
    cliente sem resposta (critério 6)."""


@dataclass(frozen=True)
class AlertaDoTurno:
    """Alerta do worker do turno: só conta, motivo e id da conversa no core, nunca dado do
    cliente nem a mensagem da exceção."""

    motivo: MotivoDoAlertaDoTurno
    conta: str
    conversa_id: uuid.UUID


class EnvelopeJaConsumido(Exception):
    """Um envelope da reivindicação já estava fora da fila: a transação é desfeita inteira."""
