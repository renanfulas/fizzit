"""O bootstrap liga SDK e exportador só quando há endpoint configurado (ADR-85)."""

from __future__ import annotations

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased

from bootstrap.observabilidade import configurar_observabilidade

ENDPOINT = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}


def test_sem_endpoint_o_sdk_fica_desligado() -> None:
    assert configurar_observabilidade({}, definir_global=False) is None
    vazio = {"OTEL_EXPORTER_OTLP_ENDPOINT": "  "}
    assert configurar_observabilidade(vazio, definir_global=False) is None


def test_com_endpoint_liga_sdk_com_servico_e_amostragem() -> None:
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_SERVICE_NAME": "fizzit-teste", "OTEL_TRACES_SAMPLER_ARG": "0.25"},
        definir_global=False,
    )
    assert isinstance(provedor, TracerProvider)
    try:
        assert provedor.resource.attributes["service.name"] == "fizzit-teste"
        assert isinstance(provedor.sampler, ParentBased)
        assert "0.25" in provedor.sampler.get_description()  # type: ignore[no-untyped-call]
    finally:
        provedor.shutdown()


def test_amostragem_invalida_cai_no_padrao_sem_quebrar() -> None:
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "abc"}, definir_global=False
    )
    assert provedor is not None
    try:
        assert "0.1" in provedor.sampler.get_description()
    finally:
        provedor.shutdown()


def test_exportador_injetado_recebe_os_spans() -> None:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "1"}, exportador=memoria, definir_global=False
    )
    assert provedor is not None
    with provedor.get_tracer("teste").start_as_current_span("x"):
        pass
    provedor.force_flush()
    assert [s.name for s in memoria.get_finished_spans()] == ["x"]
    provedor.shutdown()
