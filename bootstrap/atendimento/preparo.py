"""Preparo do banco de uma instalação, com o papel dono: schema, permissões e migrations.

Idempotente. Os papéis e o banco já existem (quem os cria é quem opera o Postgres).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sqlalchemy import Connection, text

from core.base.api import aplicar_migracoes

_MIGRACOES = Path(__file__).resolve().parent.parent.parent / "migrations"
MIGRATIONS = _MIGRACOES / "core"
MIGRATIONS_DA_MEDICAO = _MIGRACOES / "learning"

# Trilhas da entrada: a aplicação insere e lê, sem reescrever (#46, B5). Apaga só o que passou da
# retenção: um gatilho recusa a linha com menos de 90 dias (ADR-129).
_SEM_REESCRITA = ("core.entrada_evento", "core.entrada_quarentena_descarte")
_IDENTIFICADOR = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def recusar_papel_sem_rls(conexao: Connection) -> None:
    """O isolamento entre contas é a RLS (critério 1). Superusuário e `BYPASSRLS` a ignoram, e o
    dono do schema, ou quem pode virar ele, a desliga."""
    sem_isolamento = conexao.execute(
        text(
            "SELECT r.rolsuper OR r.rolbypassrls "
            "OR COALESCE(pg_has_role(r.oid, n.nspowner, 'MEMBER'), false) "
            "FROM pg_roles r LEFT JOIN pg_namespace n ON n.nspname = 'core' "
            "WHERE r.rolname = current_user"
        )
    ).scalar_one()
    if sem_isolamento:
        raise SystemExit("o papel de DATABASE_URL ignora ou pode desligar a RLS")


def preparar_core(conexao: Connection, *, papel_app: str) -> None:
    """`conexao` é do papel dono, em AUTOCOMMIT."""
    if not _IDENTIFICADOR.fullmatch(papel_app):
        raise ValueError("nome de papel fora do formato")
    if conexao.execute(text("SELECT 1 FROM pg_namespace WHERE nspname = 'core'")).first() is None:
        conexao.execute(text("CREATE SCHEMA core"))
    conexao.execute(text(f'GRANT USAGE ON SCHEMA core TO "{papel_app}"'))
    conexao.execute(
        text(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA core "
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{papel_app}"'
        )
    )
    aplicar_migracoes(conexao, MIGRATIONS)
    for tabela in _SEM_REESCRITA:
        conexao.execute(text(f'REVOKE UPDATE ON {tabela} FROM "{papel_app}"'))
        conexao.execute(text(f'GRANT DELETE ON {tabela} TO "{papel_app}"'))


def preparar_medicao(conexao: Connection, *, papel_app: str) -> None:
    """Schema, permissões e migrations da medição. `conexao` é do papel dono, em AUTOCOMMIT.

    O executor de `core/base` guarda só o histórico do core; o daqui fica em `learning`."""
    if not _IDENTIFICADOR.fullmatch(papel_app):
        raise ValueError("nome de papel fora do formato")
    existe = text("SELECT 1 FROM pg_namespace WHERE nspname = 'learning'")
    if conexao.execute(existe).first() is None:
        conexao.execute(text("CREATE SCHEMA learning"))
    conexao.execute(text(f'GRANT USAGE ON SCHEMA learning TO "{papel_app}"'))
    conexao.execute(
        text(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA learning "
            f'GRANT SELECT, INSERT ON TABLES TO "{papel_app}"'
        )
    )
    conexao.execute(
        text(
            "CREATE TABLE IF NOT EXISTS learning.base_migracoes "
            "(nome text PRIMARY KEY, soma text NOT NULL, "
            "aplicada_em timestamptz NOT NULL DEFAULT now())"
        )
    )
    conexao.execute(text(f'REVOKE ALL ON learning.base_migracoes FROM "{papel_app}"'))
    consulta = text("SELECT nome, soma FROM learning.base_migracoes")
    aplicadas = {nome: soma for nome, soma in conexao.execute(consulta)}
    driver = conexao.connection.driver_connection
    assert driver is not None
    for arquivo in sorted(MIGRATIONS_DA_MEDICAO.glob("*.sql")):
        sql = arquivo.read_text(encoding="utf-8")
        soma = hashlib.sha256(sql.encode()).hexdigest()
        if arquivo.name in aplicadas:
            if aplicadas[arquivo.name] != soma:
                raise SystemExit(f"{arquivo.name} mudou depois de aplicada")
            continue
        with driver.transaction():  # o arquivo e o registro dele entram juntos
            driver.execute(sql)
            driver.execute(
                "INSERT INTO learning.base_migracoes (nome, soma) VALUES (%s, %s)",
                (arquivo.name, soma),
            )
