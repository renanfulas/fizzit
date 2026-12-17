"""Id de correlação da entrada ao envio (C0.7b; ADR-06, ADR-85).

Os testes fazem o papel do `bootstrap/`: um span da entrada grava o `traceparent` no envelope; o
worker retoma o trace ao reivindicar e concluir o turno; o registro da outbox grava o contexto da
operação e o despachante, sem nenhum contexto aberto, o retoma ao enviar. Provedor de spans em
memória, injetado por `usar_provedor` (nunca o global). Dados fictícios montados em tempo de
execução: nenhum telefone, nome ou texto do cliente pode aparecer num atributo.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Engine, text

from contracts.interpretacao import MensagemRecebida
from contracts.rotas import OrigemAutenticada
from core.base.api import transacao
from core.conversas import api as conversas
from core.conversas.tests.apoio import (
    ROTA_A,
    A,
    InterpretadorFalso,
    Relogio,
    chaves_ficticias,
    limpar_core,
)
from core.efeitos import api as efeitos
from core.efeitos.tests.apoio import EM_VOO, ESPERA, LOTE, PRAZO, ProvedorFalso, pedido
from core.entrada.api import Envelopes, EventoAdmitido
from core.observabilidade import api as obs

pytestmark = pytest.mark.banco

TRACE_FORJADO = "ab" * 16
SPAN_FORJADO = "cd" * 8
FORJADO = f"00-{TRACE_FORJADO}-{SPAN_FORJADO}-01"
MARCADORES = ("Cliente Teste", "MARCADOR-0001", "remetente-0001", "wamid.", "conversa-xxxx")


class _InterpretadorComCabecalho(InterpretadorFalso):
    """Como o conector: o corpo do cliente traz um `traceparent` forjado, que o core ignora."""

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida:
        return super().interpretar(origem, corpo)


class _SemConferencia:
    def conferir(self, tx: Any, conferencia: Any) -> None:
        return None


@pytest.fixture
def exportador() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def provedor(exportador: InMemorySpanExporter) -> Iterator[TracerProvider]:
    sdk = TracerProvider()
    sdk.add_span_processor(SimpleSpanProcessor(exportador))
    yield sdk
    sdk.shutdown()


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Engine:
    limpar_core(engine_admin)
    return engine_app


def _entregar(banco: Engine, chaves: dict[str, Any], relogio: Relogio) -> None:
    envelopes = Envelopes(
        chaves=lambda conta: chaves[conta], interpretador=_InterpretadorComCabecalho()
    )
    corpo = f"conversa-xxxx|wamid.fict-0001|Cliente Teste MARCADOR-0001 traceparent: {FORJADO}"
    evento = EventoAdmitido(
        rota=ROTA_A,
        id_evento="evento-0001",
        corpo=corpo.encode(),
        recebido_em=relogio(),
        atrasado=False,
    )
    with transacao(banco, A) as tx:
        envelopes.entregar(tx, evento)


def _traceparents(admin: Engine, tabela: str) -> list[str | None]:
    with admin.connect() as con:
        return [r[0] for r in con.execute(text(f"SELECT traceparent FROM core.{tabela}"))]


def _atributos(spans: list[ReadableSpan]) -> list[str]:
    return [f"{c}={v}" for s in spans for c, v in dict(s.attributes or {}).items()]


def test_entrada_fila_turno_outbox_e_envio_no_mesmo_trace(
    banco: Engine,
    engine_admin: Engine,
    provedor: TracerProvider,
    exportador: InMemorySpanExporter,
) -> None:
    chaves = chaves_ficticias()
    relogio = Relogio()
    turnos = conversas.Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=50),
    )
    despachante = efeitos.Despachante(
        provedor=ProvedorFalso(),
        conferente=_SemConferencia(),
        chaves=lambda conta: chaves[conta],
        alertar=lambda alerta: None,
        relogio=relogio,
        limites=efeitos.LimitesDoDespacho(
            em_voo=EM_VOO, espera=ESPERA, prazo_de_reconciliacao=PRAZO, lote=LOTE
        ),
    )

    with obs.usar_provedor(provedor):
        # 1. Entrada: o envelope grava o contexto do span do servidor.
        _entregar(banco, chaves, relogio)
        (gravado,) = _traceparents(engine_admin, "entrada_envelope")
        assert gravado is not None and obs.traceparent_valido(gravado)
        assert TRACE_FORJADO not in gravado  # o corpo do cliente não vira contexto

        # 2. Fila e turno: o worker retoma o trace do envelope gravado.
        with transacao(banco, A) as tx:
            reivindicacao = turnos.reivindicar(tx)
        assert reivindicacao is not None
        with transacao(banco, A) as tx:
            assert turnos.concluir(tx, reivindicacao) is not None

        # 3. Outbox: o registro grava o contexto do trabalho retomado do turno.
        with obs.retomar_contexto(reivindicacao.traceparent), transacao(banco, A) as tx:
            efeitos.registrar_operacao(tx, chaves[A], pedido(marcador="MARCADOR-0001"))
        (da_outbox,) = _traceparents(engine_admin, "efeitos_operacao")
        assert da_outbox is not None

        # 4. Envio: o despachante, sem contexto aberto, retoma o que a outbox gravou.
        assert obs.contexto_atual() is None
        with transacao(banco, A) as tx:
            (tentativa,) = despachante.admitir(tx)
        assert tentativa.traceparent == da_outbox
        desfecho = despachante.executar(tentativa)
        assert desfecho.tipo is efeitos.TipoDeDesfecho.ACEITO

    spans = {s.name: s for s in exportador.get_finished_spans()}
    esperados = {
        "entrada.envelope",
        "conversas.fila",
        "conversas.turno",
        "efeitos.registrar",
        "efeitos.executar",
    }
    assert esperados <= set(spans)
    traces = {spans[nome].context.trace_id for nome in esperados}
    assert len(traces) == 1
    assert format(next(iter(traces)), "032x") == gravado[3:35]
    assert gravado[3:35] != TRACE_FORJADO
    # A retomada liga cada trecho ao anterior: a fila é filha da entrada, o envio da outbox.
    assert spans["conversas.fila"].parent is not None
    assert spans["conversas.fila"].parent.span_id == spans["entrada.envelope"].context.span_id
    assert spans["efeitos.executar"].parent is not None
    assert spans["efeitos.executar"].parent.span_id == spans["efeitos.registrar"].context.span_id


def test_nenhum_atributo_leva_telefone_nome_ou_texto_do_cliente(
    banco: Engine,
    provedor: TracerProvider,
    exportador: InMemorySpanExporter,
) -> None:
    chaves = chaves_ficticias()
    relogio = Relogio()
    turnos = conversas.Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=50),
    )
    with obs.usar_provedor(provedor):
        _entregar(banco, chaves, relogio)
        with transacao(banco, A) as tx:
            reivindicacao = turnos.reivindicar(tx)
        assert reivindicacao is not None
        with transacao(banco, A) as tx:
            turnos.concluir(tx, reivindicacao)
        with obs.retomar_contexto(reivindicacao.traceparent), transacao(banco, A) as tx:
            efeitos.registrar_operacao(tx, chaves[A], pedido(marcador="MARCADOR-0001"))
    spans = list(exportador.get_finished_spans())
    assert spans
    atributos = _atributos(spans)
    assert atributos
    for item in atributos:
        for marcador in MARCADORES:
            assert marcador not in item
        chave, valor = item.split("=", 1)
        if not chave.endswith("_id"):  # UUID v7 opaco é a exceção documentada do filtro
            assert not obs.parece_pessoal(valor)
        assert FORJADO not in item
    chaves_usadas = {a.split("=", 1)[0] for a in atributos}
    assert chaves_usadas <= set(obs.CHAVES_PERMITIDAS)


def test_sem_provedor_configurado_nada_quebra_e_nada_e_gravado(
    banco: Engine, engine_admin: Engine
) -> None:
    chaves = chaves_ficticias()
    relogio = Relogio()
    turnos = conversas.Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=conversas.LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=50),
    )
    _entregar(banco, chaves, relogio)
    assert _traceparents(engine_admin, "entrada_envelope") == [None]
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None and reivindicacao.traceparent is None
    with transacao(banco, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None
    with transacao(banco, A) as tx:
        efeitos.registrar_operacao(tx, chaves[A], pedido(marcador="MARCADOR-0001"))
    assert _traceparents(engine_admin, "efeitos_operacao") == [None]


@pytest.mark.parametrize(
    "valor",
    [
        "",
        "lixo",
        FORJADO.upper(),
        f"00-{'0' * 32}-{SPAN_FORJADO}-01",
        f"00-{TRACE_FORJADO}-{'0' * 16}-01",
        f"01-{TRACE_FORJADO}-{SPAN_FORJADO}-01",
        FORJADO + "x",
        "00-" + "a" * 5000,
        None,
        7,
    ],
)
def test_contexto_fora_do_formato_nao_e_retomado(valor: Any, provedor: TracerProvider) -> None:
    with obs.usar_provedor(provedor), obs.retomar_contexto(valor):
        assert obs.contexto_atual() is None


def test_traceparent_externo_anexado_ao_contexto_nunca_vira_pai_da_entrada(
    banco: Engine,
    engine_admin: Engine,
    provedor: TracerProvider,
    exportador: InMemorySpanExporter,
) -> None:
    from opentelemetry import context as otel_context
    from opentelemetry import trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    remoto = SpanContext(
        trace_id=int(TRACE_FORJADO, 16),
        span_id=int(SPAN_FORJADO, 16),
        is_remote=True,
        trace_flags=TraceFlags(1),
    )
    chaves = chaves_ficticias()
    token = otel_context.attach(trace.set_span_in_context(NonRecordingSpan(remoto)))
    try:
        with obs.usar_provedor(provedor):
            _entregar(banco, chaves, Relogio())
    finally:
        otel_context.detach(token)
    (span,) = [s for s in exportador.get_finished_spans() if s.name == "entrada.envelope"]
    assert span.parent is None
    assert format(span.context.trace_id, "032x") != TRACE_FORJADO
    (gravado,) = _traceparents(engine_admin, "entrada_envelope")
    assert gravado is not None and TRACE_FORJADO not in gravado


_VALIDO = f"00-{'1' * 32}-{'2' * 16}-01"
_RUINS = {
    "maiusculo": f"00-{'A' * 32}-{'2' * 16}-01",
    "trace_zerado": f"00-{'0' * 32}-{'2' * 16}-01",
    "span_zerado": f"00-{'1' * 32}-{'0' * 16}-01",
    "comprido": _VALIDO + "-extra-" + "a" * 40,
    "versao": f"01-{'1' * 32}-{'2' * 16}-01",
}


def _violacao(engine: Engine, sql: str, parametros: dict[str, Any]) -> bool:
    from psycopg.errors import CheckViolation
    from sqlalchemy.exc import IntegrityError

    try:
        with engine.begin() as con:
            con.execute(text(sql), parametros)
    except IntegrityError as erro:
        return isinstance(erro.orig, CheckViolation)
    return False


@pytest.mark.parametrize("tabela", ["entrada_envelope", "efeitos_operacao"])
def test_banco_recusa_traceparent_fora_do_formato_em_insert_e_update(
    banco: Engine, engine_admin: Engine, tabela: str
) -> None:
    chaves = chaves_ficticias()
    relogio = Relogio()
    _entregar(banco, chaves, relogio)
    with transacao(banco, A) as tx:
        efeitos.registrar_operacao(tx, chaves[A], pedido(marcador="MARCADOR-0001"))
    for nome, ruim in _RUINS.items():
        assert _violacao(
            engine_admin,
            f"UPDATE core.{tabela} SET traceparent = :v",
            {"v": ruim},
        ), nome
    # INSERT: copia uma linha existente com o valor ruim (a chave única não importa, o CHECK vem
    # antes), então basta a violação ser de CHECK.
    for nome, ruim in _RUINS.items():
        assert _violacao(
            engine_admin,
            f"INSERT INTO core.{tabela} SELECT (jsonb_populate_record(NULL::core.{tabela}, "
            "to_jsonb(t) || jsonb_build_object('traceparent', CAST(:v AS text)))).* "
            f"FROM core.{tabela} t LIMIT 1",
            {"v": ruim},
        ), nome
    assert (
        _violacao(engine_admin, f"UPDATE core.{tabela} SET traceparent = :v", {"v": _VALIDO})
        is False
    )
