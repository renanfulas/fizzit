"""Releitura exigida pela resposta que caiu (C0.21; ADR-110).

A mensagem devolvida só volta a um turno depois de uma leitura planejada com a exigência já gravada:
é ela que tira da fila o que um humano respondeu. O caminho inteiro, com turno e envio, está em
`core/conversas/tests/test_conversa_mudou.py`; aqui ficam os desfechos da leitura.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from contracts.leitura import FalhaDeLeitura
from core.base.api import transacao
from core.entrada.api import (
    ContaDaTransacaoDivergente,
    RefConversa,
    conversas_a_reler,
    devolver_para_releitura,
    espera_releitura,
    fixar_vista,
    ler_pendentes,
    marcar_consumidos,
    ultima_vista,
)
from core.entrada.infra import leitura as infra
from core.entrada.tests.apoio_ingress import CANAL_A, A, B, Relogio, pendentes
from core.entrada.tests.apoio_leitura import (
    CONVERSA,
    HUMANO,
    MINUTO,
    Provedor,
    alertas,
    avisar,
    gravar,
    ler_varredura,
    montar_leitura,
    varrer,
)

pytestmark = pytest.mark.banco

REF = RefConversa(canal=CANAL_A, conversa=CONVERSA)
FORA_DO_AR = FalhaDeLeitura("fora_do_ar", definitiva=False)


class Cena:
    """Um canal com `m-1` já respondida por um turno, e a resposta esperando na outbox."""

    def __init__(self, engine: Engine, chaves: dict[str, Any]) -> None:
        self.engine, self.chaves = engine, chaves
        self.relogio = Relogio()
        self.provedor = Provedor(self.relogio)
        self.leitura = montar_leitura(chaves, self.relogio)
        self.varrer()
        self.provedor.escrever("m-1")
        self.varrer()
        with transacao(engine, A) as tx:
            vista = ultima_vista(tx, chaves[A], REF)
            assert vista == "m-1"
            lidos = ler_pendentes(tx, chaves[A], REF, limite=10)
            fixar_vista(tx, chaves[A], REF, vista)
            self.ids = [e.id for e in lidos.envelopes]
            assert marcar_consumidos(tx, self.ids) == 1
        self.relogio.avancar(MINUTO)

    def varrer(self) -> Any:
        return varrer(self.engine, self.leitura, self.provedor)

    def cair(self) -> int:
        with transacao(self.engine, A) as tx:
            return devolver_para_releitura(tx, REF, self.ids)

    def fila(self) -> list[str]:
        """O que pode ir a um turno agora."""
        return [
            e.id_mensagem.removeprefix("wamid.") for e in pendentes(self.engine, self.chaves, A)
        ]

    def espera(self) -> tuple[bool, int]:
        """Se a conversa espera releitura, e quantas o worker deve reler já."""
        with transacao(self.engine, A) as tx:
            return espera_releitura(tx, REF), len(conversas_a_reler(tx, limite=10))


@pytest.fixture
def cena(banco_ingress: Engine, chaves: dict[str, Any]) -> Cena:
    return Cena(banco_ingress, chaves)


def test_devolvida_so_volta_a_um_turno_depois_da_releitura(
    cena: Cena, engine_admin: Engine
) -> None:
    assert cena.cair() == 1
    assert cena.cair() == 0  # já está na fila
    assert (cena.fila(), cena.espera()) == ([], (True, 1))
    assert cena.varrer().completa  # nada mudou no canal: ela é lida porque está devida
    assert (cena.fila(), cena.espera()) == (["m-1"], (False, 0))
    with engine_admin.connect() as con:
        devidas = con.execute(
            text("SELECT count(*) FROM core.entrada_leitura WHERE devida_em IS NOT NULL")
        ).scalar_one()
    assert devidas == 0


def test_leitura_planejada_antes_da_devolucao_nao_vale(cena: Cena) -> None:
    cena.provedor.escrever("m-2")
    feita = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    cena.cair()
    assert gravar(cena.engine, cena.leitura, feita).completa
    assert (cena.fila(), cena.espera()) == ([], (True, 1))
    cena.varrer()
    assert (cena.fila(), cena.espera()) == (["m-1", "m-2"], (False, 0))


def test_respondida_por_humano_sai_na_releitura(cena: Cena) -> None:
    cena.provedor.escrever("h-1", HUMANO)
    cena.varrer()  # já passou do humano quando a resposta cai
    cena.cair()
    avisar(cena.engine, cena.leitura, cena.provedor)
    assert (cena.fila(), cena.espera()) == ([], (False, 0))


def test_leitura_gravada_durante_a_devolucao_nao_encurta_a_releitura(
    cena: Cena, novo_engine: Callable[[], Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A devolução confirma no meio da gravação de uma leitura que já viu o humano: depois de ela
    olhar a fila, antes de anotar a última vista. Se a vista avançasse, a releitura pararia na
    primeira página, sem o humano, e "m-1" iria ao bot."""
    cena.provedor.escrever("h-1", HUMANO)
    cena.relogio.avancar(MINUTO)
    novas = [f"n-{n}" for n in range(cena.provedor.leitor.por_pagina + 1)]
    for nova in novas:
        cena.provedor.escrever(nova)
    feita = ler_varredura(cena.engine, cena.leitura, cena.provedor)
    garantir = infra.garantir_conversa
    devolvidas: list[int] = []

    def e_a_resposta_cai(tx: Any, *args: Any) -> UUID:
        if not devolvidas:
            devolvidas.append(0)
            devolvidas[0] = cena.cair()
        return garantir(tx, *args)

    monkeypatch.setattr(infra, "garantir_conversa", e_a_resposta_cai)
    assert gravar(novo_engine(), cena.leitura, feita).completa
    assert devolvidas == [1]
    assert (cena.fila(), cena.espera()) == ([], (True, 1))
    cena.varrer()
    assert (cena.fila(), cena.espera()) == (novas, (False, 0))


