"""SQL de `conversas`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Tabelas em `migrations/core/202612101110_claude_conversas_turno.sql`, com RLS forçada. Só ids:
nenhum parâmetro leva texto do cliente. O `tenant_id` gravado é sempre a conta da transação.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, text

from core.base.api import novo_id


def garantir_conversa(tx: Connection, conta: str, canal_id: str, conversa: str) -> uuid.UUID:
    """Id da conversa no core, criado na primeira vez; estável para o mesmo canal e conversa."""
    criada = tx.execute(
        text(
            "INSERT INTO core.conversas_conversa (tenant_id, id, canal_id, conversa) "
            "VALUES (:t, :i, :c, :v) "
            "ON CONFLICT (tenant_id, canal_id, conversa) DO NOTHING RETURNING id"
        ),
        {"t": conta, "i": novo_id(), "c": canal_id, "v": conversa},
    ).scalar_one_or_none()
    if criada is not None:
        return uuid.UUID(str(criada))
    existente = tx.execute(
        text(
            "SELECT id FROM core.conversas_conversa "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    ).scalar_one()
    return uuid.UUID(str(existente))


def reivindicar(
    tx: Connection, conta: str, conversa_id: uuid.UUID, agora: datetime, ate: datetime
) -> int | None:
    """Reivindica a conversa livre (sem prazo ou com prazo vencido) e devolve a geração nova.

    `None` se outra transação segura a linha (`SKIP LOCKED`) ou se a reivindicação de outro worker
    ainda vale. A condição é reavaliada na versão mais recente da linha travada.
    """
    valor = tx.execute(
        text(
            "UPDATE core.conversas_conversa SET geracao = geracao + 1, reivindicada_ate = :ate "
            "WHERE tenant_id = :t AND id = ("
            "SELECT id FROM core.conversas_conversa WHERE tenant_id = :t AND id = :i "
            "AND (reivindicada_ate IS NULL OR reivindicada_ate <= :agora) "
            "FOR UPDATE SKIP LOCKED) RETURNING geracao"
        ),
        {"t": conta, "i": conversa_id, "agora": agora, "ate": ate},
    ).scalar_one_or_none()
    return None if valor is None else int(valor)


def travar_reivindicacao(
    tx: Connection, conta: str, conversa_id: uuid.UUID, geracao: int, agora: datetime
) -> bool:
    """Trava a linha se a reivindicação `geracao` ainda vale (mesma geração, prazo em vigor)."""
    valor = tx.execute(
        text(
            "SELECT 1 FROM core.conversas_conversa WHERE tenant_id = :t AND id = :i "
            "AND geracao = :g AND reivindicada_ate > :agora FOR UPDATE"
        ),
        {"t": conta, "i": conversa_id, "g": geracao, "agora": agora},
    ).scalar_one_or_none()
    return valor is not None


def liberar(tx: Connection, conta: str, conversa_id: uuid.UUID) -> None:
    tx.execute(
        text(
            "UPDATE core.conversas_conversa SET reivindicada_ate = NULL "
            "WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": conversa_id},
    )


def registrar_turno(
    tx: Connection,
    conta: str,
    turno_id: uuid.UUID,
    conversa_id: uuid.UUID,
    geracao: int,
    registrado_em: datetime,
    envelopes: Sequence[uuid.UUID],
) -> bool:
    """Registra o turno e seus envelopes; `False` se a geração já tinha turno."""
    criado = tx.execute(
        text(
            "INSERT INTO core.conversas_turno (tenant_id, id, conversa_id, geracao, registrado_em) "
            "VALUES (:t, :i, :c, :g, :r) "
            "ON CONFLICT (tenant_id, conversa_id, geracao) DO NOTHING RETURNING id"
        ),
        {"t": conta, "i": turno_id, "c": conversa_id, "g": geracao, "r": registrado_em},
    ).scalar_one_or_none()
    if criado is None:
        return False
    for posicao, envelope_id in enumerate(envelopes):
        tx.execute(
            text(
                "INSERT INTO core.conversas_turno_envelope "
                "(tenant_id, envelope_id, turno_id, posicao) VALUES (:t, :e, :i, :p)"
            ),
            {"t": conta, "e": envelope_id, "i": turno_id, "p": posicao},
        )
    return True


def listar_turnos(
    tx: Connection, conta: str, conversa_id: uuid.UUID
) -> list[tuple[uuid.UUID, tuple[uuid.UUID, ...]]]:
    """Turnos da conversa na ordem de registro (geração), cada um com os envelopes em ordem."""
    turnos = tx.execute(
        text(
            "SELECT id FROM core.conversas_turno WHERE tenant_id = :t AND conversa_id = :c "
            "ORDER BY geracao"
        ),
        {"t": conta, "c": conversa_id},
    ).all()
    saida: list[tuple[uuid.UUID, tuple[uuid.UUID, ...]]] = []
    for (turno_id,) in turnos:
        envelopes = tx.execute(
            text(
                "SELECT envelope_id FROM core.conversas_turno_envelope "
                "WHERE tenant_id = :t AND turno_id = :i ORDER BY posicao"
            ),
            {"t": conta, "i": turno_id},
        ).all()
        saida.append((turno_id, tuple(e[0] for e in envelopes)))
    return saida
