"""Falhas comuns a provedor com efeito v1: nada do provedor vaza pela exceção."""

from __future__ import annotations

import pytest

from contracts.provedor import CODIGO_ILEGIVEL, ConsultaIndisponivel, OperacaoRecusada


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("limite_excedido", "limite_excedido"),
        ("Cliente Teste, Rua Fictícia 1", CODIGO_ILEGIVEL),
        ("", CODIGO_ILEGIVEL),
        ("a" * 65, CODIGO_ILEGIVEL),
        ("codigo\n", CODIGO_ILEGIVEL),
    ],
)
def test_codigo_nunca_leva_texto_do_provedor(codigo: str, esperado: str) -> None:
    recusa = OperacaoRecusada(codigo, definitiva=True)
    leitura = ConsultaIndisponivel(codigo)
    assert recusa.codigo == leitura.codigo == esperado
    assert str(recusa).endswith(esperado)
    assert str(leitura).endswith(esperado)
