"""Fixtures dos testes `banco` do core (ADR-83, ADR-94).

Provisiona o schema `core` no banco isolado da execução (`banco_isolado`, no `conftest.py` da raiz,
que também cria os papéis globais sob trava) e aplica as migrations pelo executor de `core/base`.
Os testes conectam com o papel da aplicação (`FIZZIT_TEST_DATABASE_URL`, com o banco trocado pelo
isolado); só estas fixtures usam o administrador (`FIZZIT_TEST_ADMIN_DATABASE_URL`). O
provisionamento apaga o schema `core` do banco isolado, nunca o do banco configurado, e só roda em
banco cujo nome termina em `_test`.

Contrato esperado de `core.base.api` (escrito antes do código, na C0.4a):
- `criar_engine(url, **opcoes)`: engine com limpeza da sessão ao devolver a conexão ao pool.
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
from typing import TYPE_CHECKING, NoReturn

import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

if TYPE_CHECKING:
    from banco_teste import BancoIsolado

RAIZ = Path(__file__).resolve().parent.parent
MIGRATIONS = RAIZ / "migrations" / "core"
DONO = "fizzit_owner"


def _recusar(mensagem: str) -> NoReturn:
    if os.environ.get("CI") == "true":
        pytest.fail(f"{mensagem} (ADR-83)")
    pytest.skip(mensagem)


def _url(valor: str) -> str:
    banco = make_url(valor).database or ""
    if not banco.endswith("_test"):
        _recusar(f"{banco!r} não termina em _test: provisionamento recusado")
    return valor


def _sqlalchemy(url: str) -> str:
    return make_url(url).set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine_admin(banco_isolado: BancoIsolado) -> Iterator[Engine]:
    """Engine do administrador em AUTOCOMMIT no banco da execução; provisiona e roda o executor."""
    admin = create_engine(_sqlalchemy(_url(banco_isolado.admin_url)), isolation_level="AUTOCOMMIT")
    yield admin
    admin.dispose()


@pytest.fixture(scope="session")
def engine_app(engine_admin: Engine, banco_isolado: BancoIsolado) -> Iterator[Engine]:
    """Engine do papel da aplicação, com a base provisionada e migrada.

    Os papéis são globais e já vêm criados por `banco_isolado`, sob trava; aqui só entra o que é
    do banco da execução (schema, privilégios padrão e migrations).
    """
    from core.base.api import aplicar_migracoes, criar_engine

    app_url = _url(banco_isolado.app_url)
    app = make_url(app_url)
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS core CASCADE"))
        con.execute(text(f'CREATE SCHEMA core AUTHORIZATION "{DONO}"'))
        con.execute(text(f'GRANT USAGE ON SCHEMA core TO "{app.username}"'))
        con.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{DONO}" IN SCHEMA core '
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{app.username}"'
            )
        )
        con.execute(text(f'SET ROLE "{DONO}"'))
        aplicar_migracoes(con, MIGRATIONS)
        con.execute(text("RESET ROLE"))
    engine = criar_engine(_sqlalchemy(app_url), pool_size=1, max_overflow=0)
    yield engine
    engine.dispose()
    with engine_admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS core CASCADE"))


@pytest.fixture
def conexao_dono(engine_app: Engine, engine_admin: Engine) -> Iterator[Connection]:
    """Conexão em AUTOCOMMIT com o papel dono, para testar o executor de migrations."""
    with engine_admin.connect() as con:
        con.execute(text(f'SET ROLE "{DONO}"'))
        try:
            yield con
        finally:
            con.execute(text("RESET ROLE"))


@pytest.fixture(scope="session")
def papel_app(engine_app: Engine) -> str:
    return str(engine_app.url.username)
