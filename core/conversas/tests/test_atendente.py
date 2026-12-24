"""Aceite da C0.24: o atendente assume ao escrever e devolve ao encerrar (ADR-115).

A loja inteira roda sobre os fakes do contrato (`apoio_refeitas`): leitura, turno, outbox e envio.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from core.base.api import transacao
from core.conversas.api import ControlePeloCanal
from core.conversas.infra import repositorio
from core.conversas.tests.apoio import (
    A,
    Relogio,
    chaves_ficticias,
    engine_curto,
    limpar_core,
)
from core.conversas.tests.apoio_refeitas import HUMANO, PAUSA, REF, Loja
from core.envio import api as envio

pytestmark = pytest.mark.banco


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.fixture
def loja(banco: Engine) -> Loja:
    return Loja(banco, chaves_ficticias(), Relogio())


def _atender(loja: Loja) -> None:
    """Uma passada do worker, com a releitura e a pausa de quem refaz."""
    loja.ler()
    loja.responder()
    loja.despachar()
    loja.reler()
    loja.relogio.avancar(timedelta(minutes=1) + PAUSA)


def _controle(loja: Loja) -> envio.Controle:
    with transacao(loja.engine, A) as tx:
        ident = repositorio.id_da_conversa(tx, A, REF.canal.id, REF.conversa)
        assert ident is not None
        return envio.estado_do_controle(tx, ident).controle


def test_o_bot_se_cala_ate_o_atendente_encerrar(loja: Loja) -> None:
    loja.canal.escrever("Oi")
    _atender(loja)
    assert loja.canal.enviadas == ["R: Oi"]

    loja.canal.escrever("Aqui é o atendente", HUMANO)
    _atender(loja)
    for texto in ("E o prazo?", "Alô?"):
        loja.canal.escrever(texto)
        _atender(loja)
    assert loja.canal.enviadas == ["R: Oi"]
    assert _controle(loja) is envio.Controle.HUMANO

    loja.canal.encerrar()
    loja.canal.escrever("Quero outra coisa")
    _atender(loja)
    assert loja.canal.enviadas == ["R: Oi", "R: Quero outra coisa"]
    assert _controle(loja) is envio.Controle.BOT

    loja.canal.escrever("Voltei, sou o atendente", HUMANO)
    loja.canal.escrever("Certo")
    _atender(loja)
    assert len(loja.canal.enviadas) == 2


def test_tudo_lido_de_uma_vez_responde_so_o_que_veio_depois_do_encerramento(loja: Loja) -> None:
    loja.canal.escrever("Oi")
    loja.canal.escrever("Aqui é o atendente", HUMANO)
    loja.canal.escrever("Obrigado")
    loja.canal.encerrar()
    loja.canal.escrever("Tem mais uma coisa")
    _atender(loja)
    _atender(loja)
    assert loja.canal.enviadas == ["R: Tem mais uma coisa"]


def test_o_atendente_que_comeca_a_conversa_tambem_assume(loja: Loja) -> None:
    """A conversa ainda não existe no core: não houve turno."""
    loja.canal.escrever("Oi, sou o atendente", HUMANO)
    loja.ler()
    loja.canal.escrever("Oi")
    _atender(loja)
    assert loja.canal.enviadas == []
    assert loja.recusadas == ["humano_no_controle"]


def test_resposta_na_outbox_cai_quando_o_atendente_assume(loja: Loja) -> None:
    loja.canal.escrever("Oi")
    loja.ler()
    assert loja.responder()
    loja.canal.escrever("Aqui é o atendente", HUMANO)
    loja.ler()
    loja.despachar()
    assert loja.canal.tentados == []  # nem chegou à conferência no provedor
    assert loja.canal.enviadas == []


@pytest.mark.parametrize("confere", [True, False])
@pytest.mark.parametrize("respondeu", [True, False], ids=["respondeu antes", "so encerrou"])
def test_resposta_na_outbox_cai_quando_a_pessoa_encerra(
    banco: Engine, confere: bool, respondeu: bool
) -> None:
    """O encerramento fecha o que veio antes dele, mesmo com o bot no controle o tempo todo."""
    loja = Loja(banco, chaves_ficticias(), Relogio(), confere=confere)
    loja.canal.escrever("Oi")
    loja.ler()
    assert loja.responder()
    if respondeu:
        loja.canal.escrever("Já resolvi", HUMANO)
    loja.canal.encerrar()
    loja.ler()
    _atender(loja)
    assert loja.canal.tentados == []

    loja.canal.escrever("Quero outra coisa")
    _atender(loja)
    assert loja.canal.enviadas == ["R: Quero outra coisa"]


def test_atendente_escreve_entre_a_leitura_e_o_envio(loja: Loja) -> None:
    """A conferência recusa, a releitura vê o atendente, e a conversa fica com ele."""
    loja.canal.escrever("Oi")
    loja.ler()
    assert loja.responder()
    loja.canal.escrever("Aqui é o atendente", HUMANO)
    loja.despachar()
    loja.canal.escrever("E o prazo?")
    assert loja.reler() == 1
    for _ in range(3):
        _atender(loja)
    assert loja.canal.enviadas == []


def test_reler_o_encerramento_nao_desfaz_a_tomada_feita_por_codigo(loja: Loja) -> None:
    """O kernel vai poder chamar uma pessoa (ADR-66) sem que a releitura devolva a conversa."""
    loja.canal.escrever("Aqui é o atendente", HUMANO)
    loja.canal.encerrar()
    loja.canal.escrever("Quero falar com uma pessoa")
    loja.ler()
    assert _controle(loja) is envio.Controle.BOT
    with transacao(loja.engine, A) as tx:
        ControlePeloCanal().assumir(tx, REF)
    loja.ler()
    loja.canal.escrever("Alô?")
    _atender(loja)
    assert _controle(loja) is envio.Controle.HUMANO
    assert loja.canal.enviadas == []


def test_conversa_de_outra_conta_nao_muda_de_controle(loja: Loja) -> None:
    with (
        transacao(loja.engine, "conta-bbbbbbbbbbbbbbbbr") as tx,
        pytest.raises(ValueError, match="outra conta"),
    ):
        ControlePeloCanal().assumir(tx, REF)
