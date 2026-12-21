"""Testa revisão de CSV e venda pelo menu nas portas da loja fictícia."""

import json
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from .ambiente import servir
from .test_ambiente import http, produto, turno

MODELO = (Path(__file__).parent.parent / "gerente" / "modelo-cardapio.csv").read_bytes()


def carregar(url: str, dados: bytes, status: int = 200) -> dict[str, Any]:
    destino = urlsplit(url)
    assert destino.hostname is not None and destino.port is not None
    con = HTTPConnection(destino.hostname, destino.port, timeout=5)
    try:
        con.request(
            "POST", "/planilha/revisar", body=dados,
            headers={"Origin": f"http://{destino.netloc}", "Content-Type": "text/csv"},
        )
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
        assert not produto(urls.cliente, "SL")["disponivel"]
        assert produto(urls.cliente, "BL")["preco"] == "R$ 16,00"
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        pedido = turno(urls.cliente, sessao, 0, "mais", alvo="BL")
        assert pedido["total"] == "R$ 16,00" and pedido["confirmar"]
        recibo = turno(urls.cliente, sessao, 1, "confirmar", alvo=pedido["confirmar"])
        assert recibo["pedido"] and "Aguarde o aceite" in recibo["mensagem"]


def test_lote_misto_invalido_nao_publica_nem_abre_revisao_parcial() -> None:
    with servir() as urls:
        ruim = MODELO + b"BX;Invalido;Unidade;zero;sim\n"
        resposta = carregar(urls.gerente, ruim, 422)
        assert "Linha 5" in resposta["erro"]
        assert not http(urls.gerente, "/estado")["pendentes"]
        assert produto(urls.cliente, "CF")["preco"] == "R$ 5,00"
        assert produto(urls.cliente, "SL")["disponivel"]
        carregar(urls.cliente, MODELO, 403)
