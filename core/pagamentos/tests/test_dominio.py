"""Regras puras: chaves, política e espera do pagamento."""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import timedelta
from typing import Any

import pytest

from contracts.dinheiro import Moeda, Money
from contracts.fakes.pagamento import PagamentoFalso
from contracts.pagamento import MotivoDoEstorno
from contracts.pedido import PedidoRef
from core.pagamentos.api import (
    PoliticaDePagamento,
    chave_da_cobranca,
    conferir_espera_do_pagamento,
)
from core.pagamentos.dominio.modelos import chave_do_estorno

PEDIDO = PedidoRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="pedido-0001")
HORA = timedelta(hours=1)


def politica(**mudancas: Any) -> PoliticaDePagamento:
    base = PoliticaDePagamento(
        teto_de_estorno=None,
        prazo_sem_solucao=HORA,
        prazo_do_preparo=HORA,
        prazo_do_preparo_para_o_operador=HORA,
        prazo_da_devolucao=HORA,
        prazo_da_excecao=HORA,
        janela_do_pagamento_tardio=HORA,
        intervalo_de_releitura=HORA,
        limite_de_cancelamentos=1,
        limite_de_tentativas=1,
    )
    return replace(base, **mudancas)


def test_chave_nasce_so_de_conta_pedido_revisao_e_tentativa() -> None:
    """Fixada por escrito: mudar a conta faz um banco restaurado cobrar de novo."""
    chave = chave_da_cobranca(PEDIDO, 2, 1)
    assert chave == "b62a0a7b-44ea-5064-bc0a-4963b95b0aa0"
    outra_conta = PedidoRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id=PEDIDO.id)
    outro_pedido = PedidoRef(tenant_id=PEDIDO.tenant_id, id="pedido-0002")
    chaves = {
        chave,
        chave_da_cobranca(PEDIDO, 1, 2),
        chave_da_cobranca(PEDIDO, 2, 2),
        chave_da_cobranca(outra_conta, 2, 1),
        chave_da_cobranca(outro_pedido, 2, 1),
        *(chave_do_estorno(chave, motivo) for motivo in MotivoDoEstorno),
    }
    assert len(chaves) == 5 + len(MotivoDoEstorno)


@pytest.mark.parametrize(("revisao", "tentativa"), [(0, 1), (1, 0)])
def test_chave_recusa_numero_invalido(revisao: int, tentativa: int) -> None:
    with pytest.raises(ValueError):
        chave_da_cobranca(PEDIDO, revisao, tentativa)


def test_politica_nao_tem_valor_padrao() -> None:
    with pytest.raises(TypeError):
        PoliticaDePagamento()  # type: ignore[call-arg]
    for campo in fields(PoliticaDePagamento):
        valores = {f.name: getattr(politica(), f.name) for f in fields(PoliticaDePagamento)}
        del valores[campo.name]
        with pytest.raises(TypeError):
            PoliticaDePagamento(**valores)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"prazo_sem_solucao": timedelta()},
        {"janela_do_pagamento_tardio": -HORA},
        {"prazo_do_preparo_para_o_operador": HORA / 2},
        {"limite_de_cancelamentos": 0},
        {"limite_de_tentativas": 0},
        {"teto_de_estorno": Money(centavos=0, moeda=Moeda.BRL)},
    ],
)
def test_politica_invalida_e_recusada(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        politica(**mudanca)


def test_espera_precisa_caber_no_que_o_provedor_aceita() -> None:
    capacidades = PagamentoFalso().provedor.descrever()
    limitado = capacidades.model_copy(
        update={"validade_minima": timedelta(minutes=30), "validade_maxima": HORA}
    )
    folga = timedelta(minutes=2)
    assert conferir_espera_do_pagamento(limitado, timedelta(minutes=32), folga=folga) == timedelta(
        minutes=32
    )
    for espera in (timedelta(minutes=31), HORA + folga):
        with pytest.raises(ValueError):
            conferir_espera_do_pagamento(limitado, espera, folga=folga)
    with pytest.raises(ValueError):
        conferir_espera_do_pagamento(limitado, HORA, folga=timedelta())
