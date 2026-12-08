"""Fixtures dos testes `banco` do core (ADR-83, ADR-94).

Provisiona papéis e schema `core` num Postgres descartável e aplica as migrations pelo executor de
`core/base`. Os testes conectam com o papel da aplicação (`FIZZIT_TEST_DATABASE_URL`); só esta
fixture usa o administrador (`FIZZIT_TEST_ADMIN_DATABASE_URL`).

Contrato esperado de `core.base.api` (escrito antes do código, na C0.4a):
- `transacao(engine, tenant_id)`: gerenciador de contexto síncrono que abre a transação, aplica
  `set_config('app.tenant_id', tenant_id, true)`, devolve a conexão SQLAlchemy e confirma ao sair
  (desfaz se houver exceção). Conta vazia ou ausente levanta `SemConta` antes de tocar no banco.
- `aplicar_migracoes(conexao, diretorio)`: executor de SQL puro, em ordem de nome, registrando as
  aplicadas em `core.base_migracoes`; devolve os nomes aplicados.
- `novo_id()`: UUIDv7.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

RAIZ = Path(__file__).resolve().parent.parent
MIGRATIONS = RAIZ / "migrations" / "core"
DONO = "fizzit_owner"


def _url(nome: str) -> str:
    valor = os.environ.get(nome)
    if valor:
        return valor
    if os.environ.get("CI") == "true":
        pytest.fail(f"{nome} ausente no CI (ADR-83)")
    pytest.skip(f"{nome} ausente: teste de banco pulado localmente")


def _sqlalchemy(url: str) -> str:
    return make_url(url).set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine_app() -> Iterator[Engine]:
    """Engine do papel da aplicação, com a base provisionada e migrada."""
    from core.base.api import aplicar_migracoes

    app_url, admin_url = _url("FIZZIT_TEST_DATABASE_URL"), _url("FIZZIT_TEST_ADMIN_DATABASE_URL")
    admin = create_engine(_sqlalchemy(admin_url), isolation_level="AUTOCOMMIT")
    app = make_url(app_url)
    senha = (app.password or "").replace("'", "''")
    with admin.connect() as con:
        for nome, opcoes in ((DONO, "NOLOGIN"), (str(app.username), f"LOGIN PASSWORD '{senha}'")):
            if not con.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": nome}
            ).first():
                con.execute(text(f'CREATE ROLE "{nome}" {opcoes}'))
            con.execute(
                text(f'ALTER ROLE "{nome}" NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE')
            )
        con.execute(text("DROP SCHEMA IF EXISTS core CASCADE"))
        con.execute(text(f'CREATE SCHEMA core AUTHORIZATION "{DONO}"'))
        con.execute(text(f'GRANT USAGE ON SCHEMA core TO "{app.username}"'))
        con.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{DONO}" IN SCHEMA core '
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{app.username}"'
            )
        )
        con.execute(text(f'GRANT "{DONO}" TO CURRENT_USER'))
        con.execute(text(f'SET ROLE "{DONO}"'))
        aplicar_migracoes(con, MIGRATIONS)
        con.execute(text("RESET ROLE"))
    engine = create_engine(_sqlalchemy(app_url), pool_size=1, max_overflow=0)
    yield engine
    engine.dispose()
    with admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS core CASCADE"))
    admin.dispose()


@pytest.fixture(scope="session")
def papel_app(engine_app: Engine) -> str:
    return str(engine_app.url.username)
