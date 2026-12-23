"""Quem atende a conversa, pela ordem dos registros lidos (C0.24; ADR-115). Sem banco.

O teste exaustivo percorre toda conversa curta de cliente, atendente, encerramento e bot, com
leitura em qualquer subconjunto dos momentos e páginas de vários tamanhos.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import product

import pytest

from contracts.fakes.leitura import LeitorFalso
from contracts.leitura import AutorDaMensagem
from core.entrada.api import PlanoDeLeitura
from core.entrada.dominio.leitura import (
    Alvo,
    Desfecho,
    LeituraDaConversa,
    do_cliente,
    sinal_do_atendente,
)
from core.entrada.tests.apoio_ingress import CANAL_A, INICIO, Relogio
from core.entrada.tests.apoio_leitura import (
    BOT,
    CLIENTE,
    CONVERSA,
    HUMANO,
    MINUTO,
    Provedor,
    mensagem,
    montar_leitura,
)

AUTORES = {"c": CLIENTE, "h": HUMANO, "b": BOT}
ENCERRA = "e"


def _acontece(leitor: LeitorFalso, passo: int, evento: str) -> None:
    if evento == ENCERRA:
        leitor.encerrar(CONVERSA)
        return
    nova = mensagem(f"m-{passo}", INICIO + passo * MINUTO, AUTORES[evento])
    leitor.mensagens[CONVERSA].insert(0, nova)


def _ler(leitor: LeitorFalso, ate: str | None, sinal: str | None) -> LeituraDaConversa:
    leitura = montar_leitura({}, Relogio())
    conversa = Provedor(Relogio()).ref()
    plano = PlanoDeLeitura(
        canal=CANAL_A,
        partida=INICIO,
        planejado_em=INICIO,
        alvos=(Alvo(conversa=conversa, ate=ate, sinal=sinal),),
    )
    return leitura.ler(leitor, plano).conversas[0]


def _dono(historia: str) -> str:
    """A regra da ADR-115 escrita de outro jeito: o último entre atendente e encerramento."""
    dono = "bot"
    for evento in historia:
        dono = {"h": "humano", ENCERRA: "bot"}.get(evento, dono)
    return dono


@pytest.mark.parametrize("por_pagina", [1, 2, 20])
def test_toda_conversa_curta_tem_o_dono_certo_seja_quando_for_lida(por_pagina: int) -> None:
    tamanho = 4
    conferidas = 0
    for historia in map("".join, product("cheb", repeat=tamanho)):
        for momentos in product([True, False], repeat=tamanho - 1):
            leitor = LeitorFalso(
                canal=CANAL_A,
                conversas=[],
                mensagens={CONVERSA: []},
                alheias=[],
                por_pagina=por_pagina,
            )
            dono, ate, aplicado = "bot", None, None
            for passo, (evento, le) in enumerate(zip(historia, (*momentos, True), strict=True)):
                _acontece(leitor, passo, evento)
                if not le:
                    continue
                lida = _ler(leitor, ate, aplicado)
                assert lida.desfecho is Desfecho.LIDA
                sinal = sinal_do_atendente(lida)
                if sinal is not None and sinal.marca != aplicado:
                    dono, aplicado = "bot" if sinal.encerrou else "humano", sinal.marca
                if lida.mensagens:
                    ate = lida.mensagens[0].id
                assert dono == _dono(historia[: passo + 1]), (historia, momentos, passo)
                conferidas += 1
    assert conferidas > 4**tamanho


def test_so_vai_ao_bot_o_que_ninguem_respondeu_nem_encerrou() -> None:
    for historia in map("".join, product("cheb", repeat=5)):
        leitor = LeitorFalso(
            canal=CANAL_A, conversas=[], mensagens={CONVERSA: []}, alheias=[], por_pagina=2
        )
        for passo, evento in enumerate(historia):
            _acontece(leitor, passo, evento)
        lida = _ler(leitor, None, None)
        abertas = [
            m.lida.id
            for m in do_cliente(lida.mensagens, INICIO, lida.encerramentos)
            if not m.respondida
        ]
        fechado = max(historia.rfind("h"), historia.rfind(ENCERRA))
        assert abertas == [
            f"m-{n}" for n, evento in enumerate(historia) if evento == "c" and n > fechado
        ], historia


def test_encerramento_fecha_ate_a_mensagem_com_hora_adiantada() -> None:
    """A hora não decide: quem encerrou via a conversa inteira."""
    leitor = LeitorFalso(canal=CANAL_A, conversas=[], mensagens={CONVERSA: []}, alheias=[])
    leitor.mensagens[CONVERSA].insert(0, mensagem("m-1", INICIO + timedelta(days=1)))
    leitor.encerrar(CONVERSA)
    lida = _ler(leitor, None, None)
    assert [m.respondida for m in do_cliente(lida.mensagens, INICIO, lida.encerramentos)] == [True]


def test_atendente_do_historico_tambem_assume() -> None:
    leitor = LeitorFalso(canal=CANAL_A, conversas=[], mensagens={CONVERSA: []}, alheias=[])
    leitor.mensagens[CONVERSA] = [
        mensagem("m-2", INICIO + MINUTO),
        mensagem("m-1", INICIO - timedelta(days=30), AutorDaMensagem.HUMANO),
    ]
    sinal = sinal_do_atendente(_ler(leitor, None, None))
    assert sinal is not None and not sinal.encerrou


def _conversa_antiga(*autores: AutorDaMensagem, por_pagina: int = 2) -> LeitorFalso:
    """Uma conversa inteira de antes da ligação do canal, da mais antiga para a mais nova."""
    leitor = LeitorFalso(
        canal=CANAL_A, conversas=[], mensagens={CONVERSA: []}, alheias=[], por_pagina=por_pagina
    )
    for n, autor in enumerate(autores):
        leitor.mensagens[CONVERSA].insert(
            0, mensagem(f"a-{n}", INICIO - timedelta(days=2) + n * MINUTO, autor)
        )
    return leitor


@pytest.mark.parametrize("depois_dele", range(1, 8))
def test_primeira_leitura_procura_o_atendente_alem_da_primeira_pagina(depois_dele: int) -> None:
    leitor = _conversa_antiga(HUMANO, *[CLIENTE] * depois_dele)
    lida = _ler(leitor, None, None)
    assert lida.desfecho is Desfecho.LIDA
    sinal = sinal_do_atendente(lida)
    assert sinal is not None and not sinal.encerrou


def test_primeira_leitura_para_no_primeiro_sinal() -> None:
    leitor = _conversa_antiga(*[CLIENTE] * 6, HUMANO, CLIENTE, CLIENTE)
    lida = _ler(leitor, None, None)
    assert (lida.desfecho, len(lida.mensagens)) == (Desfecho.LIDA, 4)


def test_primeira_leitura_sem_atendente_vai_ate_o_comeco_e_fica_com_o_bot() -> None:
    lida = _ler(_conversa_antiga(*[CLIENTE] * 7), None, None)
    assert (lida.desfecho, len(lida.mensagens)) == (Desfecho.LIDA, 7)
    assert sinal_do_atendente(lida) is None


def test_conversa_ja_lida_nao_volta_ao_historico() -> None:
    lida = _ler(_conversa_antiga(*[CLIENTE] * 7), "a-6", None)
    assert (lida.desfecho, len(lida.mensagens)) == (Desfecho.LIDA, 2)


@pytest.mark.parametrize("ate", [None, "sumiu-do-provedor"])
def test_leitura_que_para_no_limite_sem_saber_quem_atende_fica_com_a_pessoa(
    ate: str | None,
) -> None:
    leitor = _conversa_antiga(HUMANO, *[CLIENTE] * 30)
    lida = _ler(leitor, ate, None)
    assert lida.desfecho is Desfecho.TRUNCADA
    sinal = sinal_do_atendente(lida)
    assert sinal is not None and not sinal.encerrou


def test_leitura_truncada_que_viu_o_encerramento_e_do_bot() -> None:
    leitor = _conversa_antiga(HUMANO, *[CLIENTE] * 30)
    leitor.encerrar(CONVERSA)
    lida = _ler(leitor, "sumiu-do-provedor", None)
    assert lida.desfecho is Desfecho.TRUNCADA
    sinal = sinal_do_atendente(lida)
    assert sinal is not None and sinal.encerrou


def test_repr_do_sinal_nao_mostra_o_id() -> None:
    leitor = LeitorFalso(canal=CANAL_A, conversas=[], mensagens={CONVERSA: []}, alheias=[])
    _acontece(leitor, 1, "h")
    sinal = sinal_do_atendente(_ler(leitor, None, None))
    assert "m-1" not in f"{sinal!r} {sinal}"
