"""Eval: quem fala com o cliente, o bot ou o atendente (C0.24; ADR-115).

Cada diálogo corre na loja inteira (leitura, turno, outbox e envio) sobre os fakes do contrato. O
bot repete o que considerou, então a fala dele mostra a que mensagens respondeu. Esperado: ele se
cala quando o atendente escreve e só volta a falar do que veio depois de uma pessoa encerrar.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from core import conftest as fixtures_do_core
from core.conversas.tests.apoio import Relogio, chaves_ficticias, engine_curto, limpar_core
from core.conversas.tests.apoio_refeitas import HUMANO, PAUSA, Loja

pytestmark = pytest.mark.banco

engine_admin = fixtures_do_core.engine_admin
engine_app = fixtures_do_core.engine_app

CLIENTE, ATENDENTE, ENCERRA = "cliente", "atendente", "encerra"
Passo = tuple[str, str]
FIM: Passo = (ENCERRA, "")

DIALOGOS: dict[str, tuple[list[Passo], list[str]]] = {
    "sem atendente, o bot responde a tudo": (
        [(CLIENTE, "Oi"), (CLIENTE, "Tem entrega?")],
        ["R: Oi", "R: Tem entrega?"],
    ),
    "o atendente entra e o cliente continua com ele": (
        [
            (CLIENTE, "Oi"),
            (ATENDENTE, "Oi, eu cuido disso"),
            (CLIENTE, "Obrigado"),
            (CLIENTE, "E o prazo?"),
        ],
        ["R: Oi"],
    ),
    "o atendente esquece de encerrar": (
        [(ATENDENTE, "Resolvido"), (CLIENTE, "Oi de novo"), (CLIENTE, "Alguém aí?")],
        [],
    ),
    "o atendente encerra e o cliente volta": (
        [
            (CLIENTE, "Oi"),
            (ATENDENTE, "Resolvido"),
            (CLIENTE, "Valeu"),
            FIM,
            (CLIENTE, "Quero outro"),
        ],
        ["R: Oi", "R: Quero outro"],
    ),
    "o atendente volta depois de encerrar": (
        [(ATENDENTE, "Resolvido"), FIM, (ATENDENTE, "Só mais uma coisa"), (CLIENTE, "Diga")],
        [],
    ),
    "encerrar sem ter escrito fecha o que estava aberto": (
        [(CLIENTE, "Oi"), FIM, (CLIENTE, "Quero outro")],
        ["R: Oi", "R: Quero outro"],
    ),
}


@pytest.fixture
def loja(engine_admin: Engine, engine_app: Engine) -> Iterator[Loja]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield Loja(engine, chaves_ficticias(), Relogio())
    engine.dispose()


def _acontece(loja: Loja, passo: Passo) -> None:
    quem, texto = passo
    if quem == ENCERRA:
        loja.canal.encerrar()
    elif quem == ATENDENTE:
        loja.canal.escrever(texto, HUMANO)
    else:
        loja.canal.escrever(texto)


def _trabalha(loja: Loja) -> None:
    loja.ler()
    loja.responder()
    loja.despachar()
    loja.reler()
    loja.relogio.avancar(timedelta(minutes=1) + PAUSA)


@pytest.mark.parametrize("nome", DIALOGOS)
def test_so_um_fala_com_o_cliente(loja: Loja, nome: str) -> None:
    passos, falas = DIALOGOS[nome]
    for passo in passos:
        _acontece(loja, passo)
        _trabalha(loja)
    for _ in range(2):  # o worker segue rodando depois do fim
        _trabalha(loja)
    assert loja.canal.enviadas == falas


@pytest.mark.parametrize("nome", DIALOGOS)
def test_worker_atrasado_nunca_fala_por_cima_do_atendente(loja: Loja, nome: str) -> None:
    """O diálogo inteiro chega antes da primeira leitura: sobra só o que ninguém respondeu."""
    passos, _ = DIALOGOS[nome]
    for passo in passos:
        _acontece(loja, passo)
    for _ in range(3):
        _trabalha(loja)
    quem = [q for q, _ in passos]
    fechado = max((n for n, q in enumerate(quem) if q in (ATENDENTE, ENCERRA)), default=-1)
    abertas = [texto for q, texto in passos[fechado + 1 :] if q == CLIENTE]
    com_o_bot = fechado == -1 or quem[fechado] == ENCERRA
    assert loja.canal.enviadas == (["R: " + " + ".join(abertas)] if com_o_bot and abertas else [])


def test_resposta_pronta_nao_sai_depois_que_a_pessoa_encerra(loja: Loja) -> None:
    loja.canal.escrever("Oi")
    loja.ler()
    assert loja.responder()
    loja.canal.encerrar()
    for _ in range(3):
        _trabalha(loja)
    assert loja.canal.enviadas == []


def test_atendente_de_uma_conversa_antiga_e_longa_cala_o_bot(loja: Loja) -> None:
    """O canal é ligado depois, e a última mensagem do atendente está páginas atrás."""
    loja.canal.escrever("Aqui é o atendente", HUMANO)
    for n in range(3 * loja.canal.leitor.por_pagina):
        loja.canal.escrever(f"antiga {n}")
    loja.relogio.avancar(timedelta(days=1))
    loja.canal.escrever("Alguém aí?")
    for _ in range(3):
        _trabalha(loja)
    assert loja.canal.enviadas == []
