"""Classe de dado de cada campo de contrato (ADR-37). Versão: v1.

Todo campo de modelo publicado em ``contracts/`` declara uma classe com
``Annotated[T, classe(...)]``. A classe vai para os metadados do campo e para o JSON Schema na
chave ``x-classe-de-dado``, de onde o core, os conectores, os packs e o aprendizado a leem para
decidir cifra, máscara de log e trace, retenção e exportação.
Este módulo só descreve a classe; quem aplica a regra é quem consome.

Campo cujo tipo é outro modelo (por exemplo um ``Money`` dentro de um total) declara a classe do
valor inteiro. As classes dos campos internos valem quando o modelo aparece sozinho.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

CHAVE_JSON_SCHEMA = "x-classe-de-dado"


class ClasseDeDado(StrEnum):
    """Classes de dado da ADR-37, da menos à mais restrita. Versão: v1."""

    PUBLICA = "publica"
    INTERNA = "interna"
    PESSOAL = "pessoal"
    SENSIVEL = "sensivel"
    FINANCEIRA_FISCAL = "financeira_fiscal"


def classe(valor: ClasseDeDado) -> Any:
    """Marca para ``Annotated``: grava a classe no campo e no JSON Schema.

    Devolve um ``FieldInfo`` do Pydantic; combine com outro ``Field`` no mesmo ``Annotated`` se
    precisar de restrições extras.
    """
    return Field(json_schema_extra={CHAVE_JSON_SCHEMA: valor.value})


def classe_do_campo(modelo: type[BaseModel], nome: str) -> ClasseDeDado | None:
    """Classe declarada no campo ``nome`` do modelo, ou ``None`` se o campo não declarou.

    Levanta ``KeyError`` se o campo não existe no modelo.
    """
    extra = modelo.model_fields[nome].json_schema_extra
    if not isinstance(extra, dict):
        return None
    valor = extra.get(CHAVE_JSON_SCHEMA)
    if not isinstance(valor, str):
        return None
    return ClasseDeDado(valor)


def campos_sem_classe(modelo: type[BaseModel]) -> list[str]:
    """Nomes dos campos do modelo que não declaram classe de dado (lista vazia quando todos têm)."""
    return [nome for nome in modelo.model_fields if classe_do_campo(modelo, nome) is None]
