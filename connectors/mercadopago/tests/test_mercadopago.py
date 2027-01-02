"""Conector Mercado Pago contra o contrato de pagamento v1, com provedor simulado e sem rede."""

from __future__ import annotations

import http.server
import json
import logging
import re
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic import SecretStr, ValidationError

from connectors.mercadopago import (
    ConfiguracaoDoMercadoPago,
    SegredosDoMercadoPago,
    build_mercadopago,
)
from connectors.mercadopago.cliente import Disjuntor, Prazo, Requisicao, Resposta, abrir_pela_rede
from connectors.mercadopago.leitura import CAMPO_DA_CHAVE, referencia_da_cobranca
from connectors.mercadopago.tests.simulado import AGORA, SEGREDO, TOKEN, CenarioMercadoPago
from contracts.conta import EmpresaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pagamento import (
    EMPRESA_FICTICIA,
    ImplementacaoDePagamento,
    ImplementacaoDoLink,
    casos_de_contrato,
    casos_do_link,
    cobranca_ficticia,
)
from contracts.pagador import Pagador
from contracts.pagamento import (
    Cobranca,
    CobrancaIlegivel,
    EstadoDaCobranca,
    EstadoDoEstorno,
    EstornoPorPessoa,
    PedidoDeCancelamento,
    PedidoDeEstorno,
    PeriodoDeCobrancas,
)
from contracts.provedor import (
    AvisoNaoAutenticado,
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

EMAIL = "cliente@example.com"


@pytest.fixture
def cenario() -> CenarioMercadoPago:
    return CenarioMercadoPago()


def _estorno(cobranca: str, centavos: int, chave: str = "estorno-0001") -> PedidoDeEstorno:
    return PedidoDeEstorno(
        chave=chave,
        empresa=EMPRESA_FICTICIA,
        cobranca=cobranca,
        valor=Money(centavos=centavos, moeda=Moeda.BRL),
        autorizacao=EstornoPorPessoa(pessoa="pessoa-0001"),
    )


def _cancelamento(cobranca: str) -> PedidoDeCancelamento:
    return PedidoDeCancelamento(chave="cancela-0001", empresa=EMPRESA_FICTICIA, cobranca=cobranca)


def _paga(cenario: CenarioMercadoPago) -> str:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.pagar(aberta.id_externo)
    return aberta.id_externo


@pytest.mark.parametrize("caso", casos_de_contrato(), ids=lambda caso: caso.nome)
def test_contrato(caso: CasoDeContrato, cenario: CenarioMercadoPago) -> None:
    implementacao: ImplementacaoDePagamento = cenario
    caso.verificar(caso.executar(implementacao))


@pytest.mark.parametrize("caso", casos_do_link(), ids=lambda caso: caso.nome)
def test_contrato_do_link(caso: CasoDeContrato, cenario: CenarioMercadoPago) -> None:
    implementacao: ImplementacaoDoLink = cenario
    caso.verificar(caso.executar(implementacao))


def test_lista_pagina_todas_as_cobrancas(cenario: CenarioMercadoPago) -> None:
    primeira = cenario.provedor.cobrar(cobranca_ficticia())
    for _ in range(50):
        cenario.duplicar(primeira.id_externo)

    periodo = PeriodoDeCobrancas(
        desde=AGORA - timedelta(seconds=1), ate=AGORA + timedelta(seconds=1)
    )
    itens = cenario.listagem.listar(periodo)
    buscas = [
        parse_qs(urlsplit(pedido.url).query)
        for pedido in cenario.servidor.pedidos
        if "/v1/payments/search?" in pedido.url and "collector.id=" in pedido.url
    ]

    assert len(itens) == 51
    assert [int(busca["offset"][0]) for busca in buscas] == [0, 50]


def test_lista_ignora_venda_por_fora_sem_marcadores_de_origem(cenario: CenarioMercadoPago) -> None:
    criada = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.vender_por_fora(external_reference=None)

    itens = cenario.listagem.listar(
        PeriodoDeCobrancas(desde=AGORA, ate=AGORA + timedelta(seconds=1))
    )

    assert len(itens) == 1
    assert isinstance(itens[0], Cobranca)
    assert itens[0].id_externo == criada.id_externo


def test_lista_nao_expoe_identificadores_de_outra_empresa(cenario: CenarioMercadoPago) -> None:
    propria = cenario.provedor.cobrar(cobranca_ficticia("cobranca-propria-0001"))
    outra_empresa = EmpresaRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="empresa-0001")
    chave_externa = "chave-externa-0001"
    pagamentos_anteriores = set(cenario.servidor.pagamentos)
    cenario.vender_por_fora(external_reference=referencia_da_cobranca(outra_empresa, chave_externa))
    (id_externo,) = set(cenario.servidor.pagamentos) - pagamentos_anteriores
    cenario.servidor.pagamentos[id_externo]["metadata"][CAMPO_DA_CHAVE] = chave_externa

    itens = cenario.listagem.listar(
        PeriodoDeCobrancas(desde=AGORA, ate=AGORA + timedelta(seconds=1))
    )

    ilegiveis = [item for item in itens if isinstance(item, CobrancaIlegivel)]
    assert len(itens) == 2 and len(ilegiveis) == 1
    assert isinstance(itens[0], Cobranca) and itens[0].id_externo == propria.id_externo
    assert ilegiveis[0].id_externo is None
    assert ilegiveis[0].chave is None


