"""Testes sintéticos de transporte Chatwoot fail-closed."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from connectors.chatwoot.client import ChatwootClient, ErroChatwoot


class Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        self.closed = False

    def read(self) -> bytes:
        return self.body

    def close(self) -> None:
        self.closed = True


def test_cliente_exige_https_fora_de_loopback() -> None:
    with pytest.raises(ValueError):
        ChatwootClient("http://chatwoot.example", "1", "segredo")
    ChatwootClient("http://localhost:3000", "1", "token")
    ChatwootClient("https://chatwoot.example", "1", "token")


def test_resposta_malformada_e_fechada_sem_devolver_corpo() -> None:
    response = Response(200, b"not-json")
    client = ChatwootClient("http://localhost", "1", "token", abrir=lambda *_: response)
    with pytest.raises(ErroChatwoot):
        client._request("GET", "/x")
    assert response.closed


def test_payload_nao_objeto_e_fechado_fail_closed() -> None:
    response = Response(200, json.dumps([{"id": 1}]).encode())
    client = ChatwootClient("http://localhost", "1", "token", abrir=lambda *_: response)
    with pytest.raises(ErroChatwoot):
        client._request("GET", "/x")
    assert response.closed


def test_resposta_objeto_e_fechada() -> None:
    response = Response(200, b'{"id":1}')
    client = ChatwootClient("http://localhost", "1", "token", abrir=lambda *_: response)
    assert client._request("GET", "/x") == {"id": 1}
    assert response.closed


def test_http_error_fecha_resposta_e_nao_vaza_corpo() -> None:
    class CloseableHTTPError(urllib.error.HTTPError):
        closed = False

        def close(self) -> None:
            self.closed = True

    error = CloseableHTTPError("https://chatwoot.example/x", 503, "secret body", Message(), None)

    def abrir(request: urllib.request.Request, timeout: float) -> Response:
        raise error

    client = ChatwootClient("https://chatwoot.example", "1", "token", abrir=abrir)
    with pytest.raises(ErroChatwoot) as captured:
        client._request("GET", "/x")
    assert error.closed
    assert "secret body" not in str(captured.value)


def test_paginacao_usa_id_inteiro_no_parametro_before() -> None:
    response = Response(200, b'{"payload":[]}')
    captured: list[urllib.request.Request] = []

    def abrir(request: urllib.request.Request, timeout: float) -> Response:
        captured.append(request)
        return response

    client = ChatwootClient("http://localhost", "1", "token", abrir=abrir)
    client.listar_mensagens("4217", before=17)
    assert captured[0].full_url.endswith("/messages?before=17")


@pytest.mark.parametrize("cursor", [0, -1, True, "17"])
def test_cursor_before_invalido_e_recusado(cursor: object) -> None:
    client = ChatwootClient("http://localhost", "1", "token", abrir=lambda *_: Response(200, b"{}"))
    with pytest.raises(ValueError):
        client.listar_mensagens("4217", before=cursor)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_redirect_http_nunca_e_seguido(status: int, method: str) -> None:
    recebido: list[tuple[str, str | None]] = []

    class Destino(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            recebido.append(("GET", self.headers.get("api_access_token")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self) -> None:
            recebido.append(("POST", self.headers.get("api_access_token")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args: Any) -> None:
            return

    class Origem(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._redirect()

        def do_POST(self) -> None:
            self._redirect()

        def _redirect(self) -> None:
            self.send_response(status)
            self.send_header("Location", destino_url)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    destino = ThreadingHTTPServer(("127.0.0.1", 0), Destino)
    destino_url = f"http://127.0.0.1:{destino.server_port}/exfiltra"
    origem = ThreadingHTTPServer(("127.0.0.1", 0), Origem)
    threads = [Thread(target=srv.serve_forever, daemon=True) for srv in (destino, origem)]
    for thread in threads:
        thread.start()
    try:
        client = ChatwootClient(f"http://127.0.0.1:{origem.server_port}", "1", "token-secreto")
        with pytest.raises(ErroChatwoot) as error:
            client._request(method, "/redirect", {"content": "x"} if method == "POST" else None)
        assert error.value.status == status
        assert recebido == []
    finally:
        for srv in (origem, destino):
            srv.shutdown()
            srv.server_close()
        for thread in threads:
            thread.join(timeout=2)
