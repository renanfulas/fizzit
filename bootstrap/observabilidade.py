"""Liga o SDK do OpenTelemetry, o exportador OTLP e a amostragem (ADR-85).

Só o `bootstrap/` configura o SDK; o core usa apenas a API, por `core.observabilidade`. Sem
`OTEL_EXPORTER_OTLP_ENDPOINT`, nada é ligado e os spans do core viram operações vazias. O Langfuse
está adiado e desligado (ADR-94): nada aqui envia conteúdo de prompt ou resposta.

Defesa em profundidade: todo span passa por `ProcessadorSaneador` antes do exportador, que reaplica
a lista de permissão de atributos do core, troca nome de span fora do padrão, remove eventos
`exception` e a descrição do status, e reconstrói o escopo de instrumentação só com nome e versão
validados (sem `schema_url` nem atributos do escopo). Isso cobre spans abertos por bibliotecas de
terceiros, que não passam pelo `SpanSeguro`.

Endpoint OTLP só com `https`, exceto `localhost`, `127.0.0.1` e `::1`; fora disso a partida falha.
Endpoint, cabeçalhos e certificados vêm do mesmo mapping de ambiente (`ambiente`). Limite do
exportador OTLP: ele ainda mescla, por baixo dos cabeçalhos passados aqui, os lidos do `os.environ`
(e o timeout); em produção `ambiente` é o próprio `os.environ`, então não há divergência. A
amostragem é
`ParentBased(TraceIdRatioBased(OTEL_TRACES_SAMPLER_ARG))`; `OTEL_TRACES_SAMPLER` é ignorada. Guardar
sempre erros e turnos com efeito (ADR-85) exige tail sampling no coletor, fora deste código.
"""

from __future__ import annotations

import os
import re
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
AMOSTRAGEM_PADRAO = 0.1
NOME_SUBSTITUTO = "span_saneado"
ESCOPO_SUBSTITUTO = "escopo_saneado"
_NOME_ESCOPO = re.compile(r"[A-Za-z0-9_.\-]{1,128}")
_VERSAO_ESCOPO = re.compile(r"[A-Za-z0-9_.+\-]{1,32}")
HOSTS_LOCAIS = frozenset({"localhost", "127.0.0.1", "::1"})


def _amostragem(ambiente: Mapping[str, str]) -> float:
    try:
        razao = float(ambiente.get("OTEL_TRACES_SAMPLER_ARG", ""))
    except ValueError:
        return AMOSTRAGEM_PADRAO
    return razao if 0.0 <= razao <= 1.0 else AMOSTRAGEM_PADRAO


def validar_endpoint(variavel: str, url: str) -> None:
    """Recusa endpoint OTLP sem `https`, salvo em host local. Não ecoa a URL no erro."""
    partes = urlsplit(url)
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
        resource=span.resource,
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
        resource=Resource.create({"service.name": env.get("OTEL_SERVICE_NAME") or SERVICO_PADRAO}),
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
