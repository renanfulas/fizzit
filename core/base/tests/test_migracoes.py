"""Executor de migrations de `core/base` (ADR-94)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.conta import PADRAO_DO_TENANT_ID

RAIZ = Path(__file__).resolve().parents[3]
MIGRATIONS = RAIZ / "migrations" / "core"
NOME = "202612081000_claude_teste.sql"


def test_migrations_do_repositorio_sao_validas() -> None:
    from core.base.infra.migracoes import ler_migracoes

    nomes = [nome for nome, _, _ in ler_migracoes(MIGRATIONS)]
    assert nomes and nomes == sorted(nomes)
    assert all("_claude_" in nome for nome in nomes)


@pytest.mark.parametrize("nome", ["0001_inicial.sql", "202612081000_Claude_x.sql", "x.sql"])
def test_nome_fora_do_formato_reprova(tmp_path: Path, nome: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, ler_migracoes

    (tmp_path / nome).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigracaoInvalida):
        ler_migracoes(tmp_path)


@pytest.mark.parametrize(
    "nome",
    ["202612081000_claude_x.sql\n", "202612081000_claude_x.sql.sql", " 202612081000_c_x.sql"],
)
def test_nome_e_conferido_por_inteiro(nome: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, validar_nome

    with pytest.raises(MigracaoInvalida):
        validar_nome(nome)


@pytest.mark.parametrize(
    "comando",
    [
        "BEGIN;",
        "begin\n;",
        "BEGIN WORK;",
        "BEGIN TRANSACTION;",
        "BEGIN ISOLATION LEVEL SERIALIZABLE;",
        "START TRANSACTION;",
        "COMMIT;",
        "commit work;",
        "END;",
        "end transaction;",
        "ABORT;",
        "rollback;",
        "ROLLBACK TO SAVEPOINT s;",
        "SAVEPOINT s;",
        "RELEASE SAVEPOINT s;",
        "PREPARE TRANSACTION 'x';",
        "COMMIT PREPARED 'x';",
        "ROLLBACK PREPARED 'x';",
        "SELECT 1; COMMIT;",
        "SELECT 1;COMMIT",
        "SELECT 1; /* comentário */ COMMIT;",
        "SELECT 1; -- comentário\nCOMMIT;",
        "SELECT 'texto; com ponto e vírgula'; COMMIT;",
        "DO $x$ BEGIN PERFORM 1; END $x$; COMMIT;",
        "CREATE TABLE sonda_a (x int); COMMIT; SELECT 1/0;",
        "CREATE FUNCTION f() RETURNS int LANGUAGE sql BEGIN ATOMIC SELECT 1; END;",
    ],
)
def test_controle_de_transacao_no_arquivo_reprova(tmp_path: Path, comando: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, ler_migracoes

    sql = f"{comando}\nSELECT 1;\n"
    (tmp_path / NOME).write_text(sql, encoding="utf-8")
    with pytest.raises(MigracaoInvalida):
        ler_migracoes(tmp_path)


@pytest.mark.parametrize(
    "sql",
    [
        "DO $x$\nBEGIN\n    PERFORM 1;\nEND;\n$x$;\n",
        "DO $$\nBEGIN\n    COMMIT;\nEND\n$$;\n",
        "SELECT 'COMMIT; ROLLBACK; END';\n",
        "SELECT E'it\\'s; commit';\n",
        "SELECT 'a''; commit';\n",
        'CREATE TABLE "commit; end" (x int);\n',
        "-- COMMIT;\nSELECT 1;\n",
        "/* COMMIT; /* aninhado */ ROLLBACK; */ SELECT 1;\n",
        "COMMENT ON TABLE t IS 'fim; end';\n",
        "SELECT x$end$y FROM t;\n",
        "SELECT 1; SELECT 'abort';\n",
    ],
)
def test_texto_fora_de_comando_e_aceito(tmp_path: Path, sql: str) -> None:
    from core.base.infra.migracoes import ler_migracoes

    (tmp_path / NOME).write_text(sql, encoding="utf-8")
    assert [n for n, _, _ in ler_migracoes(tmp_path)] == [NOME]


@pytest.mark.parametrize(
    "sql", ["SELECT 'sem fim;", "DO $x$ BEGIN END;", "/* sem fim", 'SELECT "x']
)
def test_trecho_sem_fim_reprova(tmp_path: Path, sql: str) -> None:
    from core.base.infra.migracoes import MigracaoInvalida, ler_migracoes

    (tmp_path / NOME).write_text(sql, encoding="utf-8")
    with pytest.raises(MigracaoInvalida):
        ler_migracoes(tmp_path)


def test_aplicada_ausente_do_disco_reprova() -> None:
    from core.base.infra.migracoes import MigracaoInvalida, pendentes

    lidas = [("202612081010_claude_b.sql", "SELECT 1;", "s2")]
    with pytest.raises(MigracaoInvalida, match="ausentes do disco"):
        pendentes(lidas, {"202612081000_claude_a.sql": "s1", "202612081010_claude_b.sql": "s2"})


def test_nova_anterior_a_ultima_aplicada_reprova() -> None:
    from core.base.infra.migracoes import MigracaoInvalida, pendentes

    lidas = [
        ("202612081000_claude_a.sql", "SELECT 1;", "s1"),
        ("202612081005_claude_tardia.sql", "SELECT 1;", "s3"),
        ("202612081010_claude_b.sql", "SELECT 1;", "s2"),
    ]
    with pytest.raises(MigracaoInvalida, match="anterior à última"):
        pendentes(lidas, {"202612081000_claude_a.sql": "s1", "202612081010_claude_b.sql": "s2"})


def test_aplicada_alterada_reprova_e_nova_posterior_passa() -> None:
    from core.base.infra.migracoes import MigracaoInvalida, pendentes

    aplicadas = {"202612081000_claude_a.sql": "s1"}
    with pytest.raises(MigracaoInvalida, match="mudou"):
        pendentes([("202612081000_claude_a.sql", "SELECT 2;", "outra")], aplicadas)
    nova = ("202612081010_claude_b.sql", "SELECT 1;", "s2")
    assert pendentes([("202612081000_claude_a.sql", "SELECT 1;", "s1"), nova], aplicadas) == [nova]


@pytest.mark.banco
def test_executor_exige_autocommit(engine_app: Engine) -> None:
    from core.base.api import MigracaoInvalida, aplicar_migracoes

    with engine_app.connect() as con, pytest.raises(MigracaoInvalida, match="AUTOCOMMIT"):
        aplicar_migracoes(con, MIGRATIONS)


@pytest.mark.banco
def test_reaplicar_nao_faz_nada(conexao_dono: Connection) -> None:
    from core.base.api import aplicar_migracoes

    assert aplicar_migracoes(conexao_dono, MIGRATIONS) == []


@pytest.mark.banco
@pytest.mark.parametrize(
    "conteudo",
    [
        "CREATE TEMP TABLE sonda_a (x int);\nCOMMIT;",
        "CREATE TEMP TABLE sonda_a (x int);\nCOMMIT;\nBEGIN;",
        "CREATE TEMP TABLE sonda_a (x int);\nROLLBACK;",
    ],
)
def test_arquivo_que_encerra_a_transacao_nao_e_registrado(
    conexao_dono: Connection, conteudo: str
) -> None:
    # O filtro de `ler_migracoes` já recusa estes arquivos; aqui a defesa em profundidade do banco.
    from core.base.infra.migracoes import MigracaoInvalida, aplicar_arquivo

    nome = "209912312359_claude_sonda.sql"
    try:
        with pytest.raises(MigracaoInvalida, match="encerrou a transação"):
            aplicar_arquivo(conexao_dono, nome, conteudo, "soma")
        registrada = conexao_dono.execute(
            text("SELECT count(*) FROM core.base_migracoes WHERE nome = :n"), {"n": nome}
        ).scalar_one()
        assert registrada == 0
    finally:
        conexao_dono.execute(text("DROP TABLE IF EXISTS pg_temp.sonda_a"))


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
def test_escrita_no_registro_revogada_tambem_de_public(
    conexao_dono: Connection, engine_app: Engine
) -> None:
    from core.base.api import aplicar_migracoes

    conexao_dono.execute(text("GRANT INSERT, UPDATE, DELETE ON core.base_migracoes TO PUBLIC"))
    aplicar_migracoes(conexao_dono, MIGRATIONS)
    with engine_app.connect() as con:
        for privilegio in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            assert not con.execute(
                text("SELECT has_table_privilege('core.base_migracoes', :p)"), {"p": privilegio}
            ).scalar_one(), privilegio
        publicos = con.execute(
            text(
                "SELECT count(*) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a "
                "WHERE c.oid = 'core.base_migracoes'::regclass AND a.grantee = 0"
            )
        ).scalar_one()
        con.rollback()
    assert publicos == 0


@pytest.mark.banco
def test_funcao_de_politica_nao_e_security_definer(engine_app: Engine) -> None:
    with engine_app.connect() as con:
        definidor, volatil = con.execute(
            text("SELECT prosecdef, provolatile FROM pg_proc WHERE oid = CAST(:f AS regprocedure)"),
            {"f": "core.base_conta_atual()"},
        ).one()
    assert not definidor and volatil == "s"


@pytest.mark.banco
def test_toda_tabela_de_conta_exige_o_formato_do_id(conexao_dono: Connection) -> None:
    """Tabela nova com `tenant_id` traz o `CHECK` do formato (ADR-105), igual ao do contrato e já
    validado: um `CHECK` mais largo (com `OR`) ou `NOT VALID` não conta."""
    esperado = f"CHECK ((tenant_id ~ '{PADRAO_DO_TENANT_ID}'::text))"
    sem_formato = conexao_dono.execute(
        text(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' "
            "AND NOT a.attisdropped "
            "WHERE c.relnamespace = 'core'::regnamespace AND c.relkind IN ('r', 'p') "
            "AND NOT c.relispartition AND NOT EXISTS (SELECT 1 FROM pg_constraint k "
            "WHERE k.conrelid = c.oid AND k.contype = 'c' AND k.convalidated "
            "AND pg_get_constraintdef(k.oid) = :esperado)"
        ),
        {"esperado": esperado},
    ).scalars()
    assert list(sem_formato) == []
