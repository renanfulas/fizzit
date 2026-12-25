"""Sessão de `core/base`: transação só de leitura e conta da transação (ADR-89, ADR-94)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.banco


def test_somente_leitura_recusa_escrita(engine_app: Engine) -> None:
    from core.base.api import transacao

    with (
        pytest.raises(DBAPIError) as erro,
        transacao(engine_app, "conta-aaaaaaaaaaaaaaaag", somente_leitura=True) as tx,
    ):
        assert tx.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == (
            "conta-aaaaaaaaaaaaaaaag"
        )
        tx.execute(text("CREATE TEMP TABLE escrita_proibida (x int)"))
    assert getattr(erro.value.orig, "sqlstate", None) == "25006"


def test_conta_da_transacao(engine_app: Engine) -> None:
    from core.base.api import conta_da_transacao, transacao

    with transacao(engine_app, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert conta_da_transacao(tx) == "conta-bbbbbbbbbbbbbbbbr"


def test_conta_com_espaco_nas_bordas_e_recusada(engine_app: Engine) -> None:
    from core.base.api import SemConta, transacao

    with pytest.raises(SemConta), transacao(engine_app, " conta-aaaaaaaaaaaaaaaag"):
        pass


def test_tempo_limite_cancela_o_comando_e_nao_fica_na_conexao(engine_app: Engine) -> None:
    from core.base.api import transacao

    with (
        pytest.raises(DBAPIError) as erro,
        transacao(
            engine_app, "conta-aaaaaaaaaaaaaaaag", tempo_limite=timedelta(milliseconds=50)
        ) as tx,
    ):
        tx.execute(text("SELECT pg_sleep(5)"))
    assert getattr(erro.value.orig, "sqlstate", None) == "57014"
    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:  # o pool tem uma conexão só
        assert tx.execute(text("SHOW statement_timeout")).scalar_one() == "0"
