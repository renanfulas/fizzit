"""Fluxo fictício de solicitação, aceite, recusa e resumo semanal."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from evals.packs.vendas.atendimento import CARDAPIO, Revisao

from .ambiente import servir
from .pedidos import Decisao, Fila
from .test_ambiente import aprovar, http, pedir_revisao, turno


def confirmar(cliente: str, texto: str = "Quero dois cafés.") -> tuple[str, str]:
    sessao = http(cliente, "/iniciar", {})["sessao"]
    proposta = turno(cliente, sessao, 0, texto=texto)
    recibo = turno(cliente, sessao, 1, "confirmar", alvo=proposta["confirmar"])
    assert recibo["fim"] == "confirmado"
    return str(sessao), str(recibo["pedido"])


def test_confirmacao_repetida_so_cria_um_pedido_e_aceite_atualiza_cliente() -> None:
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        proposta = turno(urls.cliente, sessao, 0, texto="Quero dois cafés.")
        comando = {
            "evento": uuid4().hex,
            "versao": 1,
            "acao": "confirmar",
            "alvo": proposta["confirmar"],
        }
        recibo = http(urls.cliente, "/turno", comando, sessao=sessao)
        assert http(urls.cliente, "/turno", comando, sessao=sessao) == recibo
        assert "Aguarde o aceite" in recibo["mensagem"]
        fila = http(urls.gerente, "/pedidos/estado")
        (pedido,) = fila["pedidos"]
        assert pedido["estado"] == "aguardando" and pedido["centavos"] == 1000
        assert fila["semana"]["solicitados"] == 1
        assert fila["semana"]["aceitos"] == 0

        decisao = {
            "evento": uuid4().hex,
            "pedido": pedido["numero"],
            "versao": pedido["versao"],
            "aceitar": True,
        }
        assert not http(urls.gerente, "/pedidos/decisao", decisao)["repetido"]
        assert http(urls.gerente, "/pedidos/decisao", decisao)["repetido"]
        cliente = http(urls.cliente, "/meu-pedido", sessao=sessao)
        assert cliente == {"numero": pedido["numero"], "estado": "aceito"}
        resumo = http(urls.gerente, "/pedidos/estado")["semana"]
        assert resumo["aceitos"] == 1
        assert resumo["aceitos_centavos"] == 1000
        assert resumo["itens_aceitos"] == [{"nome": "Café coado (Xícara de 150 ml)", "qtd": 2}]


def test_semana_agrupa_a_mesma_unidade_e_soma_os_precos_de_cada_revisao() -> None:
    agora = datetime(2026, 12, 18, 14, tzinfo=ZoneInfo("America/Sao_Paulo"))
    fila = Fila(lambda: agora)
    for chave, qtd, preco in (("antes", 2, 500), ("depois", 1, 700)):
        cafe = replace(CARDAPIO["CF"], centavos=preco)
        numero = fila.registrar(Revisao(chave, 60, (("CF", qtd, cafe),)))
        fila.decidir(
            Decisao(evento=uuid4().hex, pedido=numero, versao=1, aceitar=True),
            disponivel=lambda _: True,
        )
    semana = fila.semana()
    assert semana["aceitos_centavos"] == 1700
    assert semana["itens_aceitos"] == [{"nome": "Café coado (Xícara de 150 ml)", "qtd": 3}]


def test_recusa_chega_so_ao_cliente_do_pedido_e_nao_conta_como_aceito() -> None:
    with servir() as urls:
        sessao, pedido = confirmar(urls.cliente)
        outra = http(urls.cliente, "/iniciar", {})["sessao"]
        decisao = {"evento": uuid4().hex, "pedido": pedido, "versao": 1, "aceitar": False}
        http(urls.gerente, "/pedidos/decisao", decisao)
        assert http(urls.cliente, "/meu-pedido", sessao=sessao)["estado"] == "recusado"
        http(urls.cliente, "/meu-pedido", sessao=outra, codigo=404)
        http(urls.cliente, "/meu-pedido", codigo=403)
        http(urls.cliente, "/pedidos/estado", codigo=404)
        http(urls.cliente, "/pedidos/decisao", decisao, sessao=sessao, codigo=403)
        resumo = http(urls.gerente, "/pedidos/estado")["semana"]
        assert resumo["recusados"] == 1 and not resumo["aceitos"]
        assert not resumo["aceitos_centavos"]


def test_item_pausado_depois_da_solicitacao_bloqueia_aceite() -> None:
    with servir() as urls:
        sessao, pedido = confirmar(urls.cliente)
        aprovar(urls.gerente, pedir_revisao(urls.gerente, "Acabou o café coado."))
        decisao = {"evento": uuid4().hex, "pedido": pedido, "versao": 1, "aceitar": True}
        falha = http(urls.gerente, "/pedidos/decisao", decisao, codigo=409)
        assert "indisponível" in falha["erro"]
        assert http(urls.cliente, "/meu-pedido", sessao=sessao)["estado"] == "aguardando"
        http(urls.gerente, "/pedidos/decisao", {**decisao, "evento": uuid4().hex, "aceitar": False})
        assert http(urls.cliente, "/meu-pedido", sessao=sessao)["estado"] == "recusado"


def test_expiracao_em_disputa_com_o_aceite() -> None:
    marca = 0.0
    inicio = datetime(2026, 12, 18, 14, tzinfo=ZoneInfo("America/Sao_Paulo"))
    fila = Fila(lambda: inicio, lambda: marca, prazo=5)
    numero = fila.registrar(Revisao("rascunho", 60, (("CF", 1, CARDAPIO["CF"]),)))
    assert fila.registrar(Revisao("rascunho", 60, (("CF", 1, CARDAPIO["CF"]),))) == numero
    marca = 5
    acao = Decisao(evento=uuid4().hex, pedido=numero, versao=1, aceitar=True)
    with pytest.raises(ValueError, match="mudou"):
        fila.decidir(acao, disponivel=lambda _: True)
    assert fila.consultar(numero) == {"numero": numero, "estado": "expirado"}
    painel = fila.painel()
    assert isinstance(painel["semana"], dict) and painel["semana"]["expirados"] == 1


def test_semana_usa_hora_da_loja_e_nao_promove_confirmacao_a_recebimento() -> None:
    fuso = ZoneInfo("America/Sao_Paulo")
    agora = datetime(2026, 12, 20, 23, 59, tzinfo=fuso)
    fila = Fila(lambda: agora)
    anterior = fila.registrar(Revisao("antes", 60, (("CF", 2, CARDAPIO["CF"]),)))
    fila.decidir(
        Decisao(evento=uuid4().hex, pedido=anterior, versao=1, aceitar=True),
        disponivel=lambda _: True,
    )
    agora += timedelta(minutes=1)
    fila.registrar(Revisao("agora", 60, (("SL", 1, CARDAPIO["SL"]),)))
    semana = fila.painel()["semana"]
    assert isinstance(semana, dict)
    assert semana["inicio"] == "2026-12-21"
    assert semana["solicitados"] == 1 and semana["aguardando"] == 1
    assert not semana["aceitos"] and not semana["aceitos_centavos"]
