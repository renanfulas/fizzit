"""Aceite da C0.4a: varredura do catálogo do schema `core` (ADR-42, ADR-43, ADR-37, ADR-94).

Vale para toda tabela de `core`, não só as de `organizacao`: tabela nova nasce sob estas regras.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.banco

CLASSES = {"publica", "interna", "pessoal", "sensivel", "financeira_fiscal"}
# Tabela de controle do executor de migrations: não guarda dado de conta.
SEM_CONTA = {"base_migracoes"}

TABELAS = text(
    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, c.oid "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p') ORDER BY c.relname"
)


def _tabelas(engine: Engine) -> list[tuple[str, bool, bool, int]]:
    with engine.connect() as con:
        linhas = [tuple(r) for r in con.execute(TABELAS)]
    return [t for t in linhas if t[0] not in SEM_CONTA]  # type: ignore[misc]


def test_toda_tabela_core_tem_rls_forcada_e_politica(engine_app: Engine) -> None:
    tabelas = _tabelas(engine_app)
    assert any(t[0].startswith("organizacao_") for t in tabelas)
    with engine_app.connect() as con:
        for nome, ligada, forcada, _ in tabelas:
            assert ligada and forcada, f"core.{nome} sem ENABLE/FORCE ROW LEVEL SECURITY"
            politicas = con.execute(
                text("SELECT count(*) FROM pg_policies WHERE schemaname='core' AND tablename=:t"),
                {"t": nome},
            ).scalar_one()
            assert politicas >= 1, f"core.{nome} sem política de conta"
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
    with engine_app.connect() as con:
        for nome, _, _, oid in _tabelas(engine_app):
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
    with engine_app.connect() as con:
        sem_classe = []
        for nome, _, _, oid in _tabelas(engine_app):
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


def test_migracoes_ficam_registradas(engine_app: Engine) -> None:
    with engine_app.connect() as con:
        aplicadas = [
            r[0] for r in con.execute(text("SELECT nome FROM core.base_migracoes ORDER BY nome"))
        ]
    assert aplicadas and aplicadas == sorted(aplicadas)
