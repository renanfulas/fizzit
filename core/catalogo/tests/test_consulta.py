"""Bordas da consulta: termo do cliente é dado, cursor adulterado não passa, erro não vaza id."""

from __future__ import annotations

import base64
import json

import pytest
from sqlalchemy import Engine

from contracts.catalogo import (
    LIMITE_DA_PAGINA,
    CursorInvalido,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    PaginaDeCatalogo,
    chave_de_texto,
)
from contracts.fakes.catalogo import AUTOR_FICTICIO, carga_ficticia, item_ficticio
from core.catalogo.tests.apoio import CatalogoNoBanco, novos_escopos

pytestmark = pytest.mark.banco


def _publicar(engine: Engine, escopo: EscopoDoCatalogo, quantos: int = 0) -> None:
    itens = [item_ficticio(f"i{n:03}", f"Item {n:03}", 100 + n) for n in range(quantos)]
    CatalogoNoBanco(engine).publicacao.publicar(
        carga_ficticia(escopo, *itens), esperada=None, autor=AUTOR_FICTICIO
    )


def _pagina(
    engine: Engine, escopo: EscopoDoCatalogo, filtro: FiltroDeCatalogo, cursor: str | None = None
) -> PaginaDeCatalogo:
    pagina = CatalogoNoBanco(engine).consulta.buscar(escopo, filtro, cursor)
    assert isinstance(pagina, PaginaDeCatalogo)
    return pagina


@pytest.mark.parametrize("termo", ["%", "_", "' OR 1=1 --", "\\", "torta%", "a\x00b", "\x00"])
def test_termo_e_dado_e_nao_curinga_nem_sql(engine_app: Engine, termo: str) -> None:
    escopo = novos_escopos(engine_app).norte
    _publicar(engine_app, escopo)
    assert _pagina(engine_app, escopo, FiltroDeCatalogo(termo=termo)).itens == ()


def test_termo_so_de_espaco_lista_tudo(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _publicar(engine_app, escopo)
    assert len(_pagina(engine_app, escopo, FiltroDeCatalogo(termo="  ")).itens) == 2


def test_pagina_cheia_exata_nao_promete_outra(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _publicar(engine_app, escopo, LIMITE_DA_PAGINA)
    pagina = _pagina(engine_app, escopo, FiltroDeCatalogo())
    assert len(pagina.itens) == LIMITE_DA_PAGINA and pagina.proxima is None


def test_ordem_segue_o_nome_sem_acento_nem_maiuscula(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    nomes = ["Zebra", "água", "Bolo", "agrião", "Água"]
    itens = [item_ficticio(f"i{n}", nome) for n, nome in enumerate(nomes)]
    CatalogoNoBanco(engine_app).publicacao.publicar(
        carga_ficticia(escopo, *itens), esperada=None, autor=AUTOR_FICTICIO
    )
    lidos = [i.nome for i in _pagina(engine_app, escopo, FiltroDeCatalogo()).itens]
    assert lidos == ["agrião", "água", "Água", "Bolo", "Zebra"]
    assert lidos == sorted(lidos, key=chave_de_texto)


def test_cursor_adulterado_e_recusado_sem_erro_de_banco(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    _publicar(engine_app, escopo, LIMITE_DA_PAGINA + 1)
    primeira = _pagina(engine_app, escopo, FiltroDeCatalogo())
    assert primeira.proxima is not None
    consulta, versao, apos = json.loads(base64.urlsafe_b64decode(primeira.proxima))
    adulterados = [
        primeira.proxima + "!",
        primeira.proxima[:-4],
        "",
        "é",
        *(
            base64.urlsafe_b64encode(json.dumps(valor, separators=(",", ":")).encode()).decode()
            for valor in (
                [consulta, versao, 2**70],
                [consulta, versao, -1],
                [consulta, versao, "1"],
                [consulta, True, apos],
                [consulta, None, apos],
                [consulta, versao],
                {"a": 1},
                1,
            )
        ),
    ]
    for cursor in adulterados:
        with pytest.raises(CursorInvalido):
            CatalogoNoBanco(engine_app).consulta.buscar(escopo, FiltroDeCatalogo(), cursor)
    assert len(_pagina(engine_app, escopo, FiltroDeCatalogo(), primeira.proxima).itens) == 1


def test_id_invalido_nao_aparece_no_erro(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    with pytest.raises(ValueError) as erro:
        CatalogoNoBanco(engine_app).consulta.obter(escopo, ["Cliente Teste"])
    assert "Cliente" not in str(erro.value)
    assert erro.value.__cause__ is None and erro.value.__context__ is None
