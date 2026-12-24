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

import pytest
from pydantic import SecretStr, ValidationError

from connectors.mercadopago import SegredosDoMercadoPago
from connectors.mercadopago.cliente import Requisicao, Resposta, abrir_pela_rede
from connectors.mercadopago.leitura import CAMPO_DA_CHAVE, referencia_da_cobranca
from connectors.mercadopago.tests.simulado import SEGREDO, TOKEN, CenarioMercadoPago
from contracts.conta import EmpresaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pagamento import (
    EMPRESA_FICTICIA,
    ImplementacaoDePagamento,
    casos_de_contrato,
    cobranca_ficticia,
)
from contracts.pagamento import (
    Cobranca,
    EstadoDaCobranca,
    EstadoDoEstorno,
    EstornoPorPessoa,
    PedidoDeCancelamento,
    PedidoDeEstorno,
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
    ("resposta", "codigo"),
    [
        (Resposta(400, b'{"cause":[{"code":4050}]}'), "mp_4050"),
        (Resposta(400, b'{"cause":[{"code":"4050"}]}'), "mp_4050"),
        (Resposta(401, b""), "credencial_recusada_401"),
    ],
)
def test_recusa_provada_deixa_tentar_de_novo(
    cenario: CenarioMercadoPago, resposta: Resposta, codigo: str
) -> None:
    cenario.servidor.recusa = resposta
    with pytest.raises(OperacaoRecusada) as recusa:
        cenario.provedor.cobrar(cobranca_ficticia())
    assert recusa.value.codigo == codigo
    assert cenario.provedor.cobrar(cobranca_ficticia()).estado is EstadoDaCobranca.ABERTA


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
        ({"status": "in_mediation"}, "estado_sem_traducao"),
        ({"status": "charged_back"}, "estado_sem_traducao"),
        ({"status": "cancelled", "status_detail": "novo"}, "estado_sem_traducao"),
        ({"status": "approved", "status_detail": "partially_bpp_refunded"}, "estado_sem_traducao"),
        ({"currency_id": "ARS"}, "moeda_divergente"),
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


def test_dois_estornos_do_mesmo_valor_no_mesmo_processo(cenario: CenarioMercadoPago) -> None:
    paga = _paga(cenario)
    cenario.provedor.estornar(_estorno(paga, 1000))
    cenario.provedor.estornar(_estorno(paga, 1000, "estorno-0002"))
    assert cenario.estornos_criados() == 2


def test_estorno_de_cobranca_aberta_e_recusado(cenario: CenarioMercadoPago) -> None:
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
