"""Testa pedidos pelo nome usando o catálogo confirmado da própria sessão."""

import json
from typing import Any

import pytest

from .atendimento import CARDAPIO, Conversa, Produto
from .test_vendas import bloqueado, pedir


@pytest.fixture
def vitrine() -> dict[str, Produto]:
    return {
        **CARDAPIO,
        "BL": Produto("Bolo de limão", "Fatia", 1600),
        "BC": Produto("Bolo de chocolate", "Fatia", 1800),
    }


def test_nome_novo_no_pedido_e_na_consulta(vitrine: dict[str, Produto]) -> None:
    c = Conversa(bloqueado, vitrine)
    consulta = pedir(c, "Quanto custa uma fatia de bolo de limão?")
    assert "R$ 16,00" in str(consulta["mensagem"]) and consulta["escolha"]
    assert not consulta["itens"]
    r = pedir(c, "Quero duas fatias de bolo de limão, por favor.")
    assert r["total"] == "R$ 32,00" and c.carrinho == {"BL": 2}


def test_pedido_ambiguo_pede_opcao_e_preserva_quantidade(vitrine: dict[str, Produto]) -> None:
    c = Conversa(bloqueado, vitrine)
    pergunta = pedir(c, "Quero dois bolos.")
    assert not pergunta["itens"]
    assert "Bolo de limão" in str(pergunta["mensagem"])
    assert "Bolo de chocolate" in str(pergunta["mensagem"])
    assert not pedir(c, "Sim.")["itens"]
    r = pedir(c, "O de limão.")
    assert r["total"] == "R$ 32,00" and c.carrinho == {"BL": 2}


def test_qualificador_desconhecido_e_ingrediente_incerto_nao_adicionam(
    vitrine: dict[str, Produto],
) -> None:
    c = Conversa(bloqueado, vitrine)
    assert not pedir(c, "Quero um bolo de banana.")["itens"]
    assert not pedir(c, "O bolo de limão tem lactose?")["itens"]
    assert not pedir(c, "Tem desconto no bolo de limão?")["itens"]
    assert not pedir(c, "Quero um suquinho de uva.")["itens"]


def test_esgotado_importado_nao_vira_substituicao_automatica(vitrine: dict[str, Produto]) -> None:
    vitrine["BL"] = Produto("Bolo de limão", "Fatia", 1600, disponivel=False)
    c = Conversa(bloqueado, vitrine)
    r = pedir(c, "Quero um bolo de limão.")
    assert not r["confirmar"] and not r["itens"]
    assert "esgotou" in str(r["mensagem"])


def test_gerador_recebe_so_referencias_conhecidas_e_sem_precos(vitrine: dict[str, Produto]) -> None:
    def gerar(_: str, dados: str, esquema: dict[str, Any]) -> str:
        entrada = json.loads(dados)
        assert entrada["produtos_citados"] == [{"codigo": "BL", "nome": "Bolo de limão"}]
        assert "1600" not in dados and "Fatia" not in dados
        codigo = esquema["properties"]["itens"]["items"]["properties"]["item"]
        assert codigo["enum"] == ["BL", "CF"]
        return json.dumps(
            {
                "tipo": "pedido",
                "itens": [
                    {"item": "BL", "acao": "somar", "qtd": 2},
                    {"item": "CF", "acao": "somar", "qtd": 1},
                ],
            }
        )

    c = Conversa(gerar, vitrine)
    r = pedir(c, "Vê se arruma duas fatias de bolo de limão e um café pra mim, por favor.")
    assert r["total"] == "R$ 37,00" and c.carrinho == {"BL": 2, "CF": 1}


def test_pedido_misto_explicito_passa_inteiro_sem_o_modelo(vitrine: dict[str, Produto]) -> None:
    c = Conversa(bloqueado, vitrine)
    r = pedir(c, "Separa duas fatias de bolo de limão e um café pra mim, por favor.")
    assert r["total"] == "R$ 37,00" and c.carrinho == {"BL": 2, "CF": 1}


def test_lista_explicita_com_item_ausente_nao_aplica_so_a_parte_conhecida(
    vitrine: dict[str, Produto],
) -> None:
    c = Conversa(bloqueado, vitrine)
    r = pedir(c, "Quero um café e uma pizza.")
    assert not r["itens"] and "todos os itens" in str(r["mensagem"])


def test_modelo_nao_pode_trocar_o_codigo_importado_por_outro(
    vitrine: dict[str, Produto],
) -> None:
    def gerar(*_: object) -> str:
        return '{"tipo":"pedido","itens":[{"item":"BC","acao":"somar","qtd":1}]}'

    c = Conversa(gerar, vitrine)
    assert not pedir(c, "Vê se arruma um bolo de limão pra mim.")["itens"]


def test_clarificacao_de_nome_ve_catalogo_vigente(vitrine: dict[str, Produto]) -> None:
    c = Conversa(bloqueado, vitrine)
    pedir(c, "Quero um bolo.")
    vitrine["BL"] = Produto("Bolo cítrico", "Fatia", 1600)
    resposta = pedir(c, "O de limão.")
    assert "cardápio mudou" in str(resposta["mensagem"])
    assert not resposta["itens"]


def test_renomear_sku_desativa_o_apelido_anterior(vitrine: dict[str, Produto]) -> None:
    vitrine["CF"] = Produto("Chá mate", "Copo", 900)
    c = Conversa(None, vitrine)
    assert not pedir(c, "Quero um café.")["itens"]
    assert pedir(c, "Quero um chá mate.")["total"] == "R$ 9,00"


def test_tamanho_explicitamente_publicado_faz_parte_do_nome(vitrine: dict[str, Produto]) -> None:
    vitrine["SG"] = Produto("Suco grande", "Copo", 1100)
    c = Conversa(bloqueado, vitrine)
    assert pedir(c, "Quero um suco grande.")["total"] == "R$ 11,00"
    assert c.carrinho == {"SG": 1}
