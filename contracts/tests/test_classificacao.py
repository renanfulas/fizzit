"""Todo campo de modelo publicado em contracts/ declara classe de dado (ADR-37)."""

from __future__ import annotations

import sys
import textwrap
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Annotated

import pytest
from pydantic import BaseModel

import contracts
from contracts.classificacao import (
    CHAVE_JSON_SCHEMA,
    ClasseDeDado,
    campos_sem_classe,
    classe,
    classe_do_campo,
    modelos_do_pacote,
    modelos_sem_classe,
)
from contracts.conta import LojaRef, TenantContext
from contracts.dinheiro import Money

FORA_DA_VARREDURA = {"tests", "examples", "fakes"}


def modelos_publicados() -> list[type[BaseModel]]:
    return modelos_do_pacote(contracts, ignorar=FORA_DA_VARREDURA)


def test_varredura_encontra_os_modelos() -> None:
    nomes = {m.__name__ for m in modelos_publicados()}
    assert {"Money", "TenantContext", "EmpresaRef", "MarcaRef", "LojaRef"} <= nomes
    assert "LocalEstoqueRef" in nomes


@pytest.mark.parametrize("modelo", modelos_publicados(), ids=lambda m: m.__name__)
def test_todo_campo_tem_classe(modelo: type[BaseModel]) -> None:
    assert campos_sem_classe(modelo) == []


def test_contracts_inteiro_sem_campo_sem_classe() -> None:
    assert modelos_sem_classe(contracts, ignorar=FORA_DA_VARREDURA) == {}


@pytest.fixture
def pacote_com_subpacotes(tmp_path: Path) -> Iterator[ModuleType]:
    """Pacote temporário: modelo com classe na raiz e modelo sem classe dois níveis abaixo."""
    nome = f"pacote_teste_{uuid.uuid4().hex}"
    raiz = tmp_path / nome
    profundo = raiz / "sub" / "profundo"
    ignorado = raiz / "tests"
    for pasta in (profundo, ignorado):
        pasta.mkdir(parents=True)
    for pasta in (raiz, raiz / "sub", profundo, ignorado):
        (pasta / "__init__.py").write_text("", encoding="utf-8")
    cabecalho = textwrap.dedent(
        """\
        from typing import Annotated
        from pydantic import BaseModel
        from contracts.classificacao import ClasseDeDado, classe
        """
    )
    (raiz / "raso.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class Raso(BaseModel):
                a: Annotated[int, classe(ClasseDeDado.PUBLICA)]
            """
        ),
        encoding="utf-8",
    )
    (profundo / "escondido.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class Escondido(BaseModel):
                a: Annotated[int, classe(ClasseDeDado.PUBLICA)]
                sem: str
            """
        ),
        encoding="utf-8",
    )
    (ignorado / "fixture.py").write_text(
        cabecalho
        + textwrap.dedent(
            """
            class DeTeste(BaseModel):
                sem: str
            """
        ),
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        yield __import__(nome)
    finally:
        sys.path.remove(str(tmp_path))
        for modulo in [m for m in sys.modules if m == nome or m.startswith(nome + ".")]:
            del sys.modules[modulo]


def test_varredura_desce_em_subpacotes(pacote_com_subpacotes: ModuleType) -> None:
    nome = pacote_com_subpacotes.__name__
    modelos = {m.__name__ for m in modelos_do_pacote(pacote_com_subpacotes, ignorar={"tests"})}
    assert modelos == {"Raso", "Escondido"}
    assert modelos_sem_classe(pacote_com_subpacotes, ignorar={"tests"}) == {
        f"{nome}.sub.profundo.escondido.Escondido": ["sem"]
    }
    assert f"{nome}.tests.fixture.DeTeste" in modelos_sem_classe(pacote_com_subpacotes)


def test_classe_aparece_no_json_schema() -> None:
    propriedades = Money.model_json_schema()["properties"]
    assert propriedades["centavos"][CHAVE_JSON_SCHEMA] == "financeira_fiscal"
    assert propriedades["moeda"][CHAVE_JSON_SCHEMA] == "publica"
    assert TenantContext.model_json_schema()["properties"]["tenant_id"][CHAVE_JSON_SCHEMA] == (
        "interna"
    )


def test_leitura_da_classe() -> None:
    assert classe_do_campo(LojaRef, "tenant_id") is ClasseDeDado.INTERNA
    with pytest.raises(KeyError):
        classe_do_campo(LojaRef, "inexistente")


def test_campo_sem_classe_e_detectado() -> None:
    class SemClasse(BaseModel):
        com: Annotated[str, classe(ClasseDeDado.PUBLICA)]
        sem: str

    assert campos_sem_classe(SemClasse) == ["sem"]
