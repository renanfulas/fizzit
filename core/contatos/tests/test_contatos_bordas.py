"""Bordas de `contatos` (C0.4b): outra conta, cifrado trocado, inexistente e entrada enorme.

Dados pessoais fictícios montados em tempo de execução (`apoio.nova_pessoa`).
"""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import Engine, text

from contracts.privacidade import IdentificadorInvalido
from core.base.api import (
    ChaveDaConta,
    ChaveDeOutraConta,
    CifraIlegivel,
    chave_da_conta,
    criar_chave_da_conta,
    transacao,
)
from core.contatos.api import buscar_por_telefone, ler_contato, registrar_contato
from core.contatos.tests.apoio import CofreFicticio, PessoaFicticia, nova_pessoa

pytestmark = pytest.mark.banco

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


@pytest.fixture
def chaves(cofre: CofreFicticio, mestra: bytes) -> dict[str, ChaveDaConta]:
    for conta in (A, B):
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in (A, B)}


def test_outra_conta_nao_ve_nem_le_o_contato(
    engine_app: Engine, chaves: dict[str, ChaveDaConta], pessoa: PessoaFicticia
) -> None:
    with transacao(engine_app, A) as tx:
        contato = registrar_contato(tx, chaves[A], telefone=pessoa.telefone, nome=pessoa.nome).id
    with transacao(engine_app, B) as tx:
        assert buscar_por_telefone(tx, chaves[B], pessoa.telefone) is None
        assert ler_contato(tx, chaves[B], contato) is None
    with pytest.raises(ChaveDeOutraConta), transacao(engine_app, B) as tx:
        ler_contato(tx, chaves[A], contato)
    with transacao(engine_app, A) as tx:
        assert ler_contato(tx, chaves[A], uuid.uuid4()) is None
        dados = ler_contato(tx, chaves[A], contato)
    assert dados is not None and (dados.email, dados.endereco) == (None, None)


def test_cifrado_trocado_entre_contatos_ou_campos_nao_abre(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    um, outro = nova_pessoa(), nova_pessoa()
    with transacao(engine_app, A) as tx:
        id_um = registrar_contato(
            tx, chaves[A], telefone=um.telefone, nome=um.nome, endereco=um.endereco
        ).id
        id_outro = registrar_contato(tx, chaves[A], telefone=outro.telefone, nome=outro.nome).id
        tx.execute(
            text(
                "UPDATE core.contatos_contato SET nome_cifrado = ("
                "SELECT nome_cifrado FROM core.contatos_contato WHERE id = :um) WHERE id = :outro"
            ),
            {"um": id_um, "outro": id_outro},
        )
    with pytest.raises(CifraIlegivel), transacao(engine_app, A) as tx:
        ler_contato(tx, chaves[A], id_outro)
    with transacao(engine_app, A) as tx:
        tx.execute(
            text("UPDATE core.contatos_contato SET nome_cifrado = endereco_cifrado WHERE id = :um"),
            {"um": id_um},
        )
    with pytest.raises(CifraIlegivel), transacao(engine_app, A) as tx:
        ler_contato(tx, chaves[A], id_um)


def test_registrar_de_novo_nao_sobrescreve_os_dados(
    engine_app: Engine, chaves: dict[str, ChaveDaConta], pessoa: PessoaFicticia
) -> None:
    with transacao(engine_app, A) as tx:
        contato = registrar_contato(tx, chaves[A], telefone=pessoa.telefone, nome=pessoa.nome).id
        repetido = registrar_contato(
            tx, chaves[A], telefone=pessoa.telefone_nacional, nome=nova_pessoa().nome
        ).id
        dados = ler_contato(tx, chaves[A], contato)
    assert repetido == contato
    assert dados is not None and dados.nome == pessoa.nome


def test_telefone_enorme_falha_rapido_sem_tocar_no_banco(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    enorme = "+" + "9" * 200_000
    inicio = time.perf_counter()
    for _ in range(3):
        with pytest.raises(IdentificadorInvalido), transacao(engine_app, A) as tx:
            registrar_contato(tx, chaves[A], telefone=enorme)
        with pytest.raises(IdentificadorInvalido), transacao(engine_app, A) as tx:
            buscar_por_telefone(tx, chaves[A], enorme)
    assert time.perf_counter() - inicio < 2.0


def test_numero_de_cartao_nao_e_gravado_em_nome_nem_endereco(
    engine_app: Engine, chaves: dict[str, ChaveDaConta]
) -> None:
    pessoa = nova_pessoa()
    cartao = "4" + "1" * 15  # número de teste público, montado para não virar literal
    # Nome fixo: se terminar em dígitos, a redação os leva junto com o cartão.
    nome = "Cliente Teste"
    with transacao(engine_app, A) as tx:
        contato = registrar_contato(
            tx,
            chaves[A],
            telefone=pessoa.telefone,
            nome=f"{nome} {cartao}",
            endereco=f"{pessoa.endereco}, cartão {cartao}",
        ).id
    with transacao(engine_app, A) as tx:
        dados = ler_contato(tx, chaves[A], contato)

    assert dados is not None and dados.nome is not None and dados.endereco is not None
    assert cartao not in dados.nome and cartao not in dados.endereco
    assert dados.nome.startswith(nome) and dados.endereco.startswith(pessoa.endereco)
