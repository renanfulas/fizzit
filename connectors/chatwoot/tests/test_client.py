"""Testes sintéticos de transporte Chatwoot fail-closed."""

from __future__ import annotations

import asyncio
import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from threading import enumerate as threads_ativos
from typing import Any

import aiohttp
import pytest

from connectors.chatwoot.client import MAX_RESPOSTA_BYTES, ChatwootClient, ErroChatwoot


class Response:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        self.closed = False
        self.read_calls = 0

    def read(self) -> bytes:
        self.read_calls += 1
        return self.body

    def close(self) -> None:
        self.closed = True


def test_cliente_exige_https_fora_de_loopback() -> None:
    with pytest.raises(ValueError):
        ChatwootClient("http://chatwoot.example", "1", "segredo")
    with pytest.raises(ValueError):
        ChatwootClient("http://localhost:3000", "1", "token")
    ChatwootClient("http://127.0.0.1:3000", "1", "token")
    ChatwootClient("http://[::1]:3000", "1", "token")
    ChatwootClient("https://chatwoot.example", "1", "token")


@pytest.mark.parametrize("token", ["", "token-ficticio\n", "token ficticio", "token-fictício"])
def test_token_que_nao_cabe_no_cabecalho_e_recusado_sem_eco(token: str) -> None:
    with pytest.raises(ValueError, match="configuração inválida") as erro:
        ChatwootClient("https://chatwoot.example", "1", token)
    assert "token" not in str(erro.value)


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("inf"), float("nan")])
def test_cliente_exige_prazo_total_finito_e_positivo(timeout: float) -> None:
    with pytest.raises(ValueError):
        ChatwootClient("https://chatwoot.example", "1", "token", timeout=timeout)


@pytest.mark.parametrize("corpo", [b"not-json", b'{"id":' + b"[" * 200_000])
def test_resposta_malformada_e_fechada_sem_devolver_corpo(corpo: bytes) -> None:
    response = Response(200, corpo)
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: response)
    with pytest.raises(ErroChatwoot):
        client._request("GET", "/x")
    assert response.closed


def test_payload_nao_objeto_e_fechado_fail_closed() -> None:
    response = Response(200, json.dumps([{"id": 1}]).encode())
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: response)
    with pytest.raises(ErroChatwoot):
        client._request("GET", "/x")


@pytest.mark.parametrize(("sobra", "vale"), [(0, True), (1, False)])
def test_resposta_maior_que_limite_e_fechada_sem_parsear_corpo(
    monkeypatch: pytest.MonkeyPatch, sobra: int, vale: bool
) -> None:
    monkeypatch.setattr("connectors.chatwoot.client.MAX_RESPOSTA_BYTES", 1000)
    response = Response(200, b'{"id": 17}'.ljust(1000 + sobra))  # JSON válido nos dois casos
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: response)
    if vale:
        assert client._request("POST", "/x") == {"id": 17}
    else:
        with pytest.raises(ErroChatwoot):
            client._request("POST", "/x")
    assert response.closed


def test_resposta_de_erro_nao_le_corpo() -> None:
    response = Response(503, bytes(MAX_RESPOSTA_BYTES + 1))
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: response)
    with pytest.raises(ErroChatwoot):
        client._request("GET", "/x")
    assert response.closed
    assert response.read_calls == 0


def test_resposta_objeto_e_fechada() -> None:
    response = Response(200, b'{"id":1}')
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: response)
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

    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=abrir)
    client.listar_mensagens("4217", before=17)
    assert captured[0].full_url.endswith("/messages?before=17")


@pytest.mark.parametrize("cursor", [0, -1, True, "17"])
def test_cursor_before_invalido_e_recusado(cursor: object) -> None:
    client = ChatwootClient("http://127.0.0.1", "1", "token", abrir=lambda *_: Response(200, b"{}"))
    with pytest.raises(ValueError):
        client.listar_mensagens("4217", before=cursor)  # type: ignore[arg-type]


