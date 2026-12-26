"""JSON Schema de um modelo do contrato no formato que vai ao provedor de modelo. Versão: v1.

O texto é estável: a mesma definição dá os mesmos bytes, o que aproveita o cache de prompt
(ADR-86). Saem do schema a classe de dado, os títulos gerados, os docstrings das classes (que citam
regras internas) e os ``pattern``, que nem todo provedor aceita. O que sai não deixa de valer:
quem recebe a saída do modelo valida pelo modelo Pydantic, nunca pelo schema.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from contracts.classificacao import CHAVE_JSON_SCHEMA

_FORA = frozenset({CHAVE_JSON_SCHEMA, "title", "pattern"})
_MAPAS_DE_NOMES = frozenset({"properties", "$defs"})


def esquema_do_modelo(modelo: type[BaseModel]) -> dict[str, Any]:
    """Schema do modelo sem os metadados internos. A descrição de cada campo fica."""
    limpo: dict[str, Any] = _limpar(modelo.model_json_schema())
    return limpo


def em_texto(esquema: dict[str, Any]) -> str:
    """Schema como JSON compacto, com chaves ordenadas."""
    return json.dumps(esquema, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _limpar(no: Any) -> Any:
    if isinstance(no, list):
        return [_limpar(valor) for valor in no]
    if not isinstance(no, dict):
        return no
    do_docstring = "properties" in no or "enum" in no or no.get("type") == "object"
    saida: dict[str, Any] = {}
    for chave, valor in no.items():
        if chave in _FORA or (chave == "description" and do_docstring):
            continue
        if chave in _MAPAS_DE_NOMES:
            # Aqui as chaves são nomes de campo ou de definição, não palavras do JSON Schema.
            saida[chave] = {nome: _limpar(definicao) for nome, definicao in valor.items()}
        else:
            saida[chave] = _limpar(valor)
    return saida
