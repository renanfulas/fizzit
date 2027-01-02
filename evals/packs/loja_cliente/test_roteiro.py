"""A navegação e os totais do portal local usam os servidores reais do ensaio."""

from http.client import HTTPConnection
from urllib.parse import urlsplit
from uuid import uuid4

from .ambiente import servir
from .test_ambiente import http, turno
from .test_pedidos import confirmar
from .test_planilha_integrada import carregar


def _ler(url: str, rota: str, *, codigo: int = 200, tipo: str = "text/html") -> str:
    destino = urlsplit(url)
    assert destino.hostname is not None and destino.port is not None
    con = HTTPConnection(destino.hostname, destino.port, timeout=4)
    try:
        con.request("GET", rota)
        resposta = con.getresponse()
        assert resposta.status == codigo
        assert (resposta.getheader("Content-Type") or "").startswith(tipo)
        assert "default-src 'self'" in (resposta.getheader("Content-Security-Policy") or "")
        return resposta.read().decode("utf-8")
    finally:
        con.close()


def test_portal_lista_paginas_com_estilos_e_reserva_rotas_para_a_equipe() -> None:
    with servir() as urls:
        assert urls.roteiro.endswith("/ensaio")
        inicio = _ler(urls.roteiro, "/ensaio")
        assert f'href="{urls.cliente}"' in inicio and 'rel="noopener"' in inicio
        rotas = (
            ("/semana-do-ensaio", "/roteiro.css", "Pedidos desta semana"),
            ("/resumo-semanal", "/resumo-semanal.css", "Líquido após estornos"),
            ("/campanha-recompra", "/campanha-recompra.css", "Cliente se descadastra"),
            ("/resultado-campanha", "/resultado-campanha.css", "Estornos pendentes"),
        )
        for rota, estilo, trecho in rotas:
            assert f'href="{rota}"' in inicio
            pagina = _ler(urls.gerente, rota)
            assert trecho in pagina
            assert f'href="{estilo}"' in pagina and "<style>" not in pagina
            assert _ler(urls.gerente, estilo, tipo="text/css").strip()
            _ler(urls.cliente, rota, codigo=404, tipo="application/json")
        _ler(urls.cliente, "/ensaio", codigo=404, tipo="application/json")
        assert "Campanha por validade" in _ler(urls.gerente, "/lotes")


def test_pedido_aceito_atualiza_resumo_da_fila_sem_atualizar_recebimentos() -> None:
    with servir() as urls:
        recebimentos = _ler(urls.gerente, "/resumo-semanal")
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        pedido = turno(urls.cliente, sessao, 0, texto="Quero dois cafés.")
        recibo = turno(urls.cliente, sessao, 1, "confirmar", alvo=pedido["confirmar"])

        fila = _ler(urls.gerente, "/semana-do-ensaio")
        assert "Aguardando</dt><dd>1</dd>" in fila
        assert "Nenhum item aceito" in fila and "R$ 0,00" in fila

        decisao = {"evento": uuid4().hex, "pedido": recibo["pedido"], "versao": 1, "aceitar": True}
        assert not http(urls.gerente, "/pedidos/decisao", decisao)["repetido"]
        assert http(urls.gerente, "/pedidos/decisao", decisao)["repetido"]
        apurado = _ler(urls.gerente, "/semana-do-ensaio")
        assert "Aceitos</dt><dd>1</dd>" in apurado
        assert "Café coado (Xícara de 150 ml) · 2 un." in apurado and "R$ 10,00" in apurado
        assert "Líquido após estornos" not in apurado
        assert _ler(urls.gerente, "/resumo-semanal") == recebimentos


def test_troca_de_unidade_na_planilha_separa_os_cafes_na_fila_e_na_semana() -> None:
    tabela = "codigo;nome;unidade;preco;disponivel\nCF;Café coado;Copo de 200 ml;5,00;sim\n"
    with servir() as urls:
        _, antes = confirmar(urls.cliente, "Quero um café.")
        proposta = carregar(urls.gerente, tabela.encode())
        http(urls.gerente, "/acao", {"acao": "aprovar", "id": proposta["revisar"]})
        _, depois = confirmar(urls.cliente, "Quero um café.")
        nomes = {antes: "Café coado (Xícara de 150 ml)", depois: "Café coado (Copo de 200 ml)"}

        fila = http(urls.gerente, "/pedidos/estado")
        assert fila["semana"]["aguardando"] == 2
        assert not fila["semana"]["itens_aceitos"]
        for pedido in fila["pedidos"]:
            numero = pedido["numero"]
            assert pedido["estado"] == "aguardando"
            assert pedido["itens"] == [{"nome": nomes[numero], "qtd": 1, "centavos": 500}]
            decisao = {
                "evento": uuid4().hex,
                "pedido": numero,
                "versao": pedido["versao"],
                "aceitar": True,
            }
            aceito = http(urls.gerente, "/pedidos/decisao", decisao)["pedido"]
            assert aceito["estado"] == "aceito" and aceito["itens"] == pedido["itens"]

        semana = http(urls.gerente, "/pedidos/estado")["semana"]
        assert semana["solicitados"] == semana["aceitos"] == 2
        assert semana["aguardando"] == 0 and semana["aceitos_centavos"] == 1000
        assert semana["itens_aceitos"] == [
            {"nome": nome, "qtd": 1} for nome in sorted(nomes.values())
        ]
        pagina = _ler(urls.gerente, "/semana-do-ensaio")
        assert "Aceitos</dt><dd>2</dd>" in pagina and "R$ 10,00" in pagina
        for nome in nomes.values():
            assert f"{nome} · 1 un." in pagina
