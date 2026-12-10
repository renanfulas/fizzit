"""SQL do envelope e da captura (C0.6). Recebe a transação de quem chama; nunca confirma nem desfaz
(ADR-82).

Tabelas em `migrations/core/202612101200_claude_entrada_envelope.sql`. Nenhum parâmetro leva
remetente, id da mensagem ou texto em claro: só o cifrado. O `tenant_id` gravado é sempre a conta
da transação (lida por quem chama com `conta_da_transacao`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.types import Text

_COLUNAS = (
    "id, canal_id, conversa, remetente_cifrado, id_mensagem_cifrado, texto_cifrado, midias, "
    "recebido_em, atrasado"
)


@dataclass(frozen=True, repr=False)
class EnvelopeCifrado:
    """Linha a gravar: os campos pessoais já cifrados. `repr` sem nenhum campo."""

    ident: uuid.UUID
    namespace: str
    id_evento: str
    canal_id: str
    conversa: str
    remetente: bytes
    id_mensagem: bytes
    texto: bytes | None
    midias: tuple[str, ...]
    recebido_em: datetime
    atrasado: bool

    def __repr__(self) -> str:
        return "EnvelopeCifrado(<oculto>)"


def inserir(tx: Connection, conta: str, linha: EnvelopeCifrado) -> bool:
    """Grava o envelope; `False` se o evento `(namespace, id_evento)` já tinha envelope."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_envelope (tenant_id, id, namespace, id_evento, canal_id, "
            "conversa, remetente_cifrado, id_mensagem_cifrado, texto_cifrado, midias, "
            "recebido_em, atrasado) VALUES (:t, :i, :n, :e, :c, :v, :r, :m, :x, :md, :rc, :a) "
            "ON CONFLICT (tenant_id, namespace, id_evento) DO NOTHING RETURNING id"
        ).bindparams(bindparam("md", type_=ARRAY(Text))),
        {
            "t": conta,
            "i": linha.ident,
            "n": linha.namespace,
            "e": linha.id_evento,
            "c": linha.canal_id,
            "v": linha.conversa,
            "r": linha.remetente,
            "m": linha.id_mensagem,
            "x": linha.texto,
            "md": list(linha.midias),
            "rc": linha.recebido_em,
            "a": linha.atrasado,
        },
    ).scalar_one_or_none()
    return valor is not None


def inserir_captura(
    tx: Connection, conta: str, ident: uuid.UUID, envelope_id: uuid.UUID, posicao: int, midia: str
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.entrada_captura (tenant_id, id, envelope_id, posicao, midia) "
            "VALUES (:t, :i, :e, :p, :m)"
        ),
        {"t": conta, "i": ident, "e": envelope_id, "p": posicao, "m": midia},
    )


def conversas_pendentes(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    """`canal_id` e `conversa` com envelope pendente, pela ordem do pendente mais antigo."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM (SELECT DISTINCT ON (canal_id, conversa) "
                "canal_id, conversa, admitido_em, id FROM core.entrada_envelope "
                "WHERE tenant_id = :t AND consumido_em IS NULL "
                "ORDER BY canal_id, conversa, admitido_em, id) AS mais_antigo "
                "ORDER BY admitido_em, id LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )


def pendentes_da_conversa(
    tx: Connection, conta: str, canal_id: str, conversa: str, limite: int
) -> Sequence[RowMapping]:
    return (
        tx.execute(
            text(
                f"SELECT {_COLUNAS} FROM core.entrada_envelope "
                "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v "
                "AND consumido_em IS NULL ORDER BY admitido_em, id LIMIT :l"
            ),
            {"t": conta, "c": canal_id, "v": conversa, "l": limite},
        )
        .mappings()
        .all()
    )


def ler(tx: Connection, conta: str, ident: uuid.UUID) -> RowMapping | None:
    return (
        tx.execute(
            text(f"SELECT {_COLUNAS} FROM core.entrada_envelope WHERE tenant_id = :t AND id = :i"),
            {"t": conta, "i": ident},
        )
        .mappings()
        .first()
    )


def marcar_consumidos(tx: Connection, conta: str, ids: Sequence[uuid.UUID]) -> int:
    """Marca como consumidos os pendentes da lista; devolve quantos mudaram."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_envelope SET consumido_em = clock_timestamp() "
            "WHERE tenant_id = :t AND id = ANY(:ids) AND consumido_em IS NULL"
        ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))),
        {"t": conta, "ids": list(ids)},
    )
    return int(resultado.rowcount)


def capturas_pendentes(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    return (
        tx.execute(
            text(
                "SELECT envelope_id, midia FROM core.entrada_captura "
                "WHERE tenant_id = :t AND estado = 'pendente' "
                "ORDER BY criada_em, envelope_id, posicao LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )
