"""Acesso ao Google: credencial, prazo e falhas, sem segredo nem conteúdo à vista."""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest
from pydantic import ValidationError

from connectors.google_sheets import (
    ConfiguracaoDoGoogleSheets,
    SegredosDoGoogleSheets,
    client,
)
from connectors.google_sheets.client import (
    MAX_RESPOSTA_BYTES,
    URL_DO_TOKEN,
    Pedido,
    Resposta,
    enviar_http,
)
from connectors.google_sheets.tests.simulado import (
    CONFIGURACAO,
    EMAIL,
    SUCO,
    TOKEN,
    GoogleSimulado,
    chave_em_texto,
    fonte,
    planilha,
    segredos,
)
from contracts.catalogo import CargaDeCatalogo, FonteIndisponivel

VALIDA = planilha(SUCO)


def falha(google: GoogleSimulado, **configuracao: Any) -> FonteIndisponivel:
    with pytest.raises(FonteIndisponivel) as erro:
        fonte(google, **configuracao).ler()
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    return erro.value


def sem_resposta() -> Resposta:
    raise TimeoutError("detalhe-interno")


@pytest.mark.parametrize(
    ("resposta", "codigo", "definitiva"),
    [
        (lambda: Resposta(400, b""), "http-400", True),
        (lambda: Resposta(401, b""), "http-401", True),
        (lambda: Resposta(403, b""), "http-403", True),
        (lambda: Resposta(404, b""), "http-404", True),
        (lambda: Resposta(302, b""), "http-302", False),
        (lambda: Resposta(429, b""), "http-429", False),
        (lambda: Resposta(503, b""), "http-503", False),
        (sem_resposta, "sem-resposta", False),
        (lambda: Resposta(200, b""), "resposta-ilegivel", False),
        (lambda: Resposta(200, b"[]"), "resposta-ilegivel", False),
        (lambda: Resposta(200, b"\xff"), "resposta-ilegivel", False),
        (lambda: Resposta(200, b"[" * 200_000), "resposta-ilegivel", False),
        (lambda: Resposta(200, bytes(MAX_RESPOSTA_BYTES + 1)), "resposta-grande", True),
    ],
)
def test_falha_de_acesso_nao_vira_catalogo(
    resposta: Callable[[], Resposta], codigo: str, definitiva: bool
) -> None:
    erro = falha(GoogleSimulado(VALIDA, na_planilha=resposta))
    assert (erro.codigo, erro.definitiva) == (codigo, definitiva)
    erro = falha(GoogleSimulado(VALIDA, no_token=resposta))
    assert (erro.codigo, erro.definitiva) == (f"credencial-{codigo}", definitiva)


@pytest.mark.parametrize("token", [None, "", 5, "com espaço", "quebra\n"])
def test_token_ilegivel(token: object) -> None:
    corpo = json.dumps({"access_token": token}).encode()
    erro = falha(GoogleSimulado(VALIDA, no_token=lambda: Resposta(200, corpo)))
    assert erro.codigo == "credencial-resposta-ilegivel"


def _mudada(**mudancas: Any) -> bytes:
    dados = json.loads(VALIDA)
    dados["sheets"][0] |= mudancas
    return json.dumps(dados).encode()


@pytest.mark.parametrize(
    "corpo",
    [
        planilha(SUCO, aba="Outra aba"),
        _mudada(data=[]),
        _mudada(data=[{"startRow": 1, "rowData": []}]),
        _mudada(data=[{"startColumn": 1, "rowData": []}]),
        _mudada(data=[{"rowData": "segredo"}]),
        VALIDA.replace(b'"sheets"', b'"outro"'),
        VALIDA.replace(b'"locale"', b'"outro"'),
        planilha(("S", "Suco", "7,50", "disponível")).replace(b'{"stringValue": "S"}', b'{"x": 1}'),
    ],
    ids=["aba", "sem-grade", "linha", "coluna", "tipo", "sem-abas", "sem-localidade", "valor-novo"],
)
def test_resposta_fora_do_esperado_e_ilegivel(corpo: bytes) -> None:
    erro = falha(GoogleSimulado(corpo))
    assert erro.codigo == "resposta-ilegivel" and "segredo" not in repr(erro)


def test_nan_no_json_e_ilegivel() -> None:
    corpo = VALIDA.replace(b'{"stringValue": "S"}', b'{"numberValue": NaN}')
    assert falha(GoogleSimulado(corpo)).codigo == "resposta-ilegivel"


def test_expoente_gigante_no_json_e_ilegivel() -> None:
    numero = b'{"numberValue": 1e9999999999999999999}'
    corpo = VALIDA.replace(b'{"stringValue": "S"}', numero)
    assert falha(GoogleSimulado(corpo)).codigo == "resposta-ilegivel"


