"""Preparo do banco de uma instalação, com o papel dono: schema, permissões e migrations.

Idempotente. Os papéis e o banco já existem (quem os cria é quem opera o Postgres).
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import Connection, text

from core.base.api import aplicar_migracoes

MIGRATIONS = Path(__file__).resolve().parent.parent.parent / "migrations" / "core"

# Trilhas da entrada: a aplicação só insere e lê (#46, B5).
_SO_ACRESCIMO = ("core.entrada_evento", "core.entrada_quarentena_descarte")
_IDENTIFICADOR = re.compile(r"[a-z_][a-z0-9_]{0,62}")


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
    for tabela in _SO_ACRESCIMO:
        conexao.execute(text(f'REVOKE UPDATE, DELETE ON {tabela} FROM "{papel_app}"'))
