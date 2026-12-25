"""Cliente síncrono da API Inbox do Chatwoot, sem logs de payload/identificadores."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from threading import Thread
from typing import Any, Protocol
from urllib.parse import urlsplit

import aiohttp

MAX_RESPOSTA_BYTES = 64 * 1_048_576
"""Maior resposta lida. Nenhum texto de cliente pode tornar a lista da caixa ilegível.

A página de 25 conversas repete quatro vezes o texto da última mensagem de cada uma, e o Chatwoot
aceita textos de 150 mil caracteres: 25 x 4 x 150 mil x 4 bytes são 60 MB. Caractere que o JSON
escapa ocupa 6 bytes; se forem todos assim, cabem textos de 110 mil."""

CAMPO_DO_MARCADOR = "fizzit_marcador"
"""Chave do marcador de reconciliação dentro de ``content_attributes`` da mensagem."""


class RespostaHTTP(Protocol):
    status: int

    def read(self) -> bytes: ...


class AbrirURL(Protocol):
    def __call__(self, request: urllib.request.Request, timeout: float) -> RespostaHTTP: ...


# Sem ``frozen``: um gerenciador de contexto em volta da chamada (um span, por exemplo) grava o
# traceback na exceção, e a classe congelada trocaria o erro por ``TypeError``.
@dataclass(eq=False, slots=True)
class ErroChatwoot(Exception):
    status: int | None
    definitiva: bool = False


class Prazo:
    """Limite único, repartido entre as esperas e as chamadas de uma operação."""

    def __init__(self, segundos: float, cronometro: Callable[[], float] = time.monotonic) -> None:
        self._cronometro = cronometro
        self._fim = cronometro() + segundos

    def resta(self) -> float:
        return max(0.0, self._fim - self._cronometro())


def id_legivel(valor: object) -> str | None:
    """Id que o Chatwoot devolveu, ou ``None`` se veio nulo, vazio ou de outro tipo."""
    if isinstance(valor, bool) or not isinstance(valor, (int, str)):
        return None
    return str(valor) or None


_ABRE_TEMPLATE = re.compile(r"\{(?=[{%])")


def _sem_template(texto: str) -> str:
    """O mesmo texto à vista, sem ``{{`` nem ``{%``.

    O Chatwoot executa o texto de toda mensagem de saída como template Liquid. Um cliente que se
    apresentasse como ``{{agent.email}}`` receberia de volta o dado interno. O caractere invisível
    U+2060 entre as chaves impede isso, e o cliente lê o que o servidor escreveu. Uma barra não
    serve aqui: o markdown a tira, e o Chatwoot ainda troca ``{{PRESERVE_9_NEWLINES}}`` por nove
    linhas depois disso, com o número que o cliente quiser.
    """
    return _ABRE_TEMPLATE.sub("{\u2060", texto)


# Só tenta no começo de cada sequência de espaços: em cada um deles, o custo seria quadrático.
_FIM_DE_LINHA = re.compile(r"(?<![ \t])[ \t]*(?:\r\n?|\n)")
_MARCACAO = re.compile(r"[\\`*_\[\]<]|&(?=#?[A-Za-z0-9]+;)")
_MARCACAO_NO_INICIO = re.compile(r"^(?=[#>+=~-])", re.MULTILINE)
_ITEM_NUMERADO = re.compile(r"^([0-9]{1,9})(?=[.)](?:[ \t]|$))", re.MULTILINE)
_RECUO = re.compile(r"^[ \t]", re.MULTILINE)


def _aparado(texto: str) -> str:
    """Sem o que o markdown do Chatwoot tira de todo jeito, e que ninguém vê."""
    return _FIM_DE_LINHA.sub("\n", texto).lstrip("\n").rstrip(" \t\n")


def _sem_marcacao(texto: str) -> str:
    """O texto escrito de modo que o markdown do Chatwoot o devolva igual.

    O Chatwoot lê toda resposta como markdown antes de mandá-la ao WhatsApp: ``1.``, ``3.``,
    ``4.`` chegariam como ``1.``, ``2.``, ``3.``, o cliente responderia pelo número errado, e de
    um link com texto sobraria só o endereço. Aqui cada sinal de marcação leva a barra do
    CommonMark, que a leitura retira. Espaço no fim da linha se perde; ele não aparece.
    """
    texto = _MARCACAO.sub(lambda sinal: "\\" + sinal[0], _aparado(texto))
    texto = _MARCACAO_NO_INICIO.sub(r"\\", texto)
    texto = _ITEM_NUMERADO.sub(r"\1\\", texto)
    return _RECUO.sub(lambda recuo: f"&#{ord(recuo[0])};", texto)


def _inteiro(digitos: str) -> int | None:
    """``None`` para número que não é id nem hora. O Python recusa inteiro com milhares de dígitos,
    e um só, num formulário de cliente, deixaria a lista da caixa ilegível."""
    return int(digitos) if len(digitos) < 20 else None


def tamanho_entregue(texto: str) -> int:
    """Quantos caracteres o WhatsApp recebe, com emoji valendo dois, como o painel conta."""
    return sum(2 if ord(sinal) > 0xFFFF else 1 for sinal in _sem_template(_aparado(texto)))


def conferir_endereco(base_url: str) -> str:
    """O próprio endereço, ou ``ValueError`` que não o repete: ele pode trazer uma senha."""
    parsed = None
    # Senha com ``/`` ou ``#`` engana o ``urlsplit``, e o erro dele repete o endereço: por isso a
    # recusa é pelos sinais, no texto inteiro, e sai fora do ``suppress``.
    if re.fullmatch(r"[!-~]+", base_url) and not re.search(r"[@?#]", base_url):
        with suppress(ValueError):
            parsed = urlsplit(base_url)
    if parsed is None or not parsed.hostname:
        raise ValueError("configuração inválida do cliente Chatwoot")
    loopback_literal = False
    with suppress(ValueError):
        loopback_literal = ipaddress.ip_address(parsed.hostname).is_loopback
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback_literal):
        raise ValueError("Chatwoot exige HTTPS fora de loopback")
    return base_url


@dataclass(slots=True)
class _RespostaBuffer:
    status: int
    body: bytes

    def read(self) -> bytes:
        return self.body


class ChatwootClient:
    def __init__(
        self,
        base_url: str,
        account_id: str,
        token: str,
        *,
        timeout: float = 5.0,
        abrir: AbrirURL | None = None,
    ) -> None:
        conferir_endereco(base_url)
        # Quebra de linha colada no token impede todo pedido e parece queda de rede.
        if not re.fullmatch(r"[!-~]+", token):
            raise ValueError("configuração inválida do cliente Chatwoot")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout Chatwoot inválido")
        self._base = base_url.rstrip("/")
        self._account = urllib.parse.quote(account_id, safe="")
        self._token = token
        self._timeout = timeout
        self._abrir = abrir or self._abrir_url

    @staticmethod
    def _abrir_url(request: urllib.request.Request, timeout: float) -> RespostaHTTP:
        async def enviar() -> _RespostaBuffer:
            # O deadline cobre conexão, envio e leitura do corpo. O valor maior que `total`
            # impede que aiohttp arredonde o vencimento para o segundo seguinte.
            limite = aiohttp.ClientTimeout(total=timeout, ceil_threshold=timeout + 1)
            async with (
                aiohttp.TCPConnector(resolver=aiohttp.AsyncResolver()) as connector,
                aiohttp.ClientSession(
                    timeout=limite, connector=connector, trust_env=False
                ) as session,
                session.request(
                    request.get_method(),
                    request.full_url,
                    data=request.data,
                    headers=dict(request.header_items()),
                    allow_redirects=False,
                ) as response,
            ):
                if not 200 <= response.status < 300:
                    return _RespostaBuffer(response.status, b"")
                partes: list[bytes] = []
                tamanho = 0
                async for parte in response.content.iter_chunked(64 * 1024):
                    partes.append(parte)
                    tamanho += len(parte)
                    if tamanho > MAX_RESPOSTA_BYTES:
                        break  # ``_request`` a recusa pelo tamanho, com o status
                return _RespostaBuffer(response.status, b"".join(partes))

        def executar() -> _RespostaBuffer:
            # Exceções do cliente podem carregar URL, conteúdo pessoal e o cabeçalho do token. A
            # nossa sai fora do ``except`` para não as levar em ``__context__``; falha de rede
            # fica sem detalhes.
            with suppress(Exception):
                return asyncio.run(enviar())
            raise ErroChatwoot(None)

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return executar()

        # A porta é síncrona. Se for chamada por um loop ativo, termine toda a operação
        # numa thread própria antes de devolver controle; nunca deixe POST em segundo plano.
        resultado: list[_RespostaBuffer] = []
        falha: list[BaseException] = []

        def na_thread() -> None:
            try:
                resultado.append(executar())
            except BaseException as erro:
                falha.append(erro)

        thread = Thread(target=na_thread, name="chatwoot-http")
        thread.start()
        thread.join()
        if falha:
            raise falha[0]
        return resultado[0]

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
        prazo: float | None = None,
        formato: type[dict[str, Any]] | type[list[Any]] = dict,
    ) -> Any:
        """``prazo`` é o que resta do limite de quem chama; vale o menor entre ele e ``timeout``."""
        limite = self._timeout if prazo is None else min(self._timeout, prazo)
        if limite <= 0:  # no aiohttp, zero desliga o limite
            raise ErroChatwoot(None)
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        request = urllib.request.Request(
            f"{self._base}{path}",
            data=body,
            method=method,
            headers={
                "api_access_token": self._token,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        # Os erros saem fora dos ``except``: ``from None`` esconde a exceção original, mas a deixa
        # em ``__context__``, e a de um corpo ilegível carrega o próprio corpo (texto, telefone).
        status: int | None = None
        raw = b""
        try:
            response = self._abrir(request, limite)
            try:
                status = response.status
                raw = response.read() if 200 <= status < 300 else b""
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except urllib.error.HTTPError as error:
            status = error.code
            with suppress(Exception):
                error.close()
        except (TimeoutError, OSError, urllib.error.URLError):
            status = None
        if status is None or not 200 <= status < 300:
            raise ErroChatwoot(status, definitiva=status in {400, 401, 403, 404, 422})
        if len(raw) > MAX_RESPOSTA_BYTES:
            raise ErroChatwoot(status)
        parsed_body: Any = None
        with suppress(ValueError, RecursionError):  # JSON quebrado ou fundo demais, UTF-8 inválido
            parsed_body = json.loads(raw, parse_int=_inteiro) if raw else {}
        if not isinstance(parsed_body, formato):
            raise ErroChatwoot(status)
        return parsed_body

    def obter_caixa(self, inbox_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        """A caixa de entrada, se o usuário do token tem acesso a ela; senão o Chatwoot dá erro."""
        caixa = urllib.parse.quote(inbox_id, safe="")
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/inboxes/{caixa}", prazo=prazo
        )
        return data if isinstance(data, dict) else {}

    def obter_perfil(self, *, prazo: float | None = None) -> dict[str, Any]:
        """O usuário do token, que é o do próprio Fizzit (ADR-110). A resposta traz o token: não a
        guarde nem a repita."""
        data = self._request("GET", "/api/v1/profile", prazo=prazo)
        return data if isinstance(data, dict) else {}

    def listar_pessoas(self, *, prazo: float | None = None) -> list[Any]:
        """As pessoas da conta: agentes e administradores."""
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/agents", prazo=prazo, formato=list
        )
        return data if isinstance(data, list) else []

    def listar_robos(self, *, prazo: float | None = None) -> list[Any]:
        """Os robôs de atendimento (``AgentBot``) que a conta usa."""
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/agent_bots", prazo=prazo, formato=list
        )
        return data if isinstance(data, list) else []

    def listar_conversas(
        self, inbox_id: str, *, ordem: str, pagina: int, prazo: float | None = None
    ) -> dict[str, Any]:
        """Uma página de conversas da caixa, em qualquer situação (sem ``status=all`` viriam só as
        abertas)."""
        query = urllib.parse.urlencode(
            {"inbox_id": inbox_id, "status": "all", "sort_by": ordem, "page": pagina}
        )
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/conversations?{query}", prazo=prazo
        )
        return data if isinstance(data, dict) else {}

    def obter_conversa(self, conversation_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        cid = urllib.parse.quote(conversation_id, safe="")
        data = self._request(
            "GET", f"/api/v1/accounts/{self._account}/conversations/{cid}", prazo=prazo
        )
        return data if isinstance(data, dict) else {}

    def criar_mensagem(
        self, conversation_id: str, content: str, marcador: str, *, prazo: float | None = None
    ) -> dict[str, Any]:
        """Cria a mensagem de saída, que o Chatwoot entrega ao canal.

        O marcador nunca vai em ``source_id``: com ele preenchido, o Chatwoot entende que a
        mensagem já veio do canal, responde 200 e não a entrega ao cliente (issue #194).
        O texto vai sem comando de template (``_sem_template``) e sem marcação
        (``_sem_marcacao``): o cliente recebe o que o servidor escreveu.
        """
        cid = urllib.parse.quote(conversation_id, safe="")
        data = self._request(
            "POST",
            f"/api/v1/accounts/{self._account}/conversations/{cid}/messages",
            {
                "content": _sem_template(_sem_marcacao(content)),
                "message_type": "outgoing",
                "private": False,
                "content_attributes": {CAMPO_DO_MARCADOR: marcador},
            },
            prazo=prazo,
        )
        return data if isinstance(data, dict) else {}

    def listar_mensagens(
        self, conversation_id: str, *, before: int | None = None, prazo: float | None = None
    ) -> dict[str, Any]:
        if before is not None and (type(before) is not int or before <= 0):
            raise ValueError("cursor Chatwoot deve ser um ID inteiro positivo")
        cid = urllib.parse.quote(conversation_id, safe="")
        query = "" if before is None else f"?before={before}"
        data = self._request(
            "GET",
            f"/api/v1/accounts/{self._account}/conversations/{cid}/messages{query}",
            prazo=prazo,
        )
        return data if isinstance(data, dict) else {}

    def criar_nota(
        self,
        conversation_id: str,
        content: str,
        atributos: dict[str, str],
        *,
        prazo: float | None = None,
    ) -> dict[str, Any]:
        """Cria uma nota interna, que o Chatwoot não entrega ao canal. Sempre ``private``.

        Quem chama confere o ``private`` da resposta. O texto leva a mesma proteção de
        ``criar_mensagem``, e ``mention://`` é partido: numa nota, ele notifica o atendente citado
        e o põe na conversa, e o texto pode repetir o que o cliente escreveu.
        """
        cid = urllib.parse.quote(conversation_id, safe="")
        texto = _sem_template(_sem_marcacao(content)).replace("mention://", "mention:\u2060//")
        data = self._request(
            "POST",
            f"/api/v1/accounts/{self._account}/conversations/{cid}/messages",
            {
                "content": texto,
                "message_type": "outgoing",
                "private": True,
                "content_attributes": atributos,
            },
            prazo=prazo,
        )
        return data if isinstance(data, dict) else {}
