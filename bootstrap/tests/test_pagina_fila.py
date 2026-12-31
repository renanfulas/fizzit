"""A admissão ao banco da página pública, sem banco (C2.11).

O trabalho do banco é trocado por um que fica parado: o que se mede é quantos pedidos chegam a ele.
"""

from __future__ import annotations

import asyncio
import threading
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bootstrap.pagina.configuracao import ConfiguracaoDaPagina
from bootstrap.pagina.rota import FILA, FILA_POR_IP, PaginaPublica, criar_app
from bootstrap.tests.apoio_pagina import FORMULARIO, SITE, dados_da_configuracao

AGORA = datetime(2027, 1, 15, 12, tzinfo=UTC)


def _atacar(
    monkeypatch: pytest.MonkeyPatch,
    metodo: str,
    ips: Sequence[str],
    esperados: int,
    **limites: Any,
) -> tuple[int, Counter[int]]:
    """Os pedidos juntos: quantos chegaram ao banco e os status respondidos."""
    pagina = PaginaPublica(
        ConfiguracaoDaPagina.model_validate(dados_da_configuracao(**limites)),
        cast(Any, None),
        referencias=cast(Any, None),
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
                    metodo, f"/p/link-{n}", headers=cabecalhos, data=corpo
                )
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


def test_acima_do_limite_so_um_por_vez_chega_ao_banco(monkeypatch: pytest.MonkeyPatch) -> None:
    ips = ["203.0.113.10"] * 30
    chegaram, status = _atacar(monkeypatch, "GET", ips, 1, visitas_por_ip=0)
    assert (chegaram, status) == (1, Counter({429: 29, 404: 1}))


def test_toque_acima_do_limite_nao_chega_ao_banco(monkeypatch: pytest.MonkeyPatch) -> None:
    ips = ["203.0.113.10"] * 10
    chegaram, status = _atacar(monkeypatch, "POST", ips, 0, visitas_por_ip=0)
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
