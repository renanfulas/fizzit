"""Fixtures dos testes do pedido."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine

from core.base.api import criar_engine
from core.kernel.tests.apoio_pagamentos import Cena
from core.kernel.tests.apoio_pedido import KernelNoBanco


@pytest.fixture(scope="session")
def engine_paralelo(engine_app: Engine) -> Iterator[Engine]:
    """Conexões de verdade em paralelo: `engine_app` tem uma só."""
    engine = criar_engine(engine_app.url.render_as_string(hide_password=False), pool_size=6)
    yield engine
    engine.dispose()


@pytest.fixture
def kernel(engine_paralelo: Engine) -> KernelNoBanco:
    return KernelNoBanco(engine_paralelo)


@pytest.fixture
def cena(engine_paralelo: Engine) -> Cena:
    return Cena.nova(engine_paralelo)
