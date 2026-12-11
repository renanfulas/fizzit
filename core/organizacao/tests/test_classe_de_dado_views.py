"""Achado 4a da revisão do PR #37: a varredura de classes também reprova view e view materializada.

A view e a view materializada nascem e morrem numa transação desfeita, com o papel dono.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.banco

DONO = "fizzit_owner"


def test_view_e_view_materializada_sem_classe_reprovam(
    engine_app: Engine, engine_admin: Engine
) -> None:
    from core.base.api import classes_das_colunas, colunas_sem_classe

    sufixo = uuid.uuid4().hex[:8]
    view, materializada = f"organizacao_view_{sufixo}", f"organizacao_mat_{sufixo}"
    with engine_admin.connect() as bruta:
        con = bruta.execution_options(isolation_level="READ COMMITTED")
        with con.begin() as tx:
            con.execute(text(f'SET LOCAL ROLE "{DONO}"'))
            con.execute(
                text(
                    f"CREATE VIEW core.{view} WITH (security_invoker = true) AS "
                    "SELECT 1 AS um, 'x'::text AS outro"
                )
            )
            con.execute(text(f"CREATE MATERIALIZED VIEW core.{materializada} AS SELECT 1 AS um"))
            con.execute(text(f"COMMENT ON COLUMN core.{view}.um IS 'classe:interna'"))
            achadas = colunas_sem_classe(con)
            classes = classes_das_colunas(con)
            tx.rollback()

    assert f"core.{view}.outro" in achadas
    assert f"core.{materializada}.um" in achadas
    assert f"core.{view}.um" not in achadas and (view, "um") in classes
    with engine_app.connect() as con:
        assert colunas_sem_classe(con) == []
