"""Base comum dos modelos de valor publicados em ``contracts/``. Versão: v1.

O Pydantic valida no construtor e no ``model_validate``, mas não no ``model_copy(update=...)`` nem
no ``model_construct``: por esses dois caminhos um ``Money`` sairia com ``float`` ou uma referência
com ``tenant_id`` fora do formato. ``ModeloImutavel`` fecha os dois: toda cópia e toda construção
passam pela validação do contrato. Só chamar a implementação do ``BaseModel`` de propósito
(``BaseModel.model_construct.__func__``) escapa, e isso fica fora da garantia.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self

from pydantic import BaseModel, ConfigDict


class ModeloImutavel(BaseModel):
    """Modelo imutável, sem campos extras, que revalida cópia e construção. Versão: v1.

    Garantias:
    - Imutável (``frozen``) e sem campos extras.
    - ``model_copy`` e ``model_construct`` validam como o construtor: valor fora do contrato
      levanta ``ValidationError``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """Cópia validada: os campos atuais com ``update`` por cima passam por ``model_validate``.

        Levanta ``ValidationError`` se o resultado viola o contrato (tipo, faixa, formato, campo
        extra). ``deep`` é aceito por compatibilidade; o modelo é imutável e a cópia é nova.
        """
        dados = {nome: getattr(self, nome) for nome in type(self).model_fields}
        if update:
            dados.update(update)
        return type(self).model_validate(dados)

    @classmethod
    def model_construct(cls, _fields_set: set[str] | None = None, **values: Any) -> Self:
        """Construção validada: igual a ``model_validate(values)``.

        Levanta ``ValidationError`` como o construtor. ``_fields_set`` é ignorado: os campos
        marcados como definidos são os de ``values``.
        """
        return cls.model_validate(values)
