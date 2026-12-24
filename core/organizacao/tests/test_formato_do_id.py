"""O banco recusa id de conta no formato anterior (ADR-105)."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError


@pytest.mark.banco
def test_banco_recusa_id_no_formato_anterior(engine_app: Engine, engine_admin: Engine) -> None:
    """Pelo administrador, que passa por cima da RLS: quem recusa é o `CHECK`."""
    inserir = text(
        "INSERT INTO core.organizacao_marca (tenant_id, id, nome) "
        "VALUES ('empresa-xxxx', gen_random_uuid(), 'Marca de teste')"
    )
    with engine_admin.connect() as con, pytest.raises(DBAPIError, match="_formato_do_id"):
        con.execute(inserir)
