"""Exercita as duas telas pela mesma via HTTP que o navegador usa."""

import json
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Event
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

from .ambiente import servir


def http(
    url: str,
    rota: str,
    corpo: dict[str, object] | None = None,
    *,
    sessao: str = "",
    codigo: int = 200,
) -> dict[str, Any]:
    destino = urlsplit(url)
    assert destino.hostname is not None and destino.port is not None
    origem = f"{destino.scheme}://{destino.netloc}"
    con = HTTPConnection(destino.hostname, destino.port, timeout=5)
    cabecalhos = {"Origin": origem, "Content-Type": "application/json", "X-Sessao": sessao}
    try:
        con.request(
            "GET" if corpo is None else "POST",
            rota,
            body=None if corpo is None else json.dumps(corpo),
            headers=cabecalhos,
        )
        resposta = con.getresponse()
        assert resposta.status == codigo
        return cast(dict[str, Any], json.loads(resposta.read()))
    finally:
        con.close()


def pedir_revisao(gerente: str, texto: str) -> dict[str, Any]:
    return http(gerente, "/conversa", {"evento": uuid4().hex, "origem": "texto", "texto": texto})


def aprovar(gerente: str, revisao: dict[str, Any]) -> None:
    escolha = next(item for item in revisao["opcoes"] if item["rotulo"] == "Confirmar")
    recibo = http(
        gerente, "/conversa", {"evento": uuid4().hex, "origem": "botao", "opcao": escolha["id"]}
    )
    assert "Confirmado" in recibo["corpo"]


def turno(
    cliente: str,
    sessao: str,
    versao: int,
    acao: str = "falar",
    *,
    texto: str = "",
    alvo: str = "",
) -> dict[str, Any]:
    return http(
        cliente,
        "/turno",
        {"evento": uuid4().hex, "versao": versao, "acao": acao, "texto": texto, "alvo": alvo},
        sessao=sessao,
    )


def produto(cliente: str, id_produto: str) -> dict[str, Any]:
    itens = cast(list[dict[str, Any]], http(cliente, "/cardapio")["cardapio"])
    return next(p for p in itens if p["id"] == id_produto)


def test_reajuste_publicado_so_afeta_revisao_nova() -> None:
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        original = turno(urls.cliente, sessao, 0, texto="Quero um café.")
        proposta = pedir_revisao(urls.gerente, "O café coado custa 7 reais.")
        assert produto(urls.cliente, "CF")["preco"] == "R$ 5,00"

        aprovar(urls.gerente, proposta)
        assert produto(urls.cliente, "CF")["preco"] == "R$ 7,00"
        consulta = turno(urls.cliente, sessao, 1, "ver")
        assert consulta["total"] == original["total"] == "R$ 5,00"
        assert consulta["confirmar"] == original["confirmar"]
        recibo = turno(urls.cliente, sessao, 2, "confirmar", alvo=original["confirmar"])
        assert recibo["fim"] == "confirmado" and recibo["total"] == "R$ 5,00"
        outra = http(urls.cliente, "/iniciar", {})["sessao"]
        assert turno(urls.cliente, outra, 0, texto="Quero um café.")["total"] == "R$ 7,00"


def test_editar_apos_reajuste_emite_nova_revisao_para_todos_os_itens() -> None:
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        antigo = turno(urls.cliente, sessao, 0, "mais", alvo="CF")
        aprovar(urls.gerente, pedir_revisao(urls.gerente, "O café coado custa 7 reais."))
        novo = turno(urls.cliente, sessao, 1, "mais", alvo="SL")
        assert novo["total"] == "R$ 14,50"
        assert novo["confirmar"] != antigo["confirmar"]
        recusa = turno(urls.cliente, sessao, 2, "confirmar", alvo=antigo["confirmar"])
        assert not recusa["fim"] and recusa["confirmar"] == novo["confirmar"]


def test_falta_publicada_bloqueia_confirmacao_e_permite_remover_toda_a_linha() -> None:
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        turno(urls.cliente, sessao, 0, texto="Quero dois sucos.")
        original = turno(urls.cliente, sessao, 1, "mais", alvo="CF")
        proposta = pedir_revisao(urls.gerente, "Acabou o suco de laranja.")
        assert produto(urls.cliente, "SL")["disponivel"]

        aprovar(urls.gerente, proposta)
        assert not produto(urls.cliente, "SL")["disponivel"]
        recusa = turno(urls.cliente, sessao, 2, "confirmar", alvo=original["confirmar"])
        assert not recusa["fim"] and not recusa["confirmar"]
        assert not next(i for i in recusa["itens"] if i["id"] == "SL")["disponivel"]
        corrigido = turno(urls.cliente, sessao, 3, "remover", alvo="SL")
        assert corrigido["total"] == "R$ 5,00" and corrigido["confirmar"]

        aprovar(urls.gerente, pedir_revisao(urls.gerente, "Voltou o suco de laranja."))
        assert produto(urls.cliente, "SL")["disponivel"]
        assert not http(urls.gerente, "/estado")["agenda"]


def test_escolha_com_preco_antigo_nao_adiciona_item_com_preco_novo() -> None:
    with servir() as urls:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        oferta = turno(urls.cliente, sessao, 0, texto="Quanto custa um café?")
        assert "R$ 5,00" in oferta["mensagem"]
        aprovar(urls.gerente, pedir_revisao(urls.gerente, "O café coado custa 7 reais."))
        obsoleta = turno(urls.cliente, sessao, 1, "escolher", alvo=oferta["escolha"]["chave"])
        assert not obsoleta["itens"] and not obsoleta["escolha"]
        assert "A oferta mudou" in obsoleta["mensagem"]
        atual = turno(urls.cliente, sessao, 2, texto="Quanto custa um café?")
        assert "R$ 7,00" in atual["mensagem"]


def test_preco_muda_enquanto_modelo_espera_sem_travar_a_loja() -> None:
    iniciou, liberar = Event(), Event()

    def gerar(*_: object) -> str:
        iniciou.set()
        assert liberar.wait(timeout=3)
        return '{"tipo":"pedido","itens":[{"item":"CF","acao":"somar","qtd":2}]}'

    with servir(gerar=gerar) as urls, ThreadPoolExecutor(max_workers=1) as pool:
        sessao = http(urls.cliente, "/iniciar", {})["sessao"]
        revisao = http(
            urls.gerente,
            "/acao",
            {"acao": "revisar", "simples": True, "texto": "O café coado custa 7 reais."},
        )["revisar"]
        atendimento = pool.submit(turno, urls.cliente, sessao, 0, texto="Mais dois cafés.")
        try:
            assert iniciou.wait(timeout=2)
            http(urls.gerente, "/acao", {"acao": "aprovar", "id": revisao})
        finally:
            liberar.set()
        assert atendimento.result(timeout=3)["total"] == "R$ 14,00"


def test_superficies_permanecem_separadas() -> None:
    with servir() as urls:
        assert urls.cliente != urls.gerente
        http(urls.cliente, "/estado", codigo=404)
        http(urls.cliente, "/conversa", {}, codigo=403)
        http(urls.gerente, "/turno", {}, codigo=403)
