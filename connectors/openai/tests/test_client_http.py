"""O envio de verdade contra um servidor local: formulário, prazo, teto de leitura e redirect."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from pydantic import SecretStr

from connectors.openai import ConfiguracaoDaOpenAI, SegredosDaOpenAI, build_openai, client
from connectors.openai.client import MAX_RESPOSTA_BYTES, Pedido, enviar_http
from contracts.fakes.transcricao import AUDIO_FICTICIO
from contracts.transcricao import CodigoDaFalhaDeTranscricao, FalhaDeTranscricao

PEDIDO = Pedido(
    campos=(("model", "gpt-transcribe"), ("languages[]", "pt"), ("keywords[]", "torta")),
    nome_do_arquivo="audio.ogg",
    tipo_do_arquivo="audio/ogg",
    conteudo=b"OggS-audio-ficticio",
)


class Servidor:
    def __init__(self) -> None:
        self.status = 200
        self.corpo = b'{"text": "ola"}'
        self.demora = 0.0
        self.cabecalhos: dict[str, str] = {}
        self.pedidos: list[tuple[str, str, bytes]] = []


@pytest.fixture
def servidor(monkeypatch: pytest.MonkeyPatch) -> Iterator[Servidor]:
    estado = Servidor()

    class Rota(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            lido = self.rfile.read(int(self.headers["Content-Length"]))
            estado.pedidos.append((self.path, self.headers["Authorization"], lido))
            time.sleep(estado.demora)
            with suppress(OSError):  # quem chama pode desistir no meio
                self.send_response(estado.status)
                for nome, valor in estado.cabecalhos.items():
                    self.send_header(nome, valor)
                self.send_header("Content-Length", str(len(estado.corpo)))
                self.end_headers()
                self.wfile.write(estado.corpo)

        def log_message(self, *_: Any) -> None:
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Rota)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{http.server_address[1]}/v1/audio/transcriptions"
    monkeypatch.setattr(client, "URL_DA_TRANSCRICAO", url)
    try:
        yield estado
    finally:
        http.shutdown()
        http.server_close()


def test_manda_o_arquivo_e_os_campos_com_a_chave(servidor: Servidor) -> None:
    resposta = enviar_http("chave-ficticia", PEDIDO, 5.0)
    assert (resposta.status, resposta.corpo) == (200, servidor.corpo)
    [(_, autorizacao, corpo)] = servidor.pedidos
    assert autorizacao == "Bearer chave-ficticia"
    for esperado in (
        b'name="file"; filename="audio.ogg"',
        b'name="model"',
        b'name="languages[]"',
        b'name="keywords[]"',
        PEDIDO.conteudo,
    ):
        assert esperado in corpo


@pytest.mark.parametrize(
    ("preparar", "conferir"),
    [
        (lambda s: setattr(s, "status", 500), lambda r: (r.status, r.corpo) == (500, b"")),
        (
            lambda s: setattr(s, "corpo", b"a" * (3 * MAX_RESPOSTA_BYTES)),
            lambda r: MAX_RESPOSTA_BYTES < len(r.corpo) < 2 * MAX_RESPOSTA_BYTES,
        ),
    ],
    ids=["corpo de erro não é lido", "leitura para no teto"],
)
def test_le_so_o_que_precisa(
    servidor: Servidor, preparar: Callable[[Servidor], None], conferir: Callable[[Any], bool]
) -> None:
    preparar(servidor)
    assert conferir(enviar_http("chave-ficticia", PEDIDO, 5.0))


def test_audio_recusado_chega_ao_codigo_pelo_envio_real(servidor: Servidor) -> None:
    servidor.status = 400
    servidor.corpo = b'{"error": {"param": "file", "code": "invalid_value"}}'
    transcritor = build_openai(
        ConfiguracaoDaOpenAI(modelo="gpt-transcribe", regiao="global"),
        SegredosDaOpenAI(chave_da_api=SecretStr("chave-ficticia")),
    )
    with pytest.raises(FalhaDeTranscricao) as erro:
        transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=5.0)
    assert erro.value.codigo is CodigoDaFalhaDeTranscricao.ARQUIVO_INVALIDO


def test_redirecionamento_nao_e_seguido(servidor: Servidor) -> None:
    servidor.status = 307
    servidor.cabecalhos = {"Location": "/outro-lugar"}
    assert enviar_http("chave-ficticia", PEDIDO, 5.0).status == 307
    assert len(servidor.pedidos) == 1


def test_prazo_vencido_vira_timeout_sem_a_excecao_original(servidor: Servidor) -> None:
    servidor.demora = 1.0
    inicio = time.monotonic()
    with pytest.raises(TimeoutError) as erro:
        enviar_http("chave-ficticia", PEDIDO, 0.2)
    assert time.monotonic() - inicio < 0.9
    assert erro.value.__context__ is None
