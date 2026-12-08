"""Classe de dado de cada campo de contrato (ADR-37). Versão: v1.

Todo campo de modelo publicado em ``contracts/`` declara uma classe com
``Annotated[T, classe(...)]``. A classe vai para os metadados do campo e para o JSON Schema na
chave ``x-classe-de-dado``, de onde o core, os conectores, os packs e o aprendizado a leem para
decidir cifra, máscara de log e trace, retenção e exportação.
Este módulo só descreve a classe; quem aplica a regra é quem consome. ``modelos_sem_classe`` varre
um pacote e todos os seus subpacotes, para que nenhum modelo publicado escape da regra.

Campo cujo tipo é outro modelo (por exemplo um ``Money`` dentro de um total) declara a classe do
valor inteiro. As classes dos campos internos valem quando o modelo aparece sozinho.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Collection
from enum import StrEnum
from types import ModuleType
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


def modelos_do_pacote(
    pacote: ModuleType, *, ignorar: Collection[str] = ()
) -> list[type[BaseModel]]:
    """Modelos Pydantic definidos no pacote e em todos os subpacotes, em qualquer profundidade.

    Desce com ``pkgutil.walk_packages`` e importa cada módulo encontrado. Módulo ou subpacote cujo
    nome (qualquer trecho entre pontos abaixo do pacote) está em ``ignorar`` fica de fora, com tudo
    o que há abaixo dele (o ``__init__`` de um subpacote ignorado ainda é importado pelo
    ``walk_packages`` para descer, mas nada dele entra na lista). Só entram classes definidas no
    próprio módulo, não as reexportadas. Erros de importação sobem para quem chamou.
    """
    modulos: list[ModuleType] = [pacote]
    prefixo = pacote.__name__ + "."
    for info in pkgutil.walk_packages(pacote.__path__, prefixo):
        trechos = info.name.removeprefix(prefixo).split(".")
        if any(trecho in ignorar for trecho in trechos):
            continue
        modulos.append(importlib.import_module(info.name))
    modelos: list[type[BaseModel]] = []
    for modulo in modulos:
        for _, objeto in inspect.getmembers(modulo, inspect.isclass):
            if (
                issubclass(objeto, BaseModel)
                and objeto is not BaseModel
                and objeto.__module__ == modulo.__name__
            ):
                modelos.append(objeto)
    return modelos


def modelos_sem_classe(
    pacote: ModuleType, *, ignorar: Collection[str] = ()
) -> dict[str, list[str]]:
    """Campos sem classe de dado em cada modelo do pacote e dos subpacotes (vazio quando todos têm).

    A chave é ``modulo.Modelo``; o valor, a lista de ``campos_sem_classe``. Mesma varredura de
    ``modelos_do_pacote``.
    """
    faltas: dict[str, list[str]] = {}
    for modelo in modelos_do_pacote(pacote, ignorar=ignorar):
        campos = campos_sem_classe(modelo)
        if campos:
            faltas[f"{modelo.__module__}.{modelo.__qualname__}"] = campos
    return faltas
