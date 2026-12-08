"""Aceite da C0.4a: varredura do catálogo do schema `core` (ADR-42, ADR-43, ADR-37, ADR-94).

Vale para toda tabela de `core`, não só as de `organizacao`: tabela nova nasce sob estas regras.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from core.base.api import EXPRESSAO_DA_POLITICA as POLITICA

pytestmark = pytest.mark.banco

CLASSES = {"publica", "interna", "pessoal", "sensivel", "financeira_fiscal"}
# Tabela de controle do executor de migrations: não guarda dado de conta.
SEM_CONTA = {"base_migracoes"}
DONO = "fizzit_owner"

TABELAS = text(
    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, c.oid "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p') ORDER BY c.relname"
)


def _tabelas(engine: Engine) -> list[tuple[str, bool, bool, int]]:
    with engine.connect() as con:
        linhas = [tuple(r) for r in con.execute(TABELAS)]
    return [t for t in linhas if t[0] not in SEM_CONTA]


def test_toda_tabela_core_tem_rls_forcada_e_uma_politica_exata(engine_app: Engine) -> None:
    tabelas = _tabelas(engine_app)  # antes de abrir `con`: o pool tem uma só conexão
    assert any(t[0].startswith("organizacao_") for t in tabelas)
    with engine_app.connect() as con:
        for nome, ligada, forcada, _ in tabelas:
            assert ligada and forcada, f"core.{nome} sem ENABLE/FORCE ROW LEVEL SECURITY"
            politicas = con.execute(
                text(
                    "SELECT cmd, permissive, roles::text[], qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'core' AND tablename = :t"
                ),
                {"t": nome},
            ).all()
            assert len(politicas) == 1, f"core.{nome} precisa de exatamente uma política"
            cmd, permissiva, papeis, using, with_check = politicas[0]
            assert cmd == "ALL" and permissiva == "PERMISSIVE", f"core.{nome}: {cmd} {permissiva}"
            assert papeis == ["public"], f"core.{nome}: política restrita a {papeis}"
            assert using == POLITICA, f"core.{nome} USING {using!r}"
            assert with_check == POLITICA, f"core.{nome} WITH CHECK {with_check!r}"
            colunas = {
                r[0]
                for r in con.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema='core' AND table_name=:t"
                    ),
                    {"t": nome},
                )
            }
            assert "tenant_id" in colunas, f"core.{nome} sem tenant_id"


def test_papel_app_nao_e_super_bypassrls_nem_dono(engine_app: Engine, papel_app: str) -> None:
    with engine_app.connect() as con:
        super_, bypass = con.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
        assert not super_ and not bypass
        donos = con.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'core' AND pg_get_userbyid(c.relowner) = :p"
            ),
            {"p": papel_app},
        ).all()
        assert donos == [], "o papel da aplicação não pode ser dono de objeto do core"
        funcoes = con.execute(
            text("SELECT proname FROM pg_proc WHERE pg_get_userbyid(proowner) = :p"),
            {"p": papel_app},
        ).all()
        assert funcoes == [], f"o papel da aplicação é dono de funções: {funcoes}"
        dono_do_schema = con.execute(
            text("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'core'")
        ).scalar_one()
        assert dono_do_schema != papel_app


def test_papel_app_nao_herda_o_dono_nem_cria_no_schema(engine_app: Engine, papel_app: str) -> None:
    with engine_app.connect() as con:
        membro_direto = con.execute(
            text(
                "SELECT count(*) FROM pg_auth_members m "
                "JOIN pg_roles grupo ON grupo.oid = m.roleid "
                "JOIN pg_roles membro ON membro.oid = m.member "
                "WHERE grupo.rolname = :dono AND membro.rolname = :p"
            ),
            {"dono": DONO, "p": papel_app},
        ).scalar_one()
        assert membro_direto == 0, f"{papel_app} é membro de {DONO}"
        assert not con.execute(
            text("SELECT pg_has_role(current_user, :dono, 'MEMBER')"), {"dono": DONO}
        ).scalar_one(), f"{papel_app} herda {DONO} indiretamente"
        assert not con.execute(
            text("SELECT has_schema_privilege(current_user, 'core', 'CREATE')")
        ).scalar_one(), f"{papel_app} pode criar objetos no schema core"


def test_papel_app_sem_truncate_references_nem_trigger(engine_app: Engine) -> None:
    tabelas = _tabelas(engine_app)  # antes de abrir `con`: o pool tem uma só conexão
    with engine_app.connect() as con:
        indevidos = [
            f"core.{nome}: {privilegio}"
            for nome, _, _, oid in tabelas
            for privilegio in ("TRUNCATE", "REFERENCES", "TRIGGER")
            if con.execute(
                text("SELECT has_table_privilege(current_user, CAST(:o AS oid), :p)"),
                {"o": oid, "p": privilegio},
            ).scalar_one()
        ]
    assert indevidos == []


def test_sem_view_insegura_matview_ou_security_definer(engine_app: Engine) -> None:
    with engine_app.connect() as con:
        views = con.execute(
            text(
                "SELECT c.relname, c.relkind, coalesce(c.reloptions::text, '') "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'core' AND c.relkind IN ('v', 'm')"
            )
        ).all()
        for nome, tipo, opcoes in views:
            assert tipo == "v", f"core.{nome} é view materializada (sem RLS)"
            assert "security_invoker=true" in opcoes, f"view core.{nome} sem security_invoker"
        definidores = con.execute(
            text(
                "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'core' AND p.prosecdef"
            )
        ).all()
        assert definidores == [], f"funções SECURITY DEFINER no core: {definidores}"


def test_pk_fk_indices_comecam_por_tenant_id(engine_app: Engine) -> None:
    tabelas = _tabelas(engine_app)  # antes de abrir `con`: o pool tem uma só conexão
    with engine_app.connect() as con:
        for nome, _, _, oid in tabelas:
            restricoes = con.execute(
                text(
                    "SELECT conname, contype, (SELECT a.attname FROM pg_attribute a "
                    "WHERE a.attrelid = conrelid AND a.attnum = conkey[1]) "
                    "FROM pg_constraint WHERE conrelid = :o AND contype IN ('p', 'f', 'u')"
                ),
                {"o": oid},
            ).all()
            assert any(c[1] == "p" for c in restricoes), f"core.{nome} sem chave primária"
            for conname, _, primeira in restricoes:
                assert primeira == "tenant_id", f"{conname} de core.{nome} não começa por tenant_id"
            indices = con.execute(
                text(
                    "SELECT i.indexrelid::regclass::text, (SELECT a.attname FROM pg_attribute a "
                    "WHERE a.attrelid = i.indrelid AND a.attnum = i.indkey[0]) "
                    "FROM pg_index i WHERE i.indrelid = :o"
                ),
                {"o": oid},
            ).all()
            for indice, primeira in indices:
                assert primeira == "tenant_id", f"índice {indice} não começa por tenant_id"


def test_toda_coluna_do_core_tem_classe_de_dado(engine_app: Engine) -> None:
    tabelas = _tabelas(engine_app)  # antes de abrir `con`: o pool tem uma só conexão
    with engine_app.connect() as con:
        sem_classe = []
        for nome, _, _, oid in tabelas:
            for coluna, comentario in con.execute(
                text(
                    "SELECT a.attname, col_description(a.attrelid, a.attnum) FROM pg_attribute a "
                    "WHERE a.attrelid = :o AND a.attnum > 0 AND NOT a.attisdropped"
                ),
                {"o": oid},
            ):
                classe = (comentario or "").removeprefix("classe:")
                if not (comentario or "").startswith("classe:") or classe not in CLASSES:
                    sem_classe.append(f"core.{nome}.{coluna}")
        assert sem_classe == []
