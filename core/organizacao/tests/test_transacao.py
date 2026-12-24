"""Aceite da C0.4a: a transação desfaz tudo quando a etapa falha (ADR-89)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.banco


def test_excecao_desfaz_a_transacao(engine_app: Engine) -> None:
    from core.base.api import transacao

    nome = f"desfeita-{uuid.uuid4()}"
    with pytest.raises(RuntimeError), transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        tx.execute(
            text("INSERT INTO core.organizacao_empresa (tenant_id, id, nome) VALUES (:t,:i,:n)"),
            {"t": "conta-aaaaaaaaaaaaaaaag", "i": uuid.uuid4(), "n": nome},
        )
        raise RuntimeError("falha no meio da etapa")
    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        achou = tx.execute(
            text("SELECT count(*) FROM core.organizacao_empresa WHERE nome = :n"), {"n": nome}
        ).scalar_one()
    assert achou == 0