def test_lista_rejeita_total_zero_com_resultados(cenario: CenarioMercadoPago) -> None:
    cenario.provedor.cobrar(cobranca_ficticia())
    cenario.servidor.lista_total_zero_com_resultados = True

    with pytest.raises(ConsultaIndisponivel):
        cenario.listagem.listar(PeriodoDeCobrancas(desde=AGORA, ate=AGORA + timedelta(seconds=1)))


def test_lista_marca_404_de_cobranca_com_marcador(
    cenario: CenarioMercadoPago, monkeypatch: pytest.MonkeyPatch
) -> None:
    criada = cenario.provedor.cobrar(cobranca_ficticia())

    def responder_404(_prazo: Prazo, _cobranca: str) -> Resposta:
        return Resposta(404, b"{}")

    monkeypatch.setattr(cenario.listagem._cliente, "obter", responder_404)

    itens = cenario.listagem.listar(
        PeriodoDeCobrancas(desde=AGORA, ate=AGORA + timedelta(seconds=1))
    )

    assert len(itens) == 1
    assert isinstance(itens[0], CobrancaIlegivel)
    assert itens[0].id_externo == criada.id_externo
    assert itens[0].codigo == "origem_ilegivel"


def test_lista_usa_prazo_proprio_com_muitas_releituras(cenario: CenarioMercadoPago) -> None:
    for indice in range(20):
        cenario.provedor.cobrar(cobranca_ficticia(f"lista-lenta-{indice:02d}"))

    limites: list[float] = []

    def abrir_lento(requisicao: Requisicao, limite: float) -> Resposta:
        limites.append(limite)
        if requisicao.metodo == "GET":
            if limite < 0.01:
                raise TimeoutError("limite total da conferência esgotado")
            time.sleep(0.01)
        return cenario.servidor.abrir(requisicao, limite)

    portas = build_mercadopago(
        ConfiguracaoDoMercadoPago(
            empresa=EMPRESA_FICTICIA,
            recebedor="123",
            producao=False,
            tempo_limite=0.1,
            tempo_limite_listagem=5.0,
            falhas_seguidas=100,
            pausa=60.0,
        ),
        SegredosDoMercadoPago(token=SecretStr(TOKEN), segredos_do_aviso=(SecretStr(SEGREDO),)),
        ligada=lambda: True,
        abrir=abrir_lento,
        relogio=lambda: AGORA,
    )

    itens = portas.listagem.listar(
        PeriodoDeCobrancas(desde=AGORA, ate=AGORA + timedelta(seconds=1))
    )

    assert len(itens) == 20
    assert all(isinstance(item, Cobranca) for item in itens)
    assert len(limites) == 21
    assert max(limites) <= 0.1


def test_email_recusado_exige_uma_chave_nova(cenario: CenarioMercadoPago) -> None:
    pedido = cobranca_ficticia()
    cenario.recusar_email()
    with pytest.raises(OperacaoRecusada):
        cenario.provedor.cobrar(pedido)

    corrigido = pedido.model_copy(update={"pagador": Pagador(email="outro@example.com")})
    with pytest.raises(ChaveDeOperacaoReutilizada):
        cenario.provedor.cobrar(corrigido)
    assert cenario.cobrancas_criadas() == 0


# --- chave e referência ----------------------------------------------------------------------


