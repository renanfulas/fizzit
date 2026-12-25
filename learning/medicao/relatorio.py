"""Métricas do copiloto a partir dos fatos de medição (ADR-70, ADR-76).

Função pura: não sorteia grupo, não suprime sugestão e não aprova gate. Toda métrica expõe
numerador e denominador. Sem denominador, ou sem o fato que a mede, o valor é ``None``
(indisponível), nunca zero.

- **Coorte:** conversa cuja ``conversa_atribuida`` caiu em ``[desde, ate)``, com os fatos que
  vieram depois.
- **Versões:** um recorte por configuração publicada. Conversa com fatos de duas versões fica fora
  dos recortes e é contada à parte.
- **Custo:** os fatos não têm custo nem pedido (ADR-15); quem opera informa os totais do recorte.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, model_validator

from contracts.conta import ContaDivergente, TenantContext
from contracts.dinheiro import Money
from contracts.medicao import (
    ConversaAtribuida,
    ConversaEncerrada,
    DesfechoDaConversa,
    FatoDeMedicao,
    GrupoDaConversa,
    GrupoDivergente,
    IntervencaoHumana,
    SugestaoElegivel,
    SugestaoExibida,
    SugestaoRevisada,
    UsoDaSugestao,
    VersoesDoCopiloto,
)
from contracts.modelo import ModeloImutavel

_USADAS = (UsoDaSugestao.USADA, UsoDaSugestao.USADA_COM_MUDANCA)


@dataclass(frozen=True)
class Razao:
    """``numerador / denominador``. ``numerador=None`` é "não medido"."""

    numerador: int | None
    denominador: int

    @property
    def valor(self) -> float | None:
        if self.numerador is None or self.denominador == 0:
            return None
        return self.numerador / self.denominador


@dataclass(frozen=True)
class MedidasDoGrupo:
    conversas: int
    com_intervencao: Razao
    segundos_humanos_por_conversa: Razao
    """Só conversas com intervenção e todo o tempo medido entram no denominador."""
    conclusao: Razao
    abandono: Razao
    sem_desfecho: int
    sugestoes_elegiveis: int
    exibicao: Razao
    aproveitamento: Razao
    """Usadas, com ou sem mudança, por sugestão elegível. Não diz se o uso foi correto."""
    aproveitamento_correto: Razao
    """Sempre indisponível: os fatos v1 não trazem a revisão de catálogo e política."""
    usos: Mapping[UsoDaSugestao, int]
    """A última decisão por sugestão elegível; a diferença para o total está sem revisão."""


@dataclass(frozen=True)
class Recorte:
    versoes: VersoesDoCopiloto
    com_sugestao: MedidasDoGrupo
    sem_sugestao: MedidasDoGrupo
    dias: int
    """Dias inteiros entre a primeira e a última atribuição do recorte."""

    @property
    def conversas(self) -> int:
        return self.com_sugestao.conversas + self.sem_sugestao.conversas


@dataclass(frozen=True)
class Relatorio:
    recortes: tuple[Recorte, ...]
    conversas_sem_atribuicao: int
    conversas_com_versoes_misturadas: int


def _ordem(fato: FatoDeMedicao) -> tuple[datetime, str, str]:
    return fato.ocorrido_em, fato.tipo, fato.origem


def _medidas(grupo: GrupoDaConversa, conversas: Sequence[list[FatoDeMedicao]]) -> MedidasDoGrupo:
    fatos = [fato for conversa in conversas for fato in conversa]

    elegiveis = {(f.conversa, f.sugestao) for f in fatos if isinstance(f, SugestaoElegivel)}
    exibidas = [f for f in fatos if isinstance(f, SugestaoExibida)]
    revisadas = [f for f in fatos if isinstance(f, SugestaoRevisada)]
    # ``fatos`` está em ordem de ocorrência por conversa: a última revisão vence.
    decisoes = {
        (f.conversa, f.sugestao): f.uso for f in revisadas if (f.conversa, f.sugestao) in elegiveis
    }
    usos = {uso: n for uso in UsoDaSugestao if (n := list(decisoes.values()).count(uso))}

    com_intervencao = 0
    medidas: list[int] = []
    for conversa in conversas:
        tempos = [f.segundos for f in conversa if isinstance(f, IntervencaoHumana)]
        if not tempos:
            continue
        com_intervencao += 1
        conhecidos = [t for t in tempos if t is not None]
        if len(conhecidos) == len(tempos):
            medidas.append(sum(conhecidos))

    desfechos = []
    for conversa in conversas:
        encerramentos = [f for f in conversa if isinstance(f, ConversaEncerrada)]
        if encerramentos:
            desfechos.append(encerramentos[-1].desfecho)

    def por_desfecho(desfecho: DesfechoDaConversa) -> Razao:
        return Razao(desfechos.count(desfecho) if desfechos else None, len(desfechos))

    exibicao = len({(f.conversa, f.sugestao) for f in exibidas} & elegiveis) if exibidas else None
    usadas = sum(usos.get(uso, 0) for uso in _USADAS) if revisadas else None
    return MedidasDoGrupo(
        conversas=len(conversas),
        com_intervencao=Razao(com_intervencao or None, len(conversas)),
        segundos_humanos_por_conversa=Razao(sum(medidas) if medidas else None, len(medidas)),
        conclusao=por_desfecho(DesfechoDaConversa.CONCLUIDA),
        abandono=por_desfecho(DesfechoDaConversa.ABANDONADA),
        sem_desfecho=len(conversas) - len(desfechos),
        sugestoes_elegiveis=len(elegiveis),
        # No grupo sem sugestão nada é exibido: não se aplica.
        exibicao=Razao(exibicao if grupo is GrupoDaConversa.COM_SUGESTAO else None, len(elegiveis)),
        aproveitamento=Razao(
            usadas if grupo is GrupoDaConversa.COM_SUGESTAO else None, len(elegiveis)
        ),
        aproveitamento_correto=Razao(None, len(elegiveis)),
        usos=usos,
    )


def medir(
    contexto: TenantContext,
    fatos: Iterable[FatoDeMedicao],
    *,
    desde: datetime,
    ate: datetime,
) -> Relatorio:
    """Mede os fatos de uma conta. Repetir um fato não muda nada."""
    if desde.utcoffset() is None or ate.utcoffset() is None:
        raise ValueError("período sem fuso")
    unicos: dict[tuple[str, str], FatoDeMedicao] = {}
    for fato in fatos:
        if fato.tenant_id != contexto.tenant_id:
            raise ContaDivergente(contexto.tenant_id, fato.tenant_id)
        unicos.setdefault((fato.tipo, fato.origem), fato)
    conversas: dict[str, list[FatoDeMedicao]] = {}
    for fato in sorted(unicos.values(), key=_ordem):
        conversas.setdefault(fato.conversa, []).append(fato)

    sem_atribuicao = misturadas = 0
    coortes: dict[VersoesDoCopiloto, list[tuple[datetime, list[FatoDeMedicao]]]] = {}
    for conversa in conversas.values():
        if len({f.grupo for f in conversa}) > 1:
            raise GrupoDivergente
        atribuicao = next((f for f in conversa if isinstance(f, ConversaAtribuida)), None)
        if atribuicao is None:
            sem_atribuicao += any(desde <= f.ocorrido_em < ate for f in conversa)
        elif desde <= atribuicao.ocorrido_em < ate:
            if len({f.versoes for f in conversa}) > 1:
                misturadas += 1
            else:
                coorte = coortes.setdefault(atribuicao.versoes, [])
                coorte.append((atribuicao.ocorrido_em, conversa))

    recortes = []
    for versoes in sorted(coortes, key=lambda v: tuple(v.model_dump().values())):
        entradas = [entrada for entrada, _ in coortes[versoes]]
        por_grupo = {
            grupo: _medidas(grupo, [c for _, c in coortes[versoes] if c[0].grupo is grupo])
            for grupo in GrupoDaConversa
        }
        recortes.append(
            Recorte(
                versoes=versoes,
                com_sugestao=por_grupo[GrupoDaConversa.COM_SUGESTAO],
                sem_sugestao=por_grupo[GrupoDaConversa.SEM_SUGESTAO],
                dias=(max(entradas) - min(entradas)).days,
            )
        )
    return Relatorio(tuple(recortes), sem_atribuicao, misturadas)


# ---------------------------------------------------------------------------------------------
# Custo
# ---------------------------------------------------------------------------------------------


class CustosInformados(ModeloImutavel):
    """Totais do recorte, levantados fora dos fatos. ``None`` é não medido, nunca zero.

    ``humano`` inclui atendimento, implantação, suporte e intervenção.
    """

    tecnico: Money | None
    humano: Money | None
    pedidos: Annotated[int, Field(strict=True, ge=0)] | None

    @model_validator(mode="after")
    def _sem_custo_negativo(self) -> Self:
        if any(c is not None and c.centavos < 0 for c in (self.tecnico, self.humano)):
            raise ValueError("custo negativo")
        return self


@dataclass(frozen=True)
class CustoPorUnidade:
    """Totais e denominador. A média é em centavos inteiros, metade para cima."""

    unidades: int | None
    tecnico: Money | None
    humano: Money | None

    @property
    def total(self) -> Money | None:
        if self.tecnico is None or self.humano is None:
            return None
        return self.tecnico.somar(self.humano)

    def _media(self, custo: Money | None) -> Money | None:
        if custo is None or not self.unidades:
            return None
        centavos = (2 * custo.centavos + self.unidades) // (2 * self.unidades)
        return Money(centavos=centavos, moeda=custo.moeda)

    @property
    def tecnico_medio(self) -> Money | None:
        return self._media(self.tecnico)

    @property
    def humano_medio(self) -> Money | None:
        return self._media(self.humano)

    @property
    def total_medio(self) -> Money | None:
        return self._media(self.total)


def custo_por_conversa(recorte: Recorte, custos: CustosInformados) -> CustoPorUnidade:
    return CustoPorUnidade(recorte.conversas, custos.tecnico, custos.humano)


def custo_por_pedido(custos: CustosInformados) -> CustoPorUnidade:
    """Sem pedido, o custo por pedido é indisponível."""
    return CustoPorUnidade(custos.pedidos, custos.tecnico, custos.humano)


# ---------------------------------------------------------------------------------------------
# Amostra
# ---------------------------------------------------------------------------------------------


class SituacaoDaAmostra(StrEnum):
    """Fala só do tamanho da amostra; "suficiente" não aprova o gate."""

    PENDENTE = "pendente"
    INSUFICIENTE = "insuficiente"
    SUFICIENTE = "suficiente"


class MinimoDeAmostra(ModeloImutavel):
    """Declarado por quem opera antes da observação; sem valor padrão (ADR-119)."""

    conversas_por_grupo: Annotated[int, Field(strict=True, ge=1)]
    sugestoes_elegiveis: Annotated[int, Field(strict=True, ge=1)]
    """No grupo com sugestão."""
    dias: Annotated[int, Field(strict=True, ge=14)]
    """Ao menos 14 (ADR-70)."""


def situacao_da_amostra(recorte: Recorte, minimo: MinimoDeAmostra | None) -> SituacaoDaAmostra:
    if minimo is None:
        return SituacaoDaAmostra.PENDENTE
    basta = (
        min(recorte.com_sugestao.conversas, recorte.sem_sugestao.conversas)
        >= minimo.conversas_por_grupo
        and recorte.com_sugestao.sugestoes_elegiveis >= minimo.sugestoes_elegiveis
        and recorte.dias >= minimo.dias
    )
    return SituacaoDaAmostra.SUFICIENTE if basta else SituacaoDaAmostra.INSUFICIENTE
