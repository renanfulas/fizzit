"""Liga o SDK do OpenTelemetry, o exportador OTLP e a amostragem (ADR-85).

Só o `bootstrap/` configura o SDK; o core usa apenas a API, por `core.observabilidade`. Sem
`OTEL_EXPORTER_OTLP_ENDPOINT`, nada é ligado e os spans do core viram operações vazias. O Langfuse
está adiado e desligado (ADR-94): nada aqui envia conteúdo de prompt ou resposta.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

SERVICO_PADRAO = "fizzit"
AMOSTRAGEM_PADRAO = 0.1


def _amostragem(ambiente: Mapping[str, str]) -> float:
    try:
        razao = float(ambiente.get("OTEL_TRACES_SAMPLER_ARG", ""))
    except ValueError:
        return AMOSTRAGEM_PADRAO
    return razao if 0.0 <= razao <= 1.0 else AMOSTRAGEM_PADRAO


def configurar_observabilidade(
    ambiente: Mapping[str, str] | None = None,
    *,
    exportador: SpanExporter | None = None,
    definir_global: bool = True,
) -> TracerProvider | None:
    """Liga o SDK se houver endpoint configurado; devolve o provedor ou `None` se desligado.

    `exportador` substitui o OTLP (testes e diagnóstico). `definir_global=False` devolve o provedor
    sem registrá-lo como global.
    """
    env = os.environ if ambiente is None else ambiente
    if not env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip():
        return None
    provedor = TracerProvider(
        resource=Resource.create({"service.name": env.get("OTEL_SERVICE_NAME") or SERVICO_PADRAO}),
        sampler=ParentBased(TraceIdRatioBased(_amostragem(env))),
    )
    if exportador is None:
        base = env["OTEL_EXPORTER_OTLP_ENDPOINT"].strip().rstrip("/")
        endpoint = env.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or f"{base}/v1/traces"
        provedor.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    else:
        provedor.add_span_processor(SimpleSpanProcessor(exportador))
    if definir_global:
        trace.set_tracer_provider(provedor)
    return provedor
