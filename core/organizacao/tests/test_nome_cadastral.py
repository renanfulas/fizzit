"""Nome cadastral da empresa: o de quem recebe, cifrado com a chave da conta (C2.10, ADR-136)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text

from core.base.api import ChaveDeOutraConta, transacao
from core.organizacao import api
from core.organizacao.tests.test_credenciais import _chaves

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
NOME = "EMPRESA XXXX ALIMENTOS LTDA"


def test_nome_cadastral_fica_cifrado_e_e_so_da_conta(
    engine_app: Engine, engine_admin: Engine
) -> None:
    chaves = _chaves(A, B)
    chave, alheia = chaves[A], chaves[B]
    with transacao(engine_app, A) as tx:
        empresa = api.criar_empresa(tx, "Rótulo interno")
        loja = api.criar_loja(tx, empresa, "Loja Teste", "UTC")
        assert api.ler_nome_cadastral(tx, chave, empresa) is None
        api.gravar_nome_cadastral(tx, chave, empresa, f"  {NOME} ")
        assert api.ler_nome_cadastral(tx, chave, empresa) == NOME
        assert api.nome_da_loja(tx, loja) == "Loja Teste"
        with pytest.raises(ChaveDeOutraConta):
            api.ler_nome_cadastral(tx, alheia, empresa)
    with transacao(engine_app, B) as tx:
        assert api.ler_nome_cadastral(tx, alheia, empresa) is None
        assert api.nome_da_loja(tx, loja) is None
        with pytest.raises(LookupError):
            api.gravar_nome_cadastral(tx, alheia, empresa, "OUTRA EMPRESA")
    with engine_admin.connect() as con:
        gravado = con.execute(
            text("SELECT row_to_json(e)::text FROM core.organizacao_empresa e WHERE id = :i"),
            {"i": empresa},
        ).scalar_one()
    assert NOME not in gravado and NOME.encode().hex() not in gravado


@pytest.mark.parametrize(
    "nome", ["", "   ", "x" * 201, "NOME\nQUEBRADO", "FULANO " + "/".join(["123"] * 4)]
)
def test_nome_que_nao_se_mostra_a_quem_paga_e_recusado(engine_app: Engine, nome: str) -> None:
    """O nome aparece na página a quem tiver o link: documento de pessoa não vai junto."""
    chave = _chaves(A)[A]
    with transacao(engine_app, A) as tx:
        empresa = api.criar_empresa(tx, "Rótulo interno")
        with pytest.raises(ValueError) as erro:
            api.gravar_nome_cadastral(tx, chave, empresa, nome)
        assert not nome.strip() or nome not in str(erro.value)
        assert api.ler_nome_cadastral(tx, chave, uuid.uuid4()) is None
