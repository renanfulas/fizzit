"""A admissão ao banco da página pública, sem banco (C2.11).

O trabalho do banco é trocado por um que fica parado: o que se mede é quantos pedidos chegam a ele.
"""

from __future__ import annotations

import asyncio
import inspect
import re
import threading
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bootstrap.pagina import rota, tela
from bootstrap.pagina.configuracao import ConfiguracaoDaPagina
from bootstrap.pagina.rota import (
    ACIMA_DO_LIMITE,
    CONEXOES,
    FILA,
    FILA_POR_IP,
    PaginaPublica,
    criar_app,
)
from bootstrap.tests.apoio_pagina import FORMULARIO, SITE, dados_da_configuracao

AGORA = datetime(2027, 1, 15, 12, tzinfo=UTC)


class _Referencias:
    """Todo link que começa por `link` tem assinatura nossa."""

    def conta(self, link: str) -> str | None:
        return "conta-aaaaaaaaaaaaaaaag" if link.startswith("link") else None


def _atacar(
    monkeypatch: pytest.MonkeyPatch,
    metodo: str,
    ips: Sequence[str],
    esperados: int,
    links: Sequence[str] = (),
    textos: list[str] | None = None,
    **limites: Any,
) -> tuple[int, Counter[int]]:
    """Os pedidos juntos: quantos chegaram ao banco e os status respondidos."""
    pagina = PaginaPublica(
        ConfiguracaoDaPagina.model_validate(dados_da_configuracao(**limites)),
        cast(Any, None),
        referencias=cast(Any, _Referencias()),
        selo=cast(Any, None),
        coletor=lambda _: None,
        relogio=lambda: AGORA,
    )
    solto = threading.Event()
    chegaram: list[str] = []

    def no_banco(link: str, campos: object, barrado: bool) -> tuple[None, None]:
        chegaram.append(link)
        solto.wait(10)
        return None, None

    monkeypatch.setattr(pagina, "_no_banco", no_banco)

    async def rodar() -> Counter[int]:
        async with TestClient(TestServer(criar_app(pagina))) as cliente:

            async def pedir(n: int, ip: str) -> int:
                cabecalhos = {
                    "Host": SITE,
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-For": ip,
                    "Content-Type": FORMULARIO,
                }
                corpo = "revisao=1&versao=1" if metodo == "POST" else None
                resposta = await cliente.request(
                    metodo,
                    f"/p/{links[n] if links else f'link-{n}'}",
                    headers=cabecalhos,
                    data=corpo,
                )
                if textos is not None and resposta.status == 429:
                    textos.append(await resposta.text())
                return resposta.status

            pedidos = [asyncio.create_task(pedir(n, ip)) for n, ip in enumerate(ips)]
            # Os recusados respondem na hora; os admitidos ficam parados no banco.
            async with asyncio.timeout(10):
                while sum(p.done() for p in pedidos) < len(ips) - esperados:
                    await asyncio.sleep(0.01)
            solto.set()
            return Counter(await asyncio.gather(*pedidos))

    status = asyncio.run(rodar())
    return len(chegaram), status


@pytest.mark.parametrize("metodo", ["GET", "POST"])
def test_acima_do_limite_cada_link_chega_um_por_vez(
    monkeypatch: pytest.MonkeyPatch, metodo: str
) -> None:
    chegaram, status = _atacar(
        monkeypatch, metodo, ["203.0.113.10"] * 30, 1, links=["link-a"] * 30, visitas_por_ip=0
    )
    assert (chegaram, status) == (1, Counter({429: 29, 404: 1}))


def test_acima_do_limite_sobra_thread_para_quem_nao_passou(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chegaram, _ = _atacar(
        monkeypatch, "GET", ["203.0.113.10"] * 30, ACIMA_DO_LIMITE, visitas_por_ip=0
    )
    assert chegaram == ACIMA_DO_LIMITE < CONEXOES


def test_link_sem_assinatura_acima_do_limite_nao_ocupa_vaga(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chegaram, status = _atacar(
        monkeypatch, "GET", ["203.0.113.10"] * 10, 0, links=["falso"] * 10, visitas_por_ip=0
    )
    assert (chegaram, status) == (0, Counter({429: 10}))


def test_um_ip_nao_enche_a_fila(monkeypatch: pytest.MonkeyPatch) -> None:
    # Só `CONEXOES` rodam por vez; os demais admitidos esperam na fila.
    ips = ["203.0.113.10"] * 20
    _, status = _atacar(monkeypatch, "GET", ips, FILA_POR_IP)
    assert status == Counter({404: FILA_POR_IP, 429: 20 - FILA_POR_IP})


def test_a_fila_tem_teto_com_muitos_ips(monkeypatch: pytest.MonkeyPatch) -> None:
    ips = [f"203.0.113.{n}" for n in range(1, FILA + 11)]
    chegaram, status = _atacar(monkeypatch, "GET", ips, FILA)
    assert (chegaram, status) == (FILA, Counter({404: FILA, 429: 10}))


def test_a_pagina_nao_promete_o_que_nao_confirmou() -> None:
    """ADR-144: nenhum texto diz que um aviso chegou ou vai chegar."""
    for modulo in (rota, tela):
        texto = " ".join(re.findall(r'"([^"\n]*)"', inspect.getsource(modulo)))
        for promessa in ("avisada", "um aviso", "resposta chega", "tenta de novo"):
            assert promessa not in texto, (modulo.__name__, promessa)


@pytest.mark.parametrize(("metodo", "recarrega"), [("GET", True), ("POST", False)])
def test_com_a_fila_cheia_o_aviso_do_toque_perdido_fica_na_tela(
    monkeypatch: pytest.MonkeyPatch, metodo: str, recarrega: bool
) -> None:
    textos: list[str] = []
    ips = ["203.0.113.10"] * 20
    _atacar(monkeypatch, metodo, ips, FILA_POR_IP, textos=textos, visitas_por_ip=100)
    assert textos
    for texto in textos:
        assert ('http-equiv="refresh"' in texto) is recarrega
        assert ("Seu toque não foi registrado" in texto) is (metodo == "POST")
