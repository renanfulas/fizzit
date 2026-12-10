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