@pytest.mark.parametrize(
    "dados",
    [
        lambda chave: {"email_da_conta": EMAIL, "chave_privada": chave.replace("\n", "\\n")},
        lambda chave: {"email_da_conta": EMAIL, "private_key": chave},
        lambda chave: {"chave_privada": chave},
        lambda chave: {"email_da_conta": "sem-arroba", "chave_privada": chave},
        lambda chave: chave,
    ],
    ids=["quebra literal", "nome do arquivo do Google", "falta o e-mail", "e-mail ruim", "solta"],
)
def test_chave_nao_sai_nem_nos_detalhes_do_erro(dados: Callable[[str], object]) -> None:
    chave = chave_em_texto()
    with pytest.raises(ValidationError) as erro:
        SegredosDoGoogleSheets.model_validate(dados(chave))
    miolo = chave.split("\n")[1][:24]
    for visto in (str(erro.value), repr(erro.value.errors()), erro.value.json()):
        assert miolo not in visto and "PRIVATE KEY" not in visto


def test_aba_vazia_e_recusa_e_nao_falha() -> None:
    corpo = _mudada(data=[{}])
    assert not isinstance(fonte(corpo).ler(), CargaDeCatalogo)


def test_prazo_e_um_so_para_as_duas_chamadas(monkeypatch: pytest.MonkeyPatch) -> None:
    agora = [100.0]
    monkeypatch.setattr(client, "_cronometro", lambda: agora[0])

    def demora(segundos: float) -> Callable[[], Resposta]:
        def responder() -> Resposta:
            agora[0] += segundos
            return Resposta(200, json.dumps({"access_token": TOKEN}).encode())

        return responder

    google = GoogleSimulado(VALIDA, no_token=demora(3))
    fonte(google, tempo_limite=10).ler()
    assert google.prazos == [10, 7]
    google = GoogleSimulado(VALIDA, no_token=demora(10))
    assert falha(google, tempo_limite=10).codigo == "sem-resposta"
    assert len(google.pedidos) == 1


def test_fabrica_nao_le_credencial_nem_endereco_do_ambiente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for nome in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_API_KEY", "HTTPS_PROXY"):
        monkeypatch.setenv(nome, "valor-do-ambiente")
    google = GoogleSimulado(VALIDA)
    assert isinstance(fonte(google).ler(), CargaDeCatalogo)
    assert [p.url for p in google.pedidos][0] == URL_DO_TOKEN
    assert "valor-do-ambiente" not in "".join(p.url + str(p.cabecalhos) for p in google.pedidos)
    with pytest.raises(ValidationError):
        SegredosDoGoogleSheets.model_validate({})


def test_nada_sensivel_no_repr() -> None:
    google = GoogleSimulado(VALIDA)
    lida = fonte(google)
    lida.ler()
    vistos = [repr(lida), repr(segredos()), segredos().model_dump_json(), str(vars(lida))]
    vistos += [repr(p) for p in google.pedidos] + [repr(Resposta(200, VALIDA))]
    miolo = chave_em_texto().splitlines()[1]
    for visto in vistos:
        assert not any(s in visto for s in (EMAIL, miolo, TOKEN, "Suco", "assertion"))


