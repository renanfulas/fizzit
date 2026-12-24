"""Fixtures dos testes de aceite da C0.6 em `entrada` (ADR-83, ADR-94).

Nomes próprios (`banco_ingress`, `novo_engine`, `chaves`) para não cruzar com o `banco` que os
testes da C0.4c definem no próprio arquivo.

- `banco_ingress`: esvazia as tabelas de conta do schema `core` e devolve um engine da aplicação
  com pool de uma conexão e espera curta: se a `api` abrir conexão própria por fora da transação
  recebida, o teste falha em segundos em vez de travar.
- `novo_engine`: mais engines iguais, para as threads dos testes de concorrência.
- `chaves`: chave da conta de `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, com mestra
  sorteada por teste.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import Engine

from core.entrada.tests.apoio_ingress import chaves_ficticias, engine_curto, limpar_core


@pytest.fixture
def novo_engine(engine_app: Engine) -> Iterator[Callable[[], Engine]]:
    criados: list[Engine] = []

    def fabricar() -> Engine:
        engine = engine_curto(engine_app)
        criados.append(engine)
        return engine

    yield fabricar
    for engine in criados:
        engine.dispose()


@pytest.fixture
def banco_ingress(engine_admin: Engine, novo_engine: Callable[[], Engine]) -> Engine:
    limpar_core(engine_admin)
    return novo_engine()


@pytest.fixture
def chaves() -> dict[str, Any]:
    return chaves_ficticias()
