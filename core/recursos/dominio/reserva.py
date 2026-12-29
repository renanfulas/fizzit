"""Reserva ligada à revisão do pedido e o que pode acontecer com ela (ADR-20, ADR-51).

Cada `conferir_*` olha a reserva travada e devolve o motivo da recusa, `REPETIDA` se a mudança já
aconteceu, ou `None` se ela pode acontecer agora.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum

from core.recursos.dominio.recurso import LinhaReservada


class EstadoDaReserva(StrEnum):
    """`liberada` e `consumida` são fim: pagamento tardio exige reserva nova."""

    ATIVA = "ativa"
    LIBERADA = "liberada"
    CONSUMIDA = "consumida"


class SituacaoDaCobranca(StrEnum):
    """O que o dono da cobrança registrou nesta reserva.

    - `aberta`: o provedor ainda pode receber, ou não se sabe (resultado desconhecido).
    - `fechada`: consultado, o provedor não recebeu nem recebe mais.
    - `paga`: consultado, o provedor recebeu.
    """

    NENHUMA = "nenhuma"
    ABERTA = "aberta"
    FECHADA = "fechada"
    PAGA = "paga"


class DesfechoDaCobranca(StrEnum):
    """Como a cobrança terminou, pela consulta ao provedor; nunca pelo aviso nem pelo relógio."""

    FECHADA = "fechada"
    PAGA = "paga"


class MotivoDaLiberacao(StrEnum):
    VENCIMENTO = "vencimento"
    RECUSA = "recusa"
    CANCELAMENTO = "cancelamento"
    REVISAO = "revisao"


class MotivoDaRecusa(StrEnum):
    """Por que a reserva não mudou.

    - `indisponivel`: algum item não é coberto por nenhum local da loja.
    - `sem_reserva`: esta revisão nunca foi reservada.
    - `outra_revisao`: o pedido tem reserva ativa de outra revisão; solte-a antes.
    - `encerrada`: a reserva já foi liberada ou consumida. Ao reservar: o pedido já foi consumido.
    - `cobranca_aberta`, `cobranca_fechada` e `cobranca_paga`: a cobrança registrada impede.
    - `cobranca_divergente`: o id não é o da cobrança registrada, ou é de uma que já fechou.
    - `prazo_vencido` e `prazo_nao_venceu`: contra `expira_em`; no próprio instante já venceu.
    """

    INDISPONIVEL = "indisponivel"
    SEM_RESERVA = "sem_reserva"
    OUTRA_REVISAO = "outra_revisao"
    ENCERRADA = "encerrada"
    COBRANCA_ABERTA = "cobranca_aberta"
    COBRANCA_FECHADA = "cobranca_fechada"
    COBRANCA_PAGA = "cobranca_paga"
    COBRANCA_DIVERGENTE = "cobranca_divergente"
    PRAZO_VENCIDO = "prazo_vencido"
    PRAZO_NAO_VENCEU = "prazo_nao_venceu"


@dataclass(frozen=True, slots=True)
class Reserva:
    """Reserva de uma revisão. `encerrada_em` existe fora de `ativa`; `motivo`, em `liberada`."""

    id: uuid.UUID
    pedido: str
    revisao: int
    loja: uuid.UUID
    estado: EstadoDaReserva
    expira_em: datetime
    cobranca: SituacaoDaCobranca
    cobranca_id: str | None
    cobrancas_anteriores: tuple[str, ...]
    motivo: MotivoDaLiberacao | None
    encerrada_em: datetime | None
    linhas: tuple[LinhaReservada, ...]


class _Repetida(Enum):
    REPETIDA = "repetida"


REPETIDA = _Repetida.REPETIDA
type Conferencia = MotivoDaRecusa | _Repetida | None

_M = MotivoDaRecusa
_C = SituacaoDaCobranca


def conferir_liberacao(r: Reserva, motivo: MotivoDaLiberacao, agora: datetime) -> Conferencia:
    """Cobrança aberta segura sempre; a paga só é solta por cancelamento (ADR-51)."""
    if r.estado is EstadoDaReserva.LIBERADA:
        return REPETIDA
    if r.estado is not EstadoDaReserva.ATIVA:
        return _M.ENCERRADA
    if r.cobranca is _C.ABERTA:
        return _M.COBRANCA_ABERTA
    if r.cobranca is _C.PAGA and motivo is not MotivoDaLiberacao.CANCELAMENTO:
        return _M.COBRANCA_PAGA
    if motivo is MotivoDaLiberacao.VENCIMENTO and agora < r.expira_em:
        return _M.PRAZO_NAO_VENCEU
    return None


def conferir_consumo(r: Reserva) -> Conferencia:
    """Cobrança que existe precisa estar paga; exigir pagamento e aceite é do kernel (ADR-90)."""
    if r.estado is EstadoDaReserva.CONSUMIDA:
        return REPETIDA
    if r.estado is not EstadoDaReserva.ATIVA:
        return _M.ENCERRADA
    if r.cobranca is _C.ABERTA:
        return _M.COBRANCA_ABERTA
    return _M.COBRANCA_FECHADA if r.cobranca is _C.FECHADA else None


def conferir_abertura(r: Reserva, cobranca: str, agora: datetime) -> Conferencia:
    """Uma cobrança por vez; a que já fechou não reabre por repetição atrasada."""
    if r.estado is not EstadoDaReserva.ATIVA:
        return _M.ENCERRADA
    if r.cobranca is _C.PAGA:
        return _M.COBRANCA_PAGA
    if r.cobranca is _C.ABERTA:
        return REPETIDA if r.cobranca_id == cobranca else _M.COBRANCA_ABERTA
    if cobranca in (r.cobranca_id, *r.cobrancas_anteriores):
        return _M.COBRANCA_DIVERGENTE
    return _M.PRAZO_VENCIDO if agora >= r.expira_em else None


def conferir_encerramento(r: Reserva, cobranca: str, desfecho: DesfechoDaCobranca) -> Conferencia:
    """Pagamento descoberto depois de `fechada` vale; `paga` não volta."""
    if r.estado is not EstadoDaReserva.ATIVA:
        return _M.ENCERRADA
    if r.cobranca_id != cobranca:
        return _M.COBRANCA_DIVERGENTE
    if r.cobranca.value == desfecho.value:
        return REPETIDA
    return _M.COBRANCA_PAGA if r.cobranca is _C.PAGA else None
