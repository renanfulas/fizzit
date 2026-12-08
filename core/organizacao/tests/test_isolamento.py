"""Aceite da C0.4a: duas contas fictícias não se veem nem se alteram (ADR-18, ADR-42, ADR-43)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

pytestmark = pytest.mark.banco

A, B = "empresa-aaaa", "empresa-bbbb"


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


def test_consulta_sem_conta_falha(engine_app: Engine) -> None:
    # Fora da sessão de `core/base`, sem `app.tenant_id`: erro no banco, não zero linhas.
    with pytest.raises(ProgrammingError), engine_app.connect() as cru:
        cru.execute(text("SELECT * FROM core.organizacao_empresa"))
