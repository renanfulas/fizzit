"""Proposta v1: só ids e intenções."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.catalogo import LIMITE_DE_IDS
from contracts.examples import proposta as exemplos
from contracts.proposta import IntencaoProposta, ItemProposto, Proposta, esquema_da_proposta


def test_exemplos_validos() -> None:
    proposta = Proposta.model_validate(exemplos.PROPOSTA)
    assert proposta.ids_de_itens == ("G",)
    assert Proposta.model_validate_json(proposta.model_dump_json()) == proposta
    assert Proposta.model_validate(exemplos.AMBIGUA).ids_de_itens == ("P", "G")
    assert Proposta.model_validate(exemplos.NAO_LOCALIZADA).ids_de_itens == ()
    assert Proposta.model_validate(exemplos.PARA_PESSOA).intencoes == ()


@pytest.mark.parametrize("dados", exemplos.INVALIDAS.values(), ids=exemplos.INVALIDAS)
def test_proposta_invalida(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Proposta.model_validate(dados)


def _folhas(no: Any, caminho: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(no, dict):
        if no.get("type") in ("string", "integer", "number"):
            yield caminho, no
        for chave, valor in no.items():
            yield from _folhas(valor, f"{caminho}/{chave}")
    elif isinstance(no, list):
        for valor in no:
            yield from _folhas(valor, caminho)


def test_nenhum_campo_aceita_texto_livre_nem_valor() -> None:
    """Texto só com enum ou formato sem espaço; número só na quantidade e no esquema."""
    folhas = list(_folhas(Proposta.model_json_schema()))
    assert folhas
    for caminho, folha in folhas:
        if folha["type"] == "string":
            assert "enum" in folha or " " not in folha["pattern"], caminho
        else:
            assert folha["type"] == "integer", caminho
            assert "/quantidade" in caminho or "/esquema" in caminho, caminho


def test_ids_cabem_numa_consulta() -> None:
    def proposta(total: int) -> Proposta:
        ids = [f"i{n}" for n in range(total)]
        itens = tuple(ItemProposto(candidatos=tuple(ids[n : n + 10])) for n in range(0, total, 10))
        return Proposta(
            intencoes=tuple(
                IntencaoProposta(nome="consultar_item", itens=itens[n : n + 10])
                for n in range(0, len(itens), 10)
            )
        )

    assert len(proposta(LIMITE_DE_IDS).ids_de_itens) == LIMITE_DE_IDS
    with pytest.raises(ValidationError):
        proposta(LIMITE_DE_IDS + 1)


def test_erro_nao_repete_a_saida_do_modelo() -> None:
    with pytest.raises(ValidationError) as erro:
        Proposta.model_validate({"pessoa": "Cliente Teste"})
    assert "Cliente Teste" not in str(erro.value)


def test_esquema_fecha_as_intencoes_e_e_estavel() -> None:
    texto = esquema_da_proposta(["b_item", "a_item"])
    assert texto == esquema_da_proposta(["a_item", "b_item", "a_item"])
    esquema = json.loads(texto)
    nome = esquema["$defs"]["IntencaoProposta"]["properties"]["nome"]
    assert nome == {"enum": ["a_item", "b_item"], "type": "string"}
    assert esquema["additionalProperties"] is False
    assert "x-classe-de-dado" not in texto and "ADR" not in texto and "Versão" not in texto
    assert "Só se o cliente disse quantos." in texto
    with pytest.raises(ValueError):
        esquema_da_proposta([])
