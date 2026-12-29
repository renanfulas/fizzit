"""Outro módulo segura a liberação da conta restaurada até resolver o que é dele (C2.5, ADR-53)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine

from core.base.api import transacao
from core.efeitos import api
from core.efeitos.tests.apoio import A, B
from core.efeitos.tests.apoio_restauracao import DiarioEmMemoria, limites

pytestmark = pytest.mark.banco

AGORA = datetime(2027, 1, 15, 12, tzinfo=UTC)


def _recibo(banco: Engine, chaves: dict[str, Any], conta: str) -> api.ExclusoesReaplicadas:
    with transacao(banco, conta, somente_leitura=True) as tx:
        restauracao = api.restauracao_em_curso(tx)
    return api.reaplicar_exclusoes(
        DiarioEmMemoria(), chaves[conta], lambda entrada: None, restauracao=lambda: restauracao
    )


def test_so_libera_depois_de_o_modulo_soltar_e_so_na_conta_dele(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    for conta in (A, B):
        with transacao(banco, conta) as tx:
            api.iniciar_restauracao(tx, agora=AGORA, limites=limites())
    with transacao(banco, A) as tx:
        api.prender_restauracao(tx, "pagamentos")
        api.prender_restauracao(tx, "pagamentos")
    with transacao(banco, B) as tx:
        api.soltar_restauracao(tx, "pagamentos")
    livre = _recibo(banco, chaves, B)
    with transacao(banco, B) as tx:
        api.concluir_restauracao(tx, livre)
    recibo = _recibo(banco, chaves, A)
    with pytest.raises(api.ReconciliacaoPendente), transacao(banco, A) as tx:
        api.concluir_restauracao(tx, recibo)
    with transacao(banco, A) as tx:
        assert api.efeitos_travados(tx)
        api.soltar_restauracao(tx, "pagamentos")
        api.concluir_restauracao(tx, recibo)
        assert not api.efeitos_travados(tx)


def test_so_prende_durante_a_restauracao(banco: Engine) -> None:
    with pytest.raises(api.RestauracaoNaoIniciada), transacao(banco, A) as tx:
        api.prender_restauracao(tx, "pagamentos")
