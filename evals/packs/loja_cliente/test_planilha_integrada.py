"""Testa revisão de CSV e venda pelo menu nas portas da loja fictícia."""

import json
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from .ambiente import servir
from .test_ambiente import http, produto, turno

MODELO = (Path(__file__).parent.parent / "gerente" / "modelo-cardapio.csv").read_bytes()


def carregar(
    url: str,
    dados: bytes,
    status: int = 200,
    *,
    rota: str = "/planilha/revisar",
    colunas: dict[str, int] | None = None,
) -> dict[str, Any]:
    destino = urlsplit(url)
    assert destino.hostname is not None and destino.port is not None
    con = HTTPConnection(destino.hostname, destino.port, timeout=5)
    headers = {"Origin": f"http://{destino.netloc}", "Content-Type": "text/csv"}
    if colunas is not None:
        headers["X-Colunas"] = json.dumps(colunas)
    try:
        con.request("POST", rota, body=dados, headers=headers)
        resposta = con.getresponse()
        assert resposta.status == status
        return cast(dict[str, Any], json.loads(resposta.read()))
    finally:
        con.close()


def test_lote_publicado_muda_cardapio_e_item_novo_pode_ser_pedido_pelo_menu() -> None:
    with servir() as urls:
        proposta = carregar(urls.gerente, MODELO)
        assert proposta["linhas"] == 3
        assert produto(urls.cliente, "CF")["preco"] == "R$ 5,00"
        assert produto(urls.cliente, "SL")["disponivel"]
        assert all(p["id"] != "BL" for p in http(urls.cliente, "/cardapio")["cardapio"])
        http(urls.gerente, "/acao", {"acao": "aprovar", "id": proposta["revisar"]})
        assert produto(urls.cliente, "CF")["preco"] == "R$ 7,50"
        assert produto(urls.cliente, "CF")["descricao"] == "Xícara de 150 ml"
        assert not produto(urls.cliente, "SL")["disponivel"]
        assert produto(urls.cliente, "BL")["preco"] == "R$ 16,00"
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        pedido = turno(urls.cliente, sessao, 0, "mais", alvo="BL")
        assert pedido["itens"][0]["descricao"] == "Fatia"
        assert pedido["total"] == "R$ 16,00" and pedido["confirmar"]
        recibo = turno(urls.cliente, sessao, 1, "confirmar", alvo=pedido["confirmar"])
        assert recibo["pedido"] and "Aguarde o aceite" in recibo["mensagem"]


def test_troca_de_unidade_publicada_preserva_a_revisao_ja_exibida() -> None:
    tabela = "codigo;nome;unidade;preco;disponivel\nCF;Café coado;Copo de 200 ml;5,00;sim\n"
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        original = turno(urls.cliente, sessao, 0, "mais", alvo="CF")
        assert original["itens"][0]["descricao"] == "Xícara de 150 ml"

        proposta = carregar(urls.gerente, tabela.encode())
        assert produto(urls.cliente, "CF")["descricao"] == "Xícara de 150 ml"
        http(urls.gerente, "/acao", {"acao": "aprovar", "id": proposta["revisar"]})
        assert produto(urls.cliente, "CF")["descricao"] == "Copo de 200 ml"

        consulta = turno(urls.cliente, sessao, 1, "ver")
        assert consulta["itens"] == original["itens"]
        assert consulta["confirmar"] == original["confirmar"]
        editado = turno(urls.cliente, sessao, 2, "mais", alvo="CF")
        assert editado["itens"][0]["descricao"] == "Copo de 200 ml"
        assert editado["itens"][0]["qtd"] == 2
        assert editado["confirmar"] and editado["confirmar"] != original["confirmar"]


def test_lote_misto_invalido_nao_publica_nem_abre_revisao_parcial() -> None:
    with servir() as urls:
        ruim = MODELO + b"BX;Invalido;Unidade;zero;sim\n"
        resposta = carregar(urls.gerente, ruim, 422)
        assert "Linha 5" in resposta["erro"]
        assert not http(urls.gerente, "/estado")["pendentes"]
        assert produto(urls.cliente, "CF")["preco"] == "R$ 5,00"
        assert produto(urls.cliente, "SL")["disponivel"]
        carregar(urls.cliente, MODELO, 403)


def test_planilha_colada_organiza_colunas_antes_da_publicacao_no_cardapio() -> None:
    tabela = (
        "Produto\tValor antigo\tCódigo\tPreço novo\tEm venda\tEmbalagem\n"
        "Café coado\t5,00\tCF\tR$ 8,50\tSim\tXícara\n"
        "Pão integral\t10,00\tPI\tR$ 12,40\tSim\tPacote\n"
    ).encode()
    mapa = {"codigo": 2, "nome": 0, "unidade": 5, "preco": 3, "disponivel": 4}
    with servir() as urls:
        carregar(urls.cliente, tabela, 403, rota="/planilha/colunas")
        carregar(urls.gerente, tabela, 422, colunas={**mapa, "preco": 0})
        colunas = carregar(urls.gerente, tabela, rota="/planilha/colunas")
        assert colunas["sugestoes"] == {"nome": 0, "codigo": 2, "unidade": 5}
        assert not http(urls.gerente, "/estado")["pendentes"]
        proposta = carregar(urls.gerente, tabela, colunas=mapa)
        assert proposta["linhas"] == 2
        assert produto(urls.cliente, "CF")["preco"] == "R$ 5,00"
        http(urls.gerente, "/acao", {"acao": "aprovar", "id": proposta["revisar"]})
        assert produto(urls.cliente, "CF")["preco"] == "R$ 8,50"
        assert produto(urls.cliente, "PI")["preco"] == "R$ 12,40"
