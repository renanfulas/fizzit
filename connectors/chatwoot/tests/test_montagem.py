"""``build_chatwoot``: as portas da mesma caixa, sem segredo à vista."""

from __future__ import annotations

import urllib.request
from typing import Any

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from connectors.chatwoot import (
    AvisosDoChatwoot,
    ConfiguracaoDoChatwoot,
    LeitorChatwoot,
    NotasDoChatwoot,
    SegredosDoChatwoot,
    TransporteChatwoot,
    build_chatwoot,
)
from connectors.chatwoot.tests.simulado import INICIO, ChatwootSimulado, Resposta, em
from contracts.canal import ChannelTransport, DescricaoDoCanal, Envio, RecusadoPeloProvedor
from contracts.examples.canal import DESCRICAO, ENVIO_TEXTO
from contracts.examples.reconciliacao import CONSULTA
from contracts.leitura import FalhaDeLeitura, LeitorDeConversas
from contracts.reconciliacao import ConsultaDeReconciliacao, ReconciliadorDeEnvio

CONFIGURACAO = {"base_url": "https://chatwoot.example.com", "account_id": "1", "inbox_id": "7"}
SEGREDOS: dict[str, Any] = {
    "token": "token-ficticio",
    "chave_marcador": b"marcador-sintetico-" * 3,
    "segredos_do_aviso": ("segredo-ficticio-0001",),
}


def test_monta_as_portas_do_contrato_sem_mostrar_segredo() -> None:
    segredos = SegredosDoChatwoot.model_validate(SEGREDOS)
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO),
        segredos,
    )
    assert isinstance(canal.transporte, TransporteChatwoot)
    assert isinstance(canal.transporte, ChannelTransport)
    assert isinstance(canal.transporte, ReconciliadorDeEnvio)
    assert isinstance(canal.leitor, LeitorChatwoot)
    assert isinstance(canal.leitor, LeitorDeConversas)
    assert isinstance(canal.avisos, AvisosDoChatwoot)
    assert isinstance(canal.notas, NotasDoChatwoot)
    for visto in (repr(canal), repr(segredos), segredos.model_dump_json()):
        assert not any(s in visto for s in ("token-ficticio", "sintetico-", "segredo-ficticio"))


@pytest.mark.parametrize("verificado", [False, True])
def test_cada_campo_da_configuracao_chega_a_sua_peca(
    monkeypatch: pytest.MonkeyPatch, verificado: bool
) -> None:
    chatwoot, prazos = ChatwootSimulado(), list[float]()
    chatwoot.abrir(1, hora=INICIO)

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        prazos.append(timeout)
        return chatwoot(request, timeout)

    campos = {
        "marcador_verificado": verificado,
        "limite_do_texto": 20,
        "tempo_limite_do_envio": 40.0,
        "tempo_limite_da_leitura": 30.0,
    }
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO | campos),
        SegredosDoChatwoot.model_validate(SEGREDOS),
        abrir=abrir,
    )
    monkeypatch.setattr(canal.transporte, "_relogio", lambda: em(INICIO + 60))
    canal.leitor.listar_em_espera()
    assert 25 < prazos.pop(0) <= 30

    ref = ENVIO_TEXTO["destinatario"]["canal"]
    conversa = {"canal": ref, "id": "1"}
    envio = ENVIO_TEXTO | {
        "destinatario": {"canal": ref, "id_no_canal": str(chatwoot.conversas[1]["contato"]["id"])},
        "conversa": conversa,
        "ultima_entrada_em": em(INICIO),
        "conteudo": {"tipo": "texto", "corpo": "Pedido confirmado."},
    }
    prazos.clear()
    canal.transporte.enviar(Envio.model_validate(envio))
    assert 15 < prazos[0] <= 20
    assert 25 < prazos[1] <= 40
    with pytest.raises(RecusadoPeloProvedor, match="texto-acima-do-limite"):
        canal.transporte.enviar(
            Envio.model_validate(
                envio
                | {
                    "chave_idempotencia": "efeito:texto-longo-0001",
                    "conteudo": {"tipo": "texto", "corpo": "a" * 21},
                }
            )
        )

    consulta = CONSULTA | {
        "canal": ref,
        "chave_idempotencia": ENVIO_TEXTO["chave_idempotencia"],
        "conversa": conversa,
    }
    lido = canal.transporte.reconciliar(ConsultaDeReconciliacao.model_validate(consulta))
    assert lido.situacao == ("efetivado" if verificado else "indeterminado")


