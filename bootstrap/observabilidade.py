"""Liga o SDK do OpenTelemetry, o exportador OTLP e a amostragem (ADR-85).

Só o `bootstrap/` configura o SDK; o core usa apenas a API, por `core.observabilidade`. Sem
`OTEL_EXPORTER_OTLP_ENDPOINT`, nada é ligado e os spans do core viram operações vazias. O Langfuse
está adiado e desligado (ADR-94): nada aqui envia conteúdo de prompt ou resposta.

Defesa em profundidade: todo span passa por `ProcessadorSaneador` antes do exportador, que reaplica
a lista de permissão de atributos do core, troca nome de span fora do padrão, remove eventos
`exception` e a descrição do status, e reconstrói o escopo de instrumentação só com nome e versão
validados (sem `schema_url` nem atributos do escopo) e o resource só com `service.name` validado.
Isso cobre spans abertos por bibliotecas de terceiros, que não passam pelo `SpanSeguro`.

O resource é montado explícito (`Resource({"service.name": ...})`), sem `Resource.create`: não lê
`OTEL_RESOURCE_ATTRIBUTES` nem roda detectores (o detector `process` exporia a linha de comando).
`OTEL_SERVICE_NAME` fora de `[a-z][a-z0-9_.-]` (até 63) ou com cara de dado pessoal vira `fizzit`.

Endpoint OTLP só com `https`, exceto `localhost`, `127.0.0.1` e `::1`; fora disso a partida falha.
Também falha, sem ecoar a URL, endpoint com espaço ou caractere de controle (conferido antes do
`urlsplit`, que os remove em silêncio), com usuário ou senha na URL (segredo só por cabeçalho vindo
do cofre, ADR-45) ou com porta inválida.
Endpoint, cabeçalhos e certificados vêm do mesmo mapping de ambiente (`ambiente`). Limite do
exportador OTLP: ele ainda mescla, por baixo dos cabeçalhos passados aqui, os lidos do `os.environ`
(e o timeout); em produção `ambiente` é o próprio `os.environ`, então não há divergência. A
amostragem é
`ParentBased(TraceIdRatioBased(OTEL_TRACES_SAMPLER_ARG))`, com padrão 1.0 (100%, ADR-104); razão
fora de 0 a 1 ou não numérica cai no padrão, sem erro. `OTEL_TRACES_SAMPLER` é ignorada. Quando o
volume pesar, a amostragem na cauda (guardar erros e turnos com efeito, ADR-85) entra no coletor
OpenTelemetry em `deploy/`, fora deste código.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import (
    Event,
    ReadableSpan,
    Span,
    SpanProcessor,
    TracerProvider,
)
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import Link, Status
from opentelemetry.util.re import parse_env_headers

from core.observabilidade.api import nome_de_span_valido, parece_pessoal, sanitizar_atributos

SERVICO_PADRAO = "fizzit"
# ADR-104: 100% no piloto, para guardar erros e turnos com efeito sem coletor.
AMOSTRAGEM_PADRAO = 1.0
NOME_SUBSTITUTO = "span_saneado"
ESCOPO_SUBSTITUTO = "escopo_saneado"
_NOME_ESCOPO = re.compile(r"[A-Za-z0-9_.\-]{1,128}")
_VERSAO_ESCOPO = re.compile(r"[A-Za-z0-9_.+\-]{1,32}")
_NOME_SERVICO = re.compile(r"[a-z][a-z0-9_.\-]{0,62}")
HOSTS_LOCAIS = frozenset({"localhost", "127.0.0.1", "::1"})


def _amostragem(ambiente: Mapping[str, str]) -> float:
    try:
        razao = float(ambiente.get("OTEL_TRACES_SAMPLER_ARG", ""))
    except ValueError:
        return AMOSTRAGEM_PADRAO
    return razao if 0.0 <= razao <= 1.0 else AMOSTRAGEM_PADRAO


def _tem_controle_ou_espaco(texto: str) -> bool:
    # Categorias Unicode C (controle, formato, privado, não atribuído) e Z (espaços e separadores).
    return any(unicodedata.category(c)[0] in "CZ" for c in texto)


def validar_endpoint(variavel: str, url: str) -> None:
    """Recusa endpoint OTLP inseguro. Não ecoa a URL no erro.

    Antes de interpretar a URL, recusa espaço e caractere de controle ou invisível (o `urlsplit`
    remove `\\n`, `\\r` e `\\t` em silêncio, e `http://localhost:4318\\n.evil.example.com` viraria
    outro host). Depois recusa credencial na URL (usuário ou senha, mesmo vazios: segredo vem do
    cofre por cabeçalho, ADR-45), porta inválida e esquema que não seja `https`, salvo `http` em
    host local.
    """
    if _tem_controle_ou_espaco(url):
        raise ValueError(f"{variavel} tem espaço ou caractere de controle")
    partes = urlsplit(url)
    if partes.username is not None or partes.password is not None or "@" in partes.netloc:
        raise ValueError(f"{variavel} não pode levar credencial na URL; use cabeçalho do cofre")
    try:
        partes.port  # noqa: B018 - só valida; a mensagem original ecoaria a porta
    except ValueError:
        raise ValueError(f"{variavel} tem porta inválida") from None
    local = partes.scheme == "http" and (partes.hostname or "") in HOSTS_LOCAIS
    if not (partes.scheme == "https" and partes.hostname) and not local:
        raise ValueError(f"{variavel} precisa de https (http só em localhost)")


def _primeiro(ambiente: Mapping[str, str], *variaveis: str) -> str | None:
    for variavel in variaveis:
        valor = ambiente.get(variavel, "").strip()
        if valor:
            return valor
    return None


def parametros_otlp(ambiente: Mapping[str, str]) -> dict[str, Any]:
    """Endpoint, cabeçalhos e certificados do exportador, todos do mesmo mapping de ambiente."""
    base = ambiente.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    validar_endpoint("OTEL_EXPORTER_OTLP_ENDPOINT", base)
    especifico = _primeiro(ambiente, "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if especifico is not None:
        validar_endpoint("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", especifico)
    cabecalhos = _primeiro(
        ambiente, "OTEL_EXPORTER_OTLP_TRACES_HEADERS", "OTEL_EXPORTER_OTLP_HEADERS"
    )
    return {
        "endpoint": especifico or f"{base.rstrip('/')}/v1/traces",
        "headers": dict(parse_env_headers(cabecalhos or "", liberal=True)),
        "certificate_file": _primeiro(
            ambiente, "OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE", "OTEL_EXPORTER_OTLP_CERTIFICATE"
        ),
        "client_key_file": _primeiro(
            ambiente, "OTEL_EXPORTER_OTLP_TRACES_CLIENT_KEY", "OTEL_EXPORTER_OTLP_CLIENT_KEY"
        ),
        "client_certificate_file": _primeiro(
            ambiente,
            "OTEL_EXPORTER_OTLP_TRACES_CLIENT_CERTIFICATE",
            "OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE",
        ),
    }


def nome_de_servico(valor: str | None) -> str:
    """`service.name` validado (`[a-z][a-z0-9_.-]`, até 63, sem dado pessoal) ou o padrão."""
    if valor and _NOME_SERVICO.fullmatch(valor) and not parece_pessoal(valor):
        return valor
    return SERVICO_PADRAO


def montar_resource(ambiente: Mapping[str, str]) -> Resource:
    """Resource explícito só com `service.name`.

    Não usa `Resource.create`: ele leria `OTEL_RESOURCE_ATTRIBUTES` e os detectores do
    `os.environ` (o detector `process` exporia a linha de comando, com DSN e senha).
    """
    return Resource({"service.name": nome_de_servico(ambiente.get("OTEL_SERVICE_NAME"))})


def sanear_resource(resource: Resource) -> Resource:
    """Resource novo só com `service.name` validado; outros atributos e `schema_url` não saem."""
    nome = resource.attributes.get("service.name")
    return Resource({"service.name": nome_de_servico(nome if isinstance(nome, str) else None)})


def sanear_escopo(escopo: InstrumentationScope | None) -> InstrumentationScope | None:
    """Escopo novo só com nome e versão validados; `schema_url` e atributos nunca saem."""
    if escopo is None:
        return None
    nome = escopo.name
    if not (_NOME_ESCOPO.fullmatch(nome) and not parece_pessoal(nome)):
        nome = ESCOPO_SUBSTITUTO
    versao = escopo.version
    if versao is not None and not (_VERSAO_ESCOPO.fullmatch(versao) and not parece_pessoal(versao)):
        versao = None
    return InstrumentationScope(nome, versao)


def sanear_span(span: ReadableSpan) -> ReadableSpan:
    """Cópia do span só com o que pode sair: nome válido, atributos permitidos, sem exceção."""
    eventos = tuple(
        Event(evento.name, sanitizar_atributos(evento.attributes or {}), evento.timestamp)
        for evento in span.events
        if evento.name != "exception" and nome_de_span_valido(evento.name)
    )
    links = tuple(
        Link(link.context, sanitizar_atributos(link.attributes or {})) for link in span.links
    )
    return ReadableSpan(
        name=span.name if nome_de_span_valido(span.name) else NOME_SUBSTITUTO,
        context=span.context,
        parent=span.parent,
        resource=sanear_resource(span.resource),
        attributes=sanitizar_atributos(span.attributes or {}),
        events=eventos,
        links=links,
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=sanear_escopo(span.instrumentation_scope),
    )


class ProcessadorSaneador(SpanProcessor):
    """Envolve o processador do exportador e entrega a ele só a cópia saneada de cada span."""

    def __init__(self, interno: SpanProcessor) -> None:
        self._interno = interno

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        self._interno.on_start(span, parent_context=parent_context)

    def on_end(self, span: ReadableSpan) -> None:
        self._interno.on_end(sanear_span(span))

    def shutdown(self) -> None:
        self._interno.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._interno.force_flush(timeout_millis)


def configurar_observabilidade(
    ambiente: Mapping[str, str] | None = None,
    *,
    exportador: SpanExporter | None = None,
    definir_global: bool = True,
) -> TracerProvider | None:
    """Liga o SDK se houver endpoint configurado; devolve o provedor ou `None` se desligado.

    `exportador` substitui o OTLP (testes e diagnóstico). `definir_global=False` devolve o provedor
    sem registrá-lo como global. Endpoint sem https fora de host local levanta `ValueError`; se já
    houver outro provedor global, levanta `RuntimeError` em vez de seguir com spans perdidos.
    """
    env = os.environ if ambiente is None else ambiente
    if not env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip():
        return None
    parametros = parametros_otlp(env)
    provedor = TracerProvider(
        resource=montar_resource(env),
        sampler=ParentBased(TraceIdRatioBased(_amostragem(env))),
    )
    interno: SpanProcessor
    if exportador is None:
        interno = BatchSpanProcessor(OTLPSpanExporter(**parametros))
    else:
        interno = SimpleSpanProcessor(exportador)
    provedor.add_span_processor(ProcessadorSaneador(interno))
    if definir_global:
        trace.set_tracer_provider(provedor)
        if trace.get_tracer_provider() is not provedor:
            provedor.shutdown()
            raise RuntimeError("o provedor global do OpenTelemetry já foi definido")
    return provedor