def test_dns_localhost_nao_usa_executor_nem_proxy_de_ambiente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Local(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Local)
    thread = Thread(target=servidor.serve_forever, daemon=True)
    thread.start()

    def resolver_sincrono(*args: object, **kwargs: object) -> None:
        raise AssertionError("getaddrinfo síncrono não deve ser usado")

    monkeypatch.setattr(socket, "getaddrinfo", resolver_sincrono)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    try:
        client = ChatwootClient(f"http://127.0.0.1:{servidor.server_port}", "1", "token")
        assert client._request("GET", "/local") == {}
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=2)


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


@pytest.mark.relogio
def test_prazo_total_soma_espera_de_cabecalho_e_leitura_do_corpo() -> None:
    class RespostaLenta(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.22)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            try:
                self.wfile.write(b"{")
                self.wfile.flush()
                time.sleep(0.22)
                self.wfile.write(b"}")
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), RespostaLenta)
    thread = Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    try:
        client = ChatwootClient(
            f"http://127.0.0.1:{servidor.server_port}", "1", "token", timeout=0.3
        )
        inicio = time.monotonic()
        with pytest.raises(ErroChatwoot) as erro:
            client._request("GET", "/lenta")
        assert erro.value.status is None
        assert time.monotonic() - inicio < 0.9
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=2)


@pytest.mark.relogio
def test_corpo_em_gotejamento_vence_prazo_total_mesmo_com_bytes_frequentes() -> None:
    recebidos: list[bytes] = []

    class Gotejamento(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            recebido = self.rfile.read(int(self.headers["Content-Length"]))
            recebidos.append(recebido)
            self.send_response(200)
            self.send_header("Content-Length", "4")
            self.end_headers()
            try:
                for byte in (b"{", b" ", b" ", b"}"):
                    self.wfile.write(byte)
                    self.wfile.flush()
                    time.sleep(0.15)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Gotejamento)
    thread = Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    try:
        client = ChatwootClient(
            f"http://127.0.0.1:{servidor.server_port}", "1", "token", timeout=0.32
        )

        async def chamar_de_loop_ativo() -> None:
            inicio = time.monotonic()
            with pytest.raises(ErroChatwoot) as erro:
                client._request("POST", "/gotejamento", {"content": "x"})
            assert erro.value.status is None
            assert time.monotonic() - inicio < 0.9
            assert not any(t.name == "chatwoot-http" and t.is_alive() for t in threads_ativos())

        asyncio.run(chamar_de_loop_ativo())
        assert recebidos == [b'{"content":"x"}']
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=2)


