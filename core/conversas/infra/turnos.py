"""Worker do turno: uma conversa por vez, em ordem (ADR-02, ADR-82, ADR-89).

O `bootstrap/` roda o ciclo em transações curtas distintas, abertas por ele:

1. `reivindicar(tx)`: pega a conversa livre com o envelope pendente mais antigo, reivindica-a por
   prazo com geração nova e lê os pendentes dela, em ordem, até o lote.
2. Fora de qualquer transação: o que o turno faz com os envelopes (F1, C0.9: modelo, rascunho,
   resposta). Nesta tarefa nada acontece aqui.
3. `concluir(tx, reivindicacao)`: revalida geração e prazo sob trava da linha da conversa; se a
   reivindicação se perdeu, devolve `None` sem mudar nada; senão registra o turno, tira os
   envelopes da fila (`core.entrada.api.marcar_consumidos`) e libera a conversa.

Não guarda conexão, engine nem trava entre chamadas: vários `Turnos` (vários processos) disputam
pelo banco. Nada aqui loga nem guarda texto do cliente.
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
    LimitesDoTurno,
    Reivindicacao,
    ReivindicacaoDeOutraConta,
    TurnoRegistrado,
)
from core.conversas.infra import repositorio
from core.entrada import api as entrada


class Turnos:
    """Reivindica e conclui turnos de conversa na conta da transação recebida."""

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
        """Etapa 1: reivindica a conversa livre mais antiga com pendência; `None` se não há."""
        conta = conta_da_transacao(tx)
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        agora = self._agora()
        ate = agora + self._limites.reivindicacao
        for ref in entrada.conversas_pendentes(tx, limite=self._limites.candidatas):
            conversa_id = repositorio.garantir_conversa(tx, conta, ref.canal.id, ref.conversa)
            geracao = repositorio.reivindicar(tx, conta, conversa_id, agora, ate)
            if geracao is None:
                continue
            envelopes = entrada.envelopes_pendentes(tx, chave, ref, limite=self._limites.lote)
            if not envelopes:
                # Outro worker concluiu entre a leitura da fila e a reivindicação.
                repositorio.liberar(tx, conta, conversa_id)
                continue
            return Reivindicacao(
                conta=conta,
                conversa_id=conversa_id,
                conversa=ref,
                geracao=geracao,
                envelopes=tuple(envelopes),
            )
        return None

    def concluir(self, tx: Connection, reivindicacao: Reivindicacao) -> TurnoRegistrado | None:
        """Etapa 3: registra o turno se a reivindicação ainda vale; senão `None`, sem mudar nada.

        Repetir o mesmo `concluir` devolve `None`: a conversa já foi liberada.
        """
        if type(reivindicacao) is not Reivindicacao:
            raise TypeError("reivindicacao precisa sair de reivindicar")
        conta = conta_da_transacao(tx)
        if conta != reivindicacao.conta:
            raise ReivindicacaoDeOutraConta("a reivindicação não é da conta da transação")
        agora = self._agora()
        conversa_id = reivindicacao.conversa_id
        if not repositorio.travar_reivindicacao(
            tx, conta, conversa_id, reivindicacao.geracao, agora
        ):
            return None
        ids = [e.id for e in reivindicacao.envelopes]
        turno_id = novo_id()
        if not repositorio.registrar_turno(
            tx, conta, turno_id, conversa_id, reivindicacao.geracao, agora, ids
        ):
            return None
        if entrada.marcar_consumidos(tx, ids) != len(ids):
            # Só acontece se a serialização falhou: desfaz a etapa inteira em vez de registrar
            # um envelope em dois turnos.
            raise RuntimeError("envelope do turno já tinha sido consumido")
        repositorio.liberar(tx, conta, conversa_id)
        return TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=tuple(ids))


def listar_turnos(tx: Connection, conversa_id: uuid.UUID) -> list[TurnoRegistrado]:
    """Turnos da conversa na conta da transação, na ordem em que foram registrados."""
    if not isinstance(conversa_id, uuid.UUID):
        raise TypeError("conversa_id precisa ser UUID")
    conta = conta_da_transacao(tx)
    return [
        TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=envelopes)
        for turno_id, envelopes in repositorio.listar_turnos(tx, conta, conversa_id)
    ]
