"""Aceite da C0.4a: sessão de `core/base` com `SET LOCAL` (ADR-42, ADR-94)."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

# Engine apontando para um host inexistente: se a sessão tocasse o banco, o erro seria outro.
INALCANCAVEL = "postgresql+psycopg:///x?host=host-inexistente.invalid&port=1"


@pytest.mark.parametrize(
    "conta",
    [
        "",
        "   ",
        None,
        "Empresa-aaaa",
        "empresa xxxx",
        "empresa_aaaa",
        "conta-aaaaaaaaaaaaaaaag\n",
        "a" * 65,
    ],
)
def test_conta_invalida_levanta_erro_antes_do_banco(conta: str | None) -> None:
    from core.base.api import SemConta, criar_engine, transacao

    with pytest.raises(SemConta), transacao(criar_engine(INALCANCAVEL), conta):  # type: ignore[arg-type]
        pass


def test_engine_sem_limpeza_e_recusado() -> None:
    from core.base.api import EngineSemLimpeza, transacao

    with (
        pytest.raises(EngineSemLimpeza),
        transacao(create_engine(INALCANCAVEL), "conta-aaaaaaaaaaaaaaaag"),
    ):
        pass


@pytest.mark.banco
def test_set_local_nao_vaza_entre_transacoes(engine_app: Engine) -> None:
    from core.base.api import transacao

    with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
        assert tx.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == (
            "conta-aaaaaaaaaaaaaaaag"
        )
    # O pool tem uma só conexão: a próxima transação reaproveita a mesma sessão de banco.
    with engine_app.connect() as cru:
        valor = cru.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar_one()
        assert valor in (None, "")
        cru.rollback()
    with transacao(engine_app, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert tx.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one() == (
            "conta-bbbbbbbbbbbbbbbbr"
        )


@pytest.mark.banco
@pytest.mark.parametrize("falha", [False, True])
def test_set_de_sessao_nao_vaza_para_a_proxima_conexao(engine_app: Engine, falha: bool) -> None:
    # Um `SET` sem `LOCAL` dentro da transação sobreviveria ao commit; a limpeza do pool o desfaz.
    from core.base.api import transacao

    processo = None
    try:
        with transacao(engine_app, "conta-aaaaaaaaaaaaaaaag") as tx:
            tx.execute(text("SET app.tenant_id = 'conta-aaaaaaaaaaaaaaaag'"))
            processo = tx.execute(text("SELECT pg_backend_pid()")).scalar_one()
            if falha:
                raise RuntimeError("falha depois do SET")
    except RuntimeError:
        assert falha
    with engine_app.connect() as cru:
        assert cru.execute(text("SELECT pg_backend_pid()")).scalar_one() == processo
        assert cru.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar_one() in (
            None,
            "",
        )
        with pytest.raises(DBAPIError) as erro:
            cru.execute(text("SELECT core.base_conta_atual()"))
        cru.rollback()
    assert getattr(erro.value.orig, "sqlstate", None) in ("42501", "42704")


def test_novo_id_e_uuidv7() -> None:
    from core.base.api import novo_id

    primeiro, segundo = novo_id(), novo_id()
    assert primeiro.version == 7 and segundo.version == 7
    assert primeiro != segundo
    assert primeiro.int < segundo.int or primeiro.int >> 80 <= segundo.int >> 80
