"""Aceite da C0.7a: trace pai e filho, atributo sem dado pessoal e nada quebra sem SDK.

Dados pessoais fictícios são montados em tempo de execução, nunca como literal.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from typing import Any

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import NoOpTracerProvider, StatusCode

from core.observabilidade import api

TELEFONE = "55" + "11" + "9" * 5 + "0" * 4
EMAIL = "cliente" + "@" + "example.com"
CPF = ".".join(["111", "222", "333"]) + "-44"


def test_span_filho_compartilha_o_trace_do_pai(
    provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    with (
        api.iniciar_span("turno", provedor=provedor),
        api.iniciar_span("consulta_catalogo", provedor=provedor),
    ):
        pass
    filho, pai = exportador.get_finished_spans()
    assert (pai.name, filho.name) == ("turno", "consulta_catalogo")
    assert filho.context is not None and pai.context is not None
    assert filho.context.trace_id == pai.context.trace_id
    assert filho.parent is not None and filho.parent.span_id == pai.context.span_id
    assert pai.parent is None


def test_id_de_correlacao_e_o_trace_id_do_span_atual(
    provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    assert api.id_correlacao_atual() is None
    with api.iniciar_span("turno", provedor=provedor):
        correlacao = api.id_correlacao_atual()
    (span,) = exportador.get_finished_spans()
    assert span.context is not None
    assert correlacao == format(span.context.trace_id, "032x")


# A1: lista de permissão. Chaves de dado pessoal, credencial e texto livre achadas pela sonda.
CHAVES_RECUSADAS = [
    "telefone", "cliente.nome", "endereco_entrega", "email", "mensagem", "customer_phone",
    "to", "from", "customer", "cliente", "contato", "recipient", "destinatario", "sender",
    "username", "fullname", "bairro", "cidade", "zip", "documento", "rg", "nascimento", "saude",
    "alergia", "caption", "observacao", "descricao", "pergunta", "query", "args", "input",
    "output", "payload", "raw", "msg", "messages", "ip", "user_agent", "latitude", "geo", "token",
    "access_token", "authorization", "secret", "senha", "password", "cookie", "api_key",
    "chave_pix", "wa_id", "clientecpf", "fizzit.cliente", "fizzit.telefone", "fizzit.texto",
    "fizzit.origem", "fizzit.contato", "fizzit.doc", "Fizzit.Canal", "fizzit.canal ", "",
]  # fmt: skip


@pytest.mark.parametrize("chave", CHAVES_RECUSADAS)
def test_chave_fora_da_lista_de_permissao_e_descartada(chave: str) -> None:
    for valor in ("abc", 1, True, 0.5, TELEFONE):
        assert api.sanitizar_atributos({chave: valor}) == {}


def test_lista_de_permissao_e_fechada_e_registrada() -> None:
    for chave in api.CHAVES_PERMITIDAS:
        assert chave.startswith(("fizzit.", "error.", "http.", "gen_ai.")), chave
    assert not set(api.CHAVES_PERMITIDAS) & set(CHAVES_RECUSADAS)


def test_so_atributos_permitidos_chegam_ao_span(
    provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    atributos: dict[str, object] = {chave: "abc" for chave in CHAVES_RECUSADAS}
    atributos |= {"fizzit.canal": "whatsapp", "fizzit.itens": 3}
    with api.iniciar_span("turno", atributos, provedor=provedor) as span:
        api.definir_atributo(span, "customer_phone", TELEFONE)
        span.definir_atributo("fizzit.etapa", "proposta")
    (span_final,) = exportador.get_finished_spans()
    assert dict(span_final.attributes or {}) == {
        "fizzit.canal": "whatsapp",
        "fizzit.itens": 3,
        "fizzit.etapa": "proposta",
    }


# A1 e A3: valor de chave permitida em formato restrito; texto livre e dado pessoal não passam.
def _valores_pessoais() -> list[str]:
    return [
        TELEFONE,
        "+" + "55 (11) " + "9" * 4 + "1-" + "0" * 4,
        "9" * 5 + "-" + "0" * 4,  # telefone sem DDD
        CPF,
        "".join(["11", ".", "222", ".", "333", "/", "0001", "-", "81"]),  # CNPJ
        "11" + "222" + "333" + "0001" + "81",
        "01001" + "-" + "000",  # CEP
        "12.345.678" + "-9",  # RG
        "12_345_678",
        EMAIL,
        "cliente " + "@" + "example.com",
        "Rua Exemplo, 1",
        "Cliente Teste",
        "quero uma pizza de calabresa",
        "a" + TELEFONE,
        "x" * 70,  # acima do limite de qualquer formato
    ]


@pytest.mark.parametrize(
    "chave", ["fizzit.motivo", "fizzit.pedido_id", "fizzit.tenant", "http.route"]
)
@pytest.mark.parametrize("indice", range(len(_valores_pessoais())))
def test_valor_pessoal_em_chave_permitida_nao_sai_cru(chave: str, indice: int) -> None:
    valor = _valores_pessoais()[indice]
    resultado = api.sanitizar_atributos({chave: valor})
    assert resultado in ({}, {chave: api.MASCARA}), (chave, valor, resultado)


@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("fizzit.motivo", "a" + TELEFONE),
        ("fizzit.pedido_id", TELEFONE),
        ("fizzit.pedido_id", "ped_" + "1" * 8),
        ("http.route", "/pedidos/" + "1" * 9),
    ],
)
def test_mascara_e_defesa_em_profundidade(chave: str, valor: str) -> None:
    assert api.sanitizar_atributos({chave: valor}) == {chave: api.MASCARA}


@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("fizzit.canal", "whatsapp"),
        ("fizzit.etapa", "proposta.revisao-2"),
        ("fizzit.etapa", "fechamento"),
        ("fizzit.tenant", "empresa-xxxx"),
        ("fizzit.pedido_id", "ped_01hgw2xk7q"),
        ("http.route", "/webhooks/{canal}"),
        ("http.request.method", "POST"),
        ("http.response.status_code", 100),
        ("http.response.status_code", 200),
        ("http.response.status_code", 599),
        ("error.type", "ValueError"),
        ("gen_ai.request.model", "claude-opus-5-5"),
        ("gen_ai.request.model", "claude-sonnet-4-5-20250929"),
        ("gen_ai.request.model", "claude-3-5-haiku-20241022"),
        ("fizzit.ok", False),
        ("fizzit.itens", 9_999_999),
        ("fizzit.itens", -9_999_999),
        ("fizzit.itens", -3),
        ("fizzit.duracao_ms", 12.5),
        ("fizzit.duracao_ms", 9_999_999.75),
        ("fizzit.duracao_ms", -9_999_999.75),
    ],
)
def test_valor_no_formato_da_chave_passa(chave: str, valor: object) -> None:
    assert api.sanitizar_atributos({chave: valor}) == {chave: valor}


def _uuid7() -> uuid.UUID:
    ms = time.time_ns() // 1_000_000
    bits = (ms << 80) | random.getrandbits(80)
    bits = (bits & ~(0xF << 76)) | (0x7 << 76)
    bits = (bits & ~(0x3 << 62)) | (0x2 << 62)
    return uuid.UUID(int=bits)


def test_uuid_valido_em_chave_de_id_nunca_e_mascarado() -> None:
    for _ in range(2000):
        for gerado in (uuid.uuid4(), _uuid7()):
            valor = str(gerado)
            assert api.sanitizar_atributos({"fizzit.conversa_id": valor}) == {
                "fizzit.conversa_id": valor
            }


# M-2: data em qualquer chave de texto (id, rota, rótulo) é tratada como possível nascimento.
@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("fizzit.conversa_id", "1990-05-12"),
        ("fizzit.motivo", "nasc-1990-05-12"),
        ("http.route", "/clientes/1990-05-12/pedidos"),
        ("fizzit.pedido_id", "2026-12-08"),
        ("fizzit.pedido_id", "lote_2026-02-28"),
        ("fizzit.etapa", "fechamento.2024-02-29"),
        ("fizzit.estado", "em-1990-05-12"),
        ("fizzit.etapa", "x.19900512"),
        ("gen_ai.operation.name", "chat-1990-05-12"),
    ],
)
def test_data_em_chave_de_texto_nunca_sai_crua(chave: str, valor: str) -> None:
    assert api.sanitizar_atributos({chave: valor}) in ({}, {chave: api.MASCARA})


@pytest.mark.parametrize(
    "valor",
    [
        "2026-13-08",
        "2026-02-30",
        "2026-12-08" + "1",
        "1" + "2026-12-08",
        "2026-12-08_" + "9" * 8,
        "9" * 4 + "-" + "2026-01-15",
        "2026-01-15" + "-" + "9" * 4,
    ],
)
def test_data_valida_ou_invalida_em_chave_de_id_e_mascarada(valor: str) -> None:
    assert api.sanitizar_atributos({"fizzit.pedido_id": valor}) == {"fizzit.pedido_id": api.MASCARA}


# M-2: só o id de modelo aceita data compacta (`-AAAAMMDD` no fim), por regex própria.
@pytest.mark.parametrize(
    "valor",
    [
        "claude-" + TELEFONE,
        "modelo-" + "1990" + "0512",  # data antiga: não é sufixo de versão de modelo
        "claude-" + "2025" + "1399",  # data inválida
        "claude-" + "2025" + "0929" + "-" + "2025" + "0929",
        "modelo-1990-05-12",
        "claude-20250929-extra",
        "claude--20250929",
        EMAIL,
        "Claude-Sonnet",
        "x" * 70,
    ],
)
def test_id_de_modelo_fora_do_formato_nao_sai_cru(valor: str) -> None:
    chave = "gen_ai.request.model"
    assert api.sanitizar_atributos({chave: valor}) in ({}, {chave: api.MASCARA}), valor


def test_data_compacta_so_vale_na_chave_do_modelo() -> None:
    valor = "claude-sonnet-4-5-20250929"
    assert api.sanitizar_atributos({"fizzit.motivo": valor}) == {"fizzit.motivo": api.MASCARA}
    assert api.sanitizar_atributos({"gen_ai.operation.name": valor}) == {
        "gen_ai.operation.name": api.MASCARA
    }


def test_uuid_fora_de_chave_de_id_nao_passa_como_rotulo() -> None:
    valor = str(uuid.uuid4())
    assert api.sanitizar_atributos({"fizzit.motivo": valor}) in ({}, {"fizzit.motivo": api.MASCARA})


# A2 e M-1: números de 8 dígitos ou mais (telefone fixo, CEP, documento) não passam.
def _numeros_pessoais() -> list[object]:
    cep = int("22041" + "001")
    fixo = int("3234" + "5678")
    nove = int("98765" + "4321")
    return [
        int(TELEFONE),
        int("".join(c for c in CPF if c.isdigit())),
        cep,
        fixo,
        nove,
        -fixo,
        10_000_000,
        -10_000_000,
        1_000_000_000,
        True,
        "3",
        float(int(TELEFONE)),
        float(cep),
        cep + 0.5,
        -(fixo + 0.25),
        float("nan"),
        float("inf"),
        1e7,
    ]


@pytest.mark.parametrize("indice", range(len(_numeros_pessoais())))
def test_numero_grande_ou_de_tipo_errado_e_descartado(indice: int) -> None:
    valor = _numeros_pessoais()[indice]
    assert api.sanitizar_atributos({"fizzit.itens": valor}) == {}
    assert api.sanitizar_atributos({"fizzit.duracao_ms": valor}) == {}
    assert api.sanitizar_atributos({"http.response.status_code": valor}) == {}


@pytest.mark.parametrize("valor", [0, 99, 600, 999, 1000, -200, 200.0, "200", False])
def test_status_http_fora_de_100_a_599_e_descartado(valor: object) -> None:
    assert api.sanitizar_atributos({"http.response.status_code": valor}) == {}


def test_valor_que_nao_e_primitivo_e_descartado(
    provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    atributos: dict[str, Any] = {"fizzit.canal": {"a": 1}, "fizzit.etapa": ["x"], "fizzit.ok": True}
    with api.iniciar_span("turno", atributos, provedor=provedor):
        pass
    (span,) = exportador.get_finished_spans()
    assert dict(span.attributes or {}) == {"fizzit.ok": True}


# A4: só o invólucro, com nome validado.
def test_span_seguro_nao_expoe_escrita_crua(provedor: TracerProvider) -> None:
    with api.iniciar_span("turno", provedor=provedor) as span:
        assert isinstance(span, api.SpanSeguro)
        for metodo in (
            "set_attribute", "set_attributes", "record_exception", "add_event", "update_name",
            "set_status", "add_link", "end",
        ):  # fmt: skip
            assert not hasattr(span, metodo), metodo
        assert span.esta_gravando()


@pytest.mark.parametrize(
    "nome",
    ["turno " + TELEFONE, "turno_" + TELEFONE, "Turno", "turno-x", "", "turno/x", "t" * 65, EMAIL],
)
def test_nome_de_span_invalido_e_recusado(
    nome: str, provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    with pytest.raises(ValueError), api.iniciar_span(nome, provedor=provedor):
        pass
    assert exportador.get_finished_spans() == ()


def test_erro_marca_o_span_sem_vazar_a_mensagem(
    provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    with pytest.raises(ValueError), api.iniciar_span("turno", provedor=provedor):
        raise ValueError("falha com " + EMAIL)
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert "example.com" not in (span.status.description or "")
    assert span.events == ()
    assert dict(span.attributes or {})["error.type"] == "ValueError"


# B5
@pytest.mark.parametrize("erro", [GeneratorExit, asyncio.CancelledError])
def test_encerramento_e_cancelamento_nao_marcam_erro(
    erro: type[BaseException], provedor: TracerProvider, exportador: InMemorySpanExporter
) -> None:
    with pytest.raises(erro), api.iniciar_span("turno", provedor=provedor):
        raise erro()
    (span,) = exportador.get_finished_spans()
    assert span.status.status_code is StatusCode.UNSET
    assert "error.type" not in dict(span.attributes or {})


# B2: sem SDK, nada quebra, nem dentro do bloco.
@pytest.mark.parametrize("sem_sdk", [None, NoOpTracerProvider()], ids=["global", "noop"])
def test_sem_sdk_configurado_nada_quebra(sem_sdk: NoOpTracerProvider | None) -> None:
    with api.iniciar_span(
        "turno", {"telefone": TELEFONE, "fizzit.ok": True}, provedor=sem_sdk
    ) as span:
        assert isinstance(span, api.SpanSeguro)
        assert not span.esta_gravando()
        assert api.id_correlacao_atual() is None
        api.definir_atributo(span, "fizzit.etapa", "a")
        span.definir_atributo("fizzit.itens", 2)
        with api.iniciar_span("filho", provedor=sem_sdk) as filho:
            assert api.id_correlacao_atual() is None
            filho.definir_atributo("fizzit.canal", "whatsapp")
    assert api.id_correlacao_atual() is None
    with pytest.raises(RuntimeError), api.iniciar_span("turno", provedor=sem_sdk):
        raise RuntimeError("x")
