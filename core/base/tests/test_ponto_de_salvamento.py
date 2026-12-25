"""`ponto_de_salvamento`: SAVEPOINT na transação da etapa, sem confirmar nem desfazer a externa."""

from __future__ import annotations

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.banco


def _valor(tx: Connection, nome: str) -> str | None:
    valor = tx.execute(text("SELECT current_setting(:n, true)"), {"n": nome}).scalar_one()
    return None if valor in (None, "") else str(valor)


def _marcar(tx: Connection, nome: str, valor: str) -> None:
    tx.execute(text("SELECT set_config(:n, :v, true)"), {"n": nome, "v": valor})


def test_falha_no_bloco_desfaz_so_o_bloco(engine_app: Engine) -> None:
    from core.base.api import conta_da_transacao, ponto_de_salvamento, transacao

    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        _marcar(tx, "fizzit_teste.fora", "antes")
        with pytest.raises(DBAPIError), ponto_de_salvamento(tx):
            _marcar(tx, "fizzit_teste.dentro", "desfeito")
            tx.execute(text("SELECT 1 / 0"))
        # A transação externa segue aberta e utilizável, com a conta e o que veio antes.
        assert tx.in_transaction()
        assert conta_da_transacao(tx) == "conta-aaaaaaaaaaaaaaaag"
        assert _valor(tx, "fizzit_teste.fora") == "antes"
        assert _valor(tx, "fizzit_teste.dentro") is None


def test_erro_python_no_bloco_tambem_desfaz_so_o_bloco(engine_app: Engine) -> None:
    from core.base.api import ponto_de_salvamento, transacao

    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        with pytest.raises(RuntimeError), ponto_de_salvamento(tx):
            _marcar(tx, "fizzit_teste.dentro", "desfeito")
            raise RuntimeError("falha do passo")
        assert _valor(tx, "fizzit_teste.dentro") is None
        assert tx.execute(text("SELECT 1")).scalar_one() == 1


def test_sucesso_mantem_o_bloco_na_transacao_externa(engine_app: Engine) -> None:
    from core.base.api import ponto_de_salvamento, transacao

    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        with ponto_de_salvamento(tx):
            _marcar(tx, "fizzit_teste.dentro", "mantido")
        assert tx.in_transaction()
        assert _valor(tx, "fizzit_teste.dentro") == "mantido"


def test_fora_de_transacao_e_recusado(engine_app: Engine) -> None:
    from core.base.api import SemTransacaoAberta, ponto_de_salvamento

    with engine_app.connect() as conexao:
        with pytest.raises(SemTransacaoAberta), ponto_de_salvamento(conexao):
            pass
        assert not conexao.in_transaction()
