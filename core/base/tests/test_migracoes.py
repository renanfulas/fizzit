"""Executor de migrations de `core/base` (ADR-94)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

RAIZ = Path(__file__).resolve().parents[3]


def test_migrations_do_repositorio_sao_validas() -> None:
    from core.base.infra.migracoes import ler_migracoes

    nomes = [nome for nome, _, _ in ler_migracoes(RAIZ / "migrations" / "core")]
    assert nomes and nomes == sorted(nomes)
    assert all("_claude_" in nome for nome in nomes)


@pytest.mark.parametrize("nome", ["0001_inicial.sql", "202612081000_Claude_x.sql", "x.sql"])
def test_nome_fora_do_formato_reprova(tmp_path: Path, nome: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, ler_migracoes

    (tmp_path / nome).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigracaoInvalida):
        ler_migracoes(tmp_path)


@pytest.mark.parametrize("comando", ["BEGIN;", "COMMIT;", "rollback;", "START TRANSACTION;"])
def test_controle_de_transacao_no_arquivo_reprova(tmp_path: Path, comando: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, ler_migracoes

    sql = f"{comando}\nSELECT 1;\n"
    (tmp_path / "202612081000_claude_teste.sql").write_text(sql, encoding="utf-8")
    with pytest.raises(MigracaoInvalida):
        ler_migracoes(tmp_path)


def test_corpo_plpgsql_com_begin_e_aceito(tmp_path: Path) -> None:
    from core.base.infra.migracoes import ler_migracoes

    sql = "DO $x$\nBEGIN\n    PERFORM 1;\nEND;\n$x$;\n"
    (tmp_path / "202612081000_claude_teste.sql").write_text(sql, encoding="utf-8")
    assert [n for n, _, _ in ler_migracoes(tmp_path)] == ["202612081000_claude_teste.sql"]


@pytest.mark.banco
def test_registro_de_migracoes_e_so_leitura_para_a_aplicacao(engine_app: Engine) -> None:
    with engine_app.connect() as con:
        aplicadas = [
            r[0] for r in con.execute(text("SELECT nome FROM core.base_migracoes ORDER BY nome"))
        ]
        assert aplicadas and aplicadas == sorted(aplicadas)
        with pytest.raises(DBAPIError) as erro:
            con.execute(text("DELETE FROM core.base_migracoes"))
        con.rollback()
    assert getattr(erro.value.orig, "sqlstate", None) == "42501"


@pytest.mark.banco
def test_funcao_de_politica_nao_e_security_definer(engine_app: Engine) -> None:
    with engine_app.connect() as con:
        definidor, volatil = con.execute(
            text("SELECT prosecdef, provolatile FROM pg_proc WHERE oid = CAST(:f AS regprocedure)"),
            {"f": "core.base_conta_atual()"},
        ).one()
    assert not definidor and volatil == "s"