@pytest.mark.parametrize(
    "campos",
    [
        {"id_da_planilha": "../outra"},
        {"id_da_planilha": ""},
        {"id_da_planilha": "https://docs.example.com/segredo"},
        {"aba": ""},
        {"aba": "segredo\n"},
        {"aba": "a" * 101},
        {"tempo_limite": 0},
        {"tempo_limite": float("nan")},
        {"tempo_limite": 61},
        {"chave_privada": "segredo"},
    ],
)
def test_configuracao_invalida_e_recusada_sem_eco(campos: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        ConfiguracaoDoGoogleSheets.model_validate(CONFIGURACAO | campos)
    assert "segredo" not in str(erro.value)


@pytest.mark.parametrize(
    "campos",
    [{"chave_privada": "segredo"}, {"email_da_conta": "segredo"}, {"email_da_conta": ""}],
)
def test_segredo_invalido_e_recusado_sem_eco(campos: dict[str, str]) -> None:
    validos = {"email_da_conta": EMAIL, "chave_privada": chave_em_texto()}
    with pytest.raises(ValidationError) as erro:
        SegredosDoGoogleSheets.model_validate(validos | campos)
    assert "segredo" not in str(erro.value)


@pytest.mark.parametrize(
    "dados",
    [
        {"credencial": {"private_key": "segredo"}},
        {"credencial": ["segredo"]},
        {"credencial": b"segredo"},
        {"chave_privada": b"segredo"},
        {"segredo": "x"},
        ["segredo"],
        b"segredo",
    ],
)
def test_segredo_fora_do_lugar_nao_volta_no_erro(dados: object) -> None:
    validos = {"email_da_conta": EMAIL, "chave_privada": chave_em_texto()}
    tentativas: list[Callable[[], object]] = [lambda: SegredosDoGoogleSheets.model_validate(dados)]
    if isinstance(dados, dict):
        tentativas.append(lambda: SegredosDoGoogleSheets(**{**validos, **dados}))
    if b"segredo" not in (dados, *(dados.values() if isinstance(dados, dict) else ())):
        tentativas.append(lambda: SegredosDoGoogleSheets.model_validate_json(json.dumps(dados)))
    for tentar in tentativas:
        with pytest.raises(ValidationError) as erro:
            tentar()
        assert "segredo" not in str(erro.value) + repr(erro.value.errors()) + erro.value.json()


def test_credencial_em_json_vale_e_a_malformada_nao_volta_no_erro() -> None:
    dados = {"email_da_conta": EMAIL, "chave_privada": chave_em_texto()}
    texto = json.dumps(dados)
    lida = SegredosDoGoogleSheets.model_validate_json(texto)
    assert lida == SegredosDoGoogleSheets.model_validate(dados)
    with pytest.raises(ValidationError) as erro:
        SegredosDoGoogleSheets.model_validate_json(texto[:-1])
    visto = str(erro.value) + repr(erro.value.errors()) + erro.value.json()
    assert "PRIVATE KEY" not in visto and EMAIL not in visto


def test_copia_e_construcao_da_credencial_tambem_validam() -> None:
    """Sem validar, a chave ficaria como texto comum e sairia no ``repr``."""
    outra = {"email_da_conta": EMAIL.replace("@", "-b@"), "chave_privada": chave_em_texto()}
    for feito in (
        SegredosDoGoogleSheets.model_construct(None, **outra),
        segredos().model_copy(update=outra),
    ):
        assert feito == SegredosDoGoogleSheets.model_validate(outra)
        assert "PRIVATE KEY" not in repr(feito) + str(feito) + repr(feito.model_dump())


# O envio de verdade, contra um servidor em 127.0.0.1.


@contextmanager
def servidor(responder: Callable[[BaseHTTPRequestHandler], None]) -> Iterator[str]:
    class Local(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            responder(self)

        def log_message(self, format: str, *args: Any) -> None:
            return

    local = ThreadingHTTPServer(("127.0.0.1", 0), Local)
    thread = Thread(target=local.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{local.server_port}/"
    finally:
        local.shutdown()
        local.server_close()
        thread.join(timeout=2)


def _responder(status: int, corpo: bytes, **cabecalhos: str) -> Callable[..., None]:
    def responder(pedido: BaseHTTPRequestHandler) -> None:
        pedido.send_response(status)
        for nome, valor in cabecalhos.items():
            pedido.send_header(nome, valor)
        pedido.send_header("Content-Length", str(len(corpo)))
        pedido.end_headers()
        pedido.wfile.write(corpo)

    return responder


def test_envio_funciona_com_e_sem_loop_ativo() -> None:
    async def de_um_loop(url: str) -> Resposta:
        return enviar_http(Pedido("GET", url, {}), 5)

    with servidor(_responder(200, b"{}")) as url:
        assert enviar_http(Pedido("GET", url, {}), 5) == Resposta(200, b"{}")
        assert asyncio.run(de_um_loop(url)) == Resposta(200, b"{}")


def test_envio_nao_segue_redirecionamento_nem_le_corpo_de_erro() -> None:
    with servidor(_responder(302, b"segredo", Location="http://127.0.0.1:1/")) as url:
        assert enviar_http(Pedido("GET", url, {}), 5) == Resposta(302, b"")


def test_envio_para_no_limite_de_tamanho(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "MAX_RESPOSTA_BYTES", 10)

    def sem_fim(pedido: BaseHTTPRequestHandler) -> None:
        pedido.send_response(200)
        pedido.send_header("Content-Length", "1000")
        pedido.end_headers()
        pedido.wfile.write(bytes(20))
        pedido.wfile.flush()
        time.sleep(0.5)

    with servidor(sem_fim) as url:
        assert 10 < len(enviar_http(Pedido("GET", url, {}), 5).corpo) < 1000


@pytest.mark.relogio
def test_prazo_do_envio_cobre_o_corpo_em_gotejamento() -> None:
    def gotejar(pedido: BaseHTTPRequestHandler) -> None:
        pedido.send_response(200)
        pedido.send_header("Content-Length", "10")
        pedido.end_headers()
        try:
            for _ in range(10):
                pedido.wfile.write(b" ")
                pedido.wfile.flush()
                time.sleep(0.15)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    with servidor(gotejar) as url:
        inicio = time.monotonic()
        with pytest.raises(OSError):
            enviar_http(Pedido("GET", url, {}), 0.3)
        assert time.monotonic() - inicio < 0.9


def test_erro_do_envio_nao_leva_o_cabecalho() -> None:
    local = socket.create_server(("127.0.0.1", 0))

    def lixo() -> None:
        conexao, _ = local.accept()
        with conexao:
            conexao.recv(65536)
            conexao.sendall(b"isto nao e http\r\n\r\n")

    thread = Thread(target=lixo, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{local.getsockname()[1]}/"
    with pytest.raises(OSError) as erro:
        enviar_http(Pedido("GET", url, {"Authorization": f"Bearer {TOKEN}"}), 5)
    thread.join(timeout=5)
    local.close()
    assert erro.value.__context__ is None and erro.value.__cause__ is None
