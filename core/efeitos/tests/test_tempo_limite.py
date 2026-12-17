"""Tempo-limite em toda chamada ao provedor (C0.7b; ADR-06, ADR-68, ADR-89).

Estourar o tempo-limite é resultado desconhecido (envio) ou indeterminado (leitura): nunca nova
tentativa dentro do turno nem do `executar`. Sem banco: o `Tentativa` é montada à mão.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from core.efeitos.api import (
    Despachante,
    Efeito,
    LimitesDoDespacho,
    ModoDaTentativa,
    Reconciliacao,
    Reconciliado,
    Tentativa,
    TipoDeDesfecho,
)
from core.efeitos.tests.apoio import INICIO, A


class _Lento:
    """Provedor que demora mais que o tempo-limite; conta as chamadas."""

    def __init__(self, espera: float) -> None:
        self.espera = espera
        self.chamadas = 0
        self.liberar = threading.Event()

    def executar(self, efeito: Efeito) -> str:
        self.chamadas += 1
        self.liberar.wait(self.espera)
        return "id-externo-0001"

    def reconciliar(self, efeito: Efeito) -> Reconciliado:
        self.chamadas += 1
        self.liberar.wait(self.espera)
        return Reconciliado(situacao=Reconciliacao.EFETIVADO, id_externo="id-externo-0001")


class _SemConferencia:
    def conferir(self, tx: Any, conferencia: Any) -> None:
        return None


def _despachante(provedor: Any, tempo_limite: timedelta) -> Despachante:
    return Despachante(
        provedor=provedor,
        conferente=_SemConferencia(),
        chaves=lambda conta: None,  # type: ignore[arg-type,return-value]
        alertar=lambda alerta: None,
        relogio=lambda: INICIO,
        limites=LimitesDoDespacho(
            em_voo=timedelta(seconds=60),
            espera=timedelta(seconds=10),
            prazo_de_reconciliacao=timedelta(minutes=30),
            lote=10,
            tempo_limite=tempo_limite,
        ),
    )


def _tentativa(modo: ModoDaTentativa) -> Tentativa:
    return Tentativa(
        conta=A,
        operacao_id=uuid4(),
        destinatario=None,
        modo=modo,
        tentativa_id=uuid4(),
        acao="enviar_mensagem",
        chave_idempotencia="fz-0",
        prazo=INICIO + timedelta(seconds=60),
        carga=b"carga",
    )


def test_envio_que_estoura_o_tempo_limite_e_desconhecido_sem_nova_tentativa() -> None:
    provedor = _Lento(espera=5.0)
    despachante = _despachante(provedor, timedelta(milliseconds=200))
    inicio = time.monotonic()
    try:
        desfecho = despachante.executar(_tentativa(ModoDaTentativa.ENVIAR))
        assert time.monotonic() - inicio < 3.0  # voltou no tempo-limite, não em 5 s
    finally:
        provedor.liberar.set()
    assert desfecho.tipo is TipoDeDesfecho.DESCONHECIDO
    assert provedor.chamadas == 1  # sem retry no turno


def test_leitura_que_estoura_o_tempo_limite_e_indeterminada() -> None:
    provedor = _Lento(espera=5.0)
    despachante = _despachante(provedor, timedelta(milliseconds=200))
    try:
        desfecho = despachante.executar(_tentativa(ModoDaTentativa.RECONCILIAR))
    finally:
        provedor.liberar.set()
    assert desfecho.tipo is TipoDeDesfecho.INDETERMINADO
    assert provedor.chamadas == 1


def test_chamada_dentro_do_tempo_limite_segue_normal() -> None:
    provedor = _Lento(espera=0.0)
    desfecho = _despachante(provedor, timedelta(seconds=5)).executar(
        _tentativa(ModoDaTentativa.ENVIAR)
    )
    assert desfecho.tipo is TipoDeDesfecho.ACEITO
    assert desfecho.id_externo == "id-externo-0001"


def test_tempo_limite_nunca_passa_de_metade_do_prazo_em_voo() -> None:
    provedor = _Lento(espera=5.0)
    despachante = Despachante(
        provedor=provedor,
        conferente=_SemConferencia(),
        chaves=lambda conta: None,  # type: ignore[arg-type,return-value]
        alertar=lambda alerta: None,
        relogio=lambda: INICIO,
        limites=LimitesDoDespacho(
            em_voo=timedelta(milliseconds=400),
            espera=timedelta(seconds=10),
            prazo_de_reconciliacao=timedelta(minutes=30),
            lote=10,
            tempo_limite=timedelta(seconds=30),
        ),
    )
    tentativa = _tentativa(ModoDaTentativa.ENVIAR)
    inicio = time.monotonic()
    try:
        desfecho = despachante.executar(tentativa)
    finally:
        provedor.liberar.set()
    assert desfecho.tipo is TipoDeDesfecho.DESCONHECIDO
    assert time.monotonic() - inicio < 3.0


@pytest.mark.parametrize("valor", [timedelta(0), timedelta(seconds=-1), 5, None])
def test_tempo_limite_invalido_e_recusado(valor: Any) -> None:
    with pytest.raises(ValueError):
        LimitesDoDespacho(
            em_voo=timedelta(seconds=60),
            espera=timedelta(seconds=10),
            prazo_de_reconciliacao=timedelta(minutes=30),
            lote=10,
            tempo_limite=valor,
        )
