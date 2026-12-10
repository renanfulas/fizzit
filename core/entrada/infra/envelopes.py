"""SQL do envelope e da captura (C0.6). Recebe a transação de quem chama; nunca confirma nem desfaz
(ADR-82).

Tabelas em `migrations/core/202612101100_claude_entrada_envelope.sql`, com RLS forçada. Nenhum
parâmetro leva dado pessoal em claro: remetente, id da mensagem e texto chegam já cifrados. O
`tenant_id` gravado é sempre a conta da transação.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, RowMapping, text

from core.base.api import novo_id


@dataclass(frozen=True, repr=False)
class LinhaDoEnvelope:
    """O que o envelope grava; os campos pessoais já cifrados."""

    namespace: str
    id_evento: str
    canal_id: str
    conversa: str
    remetente_cifrado: bytes
    id_mensagem_cifrado: bytes
    texto_cifrado: bytes | None
    midias: tuple[str, ...]
    recebido_em: datetime
    atrasado: bool

    def __repr__(self) -> str:
        return "LinhaDoEnvelope(<oculta>)"


def inserir_envelope(tx: Connection, conta: str, ident: uuid.UUID, linha: LinhaDoEnvelope) -> bool:
    """Grava o envelope; `False` se o evento `(namespace, id_evento)` já tinha envelope."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_envelope (tenant_id, id, namespace, id_evento, canal_id, "
            "conversa, remetente_cifrado, id_mensagem_cifrado, texto_cifrado, midias, "
            "recebido_em, atrasado) VALUES (:t, :i, :n, :e, :c, :v, :r, :m, :x, :md, :rec, :a) "
            "ON CONFLICT (tenant_id, namespace, id_evento) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": linha.namespace,
            "e": linha.id_evento,
            "c": linha.canal_id,
            "v": linha.conversa,
            "r": linha.remetente_cifrado,
            "m": linha.id_mensagem_cifrado,
            "x": linha.texto_cifrado,
            "md": list(linha.midias),
            "rec": linha.recebido_em,
            "a": linha.atrasado,
        },
    ).scalar_one_or_none()
    return valor is not None


def inserir_capturas(
    tx: Connection, conta: str, envelope_id: uuid.UUID, midias: Sequence[str]
) -> None:
    for posicao, midia in enumerate(midias):
        tx.execute(
            text(
                "INSERT INTO core.entrada_captura "
                "(tenant_id, id, envelope_id, posicao, midia, estado) "
                "VALUES (:t, :i, :e, :p, :m, 'pendente')"
            ),
            {"t": conta, "i": novo_id(), "e": envelope_id, "p": posicao, "m": midia},
        )


_COLUNAS = (
    "id, canal_id, conversa, remetente_cifrado, id_mensagem_cifrado, texto_cifrado, midias, "
    "recebido_em, atrasado"
)


def conversas_pendentes(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    """`canal_id` e `conversa` com envelope pendente, pelo pendente mais antigo de cada uma."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM ("
                "SELECT DISTINCT ON (canal_id, conversa) canal_id, conversa, recebido_em, id "
                "FROM core.entrada_envelope WHERE tenant_id = :t AND consumido_em IS NULL "
                "ORDER BY canal_id, conversa, recebido_em, id) AS primeiras "
                "ORDER BY recebido_em, id LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )


def envelopes_pendentes(
    tx: Connection, conta: str, canal_id: str, conversa: str, limite: int
) -> Sequence[RowMapping]:
    return (
        tx.execute(
            text(
                f"SELECT {_COLUNAS} FROM core.entrada_envelope WHERE tenant_id = :t "
                "AND canal_id = :c AND conversa = :v AND consumido_em IS NULL "
                "ORDER BY recebido_em, id LIMIT :l"
            ),
            {"t": conta, "c": canal_id, "v": conversa, "l": limite},
        )
        .mappings()
        .all()
    )


def ler_envelope(tx: Connection, conta: str, ident: uuid.UUID) -> RowMapping | None:
    return (
        tx.execute(
            text(f"SELECT {_COLUNAS} FROM core.entrada_envelope WHERE tenant_id = :t AND id = :i"),
            {"t": conta, "i": ident},
        )
        .mappings()
        .first()
    )


def marcar_consumidos(tx: Connection, conta: str, idents: Sequence[uuid.UUID]) -> int:
    resultado = tx.execute(
        text(
            "UPDATE core.entrada_envelope SET consumido_em = now() "
            "WHERE tenant_id = :t AND id = ANY(:ids) AND consumido_em IS NULL"
        ),
        {"t": conta, "ids": list(idents)},
    )
    return int(resultado.rowcount)


def capturas_pendentes(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    return (
        tx.execute(
            text(
                "SELECT envelope_id, midia FROM core.entrada_captura "
                "WHERE tenant_id = :t AND estado = 'pendente' "
                "ORDER BY envelope_id, posicao LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )
