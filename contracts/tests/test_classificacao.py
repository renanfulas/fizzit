"""Todo campo de modelo publicado em contracts/ declara classe de dado (ADR-37)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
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
)
from contracts.conta import LojaRef, TenantContext
from contracts.dinheiro import Money

FORA_DA_VARREDURA = {"tests", "examples", "fakes"}


def modelos_publicados() -> list[type[BaseModel]]:
    modelos: list[type[BaseModel]] = []
    for info in pkgutil.iter_modules(contracts.__path__, "contracts."):
        if info.name.rsplit(".", 1)[-1] in FORA_DA_VARREDURA:
            continue
        modulo = importlib.import_module(info.name)
        for _, objeto in inspect.getmembers(modulo, inspect.isclass):
            if (
                issubclass(objeto, BaseModel)
                and objeto is not BaseModel
                and objeto.__module__ == modulo.__name__
            ):
                modelos.append(objeto)
    return modelos


def test_varredura_encontra_os_modelos() -> None:
    nomes = {m.__name__ for m in modelos_publicados()}
    assert {"Money", "TenantContext", "EmpresaRef", "MarcaRef", "LojaRef"} <= nomes
    assert "LocalEstoqueRef" in nomes


@pytest.mark.parametrize("modelo", modelos_publicados(), ids=lambda m: m.__name__)
def test_todo_campo_tem_classe(modelo: type[BaseModel]) -> None:
    assert campos_sem_classe(modelo) == []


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
