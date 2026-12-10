"""Fixtures dos testes `banco` do plano de controle (ADR-81, ADR-83, ADR-94).

O plano de controle tem banco e papéis próprios (ADR-81). No teste, ele mora no mesmo Postgres
descartável do core (`FIZZIT_TEST_ADMIN_DATABASE_URL`, banco terminado em `_test`), mas no schema
`controle`, com papéis separados dos do core:

- `fizzit_controle_dono` (`NOLOGIN`): dono do schema e dos objetos; roda `aplicar_esquema`.
- `fizzit_controle` (`LOGIN`, sem superusuário nem `BYPASSRLS`): o papel da aplicação do
  controle; só `USAGE` no schema e DML nas tabelas. A senha é a mesma do papel da aplicação do
  core em `FIZZIT_TEST_DATABASE_URL`, para não exigir variável nova no CI.

O provisionamento apaga o schema `controle` (nunca o `core`); por isso só roda em banco cujo nome
termina em `_test`, como o do core. Sem as variáveis, o teste `banco` é pulado localmente e falha
no CI (ADR-83). `controle.api` é importado antes de olhar as variáveis: sem implementação, o teste
falha em qualquer ambiente.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any, NoReturn

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

DONO = "fizzit_controle_dono"
APP = "fizzit_controle"


def _recusar(mensagem: str) -> NoReturn:
    if os.environ.get("CI") == "true":
        pytest.fail(f"{mensagem} (ADR-83)")
    pytest.skip(mensagem)


def _url(nome: str) -> str:
    valor = os.environ.get(nome)
    if not valor:
        _recusar(f"{nome} ausente: teste de banco pulado localmente")
    banco = make_url(valor).database or ""
    if not banco.endswith("_test"):
        _recusar(f"{nome} aponta para um banco que não termina em _test: provisionamento recusado")
    return valor


def _sqlalchemy(url: str, usuario: str | None = None) -> str:
    alvo = make_url(url).set(drivername="postgresql+psycopg")
    if usuario is not None:
        alvo = alvo.set(username=usuario)
    return alvo.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine_admin_controle() -> Iterator[Engine]:
    """Engine do administrador em AUTOCOMMIT; provisiona o schema `controle` e lê o catálogo."""
    from controle.api import aplicar_esquema

    admin = create_engine(
        _sqlalchemy(_url("FIZZIT_TEST_ADMIN_DATABASE_URL")), isolation_level="AUTOCOMMIT"
    )
    app = make_url(_url("FIZZIT_TEST_DATABASE_URL"))
    senha = (app.password or "").replace("'", "''")
    with admin.connect() as con:
        for nome, opcoes in ((DONO, "NOLOGIN"), (APP, f"LOGIN PASSWORD '{senha}'")):
            if not con.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": nome}
            ).first():
                con.execute(text(f'CREATE ROLE "{nome}" {opcoes}'))
            con.execute(
                text(f'ALTER ROLE "{nome}" NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE')
            )
        con.execute(text("DROP SCHEMA IF EXISTS controle CASCADE"))
        con.execute(text(f'CREATE SCHEMA controle AUTHORIZATION "{DONO}"'))
        con.execute(text(f'GRANT USAGE ON SCHEMA controle TO "{APP}"'))
        con.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{DONO}" IN SCHEMA controle '
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{APP}"'
            )
        )
        con.execute(
            text(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{DONO}" IN SCHEMA controle '
                f'GRANT USAGE, SELECT ON SEQUENCES TO "{APP}"'
            )
        )
        con.execute(text(f'GRANT "{DONO}" TO CURRENT_USER'))
        con.execute(text(f'SET ROLE "{DONO}"'))
        aplicar_esquema(con)
        con.execute(text("RESET ROLE"))
    yield admin
    with admin.connect() as con:
        con.execute(text("DROP SCHEMA IF EXISTS controle CASCADE"))
    admin.dispose()


def _tabelas_do_controle(admin: Engine) -> list[str]:
    with admin.connect() as con:
        return [
            str(r[0])
            for r in con.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'controle' AND c.relkind IN ('r', 'p') ORDER BY 1"
                )
            )
        ]


@pytest.fixture
def limpar_controle(engine_admin_controle: Engine) -> Callable[[], None]:
    """Esvazia as tabelas do schema `controle` (o schema e os papéis continuam)."""

    def limpar() -> None:
        tabelas = _tabelas_do_controle(engine_admin_controle)
        if tabelas:
            lista = ", ".join(f'controle."{t}"' for t in tabelas)
            with engine_admin_controle.connect() as con:
                con.execute(text(f"TRUNCATE {lista} RESTART IDENTITY CASCADE"))

    limpar()
    return limpar


@pytest.fixture
def engine_controle(
    engine_admin_controle: Engine,
) -> Iterator[Callable[[], Engine]]:
    """Fábrica de engines do papel `fizzit_controle`, cada um com uma só conexão no pool.

    Cada diretório do teste ganha o seu engine: dois diretórios simulam dois processos, e a
    disputa entre eles só pode ser resolvida pelo banco, não por uma trava em memória.
    """
    criados: list[Engine] = []
    url = _sqlalchemy(_url("FIZZIT_TEST_DATABASE_URL"), usuario=APP)

    def criar() -> Engine:
        engine = create_engine(url, pool_size=1, max_overflow=0)
        criados.append(engine)
        return engine

    yield criar
    for engine in criados:
        engine.dispose()


@pytest.fixture
def novo_diretorio(
    limpar_controle: Callable[[], None], engine_controle: Callable[[], Engine]
) -> Callable[..., Any]:
    """Abre um diretório real de `controle.api` sobre um engine próprio (banco já limpo)."""
    from controle.api import Diretorio

    def abrir(celula: str = "celula-0001") -> Any:
        return Diretorio(engine_controle(), celula=celula)

    return abrir
