"""Os casos publicados de ``FonteDeCatalogo`` v1, iguais para o fake e para o conector."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from connectors._testing.contract import verificar_contrato
from connectors.google_sheets.client import Resposta
from connectors.google_sheets.tests.simulado import (
    COLUNAS,
    SUCO,
    TORTA_G,
    TORTA_P,
    GoogleSimulado,
    fonte,
    planilha,
)
from contracts.catalogo import FonteDeCatalogo
from contracts.fakes.catalogo import (
    CenarioDaFonte,
    casos_da_fonte,
    cenario_da_fonte_falsa,
    escopo_ficticio,
)

OUTRA_VERSAO = planilha(TORTA_P, TORTA_G, SUCO, formato=("formato", "catalogo-2", "moeda", "BRL"))
SEM_COLUNA = planilha(
    *((linha[0], *linha[2:]) for linha in (TORTA_P, TORTA_G, SUCO)),
    colunas=(COLUNAS[0], *COLUNAS[2:]),
)


def cenario(incompativel: bytes) -> CenarioDaFonte:
    valida = planilha(TORTA_P, TORTA_G, SUCO)
    return CenarioDaFonte(
        escopo=escopo_ficticio(),
        linhas=(3, 4, 5),
        valida=fonte(valida),
        ultimo_preco_ilegivel=fonte(
            planilha(TORTA_P, TORTA_G, ("S", "Suco", "a combinar", SUCO[3]))
        ),
        primeiro_nome_vazio=fonte(planilha((TORTA_P[0], None, *TORTA_P[2:]), TORTA_G, SUCO)),
        id_repetido=fonte(planilha(TORTA_P, TORTA_G, ("P", *SUCO[1:]))),
        variacao_repetida=fonte(planilha(TORTA_P, (*TORTA_G[:5], "PEQUENA"), SUCO)),
        moeda_invalida=fonte(
            planilha(TORTA_P, TORTA_G, SUCO, formato=("formato", "catalogo-1", "moeda", "XXX"))
        ),
        sem_itens=fonte(planilha()),
        formato_incompativel=fonte(incompativel),
        indisponivel=fonte(GoogleSimulado(b"", na_planilha=lambda: Resposta(200, valida[:-9]))),
    )


@pytest.mark.parametrize(
    "factory",
    [cenario_da_fonte_falsa, lambda: cenario(OUTRA_VERSAO), lambda: cenario(SEM_COLUNA)],
    ids=["fake", "conector-outra-versao", "conector-sem-coluna"],
)
def test_casos_de_contrato(factory: Callable[[], CenarioDaFonte]) -> None:
    verificar_contrato(factory, casos_da_fonte())


def test_fonte_cumpre_o_protocolo() -> None:
    assert isinstance(fonte(planilha(SUCO)), FonteDeCatalogo)
