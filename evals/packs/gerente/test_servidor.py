"""Exercita o navegador local pela interface HTTP, sem serviço externo ou microfone."""

import json
from collections.abc import Iterator
from http.client import HTTPConnection
from threading import Thread

import pytest

from .loja import Ensaio
from .servidor import criar_servidor


@pytest.fixture
def acesso() -> Iterator[tuple[HTTPConnection, str]]:
    def transcrever(pcm: bytes) -> str:
        if pcm.startswith(b"erro"):
            raise ValueError("dado que nunca vai ao navegador")
        return "O café coado custa 7 reais. Acabou o suco de laranja."

    with criar_servidor(Ensaio(), transcrever=transcrever) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        conexao = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        try:
            yield conexao, f"http://127.0.0.1:{server.server_port}"
        finally:
            conexao.close()
            server.shutdown()
            thread.join()


def test_audio_nao_grava_antes_de_confirmar(acesso: tuple[HTTPConnection, str]) -> None:
    http, local = acesso
    http.request(
        "POST", "/audio", b"r" * 8000, {"Content-Type": "application/octet-stream", "Origin": local}
    )
    frase = json.loads(http.getresponse().read())["texto"]
    headers = {"Content-Type": "application/json", "Origin": local}
    http.request(
        "POST", "/acao", json.dumps({"acao": "revisar", "texto": frase, "origem": "audio"}), headers
    )
    proposta = json.loads(http.getresponse().read())
    assert proposta["estado"]["agenda"] == []
    assert frase not in str(proposta["estado"])
    http.request(
        "POST", "/acao", json.dumps({"acao": "aprovar", "id": proposta["revisar"]}), headers
    )
    estado = json.loads(http.getresponse().read())["estado"]
    assert estado["agenda"][0]["id"] == "SL"
    assert estado["atual"]["itens"][3]["centavos"] == 700


def test_audio_falha_sem_expor_entrada(acesso: tuple[HTTPConnection, str]) -> None:
    http, local = acesso
    headers = {"Content-Type": "application/octet-stream", "Origin": local}
    for corpo, codigo in [(b"r", 400), (b"erro" * 2000, 422), (b"x" * 8001, 400)]:
        http.request("POST", "/audio", corpo, headers)
        resposta = http.getresponse()
        assert resposta.status == codigo
        assert b"dado que nunca" not in resposta.read()


def test_tela_de_lotes_carrega_motor_da_campanha(acesso: tuple[HTTPConnection, str]) -> None:
    http, _ = acesso
    http.request("GET", "/lotes")
    pagina = http.getresponse()
    assert pagina.status == 200
    assert b'src="campanha.js"' in pagina.read()
    http.request("GET", "/campanha.js")
    script = http.getresponse()
    assert script.status == 200
    assert script.getheader("Content-Type") == "text/javascript; charset=utf-8"
    assert b"const CampanhaValidade" in script.read()


def test_limites_de_origem_tamanho_e_arquivo(acesso: tuple[HTTPConnection, str]) -> None:
    http, local = acesso
    for caminho in ["/../loja.py", "/app.js?frase=exemplo", "/exemplo-5.wav"]:
        http.request("GET", caminho)
        resposta = http.getresponse()
        resposta.read()
        assert resposta.status == 404
    for cabecalhos, tamanho, status in [
        ({"Origin": "null"}, 20, 403),
        ({"Origin": local, "Host": "localhost"}, 20, 403),
        ({"Origin": local, "Content-Type": "text/plain"}, 20, 415),
        ({"Origin": local}, 4097, 413),
        ({"Origin": local}, 20, 400),
    ]:
        http.request(
            "POST", "/acao", "a" * tamanho, {"Content-Type": "application/json", **cabecalhos}
        )
        resposta = http.getresponse()
        resposta.read()
        assert resposta.status == status
