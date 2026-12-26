"""Envio HTTP à Messages API. Sem log, sem nova tentativa e sem redirecionamento."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import aiohttp

URL_DAS_MENSAGENS = "https://api.anthropic.com/v1/messages"
VERSAO_DA_API = "2026-10-21"
MAX_RESPOSTA_BYTES = 4 * 1_048_576
"""Maior resposta lida. A saída útil é uma proposta curta; acima disso há algo errado."""


@dataclass(frozen=True, slots=True)
class Resposta:
    status: int
    corpo: bytes = field(repr=False)


Enviar = Callable[[str, bytes, float], Resposta]
"""Envia (chave, corpo, prazo em segundos). Prazo vencido levanta ``TimeoutError``; sem resposta
completa por outro motivo, ``OSError``."""


def enviar_http(chave: str, corpo: bytes, prazo: float) -> Resposta:
    """Envio de verdade. O prazo cobre DNS, conexão, espera e corpo."""

    async def enviar() -> Resposta:
        # `ceil_threshold` maior que o prazo impede o aiohttp de arredondá-lo para cima.
        limite = aiohttp.ClientTimeout(total=prazo, ceil_threshold=prazo + 1)
        async with (
            aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as conector,
            aiohttp.ClientSession(timeout=limite, connector=conector, trust_env=False) as sessao,
            sessao.post(
                URL_DAS_MENSAGENS,
                data=corpo,
                headers={
                    "x-api-key": chave,
                    "anthropic-version": VERSAO_DA_API,
                    "content-type": "application/json",
                },
                allow_redirects=False,
            ) as resposta,
        ):
            lido = bytearray()
            if resposta.status == 200:  # o corpo do erro pode repetir o pedido: não é lido
                async for parte in resposta.content.iter_chunked(64 * 1024):
                    lido += parte
                    if len(lido) > MAX_RESPOSTA_BYTES:
                        break  # quem chama recusa pelo tamanho
            return Resposta(resposta.status, bytes(lido))

    esgotou = False
    try:
        # Thread própria: a porta é síncrona e pode ser chamada de dentro de um loop ativo.
        with ThreadPoolExecutor(1, "anthropic") as executor:
            return executor.submit(lambda: asyncio.run(enviar())).result()
    except TimeoutError:
        esgotou = True
    except Exception:  # noqa: BLE001 - a exceção do aiohttp guarda o cabeçalho com a chave
        pass
    # Fora do ``except``, para não levar a exceção original.
    if esgotou:
        raise TimeoutError("prazo esgotado")
    raise OSError("sem resposta")
