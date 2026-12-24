"""A vigia da releitura só encerra depois de estar de pé há `tolerancia` (ADR-116). Sem banco.

Depois de o processo ficar parado, há acompanhamento vencido que ninguém teve chance de ler: a
releitura faz a leitura final antes de a vigia poder encerrar.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from core.efeitos.dominio.modelos import (
    CarenciaDaVigia,
    LimitesDoAcompanhamento,
    LimitesDoDespacho,
)
from core.efeitos.infra import despacho

A, B = "empresa-aaaa", "empresa-bbbb"
INICIO = datetime(2027, 1, 5, 12, tzinfo=UTC)
TOLERANCIA = timedelta(minutes=2)
MINUTO = timedelta(minutes=1)


def _em(carencia: CarenciaDaVigia, minutos: float, conta: str = A) -> bool:
    return carencia.liberada(conta, agora=INICIO + minutos * MINUTO, tolerancia=TOLERANCIA)


def test_libera_so_depois_de_a_tolerancia_de_pe() -> None:
    carencia = CarenciaDaVigia()

    assert [_em(carencia, m) for m in (0, 1, 2, 3)] == [False, False, True, True]


def test_parada_maior_que_a_tolerancia_recomeca_a_carencia() -> None:
    carencia = CarenciaDaVigia()
    assert [_em(carencia, m) for m in (0, 1, 2)][-1] is True

    assert [_em(carencia, m) for m in (60, 61, 62)] == [False, False, True]


def test_cada_conta_tem_a_sua_carencia() -> None:
    carencia = CarenciaDaVigia()
    assert [_em(carencia, m) for m in (0, 1, 2)][-1] is True

    assert _em(carencia, 2, B) is False


def _limites(**campos: Any) -> LimitesDoDespacho:
    base: dict[str, Any] = {
        "em_voo": MINUTO,
        "espera": timedelta(seconds=10),
        "prazo_de_reconciliacao": 10 * MINUTO,
        "lote": 10,
        "acompanhamento": LimitesDoAcompanhamento(acoes=frozenset({"enviar_mensagem"})),
    }
    return LimitesDoDespacho(**(base | campos))


def test_o_lote_da_releitura_cabe_duas_vezes_na_tolerancia() -> None:
    limites = _limites()

    assert limites.lote_da_releitura == 3
    assert 2 * limites.lote_da_releitura * limites.tempo_limite <= TOLERANCIA
    assert _limites(lote=2).lote_da_releitura == 2
    assert _limites(acompanhamento=None).lote_da_releitura == 10


def test_tolerancia_menor_que_duas_leituras_nao_monta() -> None:
    with pytest.raises(ValueError, match="tolerancia"):
        _limites(tempo_limite=timedelta(seconds=61))


def test_a_vigia_nao_encerra_nada_antes_da_carencia(monkeypatch: pytest.MonkeyPatch) -> None:
    encerrar = MagicMock(return_value=[])
    monkeypatch.setattr("core.efeitos.infra.acompanhamento.encerrar_parados", encerrar)
    monkeypatch.setattr(despacho, "conta_da_transacao", lambda tx: A)
    agora = [INICIO]
    despachante = despacho.Despachante(
        provedor=MagicMock(),
        conferente=MagicMock(),
        chaves=MagicMock(),
        alertar=MagicMock(),
        relogio=lambda: agora[0],
        leitor_de_status=MagicMock(),
        limites=_limites(),
    )
    tx = MagicMock()

    for minutos in (0, 1):
        agora[0] = INICIO + minutos * MINUTO
        assert despachante.vigiar_leituras_de_status(tx) == 0
    assert encerrar.call_count == 0

    agora[0] = INICIO + TOLERANCIA
    despachante.vigiar_leituras_de_status(tx)
    assert encerrar.call_count == 1
