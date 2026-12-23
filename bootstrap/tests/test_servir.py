"""As threads do processo e o que alerta sem banco (C0.9). Sem banco."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast

import pytest

from bootstrap.atendimento import servir
from bootstrap.atendimento.alertas import AlertaExterno, VigiaDasFalhas
from bootstrap.atendimento.canais import FilaDeAvisos
from bootstrap.tests.apoio import CONTA_A
from contracts.canal import CanalRef, ConversaNoCanal

CANAL = CanalRef(tenant_id=CONTA_A, id="canal-0001")


class _Pendurado:
    """Atendimento em que a leitura de uma conversa não volta."""

    def __init__(self) -> None:
        self.lendo, self.solta, self.entregou = (threading.Event() for _ in range(3))

    def ler_conversa(self, conversa: ConversaNoCanal) -> None:
        self.lendo.set()
        self.solta.wait(10)

    def entregar_alertas(self, conta: str) -> None:
        self.entregou.set()

    def responder_turnos(self, conta: str) -> int:
        return 0

    def despachar(self, conta: str) -> int:
        return 0

    def varrer(self, conta: str) -> None: ...

    def vigiar(self, conta: str) -> None: ...


def test_leitura_pendurada_nao_segura_a_entrega_dos_alertas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(servir, "INTERVALO_DO_WORKER", 0.01)
    atendimento, fila = _Pendurado(), FilaDeAvisos()
    fila.pedir(ConversaNoCanal(canal=CANAL, id="1"))
    montagem = SimpleNamespace(
        atendimento=atendimento,
        fila=fila,
        contas=[CONTA_A],
        falhas=VigiaDasFalhas(lambda alerta: None),
        diretorio=SimpleNamespace(recarregar=lambda: None),
        rota=SimpleNamespace(contagem={}),
    )
    parar = threading.Event()
    threads = servir.iniciar_trabalhadores(cast(servir.Montagem, montagem), parar)
    try:
        assert atendimento.lendo.wait(5)
        atendimento.entregou.clear()
        assert atendimento.entregou.wait(5), "o alerta ficou atrás da leitura"
    finally:
        parar.set()
        atendimento.solta.set()
        for thread in threads:
            thread.join(5)


def test_o_worker_le_poucos_avisos_por_volta_e_guarda_o_resto() -> None:
    fila = FilaDeAvisos()
    for numero in range(30):
        fila.pedir(ConversaNoCanal(canal=CANAL, id=str(numero)))

    primeira, segunda = fila.tirar(CONTA_A), fila.tirar(CONTA_A)

    assert [c.id for c in primeira] == [str(n) for n in range(20)]
    assert [c.id for c in segunda] == [str(n) for n in range(20, 30)]


def test_vigia_que_nao_completa_alerta_direto_e_repete_de_hora_em_hora() -> None:
    recebidos: list[AlertaExterno] = []
    agora = [datetime(2027, 1, 1, tzinfo=UTC)]
    falhas = VigiaDasFalhas(recebidos.append, relogio=lambda: agora[0])

    for _ in range(2):
        falhas.registrar(CONTA_A, False)
    assert recebidos == []
    for _ in range(3):
        falhas.registrar(CONTA_A, False)
    assert [(a.conta, a.motivo) for a in recebidos] == [(CONTA_A, "etapas_falhando")]

    agora[0] += timedelta(hours=1)
    falhas.registrar(CONTA_A, False)
    assert len(recebidos) == 2

    falhas.registrar(CONTA_A, True)
    for _ in range(3):
        falhas.registrar(CONTA_A, False)
    assert len(recebidos) == 3


def test_alerta_direto_que_nao_sai_e_tentado_de_novo() -> None:
    recebidos: list[AlertaExterno] = []
    fora_do_ar = [True]

    def coletor(alerta: AlertaExterno) -> None:
        if fora_do_ar[0]:
            raise OSError
        recebidos.append(alerta)

    falhas = VigiaDasFalhas(coletor)
    for _ in range(2):
        falhas.registrar(CONTA_A, False)
    with pytest.raises(OSError):
        falhas.registrar(CONTA_A, False)

    fora_do_ar[0] = False
    falhas.registrar(CONTA_A, False)

    assert len(recebidos) == 1