def test_chave_longa_volta_original_em_toda_leitura(cenario: CenarioMercadoPago) -> None:
    chave = "loja.1:" + "a" * 121
    criada = cenario.provedor.cobrar(cobranca_ficticia(chave))
    lida = cenario.consulta.consultar(criada.id_externo)
    localizada = cenario.consulta.consultar_por_chave(chave)
    assert isinstance(lida, Cobranca) and isinstance(localizada, Cobranca)
    assert criada.chave == lida.chave == localizada.chave == chave
    guardada = cenario.servidor.pagamentos[criada.id_externo]["external_reference"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", guardada)


def test_referencia_separa_chaves_e_empresas() -> None:
    outra = EmpresaRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="empresa-0001")
    chaves = ("a" * 127 + "b", "a" * 127 + "c", "a.b", "a:b")
    todas = {referencia_da_cobranca(e, c) for e in (EMPRESA_FICTICIA, outra) for c in chaves}
    assert len(todas) == 8


def test_venda_por_fora_e_ignorada(cenario: CenarioMercadoPago) -> None:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.servidor.pagamentos[aberta.id_externo].update(metadata={}, external_reference="PDV-1")
    assert cenario.consulta.consultar(aberta.id_externo) is None


# --- repetição e resultado desconhecido --------------------------------------------------------


def test_busca_atrasada_nao_autoriza_segunda_cobranca(cenario: CenarioMercadoPago) -> None:
    cenario.servidor.busca_atrasada = True
    cenario.perder_resposta()
    for _ in range(2):
        with pytest.raises(OperacaoDesconhecida):
            cenario.provedor.cobrar(cobranca_ficticia())
    assert len(cenario.servidor.com_efeito()) == 1
    nada = cenario.consulta.consultar_por_chave(cobranca_ficticia().chave)
    assert nada == NaoLocalizado(conclusiva=False)


def test_outro_processo_manda_a_mesma_chave_de_idempotencia(cenario: CenarioMercadoPago) -> None:
    cenario.servidor.busca_atrasada = True
    primeira = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.reiniciar()
    assert cenario.provedor.cobrar(cobranca_ficticia()).id_externo == primeira.id_externo
    assert cenario.cobrancas_criadas() == 1


def test_outro_processo_reconhece_a_chave_com_outro_valor(cenario: CenarioMercadoPago) -> None:
    cenario.provedor.cobrar(cobranca_ficticia())
    cenario.reiniciar()
    with pytest.raises(ChaveDeOperacaoReutilizada):
        cenario.provedor.cobrar(cobranca_ficticia(centavos=1))
    assert len(cenario.servidor.com_efeito()) == 1


