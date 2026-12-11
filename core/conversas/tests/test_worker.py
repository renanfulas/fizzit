"""Aceite da C0.6: worker do turno, uma conversa por vez (ADR-02, ADR-82, ADR-89).

Escrito antes do código (risco alto): estes testes falham até `core.conversas.api` oferecer o que
segue. Os testes fazem o papel do worker do `bootstrap/`: só eles abrem transação, por
`core.base.api.transacao` (ADR-82). Os envelopes chegam pela `api` da entrada da C0.6 (contrato
no topo de `core/entrada/tests/test_ingress.py`), como o `bootstrap/` os entrega depois da
admissão (`apoio.Fila`).

Contrato esperado de `core.conversas.api`
-----------------------------------------

- `LimitesDoTurno(reivindicacao: timedelta, lote: int)`: prazo da reivindicação e máximo de
  envelopes agrupados num turno.
- `Turnos(*, chaves: Callable[[str], ChaveDaConta], relogio: Callable[[], datetime], limites:
  LimitesDoTurno)`. Não guarda conexão, engine nem trava entre chamadas: dois `Turnos` (dois
  processos do worker) disputam pelo banco.
- `reivindicar(tx) -> Reivindicacao | None`, na transação curta da conta (etapa 1 da ADR-89): pega
  a conversa livre com o envelope pendente mais antigo (`core.entrada.api.conversas_pendentes`),
  reivindica-a por prazo (`relogio() + reivindicacao`) com geração nova e lê os pendentes dela, na
  ordem de admissão, até `lote` (as mensagens rápidas são agrupadas). Conversa reivindicada por
  outro, com prazo em vigor, é pulada; sem conversa livre com pendência, `None`. Duas transações
  concorrentes nunca reivindicam a mesma conversa.
- `Reivindicacao`: `conta: str`, `conversa_id: UUID` (id da conversa no core, estável para a
  mesma `RefConversa`; é ele que `core.envio` usa no controle bot/humano), `conversa:
  RefConversa`, `geracao: int` (cresce a cada reivindicação da conversa), `envelopes:
  tuple[Envelope, ...]`; `repr` sem os envelopes.
- `concluir(tx, reivindicacao) -> TurnoRegistrado | None`, na transação curta de escrita (etapa 3):
  revalida a reivindicação (mesma geração e prazo em vigor); se perdeu, devolve `None` e não muda
  nada. Se vale, registra o turno com os envelopes reivindicados, tira-os da fila
  (`core.entrada.api.marcar_consumidos`) e libera a conversa. Um envelope nunca entra em dois
  turnos, nem com o mesmo `concluir` repetido (a segunda chamada devolve `None`). Nesta tarefa o
  turno só é registrado: modelo, rascunho e resposta ficam para a F1 e a C0.9.
- `TurnoRegistrado`: `turno_id: UUID`, `conversa_id: UUID`, `envelopes: tuple[UUID, ...]` (na
  ordem de admissão).
- `listar_turnos(tx, conversa_id) -> list[TurnoRegistrado]`, na ordem em que foram registrados.

Banco (`migrations/core/`, prefixo `conversas_`, RLS forçada pela política padrão, `tenant_id`
primeiro na chave, classe em cada coluna). Nenhuma tabela de `conversas` guarda texto do cliente.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from core.conversas.tests.apoio import (
    A,
    Fila,
    Relogio,
    api,
    chaves_ficticias,
    conferir_catalogo,
    engine_curto,
    limpar_core,
    linhas,
    wamid_sintetico,
)

pytestmark = pytest.mark.banco

PRAZO = timedelta(seconds=60)


@pytest.fixture
def novo_engine(engine_app: Engine) -> Iterator[Callable[[], Engine]]:
    criados: list[Engine] = []

    def fabricar() -> Engine:
        engine = engine_curto(engine_app)
        criados.append(engine)
        return engine

    yield fabricar
    for engine in criados:
        engine.dispose()


@pytest.fixture
def banco_turno(engine_admin: Engine, novo_engine: Callable[[], Engine]) -> Engine:
    limpar_core(engine_admin)
    return novo_engine()


@pytest.fixture
def chaves() -> dict[str, Any]:
    return chaves_ficticias()


def _turnos(chaves: dict[str, Any], relogio: Relogio) -> Any:
    conversas = api("core.conversas.api")
    return conversas.Turnos(
        chaves=lambda conta: chaves[conta],
        relogio=relogio,
        limites=conversas.LimitesDoTurno(reivindicacao=PRAZO, lote=50),
    )


def _reivindicar(engine: Engine, turnos: Any) -> Any:
    from core.base.api import transacao

    with transacao(engine, A) as tx:
        return turnos.reivindicar(tx)


def _concluir(engine: Engine, turnos: Any, reivindicacao: Any) -> Any:
    from core.base.api import transacao

    with transacao(engine, A) as tx:
        return turnos.concluir(tx, reivindicacao)


def _ids(reivindicacao: Any) -> list[str]:
    return [e.id_mensagem for e in reivindicacao.envelopes]


def _turnos_da_conversa(engine: Engine, conversa_id: Any) -> list[Any]:
    from core.base.api import transacao

    with transacao(engine, A, somente_leitura=True) as tx:
        return list(api("core.conversas.api").listar_turnos(tx, conversa_id))


def test_uma_conversa_processada_por_vez_e_em_ordem(
    banco_turno: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    fila.mensagem(banco_turno, 1, "conversa-xxxx")
    relogio.avancar(timedelta(seconds=1))
    fila.mensagem(banco_turno, 2, "conversa-xxxx")
    relogio.avancar(timedelta(seconds=1))
    fila.mensagem(banco_turno, 3, "conversa-yyyy")

    w1 = _turnos(chaves, relogio)
    w2 = _turnos(chaves, relogio)

    # W1 pega a conversa com a pendência mais antiga, com as duas mensagens em ordem.
    r1 = _reivindicar(banco_turno, w1)
    assert r1 is not None
    assert r1.conversa.conversa == "conversa-xxxx"
    assert _ids(r1) == [wamid_sintetico("mensagem-0001"), wamid_sintetico("mensagem-0002")]

    # Chega outra mensagem da mesma conversa enquanto W1 trabalha.
    fila.mensagem(banco_turno, 4, "conversa-xxxx")

    # W2 não pega a conversa de W1: pega a outra; depois, nada mais está livre.
    r2 = _reivindicar(banco_turno, w2)
    assert r2 is not None
    assert r2.conversa.conversa == "conversa-yyyy"
    assert r2.conversa_id != r1.conversa_id
    assert _ids(r2) == [wamid_sintetico("mensagem-0003")]
    assert _reivindicar(banco_turno, w2) is None

    # W1 conclui; a mensagem 4 fica para o turno seguinte da mesma conversa, sozinha.
    t1 = _concluir(banco_turno, w1, r1)
    assert t1 is not None
    assert t1.conversa_id == r1.conversa_id
    assert list(t1.envelopes) == [e.id for e in r1.envelopes]
    r3 = _reivindicar(banco_turno, w2)
    assert r3 is not None
    assert r3.conversa_id == r1.conversa_id
    assert r3.geracao > r1.geracao
    assert _ids(r3) == [wamid_sintetico("mensagem-0004")]

    # W2 conclui Y e, com X na mão, cai: vencido o prazo, W1 retoma X com geração nova, e a
    # conclusão atrasada de W2 não registra nada.
    assert _concluir(banco_turno, w2, r2) is not None
    relogio.avancar(PRAZO + timedelta(seconds=1))
    r4 = _reivindicar(banco_turno, w1)
    assert r4 is not None
    assert r4.conversa_id == r1.conversa_id
    assert r4.geracao > r3.geracao
    assert _ids(r4) == [wamid_sintetico("mensagem-0004")]
    assert _concluir(banco_turno, w2, r3) is None
    t4 = _concluir(banco_turno, w1, r4)
    assert t4 is not None
    assert _concluir(banco_turno, w1, r4) is None, "o mesmo concluir registrou dois turnos"
    assert _reivindicar(banco_turno, w1) is None
    assert _reivindicar(banco_turno, w2) is None

    # Turnos da conversa X na ordem das mensagens; cada envelope em um só turno.
    de_x = _turnos_da_conversa(banco_turno, r1.conversa_id)
    assert [list(t.envelopes) for t in de_x] == [
        [e.id for e in r1.envelopes],
        [e.id for e in r4.envelopes],
    ]
    de_y = _turnos_da_conversa(banco_turno, r2.conversa_id)
    assert [list(t.envelopes) for t in de_y] == [[e.id for e in r2.envelopes]]

    # Nenhuma tabela de conversas guarda o texto do cliente; todas são de conta, com RLS.
    gravado = "\n".join(linhas(engine_admin, "conversas_"))
    assert "MARCADOR-" not in gravado
    conferir_catalogo(engine_admin, "conversas_")


def test_duas_mensagens_paralelas_da_mesma_conversa_nao_geram_dois_turnos(
    banco_turno: Engine, chaves: dict[str, Any], novo_engine: Callable[[], Engine]
) -> None:
    relogio = Relogio()
    fila = Fila(chaves, relogio)
    erros: list[BaseException] = []

    def em_paralelo(tarefas: list[Callable[[Engine], Any]]) -> list[Any]:
        barreira = threading.Barrier(len(tarefas))
        saidas: list[Any] = [None] * len(tarefas)
        engines = [novo_engine() for _ in tarefas]

        def rodar(i: int) -> None:
            try:
                barreira.wait(timeout=10)
                saidas[i] = tarefas[i](engines[i])
            except BaseException as erro:  # noqa: BLE001 - a thread devolve o erro ao teste
                erros.append(erro)

        threads = [threading.Thread(target=rodar, args=(i,)) for i in range(len(tarefas))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert erros == []
        return saidas

    # Duas mensagens da mesma conversa chegam ao mesmo tempo.
    em_paralelo(
        [
            lambda engine: fila.mensagem(engine, 1, "conversa-xxxx"),
            lambda engine: fila.mensagem(engine, 2, "conversa-xxxx"),
        ]
    )

    # Dois workers disputam a conversa ao mesmo tempo: só um a pega, com as duas mensagens.
    w1, w2 = _turnos(chaves, relogio), _turnos(chaves, relogio)
    reivindicacoes = em_paralelo(
        [lambda engine: _reivindicar(engine, w1), lambda engine: _reivindicar(engine, w2)]
    )
    pegas = [r for r in reivindicacoes if r is not None]
    assert len(pegas) == 1, "dois workers reivindicaram a mesma conversa"
    [r] = pegas
    assert sorted(_ids(r)) == [
        wamid_sintetico("mensagem-0001"),
        wamid_sintetico("mensagem-0002"),
    ]

    # A conclusão repetida ao mesmo tempo (worker que reenvia) registra um turno só.
    dono = w1 if reivindicacoes[0] is not None else w2
    conclusoes = em_paralelo(
        [lambda engine: _concluir(engine, dono, r), lambda engine: _concluir(engine, dono, r)]
    )
    assert len([c for c in conclusoes if c is not None]) == 1

    # Os dois workers voltam: não há mais trabalho nem segundo turno.
    assert em_paralelo(
        [lambda engine: _reivindicar(engine, w1), lambda engine: _reivindicar(engine, w2)]
    ) == [None, None]
    turnos = _turnos_da_conversa(banco_turno, r.conversa_id)
    assert len(turnos) == 1
    assert sorted(turnos[0].envelopes) == sorted(e.id for e in r.envelopes)
