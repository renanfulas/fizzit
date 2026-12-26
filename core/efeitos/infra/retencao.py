"""Prazo da carga das operações terminadas (issue #230; ADR-130).

Apaga só a carga, que é o texto enviado ao cliente. A linha fica: a origem dela é o que impede
repetir o efeito. Operação em aberto, escalada ou com a entrega ainda acompanhada conserva a carga,
e o `CHECK` da tabela recusa o contrário. Recebe a transação e nunca confirma nem desfaz (ADR-82).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from core.base.api import conta_da_transacao
from core.efeitos.infra.repositorio import TABELA

PRAZO_MINIMO_DA_CARGA = timedelta(days=1)

# As mesmas condições do índice `efeitos_operacao_carga_idx`.
_COM_CARGA_A_VENCER = (
    "tenant_id = :t AND carga_cifrada IS NOT NULL "
    "AND estado IN ('aceita', 'falhou', 'bloqueada') AND status_proxima_em IS NULL "
    "AND atualizada_em < :a"
)


def _utc(valor: datetime) -> datetime:
    if not isinstance(valor, datetime) or valor.utcoffset() != timedelta(0):
        raise ValueError("a data precisa estar em UTC")
    return valor


def apagar_cargas_vencidas(tx: Connection, *, agora: datetime, prazo: timedelta, lote: int) -> int:
    """Apaga a carga de até `lote` operações da conta terminadas há mais de `prazo` e diz quantas;
    repita enquanto vier cheio.

    `atualizada_em` é do relógio do banco, então o prazo vale também nele: processo com o relógio
    adiantado não apaga o que acabou de sair.
    """
    if type(lote) is not int or lote < 1:
        raise ValueError("lote precisa ser inteiro positivo")
    if prazo < PRAZO_MINIMO_DA_CARGA:
        raise ValueError("prazo precisa ser de ao menos 1 dia")
    corte = _utc(agora) - prazo
    resultado: Any = tx.execute(
        text(
            f"WITH alvo AS MATERIALIZED (SELECT id FROM {TABELA} WHERE {_COM_CARGA_A_VENCER} "
            "AND atualizada_em < now() - :p ORDER BY atualizada_em, id LIMIT :l "
            f"FOR UPDATE SKIP LOCKED) UPDATE {TABELA} o SET carga_cifrada = NULL FROM alvo "
            "WHERE o.tenant_id = :t AND o.id = alvo.id"
        ),
        {"t": conta_da_transacao(tx), "a": corte, "p": prazo, "l": lote},
    )
    return int(resultado.rowcount)


def ha_carga_vencida(tx: Connection, *, antes: datetime) -> bool:
    """`True` se a conta ainda guarda a carga de operação terminada antes de `antes`."""
    return bool(
        tx.execute(
            text(f"SELECT EXISTS (SELECT 1 FROM {TABELA} WHERE {_COM_CARGA_A_VENCER})"),
            {"t": conta_da_transacao(tx), "a": _utc(antes)},
        ).scalar_one()
    )
