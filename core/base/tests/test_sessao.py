"""Aceite da C0.4a: sessão de `core/base` com `SET LOCAL` (ADR-42, ADR-94)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, create_engine, text

pytestmark = pytest.mark.banco


@pytest.mark.parametrize("conta", ["", "   ", None])
def test_sem_conta_levanta_erro_antes_do_banco(conta: str | None) -> None:
    from core.base.api import SemConta, transacao

    # Engine apontando para um host inexistente: se a sessão tocasse o banco, o erro seria outro.
    inalcancavel = create_engine("postgresql+psycopg:///x?host=host-inexistente.invalid&port=1")
    with pytest.raises(SemConta), transacao(inalcancavel, conta):  # type: ignore[arg-type]
        pass


def test_set_local_nao_vaza_entre_transacoes(engine_app: Engine) -> None:
    from core.base.api import transacao

    with transacao(engine_app, "empresa-aaaa") as tx:
        assert tx.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == (
            "empresa-aaaa"
        )
    # O pool tem uma só conexão: a próxima transação reaproveita a mesma sessão de banco.
    with engine_app.connect() as cru:
        valor = cru.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar_one()
        assert valor in (None, "")
        cru.rollback()
    with transacao(engine_app, "empresa-bbbb") as tx:
        assert tx.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == (
            "empresa-bbbb"
        )


def test_excecao_desfaz_a_transacao(engine_app: Engine) -> None:
    from core.base.api import transacao

    nome = f"desfeita-{uuid.uuid4()}"
    with pytest.raises(RuntimeError), transacao(engine_app, "empresa-aaaa") as tx:
        tx.execute(
            text("INSERT INTO core.organizacao_empresa (tenant_id, id, nome) VALUES (:t,:i,:n)"),
            {"t": "empresa-aaaa", "i": uuid.uuid4(), "n": nome},
        )
        raise RuntimeError("falha no meio da etapa")
    with transacao(engine_app, "empresa-aaaa") as tx:
        achou = tx.execute(
            text("SELECT count(*) FROM core.organizacao_empresa WHERE nome = :n"), {"n": nome}
        ).scalar_one()
    assert achou == 0


def test_novo_id_e_uuidv7() -> None:
    from core.base.api import novo_id

    primeiro, segundo = novo_id(), novo_id()
    assert primeiro.version == 7 and segundo.version == 7
    assert primeiro != segundo
    assert primeiro.int < segundo.int or primeiro.int >> 80 <= segundo.int >> 80
