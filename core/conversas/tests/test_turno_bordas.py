"""Bordas do worker do turno da C0.6, além dos testes de aceite (`test_worker.py`).

- `LimitesDoTurno` recusa prazo e lote fora do intervalo.
- `Reivindicacao` não mostra os envelopes no `repr`.
- Sem pendência, `reivindicar` devolve `None` e não cria conversa.
- `concluir` numa transação de outra conta levanta `ReivindicacaoDeOutraConta` e nada muda.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from core.conversas.api import (
    LimitesDoTurno,
    ReivindicacaoDeOutraConta,
    Turnos,
)
from core.conversas.tests.apoio import (
    A,
    Fila,
    Relogio,
    chaves_ficticias,
    engine_curto,
    limpar_core,
    linhas,
)

B = "empresa-bbbb"


def test_limites_do_turno_fora_do_intervalo() -> None:
    for ajuste in (
        {"reivindicacao": timedelta(0)},
        {"lote": 0},
        {"lote": 1001},
        {"lote": True},
        {"candidatas": 0},
    ):
        valores: dict[str, Any] = {"reivindicacao": timedelta(seconds=60), "lote": 10}
        valores.update(ajuste)
        with pytest.raises(ValueError):
            LimitesDoTurno(**valores)


@pytest.fixture
def banco_turno(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.mark.banco
def test_sem_pendencia_nada_e_reivindicado(banco_turno: Engine, engine_admin: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias()
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=Relogio(),
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10),
    )
    with transacao(banco_turno, A) as tx:
        assert turnos.reivindicar(tx) is None
    assert linhas(engine_admin, "conversas_") == []


@pytest.mark.banco
def test_concluir_em_outra_conta_e_recusado(banco_turno: Engine, engine_admin: Engine) -> None:
    from core.base.api import transacao

    chaves = chaves_ficticias((A, B))
    relogio = Relogio()
    Fila(chaves, relogio).mensagem(banco_turno, 1, "conversa-xxxx")
    turnos = Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10),
    )
    with transacao(banco_turno, A) as tx:
        reivindicacao = turnos.reivindicar(tx)
    assert reivindicacao is not None
    assert "MARCADOR" not in repr(reivindicacao)
    assert "wamid" not in repr(reivindicacao)
    with pytest.raises(ReivindicacaoDeOutraConta), transacao(banco_turno, B) as tx:
        turnos.concluir(tx, reivindicacao)
    with transacao(banco_turno, A) as tx:
        assert turnos.concluir(tx, reivindicacao) is not None
