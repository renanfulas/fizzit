"""Calcula a agenda a partir de fatos confirmados, sem acionar a loja."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

type Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
type Motivo = Literal["comprar", "conferir_entrega"]


class _Dados(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class Evento(_Dados):
    """Uma falta é identificada dentro do produto da loja até a reposição."""

    produto: Id
    falta: Id
    tipo: Literal[
        "esgotou",
        "comprou",
        "voltou",
        "encerrou",
        "avisou_compra",
        "avisou_entrega",
        "adiou_compra",
        "adiou_entrega",
    ]
    em: AwareDatetime

    @property
    def motivo(self) -> Motivo:
        if self.tipo in ("comprou", "avisou_entrega", "adiou_entrega"):
            return "conferir_entrega"
        return "comprar"


class Loja(_Dados):
    tenant_id: Id
    loja_id: Id
    fuso: str
    dia_compra: int = Field(ge=0, le=6)  # segunda = 0
    hora_compra: time
    criticos: tuple[Id, ...] = ()
    eventos: tuple[Evento, ...]

    @field_validator("fuso")
    @classmethod
    def _fuso_conhecido(cls, nome: str) -> str:
        try:
            ZoneInfo(nome)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("fuso desconhecido") from exc
        return nome

    @field_validator("hora_compra")
    @classmethod
    def _hora_local(cls, hora: time) -> time:
        if hora.tzinfo is not None:
            raise ValueError("informe hora local sem deslocamento")
        return hora


class Lembrete(_Dados):
    tenant_id: Id
    loja_id: Id
    produto: Id
    falta: Id
    motivo: Motivo
    previsto_em: AwareDatetime


def _em_utc(local: datetime, fuso: ZoneInfo) -> datetime:
    # Na hora repetida usa a primeira ocorrência. Na lacuna, avança pelo salto do relógio.
    return local.replace(tzinfo=fuso, fold=0).astimezone(UTC)


def _previsao(loja: Loja, fato: Evento) -> datetime:
    fuso = ZoneInfo(loja.fuso)
    inicio = fato.em.astimezone(UTC)
    local = inicio.astimezone(fuso)
    if fato.tipo in ("comprou", "adiou_compra", "adiou_entrega"):
        return _em_utc(local.replace(tzinfo=None) + timedelta(days=1), fuso)
    if fato.produto in loja.criticos:
        return inicio
    dias = (loja.dia_compra - local.weekday()) % 7
    alvo = datetime.combine(local.date() + timedelta(days=dias), loja.hora_compra)
    if _em_utc(alvo, fuso) < inicio:
        alvo += timedelta(days=7)
    return _em_utc(alvo, fuso)


def _pendencias(loja: Loja, ate: datetime) -> Iterable[Lembrete]:
    # O histórico pode chegar fora de ordem ou repetido. Empates preservam o encerramento.
    ordem = {
        "esgotou": 0,
        "comprou": 1,
        "avisou_compra": 2,
        "avisou_entrega": 2,
        "adiou_compra": 3,
        "adiou_entrega": 3,
        "voltou": 4,
        "encerrou": 4,
    }
    fatos = sorted(
        (e for e in loja.eventos if e.em.astimezone(UTC) <= ate),
        key=lambda e: (e.em.astimezone(UTC), ordem[e.tipo]),
    )
    atuais: dict[str, Evento] = {}
    iniciadas: set[tuple[str, str]] = set()
    for fato in fatos:
        produto, falta = fato.produto, fato.falta
        chave = (produto, falta)
        if fato.tipo == "esgotou":
            if chave in iniciadas:
                continue
            if produto in atuais:
                raise ValueError("duas faltas em aberto para o mesmo produto")
            iniciadas.add(chave)
            atuais[produto] = fato
            continue
        if chave not in iniciadas:
            raise ValueError("evento sem registro de falta")
        atual = atuais.get(produto)
        if atual is None or atual.falta != falta:
            continue
        if fato.tipo in ("voltou", "encerrou"):
            del atuais[produto]
        elif fato.tipo == "comprou":
            # A primeira compra encerra a etapa. Repeti-la não muda a data da conferência.
            if atual.motivo == "comprar":
                atuais[produto] = fato
        elif fato.motivo == atual.motivo:
            # Respostas atrasadas de outra etapa não substituem o lembrete atual.
            atuais[produto] = fato

    for fato in atuais.values():
        if fato.tipo not in ("avisou_compra", "avisou_entrega"):
            yield Lembrete(
                tenant_id=loja.tenant_id,
                loja_id=loja.loja_id,
                produto=fato.produto,
                falta=fato.falta,
                motivo=fato.motivo,
                previsto_em=_previsao(loja, fato),
            )


def calcular_agenda(lojas: Iterable[Loja], *, ate: datetime) -> list[Lembrete]:
    """Recompõe a agenda no instante indicado, incluindo avisos futuros ainda pendentes."""
    if ate.utcoffset() is None:
        raise ValueError("instante de corte sem fuso")
    corte = ate.astimezone(UTC)
    agenda: list[Lembrete] = []
    vistas: set[tuple[str, str]] = set()
    for loja in lojas:
        escopo = (loja.tenant_id, loja.loja_id)
        if escopo in vistas:
            raise ValueError("histórico da loja duplicado")
        vistas.add(escopo)
        agenda.extend(_pendencias(loja, corte))
    return sorted(agenda, key=lambda a: (a.previsto_em, a.tenant_id, a.loja_id, a.produto))
