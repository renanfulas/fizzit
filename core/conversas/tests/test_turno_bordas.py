"""Bordas do worker do turno da C0.6 (além dos aceites): limites, `repr`, lote e conta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from core.conversas.api import LimitesDoTurno, Turnos
from core.conversas.tests.apoio import (
    A,
    Fila,
    Relogio,
    chaves_ficticias,
    engine_curto,
    limpar_core,
    wamid_sintetico,
)


@pytest.mark.parametrize(
    "ajuste",
    [
        {"reivindicacao": timedelta(0)},
        {"reivindicacao": 60},
        {"lote": 0},
        {"lote": True},
        {"varredura": 0},
    ],
)
def test_limites_do_turno_invalidos(ajuste: dict[str, Any]) -> None:
    valores: dict[str, Any] = {"reivindicacao": timedelta(seconds=60), "lote": 10}
    valores.update(ajuste)
    with pytest.raises(ValueError):
        LimitesDoTurno(**valores)


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.mark.banco
def test_lote_agrupa_em_ordem_e_repr_sem_envelope(banco: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias()
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    for numero in (1, 2, 3):
        fila.mensagem(banco, numero, "conversa-xxxx")
        relogio.avancar(timedelta(seconds=1))
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=2),
    )
    vistos: list[str] = []
    while True:
        with transacao(banco, A) as tx:
            reivindicacao = turnos.reivindicar(tx)
        if reivindicacao is None:
            break
        texto = repr(reivindicacao)
        assert "MARCADOR" not in texto and "wamid" not in texto and "remetente" not in texto
        vistos.extend(e.id_mensagem for e in reivindicacao.envelopes)
        with transacao(banco, A) as tx:
            assert turnos.concluir(tx, reivindicacao) is not None
    assert vistos == [wamid_sintetico(f"mensagem-{n:04d}") for n in (1, 2, 3)]


@pytest.mark.banco
def test_concluir_em_outra_conta_nao_registra(banco: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias()
    relogio = Relogio()
    Fila(chaves, relogio).mensagem(banco, 1, "conversa-xxxx")
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10),
    )
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None
    with transacao(banco, "empresa-bbbb") as tx:
        assert turnos.concluir(tx, reivindicacao) is None
    with transacao(banco, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None
    with pytest.raises(TypeError), transacao(banco, A) as tx:
        turnos.concluir(tx, object())  # type: ignore[arg-type]


@pytest.mark.banco
def test_conversa_ilegivel_recua_e_nao_trava_a_seguinte(
    banco: Engine, engine_admin: Engine
) -> None:
    from sqlalchemy import text

    from core.base.api import transacao
    from core.conversas.api import AlertaDoTurno, MotivoDoAlertaDoTurno

    chaves = chaves_ficticias()
    relogio = Relogio()
    # A conversa mais antiga foi gravada com outra chave da mesma conta (outra mestra): a
    # decifragem dela falha com a chave vigente.
    Fila(chaves_ficticias(), relogio).mensagem(banco, 1, "conversa-xxxx")
    relogio.avancar(timedelta(seconds=1))
    Fila(chaves, relogio).mensagem(banco, 2, "conversa-yyyy")
    alertas: list[AlertaDoTurno] = []
    espera = timedelta(seconds=30)
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10, espera=espera),
        alertar=alertas.append,
    )
    with transacao(banco, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None
    assert reivindicacao.conversa.conversa == "conversa-yyyy"

    with engine_admin.connect() as con:
        id_x, ate, geracao = con.execute(
            text(
                "SELECT id, reivindicada_ate, geracao FROM core.conversas_conversa "
                "WHERE conversa = 'conversa-xxxx'"
            )
        ).one()
    assert ate == relogio() + espera
    assert geracao == 1
    assert alertas == [
        AlertaDoTurno(motivo=MotivoDoAlertaDoTurno.ENVELOPE_ILEGIVEL, conta=A, conversa_id=id_x)
    ]
    assert "MARCADOR" not in repr(alertas) and "wamid" not in repr(alertas)

    # Durante o recuo a conversa ilegível não volta; depois dele, volta a ser tentada e alerta
    # de novo. Coletor que falha não muda o turno e é contado.
    with transacao(banco, A) as tx:
        assert turnos.reivindicar(tx) is None

    def quebrado(alerta: AlertaDoTurno) -> None:
        raise RuntimeError("coletor fora do ar")

    outro = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10, espera=espera),
        alertar=quebrado,
    )
    relogio.avancar(espera + timedelta(seconds=1))
    with transacao(banco, A) as tx:
        assert outro.reivindicar(tx) is None
    assert outro.alertas_nao_entregues == 1
