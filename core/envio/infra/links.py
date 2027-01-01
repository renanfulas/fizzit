"""SQL de `core.envio_link`. A conta é a da transação; a RLS não deixa ver outra."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import Connection, text


class Registro(NamedTuple):
    pessoa_id: uuid.UUID
    loja_id: uuid.UUID
    pedido_id: str
    resumo: bytes
    expira_em: datetime
    consumido_em: datetime | None
    revogado_em: datetime | None


def conta_da_transacao(tx: Connection) -> str:
    return str(tx.execute(text("SELECT core.base_conta_atual()")).scalar_one())


def inserir(
    tx: Connection,
    link_id: uuid.UUID,
    *,
    pessoa_id: uuid.UUID,
    loja_id: uuid.UUID,
    pedido_id: str,
    resumo: bytes,
    criado_em: datetime,
    expira_em: datetime,
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.envio_link "
            "(tenant_id, id, pessoa_id, loja_id, pedido_id, resumo, criado_em, expira_em) VALUES "
            "(core.base_conta_atual(), :id, :pessoa, :loja, :pedido, :resumo, :criado, :expira)"
        ),
        {
            "id": link_id,
            "pessoa": pessoa_id,
            "loja": loja_id,
            "pedido": pedido_id,
            "resumo": resumo,
            "criado": criado_em,
            "expira": expira_em,
        },
    )


def travar(tx: Connection, link_id: uuid.UUID) -> Registro | None:
    """Trava a linha: duas aberturas do mesmo link passam uma de cada vez."""
    linha = tx.execute(
        text(
            "SELECT pessoa_id, loja_id, pedido_id, resumo, expira_em, consumido_em, revogado_em "
            "FROM core.envio_link WHERE tenant_id = core.base_conta_atual() AND id = :id "
            "FOR UPDATE"
        ),
        {"id": link_id},
    ).one_or_none()
    if linha is None:
        return None
    return Registro(
        linha.pessoa_id,
        linha.loja_id,
        linha.pedido_id,
        bytes(linha.resumo),
        linha.expira_em,
        linha.consumido_em,
        linha.revogado_em,
    )


def consumir(tx: Connection, link_id: uuid.UUID, agora: datetime) -> bool:
    return (
        tx.execute(
            text(
                "UPDATE core.envio_link SET consumido_em = :agora "
                "WHERE tenant_id = core.base_conta_atual() AND id = :id "
                "AND consumido_em IS NULL AND revogado_em IS NULL"
            ),
            {"id": link_id, "agora": agora},
        ).rowcount
        == 1
    )


def revogar_do_pedido(tx: Connection, pedido_id: str, agora: datetime) -> int:
    return tx.execute(
        text(
            "UPDATE core.envio_link SET revogado_em = :agora "
            "WHERE tenant_id = core.base_conta_atual() AND pedido_id = :pedido "
            "AND consumido_em IS NULL AND revogado_em IS NULL"
        ),
        {"pedido": pedido_id, "agora": agora},
    ).rowcount
