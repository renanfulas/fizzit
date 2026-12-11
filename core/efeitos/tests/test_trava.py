"""Aceite da C0.4d: trava de efeitos por conta (ADR-06, ADR-53).

Contrato completo no topo de `test_outbox.py`. O que este teste fixa:

- `travar_efeitos(tx, motivo)` trava só a conta da transação; é idempotente e durável (vale para
  qualquer despachante, inclusive um novo).
- Travada, a conta continua registrando operações, mas nenhum envio dela é admitido; a
  reconciliação por leitura segue, porque restore e incidente começam reconciliando (ADR-53).
- A outra conta não é afetada: a trava não é global.
- `liberar_efeitos(tx)` solta a fila, que sai na ordem, uma vez.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import ESPERA, A, B, cena, ciclo, ciclos, registrar, situacao

pytestmark = pytest.mark.banco


def _travada(engine: Engine, conta: str) -> bool:
    from core.base.api import transacao
    from core.efeitos import api

    with transacao(engine, conta, somente_leitura=True) as tx:
        return bool(api.efeitos_travados(tx))


def test_trava_da_conta_suspende_os_efeitos_so_dela(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    # Antes da trava, um envio de A fica com resultado desconhecido.
    duvida = registrar(banco, chaves[A], A, destinatario=uuid4())
    c.provedor.roteiro[duvida.operacao_id] = ["timeout_enviado"]
    ciclo(c.despachante, banco, A, B)
    assert situacao(banco, A, duvida.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA

    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "restore")
    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "restore")  # idempotente
    assert _travada(banco, A) is True
    assert _travada(banco, B) is False

    # Travada, A ainda registra; B registra e envia normalmente.
    destino = uuid4()
    a1 = registrar(banco, chaves[A], A, destinatario=destino)
    a2 = registrar(banco, chaves[A], A, destinatario=destino)
    a3 = registrar(banco, chaves[A], A, destinatario=None)
    b1 = registrar(banco, chaves[B], B, destinatario=destino)
    b2 = registrar(banco, chaves[B], B, destinatario=None)
    c.relogio.avancar(ESPERA)

    # Despachante novo: a trava é durável, não memória do processo.
    depois = cena(chaves, provedor=c.provedor, relogio=c.relogio, alertas=c.alertas)
    ciclos(depois.despachante, banco, c.relogio, A, B, voltas=5)
    executadas = c.provedor.executadas()
    for travada in (a1, a2, a3):
        assert travada.operacao_id not in executadas, "envio de conta travada"
        assert situacao(banco, A, travada.operacao_id).estado == EstadoDaOperacao.PENDENTE
    assert executadas.count(duvida.operacao_id) == 1
    for livre in (b1, b2):
        assert executadas.count(livre.operacao_id) == 1, "a trava de A segurou B"
        assert situacao(banco, B, livre.operacao_id).estado == EstadoDaOperacao.ACEITA
    # A leitura de reconciliação segue durante a trava.
    assert c.provedor.tipos(duvida.operacao_id) == ["executar", "reconciliar"]
    assert situacao(banco, A, duvida.operacao_id).estado == EstadoDaOperacao.ACEITA

    # Liberada, a fila de A sai na ordem, uma vez.
    with transacao(banco, A) as tx:
        api.liberar_efeitos(tx)
    assert _travada(banco, A) is False
    ciclos(depois.despachante, banco, c.relogio, A, B, voltas=4)
    assert c.provedor.ordem[destino][-2:] == [a1.operacao_id, a2.operacao_id]
    for liberada in (a1, a2, a3):
        assert c.provedor.executadas().count(liberada.operacao_id) == 1
        assert situacao(banco, A, liberada.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert all(len(saidas) == 1 for saidas in c.provedor.efeitos.values())
