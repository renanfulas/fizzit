"""Fixture com exportador em memória ligado ao provedor global do OpenTelemetry."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


def _reiniciar_provedor_global() -> None:
    # O provedor global só aceita uma troca por processo; o teste reinicia o guardião interno.
    trace._TRACER_PROVIDER_SET_ONCE._done = False
    trace._TRACER_PROVIDER = None


@pytest.fixture
def exportador() -> Iterator[InMemorySpanExporter]:
    memoria = InMemorySpanExporter()
    provedor = TracerProvider()
    provedor.add_span_processor(SimpleSpanProcessor(memoria))
    _reiniciar_provedor_global()
    trace.set_tracer_provider(provedor)
    yield memoria
    provedor.shutdown()
    _reiniciar_provedor_global()
