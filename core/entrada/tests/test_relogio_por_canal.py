"""O alerta `relogio_adiantado` é por canal (issue #227; ADR-110).

A referência é a linha do canal, a mesma de `varredura_parada`: numa conta com dois canais, o
segundo adiantado não fica escondido atrás do primeiro.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from sqlalchemy import Engine, text

from contracts.canal import CanalRef
from core.entrada.api import MODULO_DO_ALERTA, LeituraDoCanal
from core.entrada.tests.apoio_ingress import CANAL_A, A, Relogio
from core.entrada.tests.apoio_leitura import (
    MINUTO,
    Provedor,
    gravar,
    ler_aviso,
    montar_leitura,
    varrer,
)

pytestmark = pytest.mark.banco

OUTRO_CANAL = CanalRef(tenant_id=A, id="canal-0002")


def _canais(
    engine: Engine, chaves: dict[str, Any]
) -> tuple[Relogio, LeituraDoCanal, Provedor, Provedor]:
    """Dois canais da mesma conta, cada um já varrido uma vez."""
    relogio = Relogio()
    leitura = montar_leitura(chaves, relogio)
    primeiro, segundo = Provedor(relogio), Provedor(relogio, OUTRO_CANAL)
    for provedor in (primeiro, segundo):
        varrer(engine, leitura, provedor)
    relogio.avancar(MINUTO)
    return relogio, leitura, primeiro, segundo


def _referencias(engine: Engine) -> list[str]:
    """Canal de cada alerta de relógio pendente da conta, na ordem em que nasceram."""
    from core.base.api import transacao
    from core.efeitos.api import listar_alertas_pendentes

    with transacao(engine, A, somente_leitura=True) as tx:
        pendentes = listar_alertas_pendentes(tx, modulo=MODULO_DO_ALERTA)
        canais = {
            linha.id: str(linha.canal_id)
            for linha in tx.execute(text("SELECT id, canal_id FROM core.entrada_varredura"))
        }
    return [
        canais[a.referencia]
        for a in pendentes
        if a.motivo == "relogio_adiantado" and a.referencia is not None
    ]


def test_cada_canal_adiantado_tem_o_seu_alerta(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    relogio, leitura, primeiro, segundo = _canais(banco_ingress, chaves)

    primeiro.escrever("m-1", ha=-MINUTO)
    varrer(banco_ingress, leitura, primeiro)
    segundo.escrever("m-2", ha=-MINUTO)
    gravar(banco_ingress, leitura, ler_aviso(banco_ingress, leitura, segundo))

    assert _referencias(banco_ingress) == [CANAL_A.id, OUTRO_CANAL.id]


def test_o_silencio_vale_para_cada_canal(banco_ingress: Engine, chaves: dict[str, Any]) -> None:
    relogio, leitura, primeiro, segundo = _canais(banco_ingress, chaves)

    primeiro.escrever("m-1", ha=-MINUTO)
    varrer(banco_ingress, leitura, primeiro)
    relogio.avancar(30 * MINUTO)
    segundo.escrever("m-2", ha=-MINUTO)
    varrer(banco_ingress, leitura, segundo)
    primeiro.escrever("m-3", ha=-MINUTO)
    varrer(banco_ingress, leitura, primeiro)
    assert _referencias(banco_ingress) == [CANAL_A.id, OUTRO_CANAL.id]

    relogio.avancar(31 * MINUTO)  # passou o silêncio do primeiro canal, não o do segundo
    primeiro.escrever("m-4", ha=-MINUTO)
    varrer(banco_ingress, leitura, primeiro)
    segundo.escrever("m-5", ha=-MINUTO)
    varrer(banco_ingress, leitura, segundo)
    assert _referencias(banco_ingress) == [CANAL_A.id, OUTRO_CANAL.id, CANAL_A.id]


def test_aviso_que_alerta_nao_trava_com_a_varredura_do_canal(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """A varredura trava a linha do canal e depois as conversas. O aviso que alerta o relógio
    segue a mesma ordem: na inversa, o banco mataria uma das duas transações por impasse."""
    relogio, leitura, primeiro, _ = _canais(banco_ingress, chaves)
    primeiro.escrever("m-1")
    varrer(banco_ingress, leitura, primeiro)  # a conversa passa a ter linha
    primeiro.escrever("m-2", ha=-MINUTO)
    feita = ler_aviso(banco_ingress, leitura, primeiro)
    falhas: list[Exception] = []

    def avisar() -> None:
        try:
            gravar(banco_ingress, leitura, feita)
        except Exception as erro:  # noqa: BLE001 - o teste confere fora da thread
            falhas.append(erro)

    aviso = threading.Thread(target=avisar)
    # O admin dos testes é AUTOCOMMIT; a trava só dura dentro de uma transação de verdade.
    admin = engine_admin.execution_options(isolation_level="READ COMMITTED")
    with admin.connect() as varredura, varredura.begin():
        varredura.execute(text("SET LOCAL lock_timeout = '10s'"))
        varredura.execute(
            text("UPDATE core.entrada_varredura SET rodada = rodada WHERE canal_id = :c"),
            {"c": CANAL_A.id},
        )
        aviso.start()
        _esperar_bloqueio(engine_admin)
        varredura.execute(
            text("SELECT 1 FROM core.entrada_leitura WHERE canal_id = :c FOR UPDATE"),
            {"c": CANAL_A.id},
        )
    aviso.join(timeout=30)

    assert not aviso.is_alive() and falhas == []
    assert _referencias(banco_ingress) == [CANAL_A.id]


def _esperar_bloqueio(admin: Engine) -> None:
    for _ in range(200):
        with admin.connect() as con:
            esperando = con.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if esperando:
            return
        time.sleep(0.05)
    raise AssertionError("o aviso não chegou a esperar pela linha do canal")
