"""Corpo que não se lê é problema de quem manda, não da página (C2.11).

Se alertasse, gastaria o aviso da janela, e a queda do banco logo depois passaria calada. Roda sem
Postgres: o link do ataque não existe, e a queda do banco é simulada na transação.
"""

from __future__ import annotations

import asyncio
import gzip
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from sqlalchemy.exc import OperationalError

from bootstrap.pagina import rota
from bootstrap.pagina.rota import criar_app
from bootstrap.tests.apoio_pagina import FORMULARIO, SITE, VISITANTE, Site
from core.base.api import ChaveDoSelo
from core.kernel.api import ReferenciasDoLink

CONTA = "conta-aaaaaaaaaaaaaaaag"
LINK_ERRADO = "fzlink1-nao-existe"
TIPO = ("Content-Type", FORMULARIO)
VALIDO = b"revisao=1&versao=1"


def _site(**limites: int) -> Site:
    kernel = SimpleNamespace(agora=lambda: datetime(2027, 1, 15, 12, tzinfo=UTC))
    cena: Any = SimpleNamespace(
        referencias=ReferenciasDoLink(b"r" * 32),
        selo=ChaveDoSelo(b"s" * 32),
        cena=SimpleNamespace(kernel=kernel),
    )
    sem_banco: Any = None
    return Site(cena, sem_banco, limites)


def _motivos(site: Site) -> list[str]:
    """Depois que a fila de alertas esvazia: sem isto, "não alertou" podia ser só "ainda não"."""
    site.pagina._avisador.submit(lambda: None).result()
    return site.motivos()


def _derrubar_o_banco(site: Site, monkeypatch: pytest.MonkeyPatch) -> str:
    """Um link que passa na assinatura, para a visita chegar ao banco que caiu."""

    def caido(*_: object, **__: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("fora"))

    monkeypatch.setattr(rota, "transacao", caido)
    return site.cena.referencias.emitir(CONTA)


def _mandar_e_cair(site: Site, cabecalho: str, corpo: bytes) -> int:
    """Some no meio do corpo, direto no soquete. Devolve a resposta que ninguém chegou a ler."""

    async def rodar() -> int:
        status: asyncio.Future[int] = asyncio.get_running_loop().create_future()

        async def ao_responder(_: web.Request, resposta: web.StreamResponse) -> None:
            status.set_result(resposta.status)

        app = criar_app(site.pagina)
        app.on_response_prepare.append(ao_responder)
        # O servidor de produção: o `TestServer` cancela quem ainda lê, e a falha não apareceria.
        servidor = web.AppRunner(app, access_log=None)
        await servidor.setup()
        try:
            await web.TCPSite(servidor, "127.0.0.1", 0).start()
            _, saida = await asyncio.open_connection(*servidor.addresses[0][:2])
            linhas = (
                f"POST /p/{LINK_ERRADO} HTTP/1.1\r\nHost: {SITE}\r\nX-Forwarded-Proto: https\r\n"
                f"X-Forwarded-For: {VISITANTE}\r\nContent-Type: {FORMULARIO}\r\n{cabecalho}\r\n\r\n"
            )
            saida.write(linhas.encode() + corpo)
            await saida.drain()
            await asyncio.sleep(0.1)  # a página já espera o resto quando a conexão cai
            saida.close()
            return await asyncio.wait_for(status, 4)
        finally:
            await servidor.cleanup()

    return asyncio.run(rodar())


@pytest.mark.parametrize(
    ("codificacao", "corpo"),
    [
        ("gzip", b"isto nao e gzip"),
        ("deflate", b"isto nao e deflate"),
        ("gzip", gzip.compress(VALIDO)),
        ("identity", VALIDO),
    ],
    ids=["gzip_falso", "deflate_falso", "gzip_de_verdade", "identity"],
)
def test_corpo_codificado_e_recusado_sem_alerta_e_a_queda_do_banco_alerta(
    monkeypatch: pytest.MonkeyPatch, codificacao: str, corpo: bytes
) -> None:
    site = _site()
    cabecalhos = [TIPO, ("Content-Encoding", codificacao)]
    resposta = site.pedir("POST", f"/p/{LINK_ERRADO}", corpo=corpo, cabecalhos=cabecalhos)
    assert resposta.status == 415
    assert _motivos(site) == []

    link = _derrubar_o_banco(site, monkeypatch)
    assert site.abrir(link).status == 503
    assert _motivos(site) == ["pagina_falhando"]


@pytest.mark.parametrize(
    ("cabecalho", "corpo"),
    [("Content-Length: 100", VALIDO), ("Transfer-Encoding: chunked", b"5\r\nrevis")],
    ids=["com_tamanho", "em_pedacos"],
)
def test_corpo_cortado_no_meio_nao_alerta_e_a_queda_do_banco_alerta(
    monkeypatch: pytest.MonkeyPatch, cabecalho: str, corpo: bytes
) -> None:
    site = _site()
    assert _mandar_e_cair(site, cabecalho, corpo) == 400
    assert _motivos(site) == []

    link = _derrubar_o_banco(site, monkeypatch)
    assert site.abrir(link).status == 503
    assert _motivos(site) == ["pagina_falhando"]


def test_corpo_ruim_gasta_o_limite_do_ip() -> None:
    site = _site(visitas_por_ip=2)
    for _ in range(2):
        assert site.tocar(LINK_ERRADO, {"valor": "1"}).status == 400
    assert site.abrir("fzlink1-outro").status == 429
    assert site.abrir("fzlink1-outro", ip="203.0.113.99").status == 404
