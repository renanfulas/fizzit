"""Achados da revisão de segurança da C0.4d, cada um com o seu teste.

- A1: recusa transitória repetida não segura a fila para sempre: escala com alerta e aparece nas
  pendências.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    A,
    cena,
    ciclos,
    motivos,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


def test_recusa_transitoria_repetida_escala_com_alerta_e_a_fila_segue(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    destino = uuid4()
    teimosa = registrar(banco, chaves[A], A, destinatario=destino)
    seguinte = registrar(banco, chaves[A], A, destinatario=destino)
    c.provedor.roteiro[teimosa.operacao_id] = ["erro_transitorio"] * 20

    ciclos(c.despachante, banco, c.relogio, A, voltas=15)

    # Padrão: no máximo 10 recusas transitórias; depois escala, sem reenvio sozinho.
    assert c.provedor.tipos(teimosa.operacao_id) == ["executar"] * 10
    lida = situacao(banco, A, teimosa.operacao_id)
    assert lida.estado == EstadoDaOperacao.ESCALADA
    assert lida.motivo == "recusas_esgotadas"
    assert motivos(c.alertas, teimosa.operacao_id) == ["recusas_esgotadas"]
    with transacao(banco, A, somente_leitura=True) as tx:
        pendencias = api.listar_pendencias(tx)
    assert [p.operacao_id for p in pendencias] == [teimosa.operacao_id]
    # A fila do destinatário segue, na ordem.
    assert c.provedor.ordem[destino][-1] == seguinte.operacao_id
    assert situacao(banco, A, seguinte.operacao_id).estado == EstadoDaOperacao.ACEITA
