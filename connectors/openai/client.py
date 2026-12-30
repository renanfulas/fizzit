"""Envio HTTP à API de transcrição. Sem log, sem nova tentativa e sem redirecionamento."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import aiohttp

URL_DA_TRANSCRICAO = "https://api.openai.com/v1/audio/transcriptions"
MAX_RESPOSTA_BYTES = 1_048_576
"""Maior resposta lida. Vinte mil caracteres e o uso cabem com folga."""


@dataclass(frozen=True, slots=True)
class Pedido:
    """O formulário de uma transcrição. ``campos`` repete o nome para mandar lista."""

    campos: tuple[tuple[str, str], ...] = field(repr=False)
    nome_do_arquivo: str
    tipo_do_arquivo: str
    conteudo: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class Resposta:
    status: int
    corpo: bytes = field(repr=False)


Enviar = Callable[[str, Pedido, float], Resposta]
"""Envia (chave, pedido, prazo em segundos). Prazo vencido levanta ``TimeoutError``; sem resposta
completa por outro motivo, ``OSError``."""


def enviar_http(chave: str, pedido: Pedido, prazo: float) -> Resposta:
    """Envio de verdade. O prazo cobre DNS, conexão, envio do áudio, espera e corpo."""

    async def enviar() -> Resposta:
        formulario = aiohttp.FormData()
        formulario.add_field(
            "file",
            pedido.conteudo,
            filename=pedido.nome_do_arquivo,
            content_type=pedido.tipo_do_arquivo,
        )
        for nome, valor in pedido.campos:
            formulario.add_field(nome, valor)
        # `ceil_threshold` maior que o prazo impede o aiohttp de arredondá-lo para cima.
        limite = aiohttp.ClientTimeout(total=prazo, ceil_threshold=prazo + 1)
        async with (
            aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as conector,
            aiohttp.ClientSession(timeout=limite, connector=conector, trust_env=False) as sessao,
            sessao.post(
                URL_DA_TRANSCRICAO,
                data=formulario,
                headers={"Authorization": f"Bearer {chave}"},
                allow_redirects=False,
            ) as resposta,
        ):
            lido = bytearray()
            # Do erro, só o 400 (áudio recusado ou outra causa) e o 429 (ritmo ou conta sem
            # crédito) são lidos, e deles só `error.type`, `param` e `code` são usados. Os outros
            # corpos podem repetir o pedido e não são lidos.
            if resposta.status in (200, 400, 429):
                async for parte in resposta.content.iter_chunked(64 * 1024):
                    lido += parte
                    if len(lido) > MAX_RESPOSTA_BYTES:
                        break  # quem chama recusa pelo tamanho
            return Resposta(resposta.status, bytes(lido))

    esgotou = False
    try:
        # Thread própria: a porta é síncrona e pode ser chamada de dentro de um loop ativo.
        with ThreadPoolExecutor(1, "openai") as executor:
            return executor.submit(lambda: asyncio.run(enviar())).result()
    except TimeoutError:
        esgotou = True
    except Exception:  # noqa: BLE001 - a exceção do aiohttp guarda o cabeçalho com a chave
        pass
    # Fora do ``except``, para não levar a exceção original.
    if esgotou:
        raise TimeoutError("prazo esgotado")
    raise OSError("sem resposta")