def test_resposta_http_grande_falha_fechado_durante_leitura(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O corpo acima do limite não é esperado até o fim: o servidor daqui nunca o termina."""
    limite, fim = 1_048_576, Event()
    monkeypatch.setattr("connectors.chatwoot.client.MAX_RESPOSTA_BYTES", limite)

    class RespostaGrande(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(limite * 2))
            self.end_headers()
            self.wfile.write(b"{}".ljust(limite + 1))
            fim.wait(timeout=5)

        def log_message(self, format: str, *args: Any) -> None:
            return

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), RespostaGrande)
    thread = Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    try:
        client = ChatwootClient(
            f"http://127.0.0.1:{servidor.server_port}", "1", "token", timeout=2.0
        )
        with pytest.raises(ErroChatwoot) as erro:
            client.obter_conversa("1")
        assert erro.value.status == 200  # veio resposta: não é queda de rede
    finally:
        fim.set()
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(("prazo", "esperado"), [(None, 5.0), (2.0, 2.0), (9.0, 5.0)])
def test_chamada_usa_o_menor_prazo(prazo: float | None, esperado: float) -> None:
    usados: list[float] = []

    def abrir(request: urllib.request.Request, timeout: float) -> Response:
        usados.append(timeout)
        return Response(200, b"{}")

    client = ChatwootClient("https://chatwoot.example", "1", "token", abrir=abrir)
    client.obter_conversa("1", prazo=prazo)
    assert usados == [esperado]


def test_prazo_vencido_nao_abre_conexao() -> None:
    """Zero desligaria o limite do ``aiohttp``."""

    def abrir(request: urllib.request.Request, timeout: float) -> Response:
        raise AssertionError("abriu conexão sem prazo")

    client = ChatwootClient("https://chatwoot.example", "1", "token", abrir=abrir)
    with pytest.raises(ErroChatwoot):
        client.obter_conversa("1", prazo=0.0)


def test_erro_atravessa_gerenciador_de_contexto() -> None:
    @contextmanager
    def em_volta() -> Iterator[None]:
        yield

    with pytest.raises(ErroChatwoot), em_volta():
        raise ErroChatwoot(503)


@pytest.mark.parametrize(
    ("texto", "enviado"),
    [
        ("Olá, {{agent.email}}!", "Olá, {\u2060{agent.email}}!"),
        ("{% if x %}a{% endif %}", "{\u2060% if x %}a{\u2060% endif %}"),
        ("{{{contact.phone_number}}}", "{\u2060{\u2060{contact.phone\\_number}}}"),
        ("`{% endraw %}{{x}}`", "\\`{\u2060% endraw %}{\u2060{x}}\\`"),
        ("Combo {2 un.} com 10% de desconto", "Combo {2 un.} com 10% de desconto"),
    ],
)
def test_texto_nao_leva_comando_de_template(texto: str, enviado: str) -> None:
    corpos: list[dict[str, Any]] = []

    def abrir(request: urllib.request.Request, timeout: float) -> Response:
        assert isinstance(request.data, bytes)
        corpos.append(json.loads(request.data))
        return Response(200, b'{"id": 1}')

    client = ChatwootClient("https://chatwoot.example", "1", "token", abrir=abrir)
    client.criar_mensagem("1", texto, "fz-marcador")
    assert corpos[0]["content"] == enviado
    assert not {"{{", "{%"} & {enviado[i : i + 2] for i in range(len(enviado))}


@pytest.mark.parametrize(
    "corpo",
    [b'{"content": "texto-do-cliente"', b'{"content": "texto-do-cliente \xff"}'],
    ids=["json-quebrado", "utf8-invalido"],
)
def test_erro_nao_carrega_o_corpo_da_resposta(corpo: bytes) -> None:
    client = ChatwootClient(
        "https://chatwoot.example",
        "1",
        "token",
        abrir=lambda request, timeout: Response(200, corpo),
    )
    with pytest.raises(ErroChatwoot) as error:
        client.obter_conversa("1")
    assert error.value.__context__ is None
    assert error.value.__cause__ is None


@pytest.mark.parametrize(
    "resposta",
    [b"isto nao e http\r\n\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: abc\r\n\r\n"],
    ids=["nao-http", "tamanho-invalido"],
)
def test_resposta_malformada_nao_deixa_o_token_no_erro(resposta: bytes) -> None:
    """O erro do ``aiohttp`` traz os cabeçalhos do pedido; ele não pode ir junto do nosso."""
    servidor = socket.create_server(("127.0.0.1", 0))

    def responder() -> None:
        conexao, _ = servidor.accept()
        with conexao:
            conexao.recv(65536)
            conexao.sendall(resposta)

    thread = Thread(target=responder, daemon=True)
    thread.start()
    try:
        porta = servidor.getsockname()[1]
        client = ChatwootClient(f"http://127.0.0.1:{porta}", "1", "token-secreto")
        with pytest.raises(ErroChatwoot) as error:
            client.obter_conversa("1")
    finally:
        thread.join(timeout=5)
        servidor.close()
    cadeia: list[BaseException] = []
    erro: BaseException | None = error.value
    while erro is not None:
        cadeia.append(erro)
        erro = erro.__cause__ or erro.__context__
    assert "token-secreto" not in "".join(repr(item) for item in cadeia)
    assert not any(isinstance(item, aiohttp.ClientError) for item in cadeia)
