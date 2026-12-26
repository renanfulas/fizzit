"""Aviso de redação no cadastro do contato (issue #227).

`registrar_contato` tira número de cartão de `nome` e `endereco`, e a detecção tem falso positivo
(ADR-111): quem chama precisa saber de qual campo saiu um trecho, sem receber o dado. Dados
fictícios.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine

from contracts.fakes.conta import conta_ficticia
from contracts.privacidade import MARCADOR_CARTAO
from core.base.api import ChaveDaConta, chave_da_conta, criar_chave_da_conta, transacao
from core.contatos.api import CampoRedigido, ler_contato, registrar_contato
from core.contatos.tests.apoio import CofreFicticio, PessoaFicticia

pytestmark = pytest.mark.banco

A = conta_ficticia().contexto.tenant_id
# Falso positivo conhecido, montado para o varredor do repositório não o ler como cartão.
ENDERECO_SEM_VIRGULA = " ".join(("Rua Exemplo", "1215", "893", "00000-003"))
ENDERECO_COM_VIRGULA = "Rua Exemplo 1215, 893, 00000-003"


@pytest.fixture
def chave(cofre: CofreFicticio, mestra: bytes) -> ChaveDaConta:
    criar_chave_da_conta(cofre, mestra, A)
    return chave_da_conta(cofre, mestra, A)


def test_endereco_redigido_por_falso_positivo_avisa_quem_chama(
    engine_app: Engine, chave: ChaveDaConta, pessoa: PessoaFicticia
) -> None:
    with transacao(engine_app, A) as tx:
        registro = registrar_contato(
            tx, chave, telefone=pessoa.telefone, nome=pessoa.nome, endereco=ENDERECO_SEM_VIRGULA
        )
        dados = ler_contato(tx, chave, registro.id)

    assert dados is not None and dados.endereco == f"Rua Exemplo {MARCADOR_CARTAO}"
    assert registro.criado
    assert registro.campos_redigidos == {CampoRedigido.ENDERECO}
    # O aviso só leva o nome do campo: nem o que foi enviado, nem o que sobrou dele.
    for texto in (repr(registro), str(registro)):
        assert "Rua" not in texto and "Cliente" not in texto and MARCADOR_CARTAO not in texto


def test_endereco_com_virgulas_nao_avisa(
    engine_app: Engine, chave: ChaveDaConta, pessoa: PessoaFicticia
) -> None:
    with transacao(engine_app, A) as tx:
        registro = registrar_contato(
            tx, chave, telefone=pessoa.telefone, endereco=ENDERECO_COM_VIRGULA
        )
        dados = ler_contato(tx, chave, registro.id)

    assert dados is not None and dados.endereco == ENDERECO_COM_VIRGULA
    assert registro.campos_redigidos == frozenset()


def test_cartao_no_nome_e_no_endereco_avisa_os_dois(
    engine_app: Engine, chave: ChaveDaConta, pessoa: PessoaFicticia
) -> None:
    cartao = "4" + "1" * 15  # número de teste público, montado para não virar literal
    with transacao(engine_app, A) as tx:
        registro = registrar_contato(
            tx,
            chave,
            telefone=pessoa.telefone,
            nome=f"{pessoa.nome} {cartao}",
            endereco=f"{pessoa.endereco}, cartão {cartao}",
        )

    assert registro.campos_redigidos == {CampoRedigido.NOME, CampoRedigido.ENDERECO}
    assert cartao not in repr(registro)


def test_contato_que_ja_existia_avisa_do_que_recebeu_e_diz_que_nada_gravou(
    engine_app: Engine, chave: ChaveDaConta, pessoa: PessoaFicticia
) -> None:
    with transacao(engine_app, A) as tx:
        primeiro = registrar_contato(
            tx, chave, telefone=pessoa.telefone, endereco=ENDERECO_COM_VIRGULA
        )
        repetido = registrar_contato(
            tx, chave, telefone=pessoa.telefone_nacional, endereco=ENDERECO_SEM_VIRGULA
        )
        dados = ler_contato(tx, chave, primeiro.id)

    assert (repetido.id, repetido.criado) == (primeiro.id, False)
    assert repetido.campos_redigidos == {CampoRedigido.ENDERECO}
    assert dados is not None and dados.endereco == ENDERECO_COM_VIRGULA
