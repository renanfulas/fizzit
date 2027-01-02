"""HTTP da Payments API, sem log, sem retry e sem exceção que carregue pedido ou resposta.

Cada chamada abre um span e leva o `traceparent` dele (ADR-85): é o id de correlação da operação.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from threading import Lock, Thread
from typing import Any
from urllib.parse import urlencode

import aiohttp
from opentelemetry import trace
from opentelemetry.trace import StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic import SecretStr

BASE = "https://api.mercadopago.com"
"""Fixa: endereço configurável mandaria a credencial a outro servidor."""

MAX_RESPOSTA_BYTES = 4 * 1_048_576

_ID_NO_CAMINHO = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PAGAMENTO = "/v1/payments/{id}"
_ESTORNOS = "/v1/payments/{id}/refunds"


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
    """Prazo total de uma operação, repartido entre chamadas e com teto por chamada opcional."""

    def __init__(self, segundos: float, *, limite_por_chamada: float | None = None) -> None:
        self._fim = time.monotonic() + segundos
        self._limite_por_chamada = limite_por_chamada

    def resta(self) -> float:
        restante = max(0.0, self._fim - time.monotonic())
        if self._limite_por_chamada is not None:
            return min(restante, self._limite_por_chamada)
        return restante


class Disjuntor:
    """Abre depois de ``falhas`` seguidas. Passada a ``pausa``, uma chamada ensaia a volta.

    Só conta falha do provedor: sem resposta, 429 ou 5xx. Recusa e credencial errada são respostas.
    """

    def __init__(
        self, falhas: int, pausa: float, relogio: Callable[[], float] = time.monotonic
    ) -> None:
        self._limite = falhas
        self._pausa = pausa
        self._relogio = relogio
        self._trava = Lock()
        self._seguidas = 0
        self._aberto_ate = 0.0

    def permite(self) -> bool:
        with self._trava:
            if self._seguidas < self._limite:
                return True
            agora = self._relogio()
            if agora < self._aberto_ate:
                return False
            self._aberto_ate = agora + self._pausa  # os outros esperam o resultado deste ensaio
            return True

    def registrar(self, resposta: Resposta | None) -> None:
        falhou = resposta is None or resposta.status == 429 or resposta.status >= 500
        with self._trava:
            self._seguidas = self._seguidas + 1 if falhou else 0
            if self._seguidas >= self._limite:
                self._aberto_ate = self._relogio() + self._pausa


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
    """Chamadas à conta de uma empresa. ``None`` é resposta perdida: pode ter tido efeito.

    Com o disjuntor aberto também é ``None``, sem sair à rede: quem chama já trata o pior caso.
    Leitura e escrita têm um disjuntor cada: busca que responde não esconde escrita fora do ar.
    """

    def __init__(
        self, token: SecretStr, abrir: Abrir, *, leitura: Disjuntor, escrita: Disjuntor
    ) -> None:
        self._token = token
        self._abrir = abrir
        self._leitura = leitura
        self._escrita = escrita

    def _pedir(
        self,
        prazo: Prazo,
        operacao: str,
        metodo: str,
        rota: str,
        pagamento: str = "",
        filtro: str = "",
        corpo: bytes | None = None,
        idempotencia: str | None = None,
    ) -> Resposta | None:
        limite = prazo.resta()
        if limite <= 0:  # no aiohttp, zero desliga o limite
            return None
        disjuntor = self._leitura if metodo == "GET" else self._escrita
        cabecalhos = {
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "Accept": "application/json",
        }
        if corpo is not None:
            cabecalhos["Content-Type"] = "application/json"
        if idempotencia is not None:
            cabecalhos["X-Idempotency-Key"] = idempotencia
        url = f"{BASE}{rota.replace('{id}', pagamento)}{filtro}"
        resposta = None
        with trace.get_tracer(__name__).start_as_current_span(
            "mercadopago.http",
            kind=trace.SpanKind.CLIENT,
            attributes={
                "fizzit.provedor": "mercado_pago",
                "fizzit.operacao": operacao,
                "http.request.method": metodo,
                "http.route": rota,  # o modelo da rota, sem o id
            },
        ) as span:
            if not disjuntor.permite():
                span.set_attribute("fizzit.resultado", "erro")
                span.set_attribute("fizzit.motivo", "provedor_indisponivel")
                span.set_status(StatusCode.ERROR)
                return None
            TraceContextTextMapPropagator().inject(cabecalhos)
            cabecalhos.pop("tracestate", None)  # dado de outro fornecedor de trace
            with suppress(Exception):
                resposta = self._abrir(Requisicao(metodo, url, cabecalhos, corpo), limite)
            if resposta is not None:
                span.set_attribute("http.response.status_code", resposta.status)
            if resposta and resposta.ok:
                span.set_attribute("fizzit.resultado", "ok")
            else:
                span.set_attribute("fizzit.resultado", "erro")
                span.set_status(StatusCode.ERROR)
        disjuntor.registrar(resposta)
        return resposta

    def criar(self, prazo: Prazo, corpo: bytes, idempotencia: str) -> Resposta | None:
        return self._pedir(
            prazo, "cobrar", "POST", "/v1/payments", corpo=corpo, idempotencia=idempotencia
        )

    def obter(self, prazo: Prazo, pagamento: str) -> Resposta | None:
        if not _ID_NO_CAMINHO.fullmatch(pagamento):  # ``..`` ou ``/`` mudariam a rota
            return Resposta(404, b"")
        return self._pedir(prazo, "consultar", "GET", _PAGAMENTO, pagamento)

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
        return self._pedir(prazo, "consultar", "GET", "/v1/payments/search", filtro=f"?{filtro}")

    def buscar_periodo(
        self,
        prazo: Prazo,
        *,
        recebedor: str,
        desde: datetime,
        ate: datetime,
        offset: int,
        limite: int,
    ) -> Resposta | None:
        """Uma página da busca por data de criação, na conta recebedora configurada."""
        filtro = urlencode(
            {
                "sort": "date_created",
                "criteria": "asc",
                "range": "date_created",
                "begin_date": desde.astimezone(UTC).isoformat(timespec="milliseconds"),
                "end_date": ate.astimezone(UTC).isoformat(timespec="milliseconds"),
                "collector.id": recebedor,
                "limit": limite,
                "offset": offset,
            }
        )
        return self._pedir(prazo, "listar", "GET", "/v1/payments/search", filtro=f"?{filtro}")

    def cancelar(self, prazo: Prazo, pagamento: str, idempotencia: str) -> Resposta | None:
        return self._pedir(
            prazo,
            "cancelar",
            "PUT",
            _PAGAMENTO,
            pagamento,
            corpo=b'{"status":"cancelled"}',
            idempotencia=idempotencia,
        )

    def listar_estornos(self, prazo: Prazo, pagamento: str) -> Resposta | None:
        if not _ID_NO_CAMINHO.fullmatch(pagamento):
            return Resposta(404, b"")
        return self._pedir(prazo, "consultar", "GET", _ESTORNOS, pagamento)

    def estornar(
        self, prazo: Prazo, pagamento: str, corpo: bytes, idempotencia: str
    ) -> Resposta | None:
        return self._pedir(
            prazo, "estornar", "POST", _ESTORNOS, pagamento, corpo=corpo, idempotencia=idempotencia
        )
