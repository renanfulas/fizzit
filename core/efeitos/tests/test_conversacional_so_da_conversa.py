"""Operação conversacional só com agregado `conversa` (achado A3 do issue #69; ADR-54, ADR-58).

O conferente do controle bot/humano (`core.envio`) é registrado pelo `bootstrap/` para o agregado
`conversa`. Uma operação conversacional de outro agregado (uma oferta do kernel, por exemplo)
escaparia da conferência do controle e poderia sair com um humano na conversa (critério 5). Por
isso o próprio registro a recusa, na construção do pedido e de novo em `registrar_operacao`.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import A, contar, gravar_estado, pedido


@pytest.mark.parametrize("tipo", ["rascunho", "oferta", "pedido", "conversas"])
def test_conversacional_de_outro_agregado_recusado_na_construcao(tipo: str) -> None:
    from core.efeitos.api import PedidoInvalido

    with pytest.raises(PedidoInvalido) as erro:
        pedido(
            classe="conversacional",
            tipo_agregado=tipo,
            versao_controle=1,
            marcador="MARCADOR-A3-0001",
        )
    assert "conversa" in str(erro.value)
    assert "MARCADOR-A3-0001" not in str(erro.value)


def test_conversacional_da_conversa_e_transacional_de_outro_agregado_seguem_validos() -> None:
    conversacional = pedido(classe="conversacional", tipo_agregado="conversa", versao_controle=1)
    transacional = pedido(classe="transacional", tipo_agregado="rascunho")
    assert conversacional.agregado.tipo == "conversa"
    assert transacional.agregado.tipo == "rascunho"


@pytest.mark.banco
def test_registro_recusa_conversacional_de_outro_agregado_montado_por_fora(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos.api import PedidoInvalido, RefAgregado, registrar_operacao

    agregado = uuid4()
    valido = pedido(
        classe="conversacional",
        tipo_agregado="conversa",
        agregado=agregado,
        versao_controle=1,
    )
    # Pedido montado contornando o `__post_init__`: o registro revalida e recusa.
    object.__setattr__(valido, "agregado", RefAgregado(tipo="rascunho", id=agregado))
    with pytest.raises(PedidoInvalido), transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 1, 1)
        registrar_operacao(tx, chaves[A], valido)
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_operacao") == 0
