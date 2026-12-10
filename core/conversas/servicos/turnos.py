"""Worker do turno: reivindicação por conversa, com prazo e geração (C0.6; ADR-02, ADR-82, ADR-89).

O `bootstrap/` faz o papel do worker e abre as transações; aqui só se recebe a transação da etapa:

1. `reivindicar(tx)`, na transação curta da conta: pega a conversa livre com o envelope pendente
   mais antigo (`core.entrada.api.conversas_pendentes`), trava a linha da conversa com `FOR UPDATE
   SKIP LOCKED`, lê os pendentes dela na ordem de admissão (até `lote`) e grava o prazo e uma
   geração nova. Conversa reivindicada por outro, com prazo em vigor, é pulada.
2. Modelo e rede ficam fora de qualquer transação (F1 e C0.9; nesta tarefa o turno só é
   registrado).
3. `concluir(tx, reivindicacao)`, na transação curta de escrita: revalida geração e prazo com a
   trava da conversa; se perdeu, devolve `None` sem mudar nada. Se vale, registra o turno, tira os
   envelopes da fila (`core.entrada.api.marcar_consumidos`) e libera a conversa.

Nada aqui loga.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection

from core.base.api import (
    ChaveDaConta,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
)
from core.conversas.dominio.turno import (
    EnvelopeJaConsumido,
    LimitesDoTurno,
    Reivindicacao,
    TurnoRegistrado,
)
from core.conversas.infra import repositorio
from core.entrada import api as entrada

__all__ = ["Turnos", "listar_turnos"]


class Turnos:
    """Reivindica e conclui turnos. Não guarda conexão, engine nem trava entre chamadas: dois
    `Turnos` (dois processos do worker) disputam pelo banco.

    `chaves(conta)` devolve a chave da conta sem I/O (roda com a transação aberta).
    """

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        relogio: Callable[[], datetime],
        limites: LimitesDoTurno,
    ) -> None:
        if type(limites) is not LimitesDoTurno:
            raise TypeError("limites precisa ser LimitesDoTurno")
        self._chaves = chaves
        self._relogio = relogio
        self._limites = limites

    def __repr__(self) -> str:
        return "Turnos()"

    def _agora(self) -> datetime:
        agora = self._relogio()
        if not isinstance(agora, datetime) or agora.utcoffset() is None:
            raise ValueError("o relógio precisa devolver data com fuso (UTC)")
        return agora.astimezone(UTC)

    def reivindicar(self, tx: Connection) -> Reivindicacao | None:
        """Etapa 1 do turno; ver o docstring do módulo. `None` se não há conversa livre."""
        conta = conta_da_transacao(tx)
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        agora = self._agora()
        for ref in entrada.conversas_pendentes(tx, limite=self._limites.varredura):
            repositorio.garantir_conversa(tx, conta, novo_id(), ref.canal.id, ref.conversa)
            conversa_id = repositorio.travar_livre(tx, conta, ref.canal.id, ref.conversa, agora)
            if conversa_id is None:
                continue
            envelopes = entrada.envelopes_pendentes(tx, chave, ref, limite=self._limites.lote)
            if not envelopes:
                continue
            geracao = repositorio.reivindicar(
                tx, conta, conversa_id, agora + self._limites.reivindicacao
            )
            return Reivindicacao(
                conta=conta,
                conversa_id=conversa_id,
                conversa=ref,
                geracao=geracao,
                envelopes=tuple(envelopes),
            )
        return None

    def concluir(self, tx: Connection, reivindicacao: Reivindicacao) -> TurnoRegistrado | None:
        """Etapa 3 do turno; ver o docstring do módulo. `None` se a reivindicação não vale mais."""
        if type(reivindicacao) is not Reivindicacao:
            raise TypeError("reivindicacao precisa sair de reivindicar")
        conta = conta_da_transacao(tx)
        if conta != reivindicacao.conta:
            return None
        agora = self._agora()
        conversa_id = reivindicacao.conversa_id
        if not repositorio.travar_reivindicada(
            tx, conta, conversa_id, reivindicacao.geracao, agora
        ):
            return None
        turno_id = novo_id()
        if not repositorio.inserir_turno(tx, conta, turno_id, conversa_id, reivindicacao.geracao):
            return None
        ids = tuple(envelope.id for envelope in reivindicacao.envelopes)
        for posicao, envelope_id in enumerate(ids):
            repositorio.inserir_envelope_do_turno(tx, conta, turno_id, envelope_id, posicao)
        if entrada.marcar_consumidos(tx, ids) != len(ids):
            raise EnvelopeJaConsumido("um envelope da reivindicação já estava fora da fila")
        repositorio.liberar(tx, conta, conversa_id)
        return TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=ids)


def listar_turnos(tx: Connection, conversa_id: uuid.UUID) -> list[TurnoRegistrado]:
    """Turnos da conversa, na ordem em que foram registrados."""
    conta = conta_da_transacao(tx)
    turnos: dict[uuid.UUID, list[uuid.UUID]] = {}
    for linha in repositorio.turnos_da_conversa(tx, conta, conversa_id):
        turno_id = uuid.UUID(str(linha["turno_id"]))
        turnos.setdefault(turno_id, []).append(uuid.UUID(str(linha["envelope_id"])))
    return [
        TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=tuple(envelopes))
        for turno_id, envelopes in turnos.items()
    ]
