"""``BaixadorDeAudio`` de uma caixa do Chatwoot: só consulta (ADR-88, ADR-136).

O id da mídia é ``<mensagem>-<anexo>``, como o ``LeitorChatwoot`` o escreve. O arquivo é pedido ao
mesmo endereço da instalação, sem o token da API: o link do anexo já é assinado.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp

from contracts.canal import CanalRef, ConversaNoCanal
from contracts.interpretacao import IdDaMidia
from contracts.transcricao import (
    MAXIMO_DO_AUDIO,
    ArquivoDeAudio,
    BaixadorDeAudio,
    CodigoDaFalhaDeMidia,
    FalhaDeMidia,
    FormatoDeAudio,
)

from .client import ChatwootClient, ErroChatwoot, Prazo, id_legivel

_MIDIA = re.compile(r"([1-9][0-9]{0,17})-([1-9][0-9]{0,17})")
_CONVERSA = re.compile(r"[1-9][0-9]{0,18}")
_REDIRECIONAMENTOS = 3
_DE_REDIRECIONAMENTO = frozenset({301, 302, 303, 307, 308})


@dataclass(frozen=True, slots=True)
class Baixado:
    """Resposta de um GET. ``corpo`` só vem no 200 e para de crescer pouco depois do teto."""

    status: int
    destino: str | None = field(default=None, repr=False)
    corpo: bytes = field(default=b"", repr=False)


Buscar = Callable[[str, float], Baixado]
"""Busca (endereço, prazo em segundos). Sem resposta completa levanta ``OSError``."""


def buscar_http(endereco: str, prazo: float) -> Baixado:
    """GET de verdade, sem redirecionamento automático, sem proxy do ambiente e sem credencial."""

    async def buscar() -> Baixado:
        limite = aiohttp.ClientTimeout(total=prazo, ceil_threshold=prazo + 1)
        async with (
            aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as conector,
            aiohttp.ClientSession(timeout=limite, connector=conector, trust_env=False) as sessao,
            sessao.get(endereco, allow_redirects=False) as resposta,
        ):
            lido = bytearray()
            if resposta.status == 200:
                async for parte in resposta.content.iter_chunked(64 * 1024):
                    lido += parte
                    if len(lido) > MAXIMO_DO_AUDIO:
                        break  # quem chama recusa pelo tamanho
            return Baixado(resposta.status, resposta.headers.get("Location"), bytes(lido))

    # A exceção do aiohttp guarda o endereço assinado: não sai daqui.
    with suppress(Exception), ThreadPoolExecutor(1, "chatwoot-audio") as executor:
        return executor.submit(lambda: asyncio.run(buscar())).result()
    # Fora do ``suppress``, para não levar a exceção original.
    raise OSError("sem resposta")


def formato_do_conteudo(conteudo: bytes) -> FormatoDeAudio | None:
    """O formato pelos primeiros bytes: o nome e o tipo que o canal informa vêm do cliente."""
    if conteudo.startswith(b"OggS"):
        return FormatoDeAudio.OGG
    if conteudo.startswith(b"fLaC"):
        return FormatoDeAudio.FLAC
    if conteudo.startswith(b"RIFF") and conteudo[8:12] == b"WAVE":
        return FormatoDeAudio.WAV
    if conteudo.startswith(b"\x1a\x45\xdf\xa3"):
        return FormatoDeAudio.WEBM
    if conteudo[4:8] == b"ftyp":
        return FormatoDeAudio.M4A if conteudo[8:11] == b"M4A" else FormatoDeAudio.MP4
    if conteudo.startswith(b"ID3"):
        return FormatoDeAudio.MP3
    # Quadro MPEG sem rótulo. Os bits de camada em zero são AAC, que o provedor não aceita.
    if len(conteudo) > 1 and conteudo[0] == 0xFF and conteudo[1] & 0xE0 == 0xE0:
        return FormatoDeAudio.MP3 if conteudo[1] & 0x06 else None
    return None


def _falha(codigo: CodigoDaFalhaDeMidia) -> FalhaDeMidia:
    return FalhaDeMidia(codigo, definitiva=codigo is not CodigoDaFalhaDeMidia.INDISPONIVEL)


def _do_status(status: int | None) -> CodigoDaFalhaDeMidia:
    if status in (401, 403):
        return CodigoDaFalhaDeMidia.RECUSADA
    if status in (404, 410):
        return CodigoDaFalhaDeMidia.INEXISTENTE
    return CodigoDaFalhaDeMidia.INDISPONIVEL


class BaixadorChatwoot(BaixadorDeAudio):
    """Lê o áudio de uma mensagem de uma caixa do Chatwoot."""

    def __init__(
        self,
        client: ChatwootClient,
        canal: CanalRef,
        *,
        base_url: str,
        inbox_id: str,
        buscar: Buscar = buscar_http,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        partes = urlsplit(base_url)
        self._origem = f"{partes.scheme}://{partes.netloc}"
        self._servidor = _servidor(base_url)
        self._client = client
        self._canal = canal
        self._inbox_id = inbox_id
        self._buscar = buscar
        self._cronometro = cronometro

    def __repr__(self) -> str:
        return "BaixadorChatwoot()"

    def baixar(
        self, conversa: ConversaNoCanal, midia: IdDaMidia, *, prazo_em_segundos: float
    ) -> ArquivoDeAudio | None:
        resultado: ArquivoDeAudio | None | CodigoDaFalhaDeMidia
        if conversa.canal != self._canal:
            resultado = CodigoDaFalhaDeMidia.RECUSADA
        elif not prazo_em_segundos > 0:
            resultado = CodigoDaFalhaDeMidia.INDISPONIVEL
        else:
            resultado = CodigoDaFalhaDeMidia.INDISPONIVEL
            # A exceção de um campo inesperado guarda o corpo da conversa: nada sai daqui.
            with suppress(Exception):
                resultado = self._baixar(
                    conversa.id, midia, Prazo(prazo_em_segundos, self._cronometro)
                )
        if isinstance(resultado, CodigoDaFalhaDeMidia):
            raise _falha(resultado)
        return resultado

    def _baixar(
        self, conversa: str, midia: str, prazo: Prazo
    ) -> ArquivoDeAudio | None | CodigoDaFalhaDeMidia:
        ids = _MIDIA.fullmatch(midia)
        if ids is None or not _CONVERSA.fullmatch(conversa):
            return CodigoDaFalhaDeMidia.INEXISTENTE
        anexo = self._anexo(conversa, int(ids[1]), ids[2], prazo)
        if isinstance(anexo, CodigoDaFalhaDeMidia):
            return anexo
        if anexo.get("file_type") != "audio":
            return None
        return self._arquivo(anexo.get("data_url"), prazo)

    def _anexo(
        self, conversa: str, mensagem: int, anexo: str, prazo: Prazo
    ) -> dict[str, Any] | CodigoDaFalhaDeMidia:
        try:
            # O Chatwoot devolve até 20 mensagens de id menor que o corte, as de data mais recente.
            # A pedida vem entre elas, salvo histórico importado fora de ordem.
            corpo = self._client.listar_mensagens(
                conversa, before=mensagem + 1, prazo=prazo.resta()
            )
        except ErroChatwoot as erro:
            return _do_status(erro.status)
        lidas = corpo.get("payload")
        if not isinstance(lidas, list):
            return CodigoDaFalhaDeMidia.INDISPONIVEL
        for lida in lidas:
            if not isinstance(lida, dict) or id_legivel(lida.get("id")) != str(mensagem):
                continue
            if (
                id_legivel(lida.get("conversation_id")) != conversa
                or id_legivel(lida.get("inbox_id")) != self._inbox_id
            ):
                break
            for candidato in lida.get("attachments") or ():
                if isinstance(candidato, dict) and id_legivel(candidato.get("id")) == anexo:
                    return candidato
            break
        return CodigoDaFalhaDeMidia.INEXISTENTE

    def _arquivo(self, data_url: object, prazo: Prazo) -> ArquivoDeAudio | CodigoDaFalhaDeMidia:
        if not isinstance(data_url, str) or not data_url:
            return CodigoDaFalhaDeMidia.INEXISTENTE
        # O Chatwoot escreve o endereço público dele, que o processo pode não alcançar. Só o caminho
        # e a consulta são usados, sempre no endereço configurado.
        endereco = self._no_endereco_configurado(data_url)
        publico = _servidor(data_url)
        for _ in range(_REDIRECIONAMENTOS + 1):
            resta = prazo.resta()
            if resta <= 0:
                break
            try:
                lido = self._buscar(endereco, resta)
            except OSError:
                break
            if lido.status == 200:
                return _audio(lido.corpo)
            if lido.status not in _DE_REDIRECIONAMENTO or not lido.destino:
                return _do_status(lido.status)
            destino = urljoin(endereco, lido.destino)
            # Armazenamento em outro endereço não é seguido: o processo só fala com a instalação.
            if _servidor(destino) not in (publico, self._servidor):
                break
            endereco = self._no_endereco_configurado(destino)
        return CodigoDaFalhaDeMidia.INDISPONIVEL

    def _no_endereco_configurado(self, endereco: str) -> str:
        partes = urlsplit(endereco)
        consulta = f"?{partes.query}" if partes.query else ""
        return f"{self._origem}/{partes.path.lstrip('/')}{consulta}"


def _servidor(endereco: str) -> tuple[str | None, int | None]:
    """Nome e porta, sem diferença de maiúscula. 80, 443 e a porta omitida são a mesma: atrás de um
    proxy a instalação redireciona em `http`, e o esquema dela nunca é usado aqui."""
    partes = urlsplit(endereco)
    return partes.hostname, None if partes.port in (80, 443) else partes.port


def _audio(conteudo: bytes) -> ArquivoDeAudio | CodigoDaFalhaDeMidia:
    if len(conteudo) > MAXIMO_DO_AUDIO:
        return CodigoDaFalhaDeMidia.GRANDE_DEMAIS
    if not conteudo:
        return CodigoDaFalhaDeMidia.INDISPONIVEL
    formato = formato_do_conteudo(conteudo)
    if formato is None:
        return CodigoDaFalhaDeMidia.FORMATO_NAO_SUPORTADO
    return ArquivoDeAudio(formato=formato, conteudo=conteudo)