def test_releitura_truncada_tira_da_fila_o_que_nao_alcancou(cena: Cena) -> None:
    """O humano respondeu e chegaram mais mensagens do que a leitura alcança: sem saber dele, o que
    ficou para trás não vai ao bot, e o alerta sai."""
    cena.provedor.escrever("h-1", HUMANO)
    cena.relogio.avancar(MINUTO)
    novas = [f"n-{n}" for n in range(cena.provedor.leitor.por_pagina)]
    for nova in novas:
        cena.provedor.escrever(nova)
    cena.cair()
    cena.leitura = montar_leitura(cena.chaves, cena.relogio, paginas_por_conversa=1)
    cena.varrer()
    assert (cena.fila(), cena.espera()) == (novas, (False, 0))
    assert alertas(cena.engine) == ["leitura_falhou"]


def test_releitura_que_falha_segura_a_conversa_e_fica_com_a_varredura(cena: Cena) -> None:
    cena.cair()
    cena.provedor.leitor.programar_falha(FORA_DO_AR, depois_de=2)  # depois das duas listagens
    assert not cena.varrer().completa
    assert (cena.fila(), cena.espera()) == ([], (True, 0))
    cena.relogio.avancar(timedelta(seconds=1))
    assert cena.varrer().completa
    assert (cena.fila(), cena.espera()) == (["m-1"], (False, 0))


def test_conversa_que_o_provedor_nao_tem_mais_nao_fica_presa(cena: Cena) -> None:
    cena.cair()
    del cena.provedor.leitor.mensagens[CONVERSA]
    cena.varrer()
    assert (cena.fila(), cena.espera()) == (["m-1"], (False, 0))


def test_outra_conta_e_id_invalido_nao_mudam_nada(cena: Cena) -> None:
    with transacao(cena.engine, B) as tx:
        assert devolver_para_releitura(tx, REF, cena.ids) == 0
        assert not espera_releitura(tx, REF)
        assert conversas_a_reler(tx, limite=10) == []
        with pytest.raises(ContaDaTransacaoDivergente):
            fixar_vista(tx, cena.chaves[A], REF, "m-1")
    invalidos: Any = ["nao-e-uuid"]
    with transacao(cena.engine, A) as tx:
        assert devolver_para_releitura(tx, REF, []) == 0
        with pytest.raises(TypeError):
            devolver_para_releitura(tx, REF, invalidos)
    assert cena.espera() == (False, 0)


def test_so_volta_mensagem_da_propria_conversa(cena: Cena) -> None:
    outra = RefConversa(canal=CANAL_A, conversa="conversa-0002")
    with transacao(cena.engine, A) as tx:
        assert devolver_para_releitura(tx, outra, [*cena.ids, UUID(int=uuid4().int)]) == 0
    assert cena.fila() == [] and cena.espera()[0] is False
