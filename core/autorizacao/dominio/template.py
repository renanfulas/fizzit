"""Template do canal da equipe: só os campos da lista, sem classe pessoal (ADR-74, ADR-37).

Regra pura.

A mensagem da equipe leva número do pedido, loja, itens, total e botões; nunca telefone, endereço,
documento, texto livre do cliente nem dado sensível. Detalhe pessoal vai por link autenticado
(ADR-92), fora do template. A classe sozinha não barra texto livre declarado como interno, nem um
dado financeiro que não seja o total: por isso o nome do campo também precisa estar na lista. Campo
novo entra aqui, com revisão.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import get_args

from pydantic import BaseModel

from contracts.classificacao import ClasseDeDado, classe_do_campo

CLASSES_PERMITIDAS = frozenset(
    {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA, ClasseDeDado.FINANCEIRA_FISCAL}
)


# O que a mensagem da equipe leva (ADR-74): número do pedido, loja, itens, total e botões.
CAMPOS_PERMITIDOS = frozenset({"numero_pedido", "loja", "itens", "total", "botoes"})


class TemplateDaEquipeReprovado(ValueError):
    """Campo fora da lista, pessoal, sensível ou sem classe num template do canal da equipe."""


def validar_template_da_equipe(campos: Mapping[str, ClasseDeDado | None]) -> None:
    """Reprova campo fora de `CAMPOS_PERMITIDOS`, pessoal, sensível ou sem classe (nome no erro)."""
    ruins = sorted(
        n for n, c in campos.items() if n not in CAMPOS_PERMITIDOS or c not in CLASSES_PERMITIDAS
    )
    if ruins:
        raise TemplateDaEquipeReprovado(
            "campos fora do permitido no canal da equipe: " + ", ".join(ruins)
        )


def validar_modelo_da_equipe(modelo: type[BaseModel]) -> None:
    """Mesma regra sobre um modelo Pydantic com `classe(...)` (`contracts`).

    A lista vale para os campos da mensagem; nos modelos de dentro (um item, por exemplo), todo
    campo precisa de classe permitida. Tipo aberto (`dict`, `Any`) não é inspecionado.
    """
    validar_template_da_equipe({n: classe_do_campo(modelo, n) for n in modelo.model_fields})
    ruins = sorted(_ruins_por_dentro(modelo, "", set()))
    if ruins:
        raise TemplateDaEquipeReprovado(
            "campos fora das classes permitidas no canal da equipe: " + ", ".join(ruins)
        )


def _submodelos(tipo: object) -> Iterator[type[BaseModel]]:
    """Modelos Pydantic dentro de uma anotação (lista, opcional, união, mapa)."""
    if isinstance(tipo, type) and issubclass(tipo, BaseModel):
        yield tipo
    for argumento in get_args(tipo):
        yield from _submodelos(argumento)


def _ruins_por_dentro(
    modelo: type[BaseModel], caminho: str, vistos: set[type[BaseModel]]
) -> Iterator[str]:
    for nome, campo in modelo.model_fields.items():
        for sub in _submodelos(campo.annotation):
            if sub in vistos:
                continue
            vistos.add(sub)
            for interno in sub.model_fields:
                if classe_do_campo(sub, interno) not in CLASSES_PERMITIDAS:
                    yield f"{caminho}{nome}.{interno}"
            yield from _ruins_por_dentro(sub, f"{caminho}{nome}.", vistos)
