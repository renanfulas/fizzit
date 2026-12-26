"""SQL do registro de decisão. Recebe a transação de quem chama; nunca confirma (ADR-82).

O conteúdo só chega aqui cifrado. Toda consulta filtra pela conta da sessão além da RLS.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, text


def inserir(
    tx: Connection,
    conta: str,
    *,
    turno: UUID,
    conversa: UUID,
    marca: UUID,
    loja: UUID,
    versao: int,
    conteudo: bytes,
    registrada_em: datetime,
    expira_em: datetime,
) -> bool:
    """Falso se o turno já tem registro."""
    nova = tx.execute(
        text(
            "INSERT INTO core.kernel_decisao (tenant_id, turno_id, conversa_id, marca_id, loja_id, "
            "configuracao_versao, conteudo, registrada_em, expira_em) "
            "VALUES (:t, :turno, :conversa, :marca, :loja, :versao, :conteudo, :em, :expira) "
            "ON CONFLICT (tenant_id, turno_id) DO NOTHING RETURNING 1"
        ),
        {
            "t": conta,
            "turno": turno,
            "conversa": conversa,
            "marca": marca,
            "loja": loja,
            "versao": versao,
            "conteudo": conteudo,
            "em": registrada_em,
            "expira": expira_em,
        },
    )
    return nova.first() is not None


def ler(tx: Connection, conta: str, turno: UUID) -> Row[Any] | None:
    return tx.execute(
        text(
            "SELECT conversa_id, marca_id, loja_id, configuracao_versao, conteudo, registrada_em, "
            "expira_em FROM core.kernel_decisao WHERE tenant_id = :t AND turno_id = :turno"
        ),
        {"t": conta, "turno": turno},
    ).one_or_none()


def ha_vencida(tx: Connection, conta: str, antes: datetime) -> bool:
    return bool(
        tx.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM core.kernel_decisao "
                "WHERE tenant_id = :t AND expira_em < :a)"
            ),
            {"t": conta, "a": antes},
        ).scalar_one()
    )


def apagar_vencidas(tx: Connection, conta: str, agora: datetime, lote: int) -> int:
    return tx.execute(
        text(
            "DELETE FROM core.kernel_decisao WHERE tenant_id = :t AND turno_id IN ("
            "SELECT turno_id FROM core.kernel_decisao WHERE tenant_id = :t AND expira_em <= :agora "
            "ORDER BY expira_em LIMIT :lote FOR UPDATE SKIP LOCKED)"
        ),
        {"t": conta, "agora": agora, "lote": lote},
    ).rowcount
