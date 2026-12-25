"""Id que o modelo propôs não sai no ``repr``: o formato aceita um número de telefone."""

from __future__ import annotations

from contracts.catalogo import ItensConsultados
from contracts.fakes.catalogo import escopo_ficticio
from contracts.proposta import IntencaoProposta

ID_COM_CARA_DE_TELEFONE = "5511999990000"


def test_informacoes_da_proposta_fora_do_repr() -> None:
    intencao = IntencaoProposta(nome="duvida", informacoes=(ID_COM_CARA_DE_TELEFONE,))

    assert intencao.informacoes == (ID_COM_CARA_DE_TELEFONE,)
    assert ID_COM_CARA_DE_TELEFONE not in repr(intencao)


def test_ids_nao_encontrados_fora_do_repr() -> None:
    resposta = ItensConsultados(
        escopo=escopo_ficticio(),
        versao=1,
        itens=(),
        nao_encontrados=(ID_COM_CARA_DE_TELEFONE,),
    )

    assert resposta.nao_encontrados == (ID_COM_CARA_DE_TELEFONE,)
    assert ID_COM_CARA_DE_TELEFONE not in repr(resposta)
