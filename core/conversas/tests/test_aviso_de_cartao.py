"""Aviso fixo quando o cliente manda número de cartão (ADR-103, issue #116)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from contracts.privacidade import MARCADOR_CARTAO, contem_cartao
from contracts.provedor_de_modelo import FalaDoCliente
from core.base.api import transacao
from core.conversas.api import AVISO_DE_CARTAO, LimitesDoTurno, Turnos, aviso_de_cartao
from core.conversas.tests.apoio import (
    CANAL_A,
    INICIO,
    A,
    Fila,
    Relogio,
    chaves_ficticias,
    engine_curto,
    limpar_core,
)
from core.entrada.api import Envelope, RefConversa

CARTAO = "4111111111111111"  # número de teste publicado
DINERS = "36" + "0" * 11 + "8"  # fictício, 14 dígitos


def _envelope(texto: str | None, *midias: str) -> Envelope:
    return Envelope(
        id=uuid4(),
        conversa=RefConversa(canal=CANAL_A, conversa="conversa-0001"),
        remetente="remetente-0001",
        id_mensagem="mensagem-0001",
        texto=texto,
        midias=midias,
        recebido_em=INICIO,
        atrasado=False,
    )


@pytest.mark.parametrize(
    "textos",
    [
        [MARCADOR_CARTAO],
        [f"pode passar no {MARCADOR_CARTAO} por favor"],
        ["oi", None, f"meu cartão: {MARCADOR_CARTAO}"],
        [MARCADOR_CARTAO, "e aí, passou?"],
        [CARTAO[:8], CARTAO[8:]],
        ["meu cartão", *(CARTAO[i : i + 4] for i in range(0, 16, 4)), "123"],
        [DINERS[:4], DINERS[4:10], DINERS[10:]],
        [f"é o {CARTAO[:12]}", f"{CARTAO[12:]} ok"],
    ],
)
def test_cartao_em_qualquer_mensagem_do_turno_gera_o_aviso(textos: list[str | None]) -> None:
    assert aviso_de_cartao(_envelope(t) for t in textos) == AVISO_DE_CARTAO


@pytest.mark.parametrize(
    "textos",
    [
        [],
        [None],
        [""],
        ["aceita cartão?", "cartao-redigido"],
        [CARTAO[:8], "oi", "2 pizzas"],
        ["4111", "1111", "1111", "1112"],
        [CARTAO[:8], "1111 ok", CARTAO[12:]],  # texto no meio encerra a procura
    ],
)
def test_sem_numero_de_cartao_nao_ha_aviso(textos: list[str | None]) -> None:
    assert aviso_de_cartao(_envelope(t) for t in textos) is None


@pytest.mark.parametrize(
    "faladas",
    [
        # Número colado antes do cartão, ou depois e sem o tamanho de CVV ou validade.
        ["9 94111 1111", "1111 1111"],
        ["4111 1111", "1111 11119"],
        # Palavra na ponta de uma parte.
        ["4111 1111, aí", "1111 1111"],
        ["4111 1111", "depois 1111 1111"],
        ["4111 1111 e aí", "1111 1111"],
        ["4111 1111", "continuando, 1111 1111"],
        ["4111 1111, um", "1111 1111"],
        ["4111 1111 o", "1111 1111"],
        # Outra letra sozinha, palavra numa fala com número e outro número no meio das partes.
        ["4111 1111 a", "1111 1111"],
        ["4111 1111", "são 2", "1111 1111"],
        ["4111 1111", "5", "1111 1111"],
        # Número por extenso.
        ["quatro um um um um um um um", "um um um um um um um um"],
    ],
)
def test_limites_do_cartao_ditado_que_o_readme_lista(faladas: list[str]) -> None:
    """Passam sem aviso. Se um deles passar a ser achado, tire-o também do README."""
    transcritas = [FalaDoCliente(texto=texto, transcrita=True) for texto in faladas]
    envelopes = [_envelope(None, f"{n}-1") for n in range(len(faladas))]
    assert aviso_de_cartao(envelopes, transcritas) is None


@pytest.mark.parametrize(
    "textos",
    [
        [CARTAO[:12], f"{CARTAO[12:]}123"],
        [f"12/27 {CARTAO[:8]}", CARTAO[8:]],
        [CARTAO[:6], CARTAO[6:12], CARTAO[12:]],
        ["3782822463", "10005"],
        ["3782", "82246310005"],
        [CARTAO[:8], f"e {CARTAO[8:]}"],
        [f"{CARTAO[:8]},", CARTAO[8:]],
        [CARTAO[:4], CARTAO[4:8], None, CARTAO[8:12], CARTAO[12:]],
    ],
)
def test_limites_do_cartao_dividido_que_o_readme_lista(textos: list[str | None]) -> None:
    """Passam sem aviso. Se um deles passar a ser achado, tire-o também do README."""
    assert aviso_de_cartao(_envelope(t) for t in textos) is None


@pytest.mark.banco
def test_cartao_com_cvv_colado_entra_redigido_e_o_turno_recebe_o_aviso(
    engine_admin: Engine, engine_app: Engine
) -> None:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    try:
        chaves: dict[str, Any] = chaves_ficticias()
        relogio = Relogio()
        fila = Fila(chaves, relogio)
        fila.mensagem(engine, 1, "conversa-xxxx", texto="quero pagar no cartão")
        fila.mensagem(engine, 2, "conversa-xxxx", texto=f"é o {CARTAO}123")
        fila.mensagem(engine, 3, "conversa-yyyy", texto="aceita cartão?")
        turnos = Turnos(
            chaves=lambda conta: chaves[conta],
            relogio=relogio,
            limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=50),
        )
        avisos = {}
        for _ in range(2):
            with transacao(engine, A) as tx:
                turno = turnos.reivindicar(tx)
            assert turno is not None
            textos = " ".join(e.texto or "" for e in turno.envelopes)
            assert CARTAO[:6] not in textos and not contem_cartao(textos)
            avisos[turno.conversa.conversa] = aviso_de_cartao(turno.envelopes)
        assert avisos == {"conversa-xxxx": AVISO_DE_CARTAO, "conversa-yyyy": None}
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("mensagens", "faladas", "avisa"),
    [
        ([(None, "1-1")], [f"é o {MARCADOR_CARTAO}"], True),
        ([(CARTAO[:8],), (None, "1-1")], [CARTAO[8:]], True),
        ([("segue", "1-1", "1-2")], [CARTAO[:8], CARTAO[8:]], True),
        # Mensagem só de áudio não tem texto: não afasta as partes umas das outras.
        ([(None, f"{i}-1") for i in range(4)], [CARTAO[i : i + 4] for i in range(0, 16, 4)], True),
        # Ditado dígito a dígito e dividido em dois áudios, com a pontuação do provedor.
        (
            [(None, "1-1"), (None, "2-1")],
            [", ".join(CARTAO[:8]), ": ".join(CARTAO[8:]) + "."],
            True,
        ),
        # Grupos separados por vírgula dentro de cada áudio.
        ([(None, "1-1"), (None, "2-1")], ["4111, 1111", "1111, 1111"], True),
        # Pontuação nas pontas, pares, corte fora dos grupos, aspas e validade depois.
        ([(None, "1-1"), (None, "2-1")], ["é 4111 1111,", "— 1111 1111!"], True),
        ([(None, "1-1"), (None, "2-1")], ["41, 11, 11, 11", "11, 11, 11, 11."], True),
        ([(None, "1-1"), (None, "2-1")], [f"{CARTAO[:6]}…", CARTAO[6:]], True),
        ([(None, "1-1"), (None, "2-1")], [f'"{CARTAO[:8]}"', f'"{CARTAO[8:]}"'], True),
        ([(None, "1-1"), (None, "2-1")], ["4111, 1111", "1111, 1111, 12/29"], True),
        ([(None, "1-1"), (None, "2-1")], ["mesa 9, 2222 2222", "2222 222, obrigado"], False),
        ([(None, "1-1"), (None, "2-1")], ["quero 2, 3", "4 e 5 unidades"], False),
        # Sem limite de falas: 4, 3, 2, 3 e 4 algarismos em cinco áudios, e um por áudio.
        (
            [(None, f"{n}-1") for n in range(1, 6)],
            [CARTAO[:4], CARTAO[4:7], CARTAO[7:9], CARTAO[9:12], CARTAO[12:]],
            True,
        ),
        ([(None, f"{n}-1") for n in range(1, 17)], [f"{d}." for d in CARTAO], True),
        # Palavra entre as partes interrompe a junção (limite registrado no README).
        ([(None, "1-1"), (None, "2-1")], ["4111, 1111, aí", "1111, 1111"], False),
        ([(CARTAO[:8],), (None, "1-1")], ["quero duas tortas"], False),
        # Fala sem algarismo nenhum não interrompe: do lado seguro, mesmo sendo uma frase.
        ([(CARTAO[:8],), (None, "1-1"), (CARTAO[8:],)], ["quero duas tortas"], True),
        ([(None, f"{n}-1") for n in range(1, 4)], ["4111 1111", "hum", "1111 1111"], True),
        (
            [(None, f"{n}-1") for n in range(1, 5)],
            ["4111 1111", "hum,", "peraí", "1111 1111"],
            True,
        ),
        # Ordinal depois ou antes do grupo.
        ([(None, "1-1"), (None, "2-1")], ["4111 1111º", "1111 1111"], True),
        ([(None, "1-1"), (None, "2-1")], ["4111 1111", "ª 1111 1111"], True),
        # "e", "é" e "x" sozinhos, na ponta e entre os algarismos.
        ([(None, "1-1"), (None, "2-1")], ["4111 1111 e", "é 1111 1111"], True),
        ([(None, "1-1"), (None, "2-1")], ["4111 e 1111", "1111 x 1111"], True),
        # CVV, validade ou os dois colados ao último grupo.
        ([(None, "1-1"), (None, "2-1")], ["4111 1111", "1111 1111123"], True),
        ([(None, "1-1"), (None, "2-1")], ["4111 1111", "11111111227"], True),
        ([(None, "1-1"), (None, "2-1")], ["4111 1111", "111111111231227"], True),
        ([(None, "1-1"), (None, "2-1")], ["4111", "1111 1111 1111123"], True),
    ],
)
def test_cartao_falado_conta_junto_do_escrito_na_ordem(
    mensagens: list[Any], faladas: list[str], avisa: bool
) -> None:
    transcritas = [FalaDoCliente(texto=texto, transcrita=True) for texto in faladas]
    aviso = aviso_de_cartao([_envelope(*m) for m in mensagens], transcritas)
    assert aviso == (AVISO_DE_CARTAO if avisa else None)
