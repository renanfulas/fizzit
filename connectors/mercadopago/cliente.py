"""HTTP da Payments API, sem log, sem retry e sem exceção que carregue pedido ou resposta."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal
from threading import Thread
from typing import Any
from urllib.parse import urlencode

import aiohttp
from pydantic import SecretStr

BASE = "https://api.mercadopago.com"
"""Fixa: endereço configurável mandaria a credencial a outro servidor."""

MAX_RESPOSTA_BYTES = 4 * 1_048_576

_ID_NO_CAMINHO = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True, slots=True)
class Requisicao:
    """O que vai à rede. O ``repr`` só tem o método: o resto leva credencial, id ou e-mail."""

    metodo: str
    url: str = field(repr=False)
    cabecalhos: dict[str, str] = field(repr=False)
    corpo: bytes | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class Resposta:
    status: int
    corpo: bytes = field(repr=False)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        """O corpo, com número decimal exato; ``None`` se é ilegível."""
        with suppress(ValueError, RecursionError):
            return json.loads(self.corpo, parse_float=Decimal, parse_constant=_recusar)
        return None


Abrir = Callable[[Requisicao, float], Resposta]
"""Faz uma chamada dentro do limite em segundos. Qualquer exceção vale por resposta perdida."""


def _recusar(_: str) -> None:
    raise ValueError("número inválido")


class Prazo:
    """Limite único de uma operação, repartido entre as chamadas dela."""

    def __init__(self, segundos: float) -> None:
        self._fim = time.monotonic() + segundos

    def resta(self) -> float:
        return max(0.0, self._fim - time.monotonic())


async def _enviar(requisicao: Requisicao, limite: float) -> Resposta:
    # ``ceil_threshold`` maior que o total impede o aiohttp de arredondar o limite para cima.
    tempo = aiohttp.ClientTimeout(total=limite, ceil_threshold=limite + 1)
    async with (
        aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as conexao,
        aiohttp.ClientSession(timeout=tempo, connector=conexao, trust_env=False) as sessao,
        sessao.request(
            requisicao.metodo,
            requisicao.url,
            data=requisicao.corpo,
            headers=requisicao.cabecalhos,
            allow_redirects=False,
        ) as resposta,
    ):
        partes: list[bytes] = []
        tamanho = 0
        async for parte in resposta.content.iter_chunked(64 * 1024):
            tamanho += len(parte)
            if tamanho > MAX_RESPOSTA_BYTES:
                return Resposta(resposta.status, b"")  # ilegível, mas com o status
            partes.append(parte)
        return Resposta(resposta.status, b"".join(partes))


def abrir_pela_rede(requisicao: Requisicao, limite: float) -> Resposta:
    """Numa thread própria, para servir também a quem chama de dentro de um loop de eventos."""
    respostas: list[Resposta] = []

    def executar() -> None:
        with suppress(Exception):
            respostas.append(asyncio.run(_enviar(requisicao, limite)))

    thread = Thread(target=executar, name="mercadopago-http")
    thread.start()
    thread.join()
    if not respostas:
        raise TimeoutError("sem resposta do provedor")
    return respostas[0]


class ClienteMercadoPago:
    """Chamadas à conta de uma empresa. ``None`` é resposta perdida: pode ter tido efeito."""

    def __init__(self, token: SecretStr, abrir: Abrir) -> None:
        self._token = token
        self._abrir = abrir

    def _pedir(
        self,
        prazo: Prazo,
        metodo: str,
        caminho: str,
        corpo: bytes | None = None,
        idempotencia: str | None = None,
    ) -> Resposta | None:
        limite = prazo.resta()
        if limite <= 0:  # no aiohttp, zero desliga o limite
            return None
        cabecalhos = {
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "Accept": "application/json",
        }
        if corpo is not None:
            cabecalhos["Content-Type"] = "application/json"
        if idempotencia is not None:
            cabecalhos["X-Idempotency-Key"] = idempotencia
        with suppress(Exception):
            return self._abrir(Requisicao(metodo, f"{BASE}{caminho}", cabecalhos, corpo), limite)
        return None

    def criar(self, prazo: Prazo, corpo: bytes, idempotencia: str) -> Resposta | None:
        return self._pedir(prazo, "POST", "/v1/payments", corpo, idempotencia)

    def obter(self, prazo: Prazo, pagamento: str) -> Resposta | None:
        if not _ID_NO_CAMINHO.fullmatch(pagamento):  # ``..`` ou ``/`` mudariam a rota
            return Resposta(404, b"")
        return self._pedir(prazo, "GET", f"/v1/payments/{pagamento}")

    def buscar(self, prazo: Prazo, referencia: str) -> Resposta | None:
        """Pela nossa referência, em todo o período que a API pesquisa (12 meses)."""
        filtro = urlencode(
            {
                "sort": "date_created",
                "criteria": "desc",
                "external_reference": referencia,
                "range": "date_created",
                "begin_date": "NOW-12MONTHS",
                "end_date": "NOW",
            }
        )
        return self._pedir(prazo, "GET", f"/v1/payments/search?{filtro}")

    def cancelar(self, prazo: Prazo, pagamento: str, idempotencia: str) -> Resposta | None:
        corpo = b'{"status":"cancelled"}'
        return self._pedir(prazo, "PUT", f"/v1/payments/{pagamento}", corpo, idempotencia)

    def listar_estornos(self, prazo: Prazo, pagamento: str) -> Resposta | None:
        if not _ID_NO_CAMINHO.fullmatch(pagamento):
            return Resposta(404, b"")
        return self._pedir(prazo, "GET", f"/v1/payments/{pagamento}/refunds")

    def estornar(
        self, prazo: Prazo, pagamento: str, corpo: bytes, idempotencia: str
    ) -> Resposta | None:
        caminho = f"/v1/payments/{pagamento}/refunds"
        return self._pedir(prazo, "POST", caminho, corpo, idempotencia)
