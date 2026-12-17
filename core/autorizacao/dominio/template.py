"""Template do canal da equipe: campo de classe pessoal reprova (ADR-74, ADR-37). Regra pura.

A mensagem da equipe leva número do pedido, loja, itens, total e botões; nunca telefone, endereço,
documento, texto livre do cliente nem dado sensível. Detalhe pessoal vai por link autenticado
(ADR-92), fora do template.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel

from contracts.classificacao import ClasseDeDado, classe_do_campo

CLASSES_PERMITIDAS = frozenset(
    {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA, ClasseDeDado.FINANCEIRA_FISCAL}
)


class TemplateDaEquipeReprovado(ValueError):
    """Campo de classe pessoal, sensível ou sem classe num template do canal da equipe."""


def validar_template_da_equipe(campos: Mapping[str, ClasseDeDado | None]) -> None:
    """Reprova se algum campo for pessoal ou sensível, ou não declarar classe (nome no erro)."""
    ruins = sorted(n for n, c in campos.items() if c is None or c not in CLASSES_PERMITIDAS)
    if ruins:
        raise TemplateDaEquipeReprovado(
            "campos fora das classes permitidas no canal da equipe: " + ", ".join(ruins)
        )


def validar_modelo_da_equipe(modelo: type[BaseModel]) -> None:
    """Mesma regra sobre os campos de um modelo Pydantic com `classe(...)` (`contracts`)."""
    validar_template_da_equipe({n: classe_do_campo(modelo, n) for n in modelo.model_fields})