def test_sem_leitura_nada_e_enviado(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    enviados = len(cenario.servidor.com_efeito())
    cenario.derrubar_consulta()
    for acao in (
        lambda: cenario.provedor.cobrar(cobranca_ficticia("outra-0001")),
        lambda: cenario.provedor.cancelar(_cancelamento(paga)),
        lambda: cenario.provedor.estornar(_estorno(paga, 1)),
    ):
        with pytest.raises(OperacaoDesconhecida):
            acao()
    assert len(cenario.servidor.com_efeito()) == enviados


@pytest.mark.parametrize(
    "resposta",
    [
        Resposta(500, b""),
        Resposta(429, b""),
        Resposta(302, b""),
        Resposta(400, b"<html>"),
        Resposta(400, b'{"cause":[]}'),
        Resposta(400, b'{"cause":[{"code":2004}]}'),
        Resposta(400, b'{"cause":[{"code":4037},{"code":2001}]}'),
        Resposta(400, b'{"cause":[{"code":4050},{"code":4037}]}'),
        Resposta(201, b"{}"),
        Resposta(201, b"nada"),
    ],
    ids=lambda r: f"{r.status}-{len(r.corpo)}",
)
def test_resposta_sem_prova_e_desconhecida(cenario: CenarioMercadoPago, resposta: Resposta) -> None:
    cenario.servidor.recusa = resposta
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cobrar(cobranca_ficticia())


@pytest.mark.parametrize(
    ("resposta", "codigo", "libera_chave"),
    [
        (Resposta(400, b'{"cause":[{"code":4050}]}'), "email_do_pagador_invalido", False),
        (Resposta(400, b'{"cause":[{"code":"4051"}]}'), "email_do_pagador_invalido", False),
        (Resposta(401, b""), "credencial_recusada_401", True),
    ],
)
def test_recusa_provada_deixa_tentar_de_novo(
    cenario: CenarioMercadoPago, resposta: Resposta, codigo: str, libera_chave: bool
) -> None:
    cenario.servidor.recusa = resposta
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.cobrar(cobranca_ficticia())
    assert recusa.value.codigo == codigo
    if libera_chave:
        assert cenario.provedor.cobrar(cobranca_ficticia()).estado is EstadoDaCobranca.ABERTA
    else:
        with pytest.raises(OperacaoDesconhecida):
            cenario.provedor.cobrar(cobranca_ficticia())


def test_a_hora_da_leitura_e_a_de_antes_da_chamada(
    cenario: CenarioMercadoPago, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Consulta lenta, feita antes do pagamento, não pode parecer mais nova que o aviso dele."""
    agora, abrir = [AGORA - timedelta(minutes=1)], cenario.servidor.abrir

    def demorada(requisicao: Requisicao, limite: float) -> Resposta:
        agora[0] += timedelta(seconds=3)
        return abrir(requisicao, limite)

    monkeypatch.setattr(cenario.provedor._cliente, "_abrir", demorada)
    for parte in (cenario.provedor, cenario.consulta):
        monkeypatch.setattr(parte, "_relogio", lambda: agora[0])
    criada = cenario.provedor.cobrar(cobranca_ficticia())
    assert criada.lida_em == agora[0] - timedelta(seconds=3)
    cenario.pagar(criada.id_externo)
    lida = cenario.consulta.consultar(criada.id_externo)
    assert lida is not None and lida.lida_em == agora[0] - timedelta(seconds=3)
    estorno = cenario.provedor.estornar(_estorno(criada.id_externo, 100))
    assert estorno.lido_em == agora[0] - timedelta(seconds=3)


def test_cobranca_criada_em_outra_conta_nao_e_entregue(cenario: CenarioMercadoPago) -> None:
    cenario.servidor.recebedor = 124
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cobrar(cobranca_ficticia())


# --- desligamento, disjuntor e correlação ------------------------------------------------------


def test_empresa_desligada_nao_cobra_e_o_resto_segue(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    aberta = cenario.provedor.cobrar(cobranca_ficticia("outra-0001"))
    cenario.ligada = False
    enviados = len(cenario.servidor.com_efeito())
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.cobrar(cobranca_ficticia("nova-0001"))
    assert (recusa.value.codigo, recusa.value.definitiva) == ("cobranca_desligada", False)
    assert len(cenario.servidor.com_efeito()) == enviados
    assert cenario.provedor.cobrar(cobranca_ficticia("outra-0001")) == aberta
    cenario.provedor.cancelar(_cancelamento(aberta.id_externo))
    cenario.provedor.estornar(_estorno(paga, 1))
    cenario.ligada = True
    assert cenario.provedor.cobrar(cobranca_ficticia("nova-0001")).chave == "nova-0001"


@pytest.mark.parametrize("defeito", [..., None, 0, "sim", 1], ids=repr)
def test_sem_ler_o_desligamento_nao_cobra(cenario: CenarioMercadoPago, defeito: Any) -> None:
    del cenario.ligada  # `...`: a própria leitura falha
    if defeito is not ...:
        cenario.ligada = defeito
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.cobrar(cobranca_ficticia())
    assert (recusa.value.codigo, recusa.value.definitiva) == ("desligamento_ilegivel", False)
    assert not cenario.servidor.com_efeito()


def test_desligada_depois_de_reiniciar_nao_prova_que_a_chave_nunca_saiu(
    cenario: CenarioMercadoPago,
) -> None:
    """Resposta perdida, processo novo e busca atrasada: a barreira é a outbox, que não reenvia a
    operação desconhecida (ADR-123). Aqui, a chave de idempotência impede a segunda cobrança."""
    cenario.perder_resposta()
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cobrar(cobranca_ficticia())
    cenario.ligada = False
    with pytest.raises(OperacaoDesconhecida):  # no mesmo processo, a chave é lembrada
        cenario.servidor.busca_atrasada = True
        cenario.provedor.cobrar(cobranca_ficticia())
    cenario.reiniciar()
    with pytest.raises(OperacaoRecusada, match="cobranca_desligada"):
        cenario.provedor.cobrar(cobranca_ficticia())
    cenario.ligada = True
    cenario.provedor.cobrar(cobranca_ficticia())
    assert cenario.cobrancas_criadas() == 1


def test_disjuntor_para_de_chamar_o_provedor_fora_do_ar() -> None:
    cenario = CenarioMercadoPago(falhas=2)
    cenario.derrubar_consulta()
    for _ in range(4):
        with pytest.raises(ConsultaIndisponivel):
            cenario.consulta.consultar("123")
    assert len(cenario.servidor.pedidos) == 2
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cobrar(cobranca_ficticia())
    assert len(cenario.servidor.pedidos) == 2


def test_leitura_que_responde_nao_esconde_a_escrita_fora_do_ar() -> None:
    cenario = CenarioMercadoPago(falhas=2)
    cenario.servidor.escrita_fora = True
    for n in range(5):
        with pytest.raises(OperacaoDesconhecida):
            cenario.provedor.cobrar(cobranca_ficticia(f"nova-{n:04d}"))
    assert len(cenario.servidor.com_efeito()) == 2
    assert len(cenario.servidor.pedidos) == 2 + 5  # a busca de cada uma continua


@pytest.mark.parametrize("falha", [None, Resposta(429, b""), Resposta(503, b"")])
def test_disjuntor_ensaia_a_volta_com_uma_chamada(falha: Resposta | None) -> None:
    agora = 0.0
    disjuntor = Disjuntor(2, 10.0, lambda: agora)
    disjuntor.registrar(falha)
    disjuntor.registrar(Resposta(401, b""))  # respondeu: a conta de falhas volta a zero
    disjuntor.registrar(falha)
    assert disjuntor.permite()
    disjuntor.registrar(falha)
    assert not disjuntor.permite()
    agora = 10.0
    assert [disjuntor.permite(), disjuntor.permite()] == [True, False]
    disjuntor.registrar(falha)
    agora = 19.0
    assert not disjuntor.permite()
    agora = 20.0
    assert disjuntor.permite()
    disjuntor.registrar(Resposta(200, b""))
    assert disjuntor.permite() and disjuntor.permite()


def test_chamadas_levam_o_trace_da_operacao_sem_id_no_span(
    cenario: CenarioMercadoPago, monkeypatch: pytest.MonkeyPatch
) -> None:
    exportador, sdk = InMemorySpanExporter(), TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    monkeypatch.setattr(trace, "get_tracer", sdk.get_tracer)
    de_fora = TraceContextTextMapPropagator().extract(
        {"traceparent": f"00-{'1' * 32}-{'2' * 16}-01", "tracestate": "fornecedor=conta-0001"}
    )
    with sdk.get_tracer("teste").start_as_current_span("operacao", de_fora) as operacao:
        aberta = cenario.provedor.cobrar(cobranca_ficticia())
        cenario.consulta.consultar(aberta.id_externo)
    correlacao = format(operacao.get_span_context().trace_id, "032x")
    levados = [pedido.cabecalhos["traceparent"] for pedido in cenario.servidor.pedidos]
    assert len(levados) == 3 and {valor.split("-")[1] for valor in levados} == {correlacao}
    assert not any("tracestate" in pedido.cabecalhos for pedido in cenario.servidor.pedidos)
    chamadas = [span for span in exportador.get_finished_spans() if span.name != "operacao"]
    assert [dict(span.attributes or {}) for span in chamadas][1:] == [
        {
            "fizzit.provedor": "mercado_pago",
            "fizzit.operacao": operacao_feita,
            "http.request.method": metodo,
            "http.route": rota,
            "http.response.status_code": status,
            "fizzit.resultado": "ok",
        }
        for operacao_feita, metodo, rota, status in (
            ("cobrar", "POST", "/v1/payments", 201),
            ("consultar", "GET", "/v1/payments/{id}", 200),
        )
    ]


def test_falha_e_disjuntor_aberto_aparecem_no_span(monkeypatch: pytest.MonkeyPatch) -> None:
    exportador, sdk = InMemorySpanExporter(), TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    monkeypatch.setattr(trace, "get_tracer", sdk.get_tracer)
    cenario = CenarioMercadoPago(falhas=1)
    cenario.derrubar_consulta()
    for _ in range(2):
        with pytest.raises(ConsultaIndisponivel):
            cenario.consulta.consultar("123")
    feitos = exportador.get_finished_spans()
    vistos = [span.attributes or {} for span in feitos]
    assert [visto["fizzit.resultado"] for visto in vistos] == ["erro", "erro"]
    assert [visto.get("fizzit.motivo") for visto in vistos] == [None, "provedor_indisponivel"]
    assert all(span.status.status_code is trace.StatusCode.ERROR for span in feitos)


# --- pedido ------------------------------------------------------------------------------------


def test_pedido_leva_centavos_exatos_e_idempotencia(cenario: CenarioMercadoPago) -> None:
    criada = cenario.provedor.cobrar(cobranca_ficticia(centavos=1005))
    (pedido,) = cenario.servidor.com_efeito()
    assert b'"transaction_amount":10.05,' in (pedido.corpo or b"")
    assert criada.valor == Money(centavos=1005, moeda=Moeda.BRL)
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pedido.cabecalhos["X-Idempotency-Key"])


@pytest.mark.parametrize(
    ("ajuste", "codigo"),
    [
        (timedelta(milliseconds=-1), "vencimento_fora_do_limite"),
        (timedelta(days=30), "vencimento_fora_do_limite"),
        (timedelta(microseconds=1), "vencimento_com_fracao_de_milissegundo"),
    ],
)
def test_vencimento_nao_e_ajustado(
    cenario: CenarioMercadoPago, ajuste: timedelta, codigo: str
) -> None:
    pedido = cobranca_ficticia()
    pedido = pedido.model_copy(update={"expira_em": pedido.expira_em + ajuste})
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.cobrar(pedido)
    assert recusa.value.codigo == codigo and not cenario.servidor.com_efeito()


# --- leitura -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mudanca", "codigo"),
    [
        ({"status": "in_mediation"}, "cobranca_contestada"),
        ({"status": "charged_back"}, "cobranca_contestada"),
        ({"status": "cancelled", "status_detail": "novo"}, "estado_sem_traducao"),
        ({"status": "approved", "status_detail": "partially_bpp_refunded"}, "estado_sem_traducao"),
        ({"currency_id": "ARS"}, "moeda_divergente"),
        ({"collector_id": 124}, "recebedor_divergente"),
        ({"collector_id": None}, "id_ilegivel"),
        ({"live_mode": True}, "modo_divergente"),
        ({"live_mode": 0}, "modo_divergente"),
        ({"live_mode": None}, "modo_divergente"),
        ({"metadata": {}}, "chave_perdida"),
        ({"metadata": {CAMPO_DA_CHAVE: "outra"}}, "referencia_divergente"),
        ({"point_of_interaction": {}}, "sem_codigo_pix"),
        ({"point_of_interaction": None}, "resposta_ilegivel"),
        ({"transaction_amount": "10.005"}, "valor_ilegivel"),
        ({"transaction_amount": "NaN"}, "valor_ilegivel"),
        ({"transaction_amount": True}, "valor_ilegivel"),
        ({"date_of_expiration": ""}, "resposta_ilegivel"),
        ({"date_of_expiration": "2027-01-15T12:30:00"}, "resposta_ilegivel"),
        ({"id": 1}, "cobranca_divergente"),
        (
            {
                "status": "approved",
                "status_detail": "accredited",
                "transaction_details": {"total_paid_amount": 48, "overpaid_amount": 2},
            },
            "pago_a_mais",
        ),
    ],
)
def test_leitura_sem_traducao_certa_falha(
    cenario: CenarioMercadoPago, mudanca: dict[str, Any], codigo: str
) -> None:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.servidor.pagamentos[aberta.id_externo].update(mudanca)
    with pytest.raises(ConsultaIndisponivel) as falha:
        cenario.consulta.consultar(aberta.id_externo)
    assert falha.value.codigo == codigo
    assert falha.value.__cause__ is None and falha.value.__context__ is None


def test_duas_cobrancas_com_a_mesma_chave_e_alerta(cenario: CenarioMercadoPago) -> None:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    pagamentos = cenario.servidor.pagamentos
    pagamentos["77"] = {**pagamentos[aberta.id_externo], "id": 77}
    with pytest.raises(ConsultaIndisponivel) as falha:
        cenario.consulta.consultar_por_chave(aberta.chave)
    assert falha.value.codigo == "chave_duplicada"


@pytest.mark.parametrize("cobranca", ["..", "1/refunds", "1?x=1", "1%2F2"])
def test_id_estranho_nao_muda_a_rota(cenario: CenarioMercadoPago, cobranca: str) -> None:
    assert cenario.consulta.consultar(cobranca) is None
    assert not cenario.servidor.pedidos


# --- cancelamento e estorno --------------------------------------------------------------------


def test_cancelamento_perdido_se_resolve_repetindo(cenario: CenarioMercadoPago) -> None:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.perder_resposta()
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cancelar(_cancelamento(aberta.id_externo))
    fechada = cenario.provedor.cancelar(_cancelamento(aberta.id_externo))
    assert fechada.estado is EstadoDaCobranca.CANCELADA


def test_cancelamento_recusado_com_cobranca_aberta_nao_solta(cenario: CenarioMercadoPago) -> None:
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    cenario.servidor.recusa = Resposta(400, b"")
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.cancelar(_cancelamento(aberta.id_externo))


def test_estorno_em_parte_acumula(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    primeiro = cenario.provedor.estornar(_estorno(paga, 1801))
    assert primeiro.estado is EstadoDoEstorno.EFETIVADO
    lida = cenario.consulta.consultar(paga)
    assert lida is not None and lida.estado is EstadoDaCobranca.ESTORNADA_EM_PARTE
    assert lida.valor_estornado == Money(centavos=1801, moeda=Moeda.BRL)
    with pytest.raises(OperacaoRecusada):
        cenario.provedor.estornar(_estorno(paga, 3000, "estorno-0002"))
    cenario.provedor.estornar(_estorno(paga, 2999, "estorno-0003"))
    lida = cenario.consulta.consultar(paga)
    assert lida is not None and lida.estado is EstadoDaCobranca.ESTORNADA


@pytest.mark.parametrize("centavos", [1000, 4800], ids=["parte", "total"])
def test_estorno_perdido_nao_se_repete_nem_vira_recusa_depois_de_reiniciar(
    cenario: CenarioMercadoPago, centavos: int
) -> None:
    paga = _paga(cenario)
    cenario.perder_resposta()
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.estornar(_estorno(paga, centavos))
    cenario.reiniciar()
    cenario.servidor.idempotencia.clear()  # a API não diz por quanto tempo guarda a chave
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.estornar(_estorno(paga, centavos))
    assert cenario.estornos_criados() == 1


@pytest.mark.parametrize("sobra", ["lista", "acumulado"])
def test_lista_que_nao_fecha_com_o_acumulado_nao_estorna(
    cenario: CenarioMercadoPago, sobra: str
) -> None:
    paga = _paga(cenario)
    cenario.provedor.estornar(_estorno(paga, 1000))
    if sobra == "lista":  # o acumulado ainda não mostra o estorno que a lista já tem
        cenario.servidor.pagamentos[paga].update(
            status_detail="accredited", transaction_amount_refunded=0
        )
    else:
        cenario.servidor.estornos.clear()
    enviados = len(cenario.servidor.com_efeito())
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.estornar(_estorno(paga, 500, "estorno-0002"))
    assert len(cenario.servidor.com_efeito()) == enviados


def test_estorno_recusado_nao_conta_na_lista(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    cenario.servidor.estornos["9"] = {
        "id": 9,
        "payment_id": int(paga),
        "amount": 10,
        "status": "rejected",
    }
    assert cenario.provedor.estornar(_estorno(paga, 1000)).estado is EstadoDoEstorno.EFETIVADO


def test_dois_estornos_do_mesmo_valor_no_mesmo_processo(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    cenario.provedor.estornar(_estorno(paga, 1000))
    cenario.provedor.estornar(_estorno(paga, 1000, "estorno-0002"))
    assert cenario.estornos_criados() == 2


def test_lista_com_estorno_de_outra_cobranca_nao_deixa_estornar(
    cenario: CenarioMercadoPago, monkeypatch: pytest.MonkeyPatch
) -> None:
    paga = _paga(cenario)
    cenario.provedor.estornar(_estorno(paga, 1000))
    abrir = cenario.servidor.abrir

    def trocada(requisicao: Requisicao, limite: float) -> Resposta:
        resposta = abrir(requisicao, limite)
        if requisicao.metodo == "GET" and requisicao.url.endswith("/refunds"):
            itens = [{**item, "payment_id": 7} for item in json.loads(resposta.corpo)]
            return Resposta(200, json.dumps(itens).encode())
        return resposta

    monkeypatch.setattr(cenario.provedor._cliente, "_abrir", trocada)
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.estornar(_estorno(paga, 500, "estorno-0002"))
    assert cenario.estornos_criados() == 1


def test_estorno_de_cobranca_aberta_e_recusado(cenario: CenarioMercadoPago) -> None:
    """Sem pagamento não há estorno: a recusa não depende da lista."""
    cenario.servidor.lista_fora = True
    aberta = cenario.provedor.cobrar(cobranca_ficticia())
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.estornar(_estorno(aberta.id_externo, 1))
    assert recusa.value.codigo == "sem_pagamento" and not cenario.estornos_criados()


def test_estorno_com_outro_valor_na_resposta_e_desconhecido(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    corpo = {"id": 9, "payment_id": int(paga), "amount": 2, "status": "approved"}
    cenario.servidor.recusa = Resposta(201, json.dumps(corpo).encode())
    with pytest.raises(OperacaoDesconhecida):
        cenario.provedor.estornar(_estorno(paga, 100))


# --- aviso -------------------------------------------------------------------------------------


def test_aviso_de_outro_assunto_nao_aponta_cobranca(cenario: CenarioMercadoPago) -> None:
    aviso = cenario.aviso("ord01ficticio")
    consulta = {"data.id": "ORD01FICTICIO"}  # a página manda assinar em minúsculas
    assert cenario.avisos.ler(aviso.cabecalhos, b"", consulta) is None


@pytest.mark.parametrize("assinatura", ["", "ts=1,v1=zz", "v1=" + "0" * 64, "ts=1,v1=" + "0" * 64])
def test_assinatura_invalida(cenario: CenarioMercadoPago, assinatura: str) -> None:
    with pytest.raises(AvisoNaoAutenticado):
        cenario.avisos.ler({"x-signature": assinatura}, b"", {"data.id": "1\ud800"})


# --- credencial e dado pessoal -----------------------------------------------------------------


def test_nada_sensivel_em_log_repr_ou_erro(
    cenario: CenarioMercadoPago, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    textos: list[str] = []

    def falhar(acao: Callable[[], object]) -> None:
        with pytest.raises(Exception) as falha:  # noqa: PT011 - interessa o texto de qualquer uma
            acao()
        erro = falha.value
        assert erro.__cause__ is None and erro.__context__ is None
        textos.extend([repr(erro), *traceback.format_exception(erro)])

    cenario.perder_resposta()
    falhar(lambda: cenario.provedor.cobrar(cobranca_ficticia()))
    cenario.derrubar_consulta()
    falhar(lambda: cenario.consulta.consultar("123"))
    falhar(lambda: cenario.avisos.ler({}, b"", {}))
    segredos = SegredosDoMercadoPago(
        token=SecretStr(TOKEN), segredos_do_aviso=(SecretStr(SEGREDO),)
    )
    portas = (cenario.provedor, cenario.consulta, cenario.avisos)
    textos += [repr(segredos), *map(repr, portas), *map(repr, cenario.servidor.pedidos)]
    tudo = "\n".join(textos) + caplog.text
    for sensivel in (TOKEN, SEGREDO, EMAIL):
        assert sensivel not in tudo


@pytest.mark.parametrize(
    "dados",
    [
        {"token": f"{TOKEN}\n", "segredos_do_aviso": [SEGREDO]},
        {"token": TOKEN, "segredos_do_aviso": SEGREDO},
        {"token": TOKEN, "segredos_do_aviso": [SEGREDO], "extra": SEGREDO},
        {"token": TOKEN},
        {"token": "", "segredos_do_aviso": [SEGREDO]},
    ],
)
def test_erro_de_configuracao_nao_mostra_segredo(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as falha:
        SegredosDoMercadoPago.model_validate(dados)
    erro = falha.value
    texto = f"{erro!r}{erro.errors()}{erro.json()}{erro.__context__!r}"
    assert TOKEN not in texto and SEGREDO not in texto


# --- transporte de verdade, contra um servidor em loopback -------------------------------------


@pytest.fixture
def loopback() -> Iterator[str]:
    class Servidor(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/desvio":
                self.send_response(302)
                self.send_header("Location", "/ok")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            for _ in range(20 if self.path == "/lento" else 1):
                try:
                    self.wfile.write(b"{}")
                    self.wfile.flush()
                except OSError:
                    return
                if self.path == "/lento":
                    time.sleep(0.1)

        def log_message(self, format: str, *args: object) -> None:
            pass

    servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    thread = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{servidor.server_port}"
    servidor.shutdown()
    servidor.server_close()


def test_transporte_nao_segue_desvio(loopback: str) -> None:
    assert abrir_pela_rede(Requisicao("GET", f"{loopback}/ok", {}, None), 5).corpo == b"{}"
    assert abrir_pela_rede(Requisicao("GET", f"{loopback}/desvio", {}, None), 5).status == 302


def test_transporte_corta_no_tempo_total(loopback: str) -> None:
    inicio = time.monotonic()
    with pytest.raises(TimeoutError) as falha:
        abrir_pela_rede(Requisicao("GET", f"{loopback}/lento", {}, None), 0.3)
    assert time.monotonic() - inicio < 1.5
    assert falha.value.__context__ is None
