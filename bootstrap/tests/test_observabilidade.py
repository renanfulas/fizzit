"""O bootstrap liga SDK e exportador só quando há endpoint configurado (ADR-85).

Dados pessoais fictícios são montados em tempo de execução, nunca como literal.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased
from opentelemetry.trace import Status, StatusCode

from bootstrap.observabilidade import (
    ESCOPO_SUBSTITUTO,
    NOME_SUBSTITUTO,
    SERVICO_PADRAO,
    configurar_observabilidade,
    parametros_otlp,
    sanear_span,
    validar_endpoint,
)
from core.observabilidade import api

ENDPOINT = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}
TELEFONE = "55" + "11" + "9" * 5 + "0" * 4
EMAIL = "cliente" + "@" + "example.com"
TEXTO = "quero uma pizza " + "de calabresa"
RAIZ = Path(__file__).resolve().parents[2]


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


# ADR-104: no piloto a amostragem padrão é 100%; nenhum trace é descartado na origem.
def test_amostragem_padrao_e_100_por_cento() -> None:
    provedor = configurar_observabilidade(ENDPOINT, definir_global=False)
    assert provedor is not None
    try:
        assert "1.0" in provedor.sampler.get_description()
    finally:
        provedor.shutdown()


def test_trace_com_erro_e_exportado_com_a_configuracao_padrao() -> None:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(ENDPOINT, exportador=memoria, definir_global=False)
    assert provedor is not None
    tracer = provedor.get_tracer("teste")
    for indice in range(50):
        # 50 traces de erro: com a razão antiga (0,1) a chance de todos passarem é 0,1^50.
        with pytest.raises(RuntimeError), tracer.start_as_current_span(f"turno {indice}"):
            raise RuntimeError("falha de teste")
    provedor.force_flush()
    exportados = memoria.get_finished_spans()
    provedor.shutdown()
    assert len(exportados) == 50
    assert all(s.status.status_code is StatusCode.ERROR for s in exportados)


@pytest.mark.parametrize("razao", ["abc", "1.5", "-0.1", "nan"])
def test_amostragem_invalida_cai_no_padrao_sem_quebrar(razao: str) -> None:
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": razao}, definir_global=False
    )
    assert provedor is not None
    try:
        assert "1.0" in provedor.sampler.get_description()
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


# A4: a sonda do revisor, com span cru do SDK; nada pessoal pode sair no span exportado.
def test_saneador_limpa_span_cru_antes_do_exportador() -> None:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "1"}, exportador=memoria, definir_global=False
    )
    assert provedor is not None
    tracer = provedor.get_tracer("terceiro")
    with tracer.start_as_current_span(
        "turno " + TELEFONE, record_exception=False, set_status_on_exception=False
    ) as span:
        span.set_attribute("telefone", TELEFONE)
        span.set_attribute("fizzit.motivo", "a" + TELEFONE)
        span.set_attribute("fizzit.canal", "whatsapp")
        span.record_exception(ValueError("falha com " + EMAIL))
        span.add_event(TEXTO)
        span.add_event("pedido.recebido", {"texto": TEXTO, "fizzit.itens": 2})
        span.update_name("cliente " + EMAIL)
        span.set_status(Status(StatusCode.ERROR, "falha com " + EMAIL))
    provedor.force_flush()
    (exportado,) = memoria.get_finished_spans()
    provedor.shutdown()

    assert exportado.name == NOME_SUBSTITUTO
    assert dict(exportado.attributes or {}) == {
        "fizzit.motivo": api.MASCARA,
        "fizzit.canal": "whatsapp",
    }
    assert [e.name for e in exportado.events] == ["pedido.recebido"]
    assert dict(exportado.events[0].attributes or {}) == {"fizzit.itens": 2}
    assert exportado.status.status_code is StatusCode.ERROR
    assert exportado.status.description is None
    json = exportado.to_json()
    for proibido in (TELEFONE, EMAIL, "example.com", TEXTO, "calabresa", "telefone"):
        assert proibido not in json


def test_span_do_core_passa_pelo_saneador_sem_perder_o_que_e_permitido() -> None:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "1"}, exportador=memoria, definir_global=False
    )
    assert provedor is not None
    with api.iniciar_span("turno", {"fizzit.canal": "whatsapp"}, provedor=provedor) as span:
        span.definir_atributo("fizzit.itens", 3)
    provedor.force_flush()
    (exportado,) = memoria.get_finished_spans()
    provedor.shutdown()
    assert exportado.name == "turno"
    assert dict(exportado.attributes or {}) == {"fizzit.canal": "whatsapp", "fizzit.itens": 3}


# B-1: o escopo de instrumentação de terceiros sai só com nome e versão validados.
def _exportar_com_tracer(nome: str, versao: str | None, **extras: object) -> InMemorySpanExporter:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "1"}, exportador=memoria, definir_global=False
    )
    assert provedor is not None
    tracer = provedor.get_tracer(nome, versao, **extras)  # type: ignore[arg-type]
    with tracer.start_as_current_span("x"):
        pass
    provedor.force_flush()
    provedor.shutdown()
    return memoria


def test_escopo_de_terceiro_sai_sem_schema_url_nem_atributos() -> None:
    schema = "https://exemplo/" + EMAIL
    memoria = _exportar_com_tracer(
        "lib.terceiro", "1.0", schema_url=schema, attributes={"telefone": TELEFONE}
    )
    (exportado,) = memoria.get_finished_spans()
    escopo = exportado.instrumentation_scope
    assert escopo is not None
    assert (escopo.name, escopo.version) == ("lib.terceiro", "1.0")
    assert not escopo.schema_url
    assert not dict(escopo.attributes or {})
    payload = encode_spans([exportado]).SerializeToString()
    for proibido in (TELEFONE, EMAIL, "example.com", "exemplo", "telefone"):
        assert proibido.encode() not in payload, proibido
    assert b"lib.terceiro" in payload


@pytest.mark.parametrize(
    ("nome", "versao"),
    [
        ("lib " + EMAIL, "1.0"),
        ("lib." + TELEFONE, "1.0"),
        ("x" * 200, "1.0"),
        ("lib.terceiro", TELEFONE),
        ("lib.terceiro", EMAIL),
    ],
)
def test_escopo_com_dado_pessoal_no_nome_ou_versao_e_trocado(nome: str, versao: str) -> None:
    memoria = _exportar_com_tracer(nome, versao)
    (exportado,) = memoria.get_finished_spans()
    escopo = exportado.instrumentation_scope
    assert escopo is not None
    assert escopo.name in ("lib.terceiro", ESCOPO_SUBSTITUTO)
    payload = encode_spans([exportado]).SerializeToString()
    for proibido in (TELEFONE, EMAIL, "example.com"):
        assert proibido.encode() not in payload, proibido


def test_escopo_do_core_sai_com_o_nome_do_instrumento() -> None:
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_TRACES_SAMPLER_ARG": "1"}, exportador=memoria, definir_global=False
    )
    assert provedor is not None
    with api.iniciar_span("turno", provedor=provedor):
        pass
    provedor.force_flush()
    provedor.shutdown()
    (exportado,) = memoria.get_finished_spans()
    assert exportado.instrumentation_scope is not None
    assert exportado.instrumentation_scope.name == api.NOME_DO_INSTRUMENTO


# M1: só https fora de host local; parâmetros do mesmo mapping.
@pytest.mark.parametrize(
    "ambiente",
    [
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://coletor.example.com:4318"},
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost.example.com:4318"},
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "ftp://localhost:4318"},
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "localhost:4318"},
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://"},
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "https://coletor.example.com",
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://coletor.example.com/v1/traces",
        },
    ],
)
def test_endpoint_sem_https_fora_de_host_local_falha_na_partida(
    ambiente: dict[str, str],
) -> None:
    with pytest.raises(ValueError, match="https"):
        configurar_observabilidade(ambiente, definir_global=False)


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://coletor.example.com",
        "http://localhost:4318",
        "http://127.0.0.1:4318",
        "http://[::1]:4318",
    ],
)
def test_endpoint_https_ou_local_e_aceito(endpoint: str) -> None:
    provedor = configurar_observabilidade(
        {"OTEL_EXPORTER_OTLP_ENDPOINT": endpoint}, definir_global=False
    )
    assert provedor is not None
    provedor.shutdown()


# Segunda revisão, item 4: credencial na URL (fora do cofre, ADR-45) e caractere de controle ou
# espaço, que o `urlsplit` remove em silêncio, são recusados antes de interpretar a URL.
def _endpoints_recusados() -> list[str]:
    senha = "troque" + "-aqui"
    return [
        "https://usuario:" + senha + "@coletor.example.com",
        "https://usuario" + "@" + "coletor.example.com",
        "https://:" + senha + "@coletor.example.com",
        "https://@coletor.example.com",
        "http://usuario:" + senha + "@localhost:4318",
        "http://localhost:4318\n.evil.example.com",
        "http://localhost:4318\r.evil.example.com",
        "http://localhost:4318\t.evil.example.com",
        "http://local\nhost:4318",
        "https://coletor.example.com/v1 /traces",
        "https://coletor.example.com/\x00",
        "https://coletor.example.com/\x7f",
        "https://coletor.example.com/\u200bv1",
        "https://coletor.example.com/\u00a0v1",
        "https://coletor.example.com/\u2028v1",
        "http://localhost:abc",
    ]


@pytest.mark.parametrize(
    "variavel", ["OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"]
)
@pytest.mark.parametrize("indice", range(len(_endpoints_recusados())))
def test_endpoint_com_credencial_ou_caractere_de_controle_falha_sem_ecoar(
    variavel: str, indice: int
) -> None:
    url = _endpoints_recusados()[indice]
    ambiente = {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://coletor.example.com", variavel: url}
    with pytest.raises(ValueError) as erro:
        configurar_observabilidade(ambiente, definir_global=False)
    mensagem = str(erro.value)
    assert variavel in mensagem
    for trecho in ("troque", "usuario", "evil", "abc", "coletor"):
        assert trecho not in mensagem, trecho


def test_validar_endpoint_recusa_credencial_e_controle_diretamente() -> None:
    for url in _endpoints_recusados():
        with pytest.raises(ValueError):
            validar_endpoint("X", url)


# Segunda revisão, item 3: o resource é montado explícito, sem detectores nem ambiente, e saneado.
def test_resource_ignora_ambiente_e_detectores(monkeypatch: pytest.MonkeyPatch) -> None:
    pessoal = "cliente.telefone=" + TELEFONE + ",cliente.email=" + EMAIL
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", pessoal)
    monkeypatch.setenv("OTEL_EXPERIMENTAL_RESOURCE_DETECTORS", "process,os,host")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "cliente-" + TELEFONE)
    memoria = InMemorySpanExporter()
    provedor = configurar_observabilidade(
        {
            **ENDPOINT,
            "OTEL_TRACES_SAMPLER_ARG": "1",
            "OTEL_RESOURCE_ATTRIBUTES": pessoal,
            "OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "process,os,host",
        },
        exportador=memoria,
        definir_global=False,
    )
    assert provedor is not None
    assert dict(provedor.resource.attributes) == {"service.name": SERVICO_PADRAO}
    with provedor.get_tracer("teste").start_as_current_span("x"):
        pass
    provedor.force_flush()
    provedor.shutdown()
    (exportado,) = memoria.get_finished_spans()
    assert dict(exportado.resource.attributes) == {"service.name": SERVICO_PADRAO}
    payload = encode_spans([exportado]).SerializeToString()
    for proibido in (TELEFONE, EMAIL, "example.com", "telefone", "process.", "command_line"):
        assert proibido.encode() not in payload, proibido


@pytest.mark.parametrize(
    "servico", ["cliente-" + TELEFONE, EMAIL, "Maria" + " Souza", "x" * 80, "servico\n"]
)
def test_nome_de_servico_fora_do_formato_cai_no_padrao(servico: str) -> None:
    provedor = configurar_observabilidade(
        {**ENDPOINT, "OTEL_SERVICE_NAME": servico}, definir_global=False
    )
    assert provedor is not None
    try:
        assert dict(provedor.resource.attributes) == {"service.name": SERVICO_PADRAO}
    finally:
        provedor.shutdown()


def test_saneador_troca_resource_de_span_de_outro_provedor() -> None:
    sujo = Resource(
        {
            "service.name": "fizzit",
            "process.command_line": "app --dsn postgres://u:" + "troque" + "-aqui@localhost/db",
            "cliente.telefone": TELEFONE,
        }
    )
    span = ReadableSpan(name="x", resource=sujo)
    limpo = sanear_span(span)
    assert dict(limpo.resource.attributes) == {"service.name": "fizzit"}
    sem_nome = sanear_span(ReadableSpan(name="x", resource=Resource({"host.name": "maquina"})))
    assert dict(sem_nome.resource.attributes) == {"service.name": SERVICO_PADRAO}


def test_cabecalhos_e_certificado_vem_do_mapping_injetado() -> None:
    parametros = parametros_otlp(
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "https://coletor.example.com/",
            "OTEL_EXPORTER_OTLP_HEADERS": "authorization=Bearer%20troque-aqui,x-tenant=geral",
            "OTEL_EXPORTER_OTLP_CERTIFICATE": "/etc/ssl/ca.pem",
        }
    )
    assert parametros["endpoint"] == "https://coletor.example.com/v1/traces"
    assert parametros["headers"] == {"authorization": "Bearer troque-aqui", "x-tenant": "geral"}
    assert parametros["certificate_file"] == "/etc/ssl/ca.pem"
    especificos = parametros_otlp(
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "https://coletor.example.com",
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://traces.example.com/v1/traces",
            "OTEL_EXPORTER_OTLP_HEADERS": "a=1",
            "OTEL_EXPORTER_OTLP_TRACES_HEADERS": "b=2",
        }
    )
    assert especificos["endpoint"] == "https://traces.example.com/v1/traces"
    assert especificos["headers"] == {"b": "2"}


# B1: em processo separado, para não tocar no provedor global da suíte.
def test_segunda_troca_do_provedor_global_levanta_erro() -> None:
    codigo = textwrap.dedent(
        """
        from opentelemetry import trace
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
        from bootstrap.observabilidade import configurar_observabilidade

        env = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}
        primeiro = configurar_observabilidade(env, exportador=InMemorySpanExporter())
        assert trace.get_tracer_provider() is primeiro
        try:
            configurar_observabilidade(env, exportador=InMemorySpanExporter())
        except RuntimeError:
            assert trace.get_tracer_provider() is primeiro
            print("recusado")
        """
    )
    saida = subprocess.run(
        [sys.executable, "-c", codigo], cwd=RAIZ, capture_output=True, text=True, check=True
    )
    assert saida.stdout.strip() == "recusado"
