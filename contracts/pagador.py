"""Quem paga, comum ao pedido e ao pagamento. Versão: v1.

Decisões: ADR-123 (item 8) e ADR-136 (item 6). O e-mail é digitado por quem paga, na página do link,
entra na transação da confirmação e vai só ao provedor. É dado pessoal: não aparece em ``repr``, em
log nem no ``ValidationError`` (``contracts.modelo.SemEntradaNoErro``).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import ConfigDict, Field

from contracts.classificacao import ClasseDeDado, classe
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

EmailDoPagador = Annotated[
    str, Field(min_length=3, max_length=254, pattern=r"^[^@\s\p{C}]+@[^@\s\p{C}]+$")
]
"""E-mail como o pagador o informou, só com a forma conferida. Versão: v1."""


class Pagador(SemEntradaNoErro, ModeloImutavel):
    """Quem paga, só com o que o provedor exige. Versão: v1.

    O e-mail é o do próprio pagador. Sem ele não se constrói ``Pagador``: nem quem chama nem o
    conector usa e-mail padrão, inventado ou da loja.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    email: Annotated[EmailDoPagador, Field(repr=False), classe(ClasseDeDado.PESSOAL)]
