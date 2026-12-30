"""O download de verdade contra um servidor local: sem credencial, com prazo e com teto."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from connectors.chatwoot.audio import buscar_http
from contracts.transcricao import MAXIMO_DO_AUDIO


class Servidor:
    def __init__(self) -> None:
        self.status = 200
        self.corpo = b"OggS-audio-ficticio"
        self.demora = 0.0
        self.cabecalhos: dict[str, str] = {}
        self.pedidos: list[dict[str, str]] = []
        self.url = ""


@pytest.fixture
def servidor() -> Iterator[Servidor]:
    estado = Servidor()

    class Rota(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            estado.pedidos.append({nome.lower(): v for nome, v in self.headers.items()})
            time.sleep(estado.demora)
            with suppress(OSError):  # quem chama para de ler no teto ou no prazo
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
    estado.url = f"http://127.0.0.1:{http.server_address[1]}/anexo?assinatura=ficticia"
    try:
        yield estado
    finally:
        http.shutdown()
        http.server_close()


def test_pede_o_arquivo_sem_credencial(servidor: Servidor) -> None:
    baixado = buscar_http(servidor.url, 5.0)
    assert (baixado.status, baixado.corpo) == (200, servidor.corpo)
    [cabecalhos] = servidor.pedidos
    assert "api_access_token" not in cabecalhos and "authorization" not in cabecalhos


def test_redirecionamento_volta_para_quem_decide(servidor: Servidor) -> None:
    servidor.status, servidor.cabecalhos = 302, {"Location": "/disco"}
    baixado = buscar_http(servidor.url, 5.0)
    assert (baixado.status, baixado.destino, baixado.corpo) == (302, "/disco", b"")
    assert len(servidor.pedidos) == 1


def test_leitura_para_logo_depois_do_teto(servidor: Servidor) -> None:
    servidor.corpo = b"a" * (2 * MAXIMO_DO_AUDIO)
    lido = len(buscar_http(servidor.url, 10.0).corpo)
    assert MAXIMO_DO_AUDIO < lido < MAXIMO_DO_AUDIO + 1_048_576


def test_prazo_vencido_nao_leva_o_endereco_assinado(servidor: Servidor) -> None:
    servidor.demora = 1.0
    inicio = time.monotonic()
    with pytest.raises(OSError, match="sem resposta") as erro:
        buscar_http(servidor.url, 0.2)
    assert time.monotonic() - inicio < 0.9
    assert erro.value.__context__ is None
