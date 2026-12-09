"""SQL de `entrada`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Tabelas (`migrations/core/202612091100_claude_entrada_quarentena.sql`), todas com RLS forçada:

- `core.entrada_evento`: deduplicação durável da admissão na conta, por `(tenant_id, namespace,
  id_evento)`; nenhum conteúdo.
- `core.entrada_quarentena`: só na pseudo-conta da quarentena; o conteúdo só em
  `conteudo_cifrado`.
- `core.entrada_quarentena_descarte`: registro sem conteúdo do que venceu.

Nenhum parâmetro leva corpo em claro: só o cifrado. O `tenant_id` gravado é sempre a conta da
transação (lida por quem chama com `conta_da_transacao`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from core.base.api import novo_id

# Trava consultiva da quarentena da célula, por transação: serializa as gravações para que dois
# `gravar` concorrentes não passem juntos do limite de backlog.
_TRAVA_DA_QUARENTENA = 0x656E74726164_01


def registrar_evento(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    namespace: str,
    conexao: str,
    id_evento: str,
    resumo: bytes,
    recebido_em: datetime,
) -> bytes | None:
    """Registra o evento admitido e devolve `None`; se o par `(namespace, id_evento)` já existia,
    nada grava e devolve o `resumo` do registro anterior."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_evento "
            "(tenant_id, id, namespace, conexao, id_evento, resumo, recebido_em) "
            "VALUES (:t, :i, :n, :c, :e, :h, :r) "
            "ON CONFLICT (tenant_id, namespace, id_evento) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": namespace,
            "c": conexao,
            "e": id_evento,
            "h": resumo,
            "r": recebido_em,
        },
    ).scalar_one_or_none()
    if valor is not None:
        return None
    return bytes(
        tx.execute(
            text(
                "SELECT resumo FROM core.entrada_evento "
                "WHERE tenant_id = :t AND namespace = :n AND id_evento = :e"
            ),
            {"t": conta, "n": namespace, "e": id_evento},
        ).scalar_one()
    )


def travar_quarentena(tx: Connection) -> None:
    tx.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _TRAVA_DA_QUARENTENA})


def resumo_na_quarentena(
    tx: Connection, conta: str, namespace: str, id_evento: str
) -> bytes | None:
    """`resumo` do item `(namespace, id_evento)` na quarentena, ou `None` se não está lá."""
    valor = tx.execute(
        text(
            "SELECT resumo FROM core.entrada_quarentena "
            "WHERE tenant_id = :t AND namespace = :n AND id_evento = :e"
        ),
        {"t": conta, "n": namespace, "e": id_evento},
    ).scalar_one_or_none()
    return None if valor is None else bytes(valor)


def contar_backlog(
    tx: Connection, conta: str, ate: int, namespace: str | None = None, conexao: str | None = None
) -> int:
    """Itens na quarentena (da origem, se dada), contando no máximo `ate`."""
    filtro = ""
    parametros: dict[str, Any] = {"t": conta, "ate": ate}
    if namespace is not None and conexao is not None:
        filtro = " AND namespace = :n AND conexao = :c"
        parametros.update(n=namespace, c=conexao)
    return int(
        tx.execute(
            text(
                "SELECT count(*) FROM (SELECT 1 FROM core.entrada_quarentena "
                f"WHERE tenant_id = :t{filtro} LIMIT :ate) AS limitados"
            ),
            parametros,
        ).scalar_one()
    )


def inserir_na_quarentena(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    namespace: str,
    conexao: str,
    id_evento: str,
    cifrado: bytes,
    resumo: bytes,
    recebido_em: datetime,
    expira_em: datetime,
) -> bool:
    """Grava o item cifrado; `False` se o par `(namespace, id_evento)` já estava lá."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_quarentena (tenant_id, id, namespace, conexao, id_evento, "
            "conteudo_cifrado, resumo, recebido_em, expira_em) "
            "VALUES (:t, :i, :n, :c, :e, :x, :h, :r, :v) "
            "ON CONFLICT (tenant_id, namespace, id_evento) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": namespace,
            "c": conexao,
            "e": id_evento,
            "x": cifrado,
            "h": resumo,
            "r": recebido_em,
            "v": expira_em,
        },
    ).scalar_one_or_none()
    return valor is not None


def listar_da_origem(
    tx: Connection, conta: str, namespace: str, conexao: str, agora: datetime, limite: int
) -> Sequence[RowMapping]:
    """Itens da origem ainda no prazo (`expira_em > agora`), mesmo sem o descarte ter rodado."""
    return (
        tx.execute(
            text(
                "SELECT id, namespace, conexao, id_evento, conteudo_cifrado, recebido_em, "
                "expira_em FROM core.entrada_quarentena "
                "WHERE tenant_id = :t AND namespace = :n AND conexao = :c "
                "AND expira_em > :agora ORDER BY recebido_em, id LIMIT :limite"
            ),
            {"t": conta, "n": namespace, "c": conexao, "agora": agora, "limite": limite},
        )
        .mappings()
        .all()
    )


def apagar(tx: Connection, conta: str, ident: uuid.UUID) -> bool:
    valor = tx.execute(
        text("DELETE FROM core.entrada_quarentena WHERE tenant_id = :t AND id = :i RETURNING id"),
        {"t": conta, "i": ident},
    ).scalar_one_or_none()
    return valor is not None


_REGISTRAR_DESCARTE = text(
    "INSERT INTO core.entrada_quarentena_descarte (tenant_id, id, namespace, conexao, "
    "id_evento, recebido_em, descartado_em) VALUES (:t, :i, :n, :c, :e, :r, :d) "
    "ON CONFLICT (tenant_id, namespace, id_evento, recebido_em) DO NOTHING "
    "RETURNING namespace, conexao, id_evento, recebido_em"
)


def descartar_vencidas(
    tx: Connection, conta: str, agora: datetime, lote: int
) -> Sequence[RowMapping]:
    """Apaga até `lote` itens com `expira_em <= agora` e grava o registro sem conteúdo de cada um.

    Devolve `namespace`, `conexao`, `id_evento`, `recebido_em` dos registros novos (o mesmo item
    descartado de novo não duplica o registro).
    """
    vencidas = (
        tx.execute(
            text(
                "DELETE FROM core.entrada_quarentena WHERE tenant_id = :t AND id IN ("
                "SELECT id FROM core.entrada_quarentena WHERE tenant_id = :t "
                "AND expira_em <= :agora ORDER BY expira_em, id LIMIT :lote "
                "FOR UPDATE SKIP LOCKED) "
                "RETURNING namespace, conexao, id_evento, recebido_em"
            ),
            {"t": conta, "agora": agora, "lote": lote},
        )
        .mappings()
        .all()
    )
    registrados: list[RowMapping] = []
    for linha in vencidas:
        novo = (
            tx.execute(
                _REGISTRAR_DESCARTE,
                {
                    "t": conta,
                    "i": novo_id(),
                    "n": linha["namespace"],
                    "c": linha["conexao"],
                    "e": linha["id_evento"],
                    "r": linha["recebido_em"],
                    "d": agora,
                },
            )
            .mappings()
            .first()
        )
        if novo is not None:
            registrados.append(novo)
    return registrados
