"""A vigia da releitura só encerra depois de estar de pé há `tolerancia` (ADR-116). Sem banco.

Depois de o processo ficar parado, há acompanhamento vencido que ninguém teve chance de ler: a
releitura faz a leitura final antes de a vigia poder encerrar.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from core.efeitos.dominio.modelos import (
    LimitesDoAcompanhamento,
    LimitesDoDespacho,
    VencidosDaVigia,
)
from core.efeitos.infra import despacho

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"
INICIO = datetime(2027, 1, 5, 12, tzinfo=UTC)
TOLERANCIA = timedelta(minutes=2)
MINUTO = timedelta(minutes=1)
UM, OUTRO = UUID(int=1), UUID(int=2)


def _em(vistos: VencidosDaVigia, minutos: float, *vencidos: UUID, conta: str = A) -> list[UUID]:
    agora = INICIO + minutos * MINUTO
    return vistos.liberados(conta, vencidos, agora=agora, tolerancia=TOLERANCIA)


def test_libera_so_o_que_e_visto_vencido_ha_a_tolerancia() -> None:
    vistos = VencidosDaVigia()

    assert [_em(vistos, m, UM) for m in (60, 61)] == [[], []]
    assert _em(vistos, 62, UM, OUTRO) == [UM]


@pytest.mark.parametrize("intervalo", [2.02, 3, 60], ids=["pouco-acima", "uma-falha", "parada"])
def test_volta_que_falha_ou_demora_nao_reinicia_a_conta(intervalo: float) -> None:
    """Com o banco falhando volta sim, volta não, a vigia ainda encerra e alerta."""
    vistos = VencidosDaVigia()
    assert _em(vistos, 0, UM) == []

    assert _em(vistos, intervalo, UM) == [UM]


def test_quem_sai_da_lista_e_esquecido() -> None:
    vistos = VencidosDaVigia()
    _em(vistos, 0, UM)
    _em(vistos, 1)

    assert _em(vistos, 5, UM) == []


def test_cada_conta_tem_os_seus() -> None:
    vistos = VencidosDaVigia()
    _em(vistos, 0, UM)

    assert _em(vistos, 5, UM, conta=B) == []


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


def test_a_vigia_so_encerra_o_que_ja_via_vencido(monkeypatch: pytest.MonkeyPatch) -> None:
    encerrar = MagicMock(return_value=[])
    modulo = "core.efeitos.infra.acompanhamento."
    monkeypatch.setattr(modulo + "vencidos", lambda tx, agora: [UM])
    monkeypatch.setattr(modulo + "encerrar_parados", encerrar)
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

    for minutos in (60, 61, 62):
        agora[0] = INICIO + minutos * MINUTO
        despachante.vigiar_leituras_de_status(MagicMock())

    assert [chamada.args[1] for chamada in encerrar.call_args_list] == [[], [], [UM]]
