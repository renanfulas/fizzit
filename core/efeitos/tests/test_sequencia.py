"""Aceite da C0.4d: sequência e uma tentativa em voo por destinatário (ADR-79).

Contrato completo no topo de `test_outbox.py`. O que estes testes fixam:

- Cada operação com destinatário recebe `sequencia` 1, 2, 3... por `(conta, destinatario)` na
  transação do registro, sem buraco nem repetição, inclusive com registros concorrentes.
- `admitir` devolve no máximo uma tentativa em voo por destinatário, sempre a de menor sequência
  ainda não terminada; a próxima só entra quando a anterior foi aceita ou terminou (`falhou`,
  `bloqueada`, `escalada`). Recusa transitória segura a fila e reenvia a mesma operação.
- `desconhecida` segura a fila do destinatário até o prazo de reconciliação; outros destinatários
  seguem. Vencido o prazo, a operação escala com alerta e a fila anda, sem reenvio.
- Dois despachantes concorrentes, cada um com seu engine, contra o mesmo Postgres, enviam cada
  operação uma vez e na ordem de submissão de cada destinatário.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    ESPERA,
    INICIO,
    PRAZO,
    A,
    ProvedorFalso,
    Vigia,
    admitir,
    cena,
    ciclo,
    ciclos,
    concluir,
    esperar,
    motivos,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


def test_uma_tentativa_em_voo_por_destinatario(
    banco: Engine,
    engine_admin: Engine,
    papel_app: str,
    chaves: dict[str, Any],
    novo_engine: Callable[[], Engine],
) -> None:
    from core.efeitos.api import EstadoDaOperacao, ModoDaTentativa

    outro_engine = novo_engine()
    vigia = Vigia(engine_admin, papel_app, [banco, outro_engine])
    c = cena(chaves, provedor=ProvedorFalso(vigia=vigia))
    outro = cena(
        chaves, provedor=c.provedor, conferente=c.conferente, relogio=c.relogio, alertas=c.alertas
    )
    x, y = uuid4(), uuid4()
    x1, x2, x3 = (registrar(banco, chaves[A], A, destinatario=x) for _ in range(3))
    y1, y2 = (registrar(banco, chaves[A], A, destinatario=y) for _ in range(2))
    sem_destino = registrar(banco, chaves[A], A, destinatario=None)
    assert [situacao(banco, A, o.operacao_id).sequencia for o in (x1, x2, x3, y1, y2)] == [
        1,
        2,
        3,
        1,
        2,
    ]
    assert situacao(banco, A, sem_destino.operacao_id).sequencia is None
    c.provedor.roteiro[y1.operacao_id] = ["erro_definitivo"]
    c.provedor.roteiro[x2.operacao_id] = ["erro_transitorio"]

    primeira = {t.operacao_id: t for t in admitir(c.despachante, banco, A)}
    assert set(primeira) == {x1.operacao_id, y1.operacao_id, sem_destino.operacao_id}
    assert all(t.modo == ModoDaTentativa.ENVIAR for t in primeira.values())
    # Outro despachante, ao mesmo tempo, não admite nada: x1 e y1 estão em voo.
    assert admitir(outro.despachante, outro_engine, A) == []

    for tentativa in primeira.values():
        concluir(c.despachante, banco, A, tentativa, c.despachante.executar(tentativa))
    assert situacao(banco, A, x1.operacao_id).estado == EstadoDaOperacao.ACEITA
    falha = situacao(banco, A, y1.operacao_id)
    assert falha.estado == EstadoDaOperacao.FALHOU and falha.motivo
    assert motivos(c.alertas, y1.operacao_id) == ["recusado"]

    # y1 terminou e x1 foi aceita: entram x2 e y2, cada um sozinho no seu destinatário.
    segunda = {t.operacao_id: t for t in admitir(outro.despachante, outro_engine, A)}
    assert set(segunda) == {x2.operacao_id, y2.operacao_id}
    for tentativa in segunda.values():
        desfecho = outro.despachante.executar(tentativa)
        concluir(outro.despachante, outro_engine, A, tentativa, desfecho)
    assert situacao(banco, A, x2.operacao_id).estado == EstadoDaOperacao.PENDENTE

    # Recusa transitória segura a fila: x3 não passa à frente de x2.
    assert ciclo(c.despachante, banco, A) == []
    c.relogio.avancar(ESPERA)
    reenvio = admitir(c.despachante, banco, A)
    assert [t.operacao_id for t in reenvio] == [x2.operacao_id]
    concluir(c.despachante, banco, A, reenvio[0], c.despachante.executar(reenvio[0]))
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)

    assert c.provedor.ordem[x] == [x1.operacao_id, x2.operacao_id, x2.operacao_id, x3.operacao_id]
    assert c.provedor.ordem[y] == [y1.operacao_id, y2.operacao_id]
    assert len(c.provedor.chaves(x2.operacao_id)) == 1, "reenvio com outra chave"
    for operacao in (x1, x2, x3, y2, sem_destino):
        assert situacao(banco, A, operacao.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert c.provedor.violacoes == []
    assert vigia.violacoes == [], vigia.violacoes


def test_desconhecido_segura_o_destinatario_ate_o_prazo_e_depois_segue_com_alerta(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    x, y = uuid4(), uuid4()
    x1 = registrar(banco, chaves[A], A, destinatario=x)
    x2 = registrar(banco, chaves[A], A, destinatario=x)
    y1 = registrar(banco, chaves[A], A, destinatario=y)
    c.provedor.roteiro[x1.operacao_id] = ["timeout_enviado"]
    c.provedor.sempre_indeterminado.add(x1.operacao_id)

    ciclo(c.despachante, banco, A)
    assert situacao(banco, A, x1.operacao_id).estado == EstadoDaOperacao.DESCONHECIDA
    y2 = registrar(banco, chaves[A], A, destinatario=y)

    # Dentro do prazo: x2 espera, x1 é lida de novo, y segue livre.
    ciclos(c.despachante, banco, c.relogio, A, voltas=10)
    assert c.relogio() < INICIO + PRAZO
    assert c.provedor.tipos(x2.operacao_id) == []
    assert situacao(banco, A, x2.operacao_id).estado == EstadoDaOperacao.PENDENTE
    assert c.provedor.tipos(x1.operacao_id).count("reconciliar") >= 2
    assert c.provedor.ordem[y] == [y1.operacao_id, y2.operacao_id]
    assert motivos(c.alertas, x1.operacao_id) == ["resultado_desconhecido"]

    # Um instante antes do prazo ainda segura.
    c.relogio.agora = INICIO + PRAZO - ESPERA
    ciclo(c.despachante, banco, A)
    assert c.provedor.tipos(x2.operacao_id) == []

    # Vencido o prazo: x1 escala com alerta, nunca é reenviada, e x2 sai.
    c.relogio.agora = INICIO + PRAZO + ESPERA
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert situacao(banco, A, x1.operacao_id).estado == EstadoDaOperacao.ESCALADA
    assert motivos(c.alertas, x1.operacao_id) == [
        "resultado_desconhecido",
        "prazo_de_reconciliacao",
    ]
    assert c.provedor.tipos(x1.operacao_id).count("executar") == 1
    assert c.provedor.ordem[x] == [x1.operacao_id, x2.operacao_id]
    assert situacao(banco, A, x2.operacao_id).estado == EstadoDaOperacao.ACEITA
    for operacao in (x1, x2, y1, y2):
        chave = situacao(banco, A, operacao.operacao_id).chave_idempotencia
        assert len(c.provedor.efeitos[chave]) == 1


def test_dois_dispatchers_preservam_a_ordem_de_submissao(
    banco: Engine, chaves: dict[str, Any], novo_engine: Callable[[], Engine]
) -> None:
    from core.efeitos.api import EstadoDaOperacao

    provedor = ProvedorFalso(atraso=0.003)
    base = cena(chaves, provedor=provedor)
    despachantes = [
        (
            cena(
                chaves,
                provedor=provedor,
                conferente=base.conferente,
                relogio=base.relogio,
                alertas=base.alertas,
            ).despachante,
            novo_engine(),
        )
        for _ in range(2)
    ]
    destinatarios = [uuid4(), uuid4(), uuid4()]
    por_registrador = 15
    total = 2 * por_registrador
    submetidas: dict[int, dict[UUID, list[UUID]]] = {0: defaultdict(list), 1: defaultdict(list)}
    erros: list[BaseException] = []
    parar = threading.Event()

    def registrador(indice: int, engine: Engine) -> None:
        try:
            for n in range(por_registrador):
                destino = destinatarios[(n + indice) % len(destinatarios)]
                feita = registrar(engine, chaves[A], A, destinatario=destino)
                submetidas[indice][destino].append(feita.operacao_id)
        except BaseException as exc:  # noqa: BLE001 - anotado e conferido abaixo
            erros.append(exc)

    def despachar(despachante: Any, engine: Engine) -> None:
        try:
            while not parar.is_set():
                if not ciclo(despachante, engine, A):
                    parar.wait(0.005)
        except BaseException as exc:  # noqa: BLE001 - anotado e conferido abaixo
            erros.append(exc)

    # Despachantes e registradores rodam juntos: a fila cresce enquanto é consumida.
    threads = [threading.Thread(target=despachar, args=par) for par in despachantes]
    threads += [threading.Thread(target=registrador, args=(i, novo_engine())) for i in range(2)]
    for t in threads:
        t.start()
    concluiu = esperar(lambda: len(provedor.executadas()) >= total or bool(erros), limite=60)
    # Mais um pouco, para um envio duplicado ter tempo de aparecer.
    parar.wait(0.3)
    parar.set()
    for t in threads:
        t.join(timeout=30)
    assert erros == [], [type(e).__name__ for e in erros]
    assert concluiu, f"enviou {len(provedor.executadas())} de {total}"

    executadas = provedor.executadas()
    assert len(executadas) == total and len(set(executadas)) == total, "envio repetido"
    assert provedor.violacoes == [], provedor.violacoes
    for destino in destinatarios:
        ordem = provedor.ordem[destino]
        sequencias = [situacao(banco, A, o).sequencia for o in ordem]
        assert sequencias == list(range(1, len(ordem) + 1)), "fora da ordem de sequência"
        for indice in (0, 1):
            minhas = submetidas[indice][destino]
            assert [o for o in ordem if o in set(minhas)] == minhas, "fora da ordem de submissão"
    for operacao in executadas:
        assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ACEITA
    assert all(len(saidas) == 1 for saidas in provedor.efeitos.values())
