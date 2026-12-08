"""Prova mínima de RLS contra Postgres real, conectada com o papel da aplicação (C0.13, ADR-94).

Cria um schema descartável (`fizzit_prova`) com uma tabela pai e uma filha, chave `(tenant_id, id)`,
RLS forçada e política que falha quando a conta não foi definida. Os testes de verdade da C0.4a em
diante repetem este padrão sobre as tabelas do core.

Variáveis: FIZZIT_TEST_DATABASE_URL (papel da aplicação) e FIZZIT_TEST_ADMIN_DATABASE_URL
(administrador que cria papéis e o schema). No CI o teste falha sem banco; localmente é pulado.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors, sql
from psycopg.conninfo import conninfo_to_dict

pytestmark = pytest.mark.banco

SCHEMA = "fizzit_prova"
DONO = "fizzit_prova_dono"
CLASSES = {"publica", "interna", "pessoal", "sensivel", "financeira_fiscal"}


def _url(nome: str) -> str:
    valor = os.environ.get(nome)
    if valor:
        return valor
    if os.environ.get("CI") == "true":
        pytest.fail(f"{nome} ausente no CI (ADR-83)")
    pytest.skip(f"{nome} ausente: teste de banco pulado localmente")


@pytest.fixture(scope="module")
def urls() -> Iterator[tuple[str, str]]:
    app_url, admin_url = _url("FIZZIT_TEST_DATABASE_URL"), _url("FIZZIT_TEST_ADMIN_DATABASE_URL")
    try:
        admin = psycopg.connect(admin_url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError as erro:
        if os.environ.get("CI") == "true":
            pytest.fail(f"banco não responde no CI: {erro}")
        pytest.skip(f"banco não responde: {erro}")
    for url in (app_url, admin_url):
        banco = str(conninfo_to_dict(url).get("dbname", ""))
        if not banco.endswith("_test"):
            pytest.fail(
                f"banco {banco!r} não termina em _test: recusado para não alterar papéis reais"
            )
    info = conninfo_to_dict(app_url)
    papel, senha = str(info["user"]), str(info.get("password", ""))
    with admin:
        admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(SCHEMA)))
        for nome, login in ((DONO, False), (papel, True)):
            existe = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (nome,)).fetchone()
            if not existe:
                opcoes = (
                    sql.SQL("LOGIN PASSWORD {}").format(sql.Literal(senha))
                    if login
                    else sql.SQL("NOLOGIN")
                )
                admin.execute(sql.SQL("CREATE ROLE {} {}").format(sql.Identifier(nome), opcoes))
            admin.execute(
                sql.SQL("ALTER ROLE {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(
                    sql.Identifier(nome)
                )
            )
        admin.execute(
            sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                sql.Identifier(SCHEMA), sql.Identifier(DONO)
            )
        )
        admin.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(DONO)))
        admin.execute(
            sql.SQL(
                """
            CREATE FUNCTION {s}.tenant_atual() RETURNS text LANGUAGE plpgsql STABLE
            SECURITY INVOKER AS $f$
            DECLARE t text := current_setting('app.tenant_id');
            BEGIN
              IF t IS NULL OR t = '' THEN
                RAISE EXCEPTION 'app.tenant_id nao definido' USING ERRCODE = '42501';
              END IF;
              RETURN t;
            END $f$;
            CREATE TABLE {s}.pedido (
              tenant_id text NOT NULL, id uuid NOT NULL, nome text NOT NULL,
              PRIMARY KEY (tenant_id, id));
            CREATE TABLE {s}.item (
              tenant_id text NOT NULL, id uuid NOT NULL, pedido_id uuid NOT NULL,
              PRIMARY KEY (tenant_id, id),
              FOREIGN KEY (tenant_id, pedido_id) REFERENCES {s}.pedido (tenant_id, id));
            COMMENT ON COLUMN {s}.pedido.tenant_id IS 'classe:interna';
            COMMENT ON COLUMN {s}.pedido.id IS 'classe:interna';
            COMMENT ON COLUMN {s}.pedido.nome IS 'classe:pessoal';
            COMMENT ON COLUMN {s}.item.tenant_id IS 'classe:interna';
            COMMENT ON COLUMN {s}.item.id IS 'classe:interna';
            COMMENT ON COLUMN {s}.item.pedido_id IS 'classe:interna';
            """
            ).format(s=sql.Identifier(SCHEMA))
        )
        for tabela in ("pedido", "item"):
            admin.execute(
                sql.SQL(
                    "ALTER TABLE {s}.{t} ENABLE ROW LEVEL SECURITY; "
                    "ALTER TABLE {s}.{t} FORCE ROW LEVEL SECURITY; "
                    "CREATE POLICY por_conta ON {s}.{t} USING (tenant_id = {s}.tenant_atual()) "
                    "WITH CHECK (tenant_id = {s}.tenant_atual())"
                ).format(s=sql.Identifier(SCHEMA), t=sql.Identifier(tabela))
            )
        admin.execute("RESET ROLE")
        admin.execute(
            sql.SQL(
                "GRANT USAGE ON SCHEMA {s} TO {a}; "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {s} TO {a}"
            ).format(s=sql.Identifier(SCHEMA), a=sql.Identifier(papel))
        )
    yield app_url, admin_url
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(SCHEMA)))


@pytest.fixture
def app(urls: tuple[str, str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(urls[0]) as conexao:
        yield conexao


def _conta(conexao: psycopg.Connection, tenant: str) -> None:
    conexao.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))


def _pedido(conexao: psycopg.Connection, tenant: str, id_: str) -> None:
    conexao.execute(
        sql.SQL(
            "INSERT INTO {}.pedido (tenant_id, id, nome) VALUES (%s, %s, 'Cliente Teste')"
        ).format(sql.Identifier(SCHEMA)),
        (tenant, id_),
    )


UM = "00000000-0000-7000-8000-000000000001"
DOIS = "00000000-0000-7000-8000-000000000002"
TRES = "00000000-0000-7000-8000-000000000003"


def test_papel_da_aplicacao_nao_pula_a_rls(app: psycopg.Connection) -> None:
    linha = app.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert linha == (False, False)
    donos = app.execute(
        "SELECT count(*) FROM pg_tables WHERE schemaname = %s AND tableowner = current_user",
        (SCHEMA,),
    ).fetchone()
    assert donos == (0,)
    flags = app.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class c JOIN pg_namespace n "
        "ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relkind = 'r'",
        (SCHEMA,),
    ).fetchall()
    assert flags and all(f == (True, True) for f in flags)


def test_duas_contas_nao_se_veem_nem_se_alteram(app: psycopg.Connection) -> None:
    with app.transaction():
        _conta(app, "empresa-aaaa")
        _pedido(app, "empresa-aaaa", UM)
    with app.transaction():
        _conta(app, "empresa-bbbb")
        _pedido(app, "empresa-bbbb", DOIS)
    with app.transaction():
        _conta(app, "empresa-aaaa")
        ids = [
            str(r[0])
            for r in app.execute(sql.SQL("SELECT id FROM {}.pedido").format(sql.Identifier(SCHEMA)))
        ]
        assert ids == [UM]
        apagadas = app.execute(
            sql.SQL("DELETE FROM {}.pedido WHERE id = %s").format(sql.Identifier(SCHEMA)), (DOIS,)
        ).rowcount
        assert apagadas == 0


def test_escrita_em_outra_conta_e_recusada(app: psycopg.Connection) -> None:
    with pytest.raises(errors.InsufficientPrivilege), app.transaction():
        _conta(app, "empresa-aaaa")
        _pedido(app, "empresa-bbbb", UM)


def test_consulta_sem_conta_falha_e_nao_devolve_vazio(app: psycopg.Connection) -> None:
    consulta = sql.SQL("SELECT * FROM {}.pedido").format(sql.Identifier(SCHEMA))
    with pytest.raises(psycopg.Error):
        app.execute(consulta)
    app.rollback()
    # Depois de um SET LOCAL encerrado o parâmetro fica vazio na conexão; ainda deve falhar.
    with app.transaction():
        _conta(app, "empresa-aaaa")
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute(consulta)


def test_fk_composta_nao_atravessa_conta(app: psycopg.Connection) -> None:
    with app.transaction():
        _conta(app, "empresa-aaaa")
        _pedido(app, "empresa-aaaa", TRES)
    with pytest.raises(errors.ForeignKeyViolation), app.transaction():
        _conta(app, "empresa-bbbb")
        app.execute(
            sql.SQL("INSERT INTO {}.item (tenant_id, id, pedido_id) VALUES (%s, %s, %s)").format(
                sql.Identifier(SCHEMA)
            ),
            ("empresa-bbbb", DOIS, TRES),
        )


def test_toda_coluna_tem_classe_de_dado(app: psycopg.Connection) -> None:
    sem_classe = app.execute(
        """
        SELECT c.relname, a.attname
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_description d ON d.objoid = a.attrelid AND d.objsubid = a.attnum
        WHERE n.nspname = %s AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
          AND (d.description IS NULL OR d.description NOT LIKE 'classe:%%')
        """,
        (SCHEMA,),
    ).fetchall()
    assert sem_classe == []
    classes = {
        str(r[0]).removeprefix("classe:")
        for r in app.execute(
            "SELECT d.description FROM pg_description d JOIN pg_class c ON c.oid = d.objoid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s "
            "AND d.description LIKE 'classe:%%'",
            (SCHEMA,),
        )
    }
    assert classes <= CLASSES
