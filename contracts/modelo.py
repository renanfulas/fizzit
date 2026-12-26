"""Base comum dos modelos de valor publicados em ``contracts/``. Versão: v1.

O Pydantic valida no construtor e no ``model_validate``, mas não no ``model_copy(update=...)`` nem
no ``model_construct``: por esses dois caminhos um ``Money`` sairia com ``float`` ou uma referência
com ``tenant_id`` fora do formato. ``ModeloImutavel`` fecha os dois: toda cópia e toda construção
passam pela validação do contrato. Só chamar a implementação do ``BaseModel`` de propósito
(``BaseModel.model_construct.__func__``) escapa, e isso fica fora da garantia.

``SemEntradaNoErro`` é a base de quem tem dado pessoal: o ``ValidationError`` do Pydantic guarda a
entrada em ``errors()`` e ``json()``, mesmo com ``hide_input_in_errors``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, GetCoreSchemaHandler, ValidationError, WrapValidator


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


def _validar_sem_guardar_entrada[T](modelo: str, validar: Callable[[], T]) -> T:
    """Valida; no erro ficam campo, tipo e mensagem, e a entrada sai até de ``errors()``."""
    try:
        return validar()
    except ValidationError as erro:
        linhas = erro.errors(include_url=False, include_input=False)
    raise ValidationError.from_exception_data(
        modelo,
        [
            {"type": e["type"], "loc": e["loc"], "input": None, "ctx": e.get("ctx", {})}
            for e in linhas
        ],
        hide_input=True,
    )


class SemEntradaNoErro(BaseModel):
    """Modelo cujo ``ValidationError`` não guarda a entrada, nem em ``errors()``. Versão: v1.

    Vale no construtor, em ``model_validate``, dentro de outro modelo e em ``model_validate_json``,
    inclusive com JSON malformado. O erro continua ``ValidationError``, com campo, tipo e mensagem;
    ``input`` é sempre ``None``.

    Fora da garantia: JSON malformado lido por outro caminho (``TypeAdapter.validate_json`` ou um
    modelo sem esta base), que o Pydantic recusa antes de chegar aqui; e o que o próprio erro cita,
    como o nome de um campo extra.
    """

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> Any:
        """Envolve o modelo inteiro, inclusive os validadores que a subclasse declara."""

        def validar_por_fora(dados: Any, validar: Callable[[Any], Any]) -> Any:
            return _validar_sem_guardar_entrada(cls.__name__, lambda: validar(dados))

        return WrapValidator(validar_por_fora).__get_pydantic_core_schema__(source, handler)

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **opcoes: Any) -> Self:
        """Como o do Pydantic. JSON malformado também não deixa o texto no erro."""
        validar = super().model_validate_json
        return _validar_sem_guardar_entrada(cls.__name__, lambda: validar(json_data, **opcoes))
