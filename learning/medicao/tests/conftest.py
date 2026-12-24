"""Banco dos testes `banco` da medição (ADR-83).

Cria o schema `learning` no banco isolado da execução (`banco_isolado`, do `conftest.py` da raiz) e
aplica `migrations/learning/` com o papel dono. `learning/` não importa o core, então os arquivos
rodam direto; o papel da aplicação recebe só `SELECT` e `INSERT`, que é o que o registro usa.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations" / "learning"
DONO = "fizzit_owner"


def _url(valor: str) -> str:
    return (
        make_url(valor).set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    )


@pytest.fixture(scope="session")
def engine_medicao_admin(banco_isolado: Any) -> Iterator[Engine]:
    admin = create_engine(_url(banco_isolado.admin_url), isolation_level="AUTOCOMMIT")
    app = make_url(banco_isolado.app_url).username
    with admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS learning CASCADE"))
        con.execute(text(f'CREATE SCHEMA learning AUTHORIZATION "{DONO}"'))
        con.execute(text(f'GRANT USAGE ON SCHEMA learning TO "{app}"'))
        con.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{DONO}" IN SCHEMA learning '
                f'GRANT SELECT, INSERT ON TABLES TO "{app}"'
            )
        )
        con.execute(text(f'SET ROLE "{DONO}"'))
        driver = con.connection.driver_connection
        assert driver is not None
        for arquivo in sorted(MIGRATIONS.glob("*.sql")):
            driver.execute(arquivo.read_text(encoding="utf-8"))
        con.execute(text("RESET ROLE"))
    yield admin
    with admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS learning CASCADE"))
    admin.dispose()


@pytest.fixture
def engine_medicao(banco_isolado: Any, engine_medicao_admin: Engine) -> Iterator[Engine]:
    """Engine do papel da aplicação, com as tabelas vazias."""
    with engine_medicao_admin.connect() as con:
        con.execute(text("TRUNCATE learning.medicao_fatos, learning.medicao_conversas"))
    engine = create_engine(_url(banco_isolado.app_url), pool_size=8, max_overflow=0)
    yield engine
    engine.dispose()