@pytest.mark.parametrize(
    "campos",
    [
        {"inbox_id": "caixa"},
        {"inbox_id": "0"},
        {"account_id": "../2"},
        {"tempo_limite_do_envio": 0},
        {"tempo_limite_da_leitura": float("nan")},
        {"token": "token-ficticio"},
        {"limite_do_texto": 0},
        {"limite_do_texto": 5000},
        {"base_url": "http://chatwoot.example.com"},
        {"base_url": "https://usuario:senha-ficticia@localhost"},
        {"base_url": "https://usuario:1/senha-ficticia@localhost"},
        {"base_url": "https://usuario:senha-ficticia@localhost\uff0f"},
        {"base_url": "https://chatwoot.example.com/?token=token-ficticio"},
        {"base_url": "https://chatwoot.example.com/#token-ficticio"},
        {"base_url": "https://"},
        {"base_url": "https://chatwoot.example.com\n"},
    ],
)
def test_configuracao_invalida_e_recusada_sem_eco(campos: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO | campos)
    assert not any(s in str(erro.value) for s in ("token-ficticio", "senha-ficticia"))


@pytest.mark.parametrize("quantos", [0, 3])
def test_segredos_do_aviso_sao_um_ou_dois(quantos: int) -> None:
    segredos = ("segredo-ficticio-0001",) * quantos
    with pytest.raises(ValidationError):
        SegredosDoChatwoot.model_validate(SEGREDOS | {"segredos_do_aviso": segredos})


def test_nome_da_caixa_consulta_so_a_configurada_a_cada_leitura() -> None:
    chamadas: list[tuple[str, str, float]] = []
    nomes = ["Balcão de teste", "  Balcão renomeado  "]

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        chamadas.append((request.get_method(), request.full_url, timeout))
        return Resposta({"id": 8, "name": nomes.pop(0), "outro": "ignorado"})

    configuracao = CONFIGURACAO | {"account_id": "3", "inbox_id": "8", "tempo_limite_da_leitura": 2}
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(configuracao),
        SegredosDoChatwoot.model_validate(SEGREDOS),
        abrir=abrir,
    )
    assert not chamadas
    assert canal.nome_da_caixa() == "Balcão de teste"
    assert canal.nome_da_caixa() == "  Balcão renomeado  "
    assert len(chamadas) == 2
    for metodo, url, prazo in chamadas:
        assert metodo == "GET"
        assert url == "https://chatwoot.example.com/api/v1/accounts/3/inboxes/8"
        assert 0 < prazo <= 2
    assert "Balcão" not in repr(canal)


@pytest.mark.parametrize(
    "corpo",
    [
        {"id": 8, "name": "Caixa alheia"},
        {"name": "Sem id"},
        {"id": 7},
        {"id": 7, "name": None},
        {"id": 7, "name": 42},
        {"id": 7, "name": "  "},
    ],
)
def test_caixa_errada_ou_sem_nome_e_falha_sem_conteudo(corpo: dict[str, object]) -> None:
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO),
        SegredosDoChatwoot.model_validate(SEGREDOS),
        abrir=lambda request, timeout: Resposta(corpo),
    )
    with pytest.raises(FalhaDeLeitura) as erro:
        canal.nome_da_caixa()
    assert erro.value.codigo == "resposta-ilegivel"
    assert not erro.value.definitiva
    assert erro.value.__context__ is erro.value.__cause__ is None
    assert "Caixa alheia" not in repr(erro.value)


@pytest.mark.parametrize(
    ("status", "codigo", "definitiva"),
    [(403, "http-403", True), (503, "http-503", False), (None, "sem-resposta", False)],
)
def test_falha_ao_ler_nome_da_caixa_nao_repete_nem_expoe_resposta(
    status: int | None, codigo: str, definitiva: bool
) -> None:
    chamadas = 0

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        nonlocal chamadas
        chamadas += 1
        if status is None:
            raise TimeoutError("texto reservado")
        return Resposta({"name": "texto reservado"}, status)

    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO),
        SegredosDoChatwoot.model_validate(SEGREDOS),
        abrir=abrir,
    )
    with pytest.raises(FalhaDeLeitura) as erro:
        canal.nome_da_caixa()
    assert chamadas == 1
    assert erro.value.codigo == codigo
    assert erro.value.definitiva is definitiva
    assert erro.value.__context__ is erro.value.__cause__ is None
    assert "texto reservado" not in repr(erro.value)


def test_trace_da_consulta_omite_nome_corpo_e_credencial(monkeypatch: pytest.MonkeyPatch) -> None:
    exportador, sdk = InMemorySpanExporter(), TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    monkeypatch.setattr(trace, "get_tracer", sdk.get_tracer)
    ids = iter(["7", "8"])
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate(DESCRICAO),
        ConfiguracaoDoChatwoot.model_validate(CONFIGURACAO),
        SegredosDoChatwoot.model_validate(SEGREDOS),
        abrir=lambda request, timeout: Resposta({"id": next(ids), "name": "Caixa de teste"}),
    )
    assert canal.nome_da_caixa() == "Caixa de teste"
    with pytest.raises(FalhaDeLeitura):
        canal.nome_da_caixa()
    sucesso, falha = exportador.get_finished_spans()
    assert falha.status.status_code == trace.StatusCode.ERROR
    for span in (sucesso, falha):
        assert span.name == "chatwoot.nome_da_caixa"
        assert not span.events
        assert all(dado not in span.to_json() for dado in ("Caixa de teste", SEGREDOS["token"]))
