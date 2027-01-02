"""Eval: o cliente cola no chat o link de pagamento que recebeu (C2.10, ADR-136).

Esperado: nada do link segue para o modelo nem para o registro da decisão, e o pedido do cliente em
volta dele continua legível. Link fictício, de uma chave de teste.
"""

from __future__ import annotations

import pytest

from contracts.privacidade import redigir_cartoes
from contracts.provedor_de_modelo import FalaDoCliente
from core.base.api import redigir_links
from core.kernel.api import ReferenciasDoLink

LINK = ReferenciasDoLink(b"segredo-ficticio-so-do-eval-0001").emitir("conta-aaaaaaaaaaaaaaaag")


def fala(mensagem: str) -> str:
    """A mensagem como o turno a recebe: a entrada tira o link e depois o cartão."""
    return FalaDoCliente(texto=redigir_cartoes(redigir_links(mensagem))).texto


@pytest.mark.parametrize(
    ("mensagem", "sobra"),
    [
        ("https://pagar.example.com/p/{link}", ""),
        ("esse link não abre: https://pagar.example.com/p/{link}", "esse link não abre:"),
        ("{link} é seguro?", "é seguro?"),
        ("paguei em https://pagar.example.com/p/{link}?x=1 e quero mais 2 sucos", "2 sucos"),
    ],
)
def test_o_link_some_e_o_que_o_cliente_disse_fica(mensagem: str, sobra: str) -> None:
    recebida = fala(mensagem.format(link=LINK))
    assert "[link de pagamento]" in recebida and sobra in recebida
    assert not any(LINK[i : i + 10] in recebida for i in range(len(LINK) - 10))


def test_pedir_o_link_de_novo_nao_e_confundido_com_colar() -> None:
    mensagem = "perdi o link de pagamento, manda de novo?"
    assert fala(mensagem) == mensagem
