"""Regras da pausa pela equipe, sem banco (ADR-143, ADR-145)."""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass
from datetime import timedelta

from contracts.catalogo import Disponibilidade, ItemDeCatalogo
from contracts.disponibilidade import (
    AcaoDeDisponibilidade,
    AjusteAMao,
    AlteracaoAplicada,
    AppDeVenda,
    ComandoDeDisponibilidade,
    ItemAgora,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
    SituacaoAqui,
)


@dataclass(frozen=True, slots=True)
class ConfiguracaoDaPausa:
    """O que a loja publicou para a pausa. Sem valor padrão (ADR-119)."""

    validade_da_lista: timedelta
    apps: tuple[AppDeVenda, ...]


def diverge(comando: ComandoDeDisponibilidade, lista: RevisaoDaAlteracao) -> bool:
    """O comando pede outra coisa que não a lista mostrada? Validade menor pode; maior, não."""
    return (
        comando.acao is not lista.acao
        or set(comando.itens) != {i.item for i in lista.itens}
        or comando.versao_esperada != lista.versao_esperada
        or comando.valida_ate > lista.valida_ate
    )


def situacao(item: str, pausados: Set[str], publicado: ItemDeCatalogo | None) -> SituacaoAqui:
    if item in pausados:
        return SituacaoAqui.PAUSADO
    if publicado is None:
        return SituacaoAqui.FORA_DO_CATALOGO
    if publicado.disponibilidade is Disponibilidade.ESGOTADO:
        return SituacaoAqui.ESGOTADO_NO_CATALOGO
    return SituacaoAqui.DISPONIVEL


def aplicada(
    lista: RevisaoDaAlteracao,
    recibo: ReciboDaAlteracao,
    pausados: Set[str],
    publicados: Mapping[str, ItemDeCatalogo],
    *,
    repetido: bool,
) -> AlteracaoAplicada:
    """O recibo com o estado de agora. O que fazer à mão sai do estado, não do recibo."""
    agora = tuple(
        ItemAgora(**i.model_dump(), situacao=situacao(i.item, pausados, publicados.get(i.item)))
        for i in lista.itens
    )
    pausar = recibo.acao is AcaoDeDisponibilidade.PAUSAR
    alvo = SituacaoAqui.PAUSADO if pausar else SituacaoAqui.DISPONIVEL
    pendentes = tuple(i.item for i in agora if i.situacao is alvo)
    ajustes = tuple(AjusteAMao(app=app, itens=pendentes) for app in lista.apps if pendentes)
    return AlteracaoAplicada(recibo=recibo, agora=agora, ajustes_a_mao=ajustes, repetido=repetido)
