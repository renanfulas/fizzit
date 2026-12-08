"""Provedor do SDK com exportador em memória, passado a `iniciar_span` sem tocar no global.

Os testes injetam o provedor por `iniciar_span(..., provedor=...)`; nenhum teste do core troca o
provedor global do OpenTelemetry nem mexe em detalhe interno dele.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@pytest.fixture
def exportador() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def provedor(exportador: InMemorySpanExporter) -> Iterator[TracerProvider]:
    sdk = TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    yield sdk
    sdk.shutdown()
