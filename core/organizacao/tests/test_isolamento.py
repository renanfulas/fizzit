"""Aceite da C0.4a: duas contas fictícias não se veem nem se alteram (ADR-18, ADR-42, ADR-43)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


def _empresa(tx: Connection, conta: str, nome: str) -> uuid.UUID:
    ident = uuid.uuid4()
    tx.execute(
        text("INSERT INTO core.organizacao_empresa (tenant_id, id, nome) VALUES (:t, :i, :n)"),
        {"t": conta, "i": ident, "n": nome},
    )
    return ident


def _nomes(tx: Connection) -> set[str]:
    return {r[0] for r in tx.execute(text("SELECT nome FROM core.organizacao_empresa"))}


def test_duas_contas_nao_se_veem(engine_app: Engine) -> None:
    from core.base.api import transacao

    marca = uuid.uuid4().hex
    with transacao(engine_app, A) as tx:
        _empresa(tx, A, f"a-{marca}")
    with transacao(engine_app, B) as tx:
        _empresa(tx, B, f"b-{marca}")
    with transacao(engine_app, A) as tx:
        vistos = _nomes(tx)
    assert f"a-{marca}" in vistos and f"b-{marca}" not in vistos
    with transacao(engine_app, B) as tx:
        vistos = _nomes(tx)
    assert f"b-{marca}" in vistos and f"a-{marca}" not in vistos


def test_conta_nao_altera_nem_apaga_linha_de_outra(engine_app: Engine) -> None:
    from core.base.api import transacao

    with transacao(engine_app, A) as tx:
        ident = _empresa(tx, A, "empresa da conta a")
    with transacao(engine_app, B) as tx:
        alteradas = tx.execute(
            text("UPDATE core.organizacao_empresa SET nome = 'invadida' WHERE id = :i"),
            {"i": ident},
        ).rowcount
        apagadas = tx.execute(
            text("DELETE FROM core.organizacao_empresa WHERE id = :i"), {"i": ident}
        ).rowcount
    assert alteradas == 0 and apagadas == 0
    with transacao(engine_app, A) as tx:
        nome = tx.execute(
            text("SELECT nome FROM core.organizacao_empresa WHERE id = :i"), {"i": ident}
        ).scalar_one()
    assert nome == "empresa da conta a"


def test_insert_com_tenant_alheio_viola_with_check(engine_app: Engine) -> None:
    from core.base.api import transacao

    with pytest.raises(DBAPIError) as erro, transacao(engine_app, B) as tx:
        _empresa(tx, A, "forjada")
    assert getattr(erro.value.orig, "sqlstate", None) == "42501"


def test_fk_composta_impede_loja_de_apontar_empresa_alheia(engine_app: Engine) -> None:
    from core.base.api import transacao

    with transacao(engine_app, A) as tx:
        empresa_a = _empresa(tx, A, "empresa da conta a")
    with pytest.raises(IntegrityError), transacao(engine_app, B) as tx:
        tx.execute(
            text(
                "INSERT INTO core.organizacao_loja (tenant_id, id, empresa_id, nome, fuso) "
                "VALUES (:t, :i, :e, 'loja', 'America/Sao_Paulo')"
            ),
            {"t": B, "i": uuid.uuid4(), "e": empresa_a},
        )


# Sem WHERE: a política é avaliada em cada linha, e `_garantir_linha` deixa pelo menos uma.
SEM_CONTA = [
    "SELECT * FROM core.organizacao_empresa",
    "UPDATE core.organizacao_empresa SET nome = nome",
    "DELETE FROM core.organizacao_empresa",
]


def _garantir_linha(engine: Engine) -> int:
    """Grava uma empresa na conta A e devolve o processo do banco que a gravou."""
    from core.base.api import transacao

    with transacao(engine, A) as tx:
        _empresa(tx, A, "empresa para consulta sem conta")
        return int(tx.execute(text("SELECT pg_backend_pid()")).scalar_one())


def _sqlstate(con: Connection, sql: str) -> str | None:
    with pytest.raises(DBAPIError) as erro:
        con.execute(text(sql))
    con.rollback()
    return getattr(erro.value.orig, "sqlstate", None)


@pytest.mark.parametrize("sql", SEM_CONTA)
def test_conta_nunca_definida_falha_com_42704(engine_app: Engine, sql: str) -> None:
    # Engine novo, sem pool: a conexão nunca viu `app.tenant_id`.
    from core.base.api import criar_engine

    _garantir_linha(engine_app)
    novo = criar_engine(engine_app.url, poolclass=NullPool)
    try:
        with novo.connect() as cru:
            assert (
                cru.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar_one()
                is None
            )
            assert _sqlstate(cru, sql) == "42704"
    finally:
        novo.dispose()


@pytest.mark.parametrize("sql", SEM_CONTA)
def test_conta_vazia_depois_de_transacao_falha_com_42501(engine_app: Engine, sql: str) -> None:
    # O pool tem uma só conexão: a consulta crua reaproveita a sessão que viu o `SET LOCAL`.
    processo = _garantir_linha(engine_app)
    with engine_app.connect() as cru:
        assert cru.execute(text("SELECT pg_backend_pid()")).scalar_one() == processo
        assert cru.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == ""
        cru.rollback()
        assert _sqlstate(cru, sql) == "42501"


def test_set_de_sessao_nao_mostra_linhas_na_proxima_conexao(engine_app: Engine) -> None:
    from core.base.api import transacao

    with transacao(engine_app, A) as tx:
        _empresa(tx, A, "empresa visível só na conta a")
        tx.execute(text("SET app.tenant_id = 'conta-aaaaaaaaaaaaaaaag'"))
    with engine_app.connect() as cru:
        assert _sqlstate(cru, SEM_CONTA[0]) in ("42501", "42704")


def test_tenant_fora_do_formato_viola_check(engine_app: Engine) -> None:
    # Fora da sessão de `core/base`, que já recusaria a conta antes do banco.
    with engine_app.connect() as cru:
        cru.execute(text("SELECT set_config('app.tenant_id', 'Empresa XXXX', true)"))
        with pytest.raises(IntegrityError) as erro:
            _empresa(cru, "Empresa XXXX", "conta fora do formato")
        cru.rollback()
    assert getattr(erro.value.orig, "sqlstate", None) == "23514"
