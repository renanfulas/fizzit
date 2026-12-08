"""Aceite da C0.7a: trace pai e filho, atributo sem dado pessoal e nada quebra sem SDK."""

from __future__ import annotations

from typing import Any

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from core.observabilidade import api


def test_span_filho_compartilha_o_trace_do_pai(exportador: InMemorySpanExporter) -> None:
    with api.iniciar_span("turno"), api.iniciar_span("consulta_catalogo"):
        pass
    filho, pai = exportador.get_finished_spans()
    assert (pai.name, filho.name) == ("turno", "consulta_catalogo")
    assert filho.context is not None and pai.context is not None
    assert filho.context.trace_id == pai.context.trace_id
    assert filho.parent is not None and filho.parent.span_id == pai.context.span_id
    assert pai.parent is None


def test_id_de_correlacao_e_o_trace_id_do_span_atual(exportador: InMemorySpanExporter) -> None:
    assert api.id_correlacao_atual() is None
    with api.iniciar_span("turno"):
        correlacao = api.id_correlacao_atual()
    (span,) = exportador.get_finished_spans()
    assert span.context is not None
    assert correlacao == format(span.context.trace_id, "032x")


def test_atributo_de_chave_pessoal_e_recusado(exportador: InMemorySpanExporter) -> None:
    with api.iniciar_span(
        "turno",
        {
            "telefone": "5511999990000",
            "cliente.nome": "Cliente Teste",
            "endereco_entrega": "Rua Exemplo, 1",
            "email": "cliente@example.com",
            "mensagem": "quero uma pizza",
            "fizzit.canal": "whatsapp",
            "fizzit.itens": 3,
        },
    ) as span:
        api.definir_atributo(span, "customer_phone", "5511999990000")
        api.definir_atributo(span, "fizzit.etapa", "proposta")
    (span_final,) = exportador.get_finished_spans()
    assert dict(span_final.attributes or {}) == {
        "fizzit.canal": "whatsapp",
        "fizzit.itens": 3,
        "fizzit.etapa": "proposta",
    }


def test_valor_com_dado_pessoal_em_chave_inofensiva_e_mascarado(
    exportador: InMemorySpanExporter,
) -> None:
    with api.iniciar_span(
        "turno",
        {
            "fizzit.origem": "cliente@example.com",
            "fizzit.contato": "+" + "55 (11) " + "9" * 4 + "1-" + "0" * 4,
            "fizzit.doc": ".".join(["111", "222", "333-44"]),
            "fizzit.motivo": "estoque",
        },
    ):
        pass
    (span,) = exportador.get_finished_spans()
    attrs = dict(span.attributes or {})
    assert attrs["fizzit.origem"] == api.MASCARA
    assert attrs["fizzit.contato"] == api.MASCARA
    assert attrs["fizzit.doc"] == api.MASCARA
    assert attrs["fizzit.motivo"] == "estoque"


def test_valor_que_nao_e_primitivo_e_descartado(exportador: InMemorySpanExporter) -> None:
    atributos: dict[str, Any] = {"fizzit.obj": {"a": 1}, "fizzit.ok": True}
    with api.iniciar_span("turno", atributos):
        pass
    (span,) = exportador.get_finished_spans()
    assert dict(span.attributes or {}) == {"fizzit.ok": True}


def test_erro_marca_o_span_sem_vazar_a_mensagem(exportador: InMemorySpanExporter) -> None:
    with pytest.raises(ValueError), api.iniciar_span("turno"):
        raise ValueError("falha com cliente@example.com")
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert "example.com" not in (span.status.description or "")
    assert span.events == ()
    assert dict(span.attributes or {})["error.type"] == "ValueError"


def test_sem_sdk_configurado_nada_quebra() -> None:
    # Sem provedor do SDK, a API do OpenTelemetry devolve spans que não gravam nada.
    with api.iniciar_span("turno", {"telefone": "x", "fizzit.ok": 1}) as span:
        api.definir_atributo(span, "fizzit.etapa", "a")
        with api.iniciar_span("filho"):
            pass
    assert api.id_correlacao_atual() is None
