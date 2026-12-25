"""SQL da retenção da entrada (issue #230). Recebe a transação de quem chama; nunca confirma nem
desfaz (ADR-82). `antes` é o corte: sai o que é anterior a ele."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID

_IDS = bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))
# O registro do que o atendente fez não tem prazo: apagado, voltaria a trocar quem atende (ADR-115).
_EVENTO_COM_PRAZO = "NOT starts_with(namespace, 'atendente')"


def apagar_envelopes(
    tx: Connection, conta: str, antes: datetime, prazo: timedelta, lote: int
) -> int:
    """Apaga até `lote` envelopes consumidos antes do corte, com as capturas de cada um. O que
    outra transação está devolvendo à fila é pulado.

    `consumido_em` é do relógio do banco, então o `prazo` vale também nele: processo com o relógio
    adiantado não apaga o que acabou de ser consumido.
    """
    ids: list[uuid.UUID] = list(
        tx.execute(
            text(
                "SELECT id FROM core.entrada_envelope WHERE tenant_id = :t AND consumido_em < :a "
                "AND consumido_em < now() - :p ORDER BY consumido_em, id LIMIT :l "
                "FOR UPDATE SKIP LOCKED"
            ),
            {"t": conta, "a": antes, "p": prazo, "l": lote},
        ).scalars()
    )
    if ids:
        for tabela, coluna in (("entrada_captura", "envelope_id"), ("entrada_envelope", "id")):
            tx.execute(
                text(
                    f"DELETE FROM core.{tabela} WHERE tenant_id = :t AND {coluna} = ANY(:ids)"
                ).bindparams(_IDS),
                {"t": conta, "ids": ids},
            )
    return len(ids)


def apagar_eventos(tx: Connection, conta: str, antes: datetime, lote: int) -> int:
    tabela, coluna = "entrada_evento", "recebido_em"
    return _apagar_da_trilha(tx, tabela, coluna, conta, antes, lote, filtro=_EVENTO_COM_PRAZO)


def apagar_descartes(tx: Connection, conta: str, antes: datetime, lote: int) -> int:
    tabela, coluna = "entrada_quarentena_descarte", "descartado_em"
    return _apagar_da_trilha(tx, tabela, coluna, conta, antes, lote)


def _apagar_da_trilha(
    tx: Connection,
    tabela: str,
    coluna: str,
    conta: str,
    antes: datetime,
    lote: int,
    *,
    filtro: str = "true",
) -> int:
    # Sem `FOR UPDATE`: a aplicação não tem `UPDATE` nas trilhas. `MATERIALIZED` escolhe o lote uma
    # vez só; sem isso o plano pode reavaliar a subconsulta e apagar além dele.
    resultado: Any = tx.execute(
        text(
            f"WITH alvo AS MATERIALIZED (SELECT id FROM core.{tabela} WHERE tenant_id = :t "
            f"AND {coluna} < :a AND {filtro} ORDER BY {coluna}, id LIMIT :l) "
            f"DELETE FROM core.{tabela} x USING alvo WHERE x.tenant_id = :t AND x.id = alvo.id"
        ),
        {"t": conta, "a": antes, "l": lote},
    )
    return int(resultado.rowcount)


def ha_vencido(
    tx: Connection,
    conta: str,
    *,
    quarentena: datetime,
    envelope: datetime,
    evento: datetime,
    descarte: datetime,
) -> bool:
    """`True` se alguma tabela ainda tem linha anterior ao corte dela."""
    return bool(
        tx.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM core.entrada_quarentena "
                "WHERE tenant_id = :t AND expira_em < :q) "
                "OR EXISTS (SELECT 1 FROM core.entrada_envelope "
                "WHERE tenant_id = :t AND consumido_em < :n) "
                "OR EXISTS (SELECT 1 FROM core.entrada_evento "
                f"WHERE tenant_id = :t AND recebido_em < :e AND {_EVENTO_COM_PRAZO}) "
                "OR EXISTS (SELECT 1 FROM core.entrada_quarentena_descarte "
                "WHERE tenant_id = :t AND descartado_em < :d)"
            ),
            {"t": conta, "q": quarentena, "n": envelope, "e": evento, "d": descarte},
        ).scalar_one()
    )
