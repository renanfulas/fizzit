"""Nome cadastral da empresa: o de quem recebe, cifrado com a chave da conta (C2.10, ADR-136)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text

from core.base.api import ChaveDeOutraConta, transacao
from core.organizacao import api
from core.organizacao.dominio.nome import validar_nome_cadastral
from core.organizacao.tests.test_credenciais import _chaves

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
NOME = "EMPRESA XXXX ALIMENTOS LTDA"


@pytest.mark.banco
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


@pytest.mark.banco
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


@pytest.mark.parametrize(
    "separador", ["", ".", ",", "/", " ", " - ", "\u2013", " . ", "\u00a0-\u00a0"]
)
@pytest.mark.parametrize("digitos", [11, 14], ids=["cpf", "cnpj"])
def test_documento_no_nome_e_recusado_com_qualquer_separador(digitos: int, separador: str) -> None:
    corridos = "1234567" * 2
    grupos = [corridos[:digitos][i : i + 3] for i in range(0, digitos, 3)]
    with pytest.raises(ValueError, match="nome cadastral"):
        validar_nome_cadastral("FULANO CPF" + separador.join(grupos))


def test_nome_com_poucos_numeros_continua_valendo() -> None:
    nome = "EMPRESA XXXX 24 HORAS 2020 LTDA"
    assert validar_nome_cadastral(nome) == nome
