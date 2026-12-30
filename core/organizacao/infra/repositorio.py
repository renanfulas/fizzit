"""SQL de `organizacao`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

A conta vem da sessão (`SET LOCAL app.tenant_id`), nunca de parâmetro de quem chama; a RLS confere
de novo no banco (ADR-18, ADR-42).
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from core.base.api import conta_da_transacao, novo_id


def inserir_empresa(tx: Connection, nome: str) -> uuid.UUID:
    ident = novo_id()
    tx.execute(
        text("INSERT INTO core.organizacao_empresa (tenant_id, id, nome) VALUES (:t, :i, :n)"),
        {"t": conta_da_transacao(tx), "i": ident, "n": nome},
    )
    return ident


def gravar_nome_cadastral(tx: Connection, conta: str, empresa_id: uuid.UUID, nome: bytes) -> bool:
    """`False`: a empresa não é da conta da transação."""
    return (
        tx.execute(
            text(
                "UPDATE core.organizacao_empresa SET nome_cadastral_cifrado = :n "
                "WHERE tenant_id = :t AND id = :i"
            ),
            {"t": conta, "i": empresa_id, "n": nome},
        ).rowcount
        == 1
    )


def ler_nome_cadastral(tx: Connection, conta: str, empresa_id: uuid.UUID) -> bytes | None:
    achado = tx.execute(
        text(
            "SELECT nome_cadastral_cifrado FROM core.organizacao_empresa "
            "WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": empresa_id},
    ).scalar_one_or_none()
    return None if achado is None else bytes(achado)


def ler_nome_da_loja(tx: Connection, loja_id: uuid.UUID) -> str | None:
    achado = tx.execute(
        text("SELECT nome FROM core.organizacao_loja WHERE tenant_id = :t AND id = :i"),
        {"t": conta_da_transacao(tx), "i": loja_id},
    ).scalar_one_or_none()
    return None if achado is None else str(achado)


def inserir_marca(tx: Connection, nome: str) -> uuid.UUID:
    ident = novo_id()
    tx.execute(
        text("INSERT INTO core.organizacao_marca (tenant_id, id, nome) VALUES (:t, :i, :n)"),
        {"t": conta_da_transacao(tx), "i": ident, "n": nome},
    )
    return ident


def inserir_loja(tx: Connection, empresa_id: uuid.UUID, nome: str, fuso: str) -> uuid.UUID:
    ident = novo_id()
    tx.execute(
        text(
            "INSERT INTO core.organizacao_loja (tenant_id, id, empresa_id, nome, fuso) "
            "VALUES (:t, :i, :e, :n, :f)"
        ),
        {"t": conta_da_transacao(tx), "i": ident, "e": empresa_id, "n": nome, "f": fuso},
    )
    return ident


def inserir_local_estoque(tx: Connection, nome: str) -> uuid.UUID:
    ident = novo_id()
    tx.execute(
        text(
            "INSERT INTO core.organizacao_local_estoque (tenant_id, id, nome) VALUES (:t, :i, :n)"
        ),
        {"t": conta_da_transacao(tx), "i": ident, "n": nome},
    )
    return ident


def inserir_loja_marca(tx: Connection, loja_id: uuid.UUID, marca_id: uuid.UUID) -> None:
    tx.execute(
        text(
            "INSERT INTO core.organizacao_loja_marca (tenant_id, loja_id, marca_id) "
            "VALUES (:t, :l, :m) ON CONFLICT DO NOTHING"
        ),
        {"t": conta_da_transacao(tx), "l": loja_id, "m": marca_id},
    )


def inserir_local_estoque_loja(
    tx: Connection, local_estoque_id: uuid.UUID, loja_id: uuid.UUID
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.organizacao_local_estoque_loja "
            "(tenant_id, local_estoque_id, loja_id) VALUES (:t, :e, :l) ON CONFLICT DO NOTHING"
        ),
        {"t": conta_da_transacao(tx), "e": local_estoque_id, "l": loja_id},
    )


def ler_fuso_da_loja(tx: Connection, loja_id: uuid.UUID) -> str | None:
    valor = tx.execute(
        text("SELECT fuso FROM core.organizacao_loja WHERE id = :i"), {"i": loja_id}
    ).scalar_one_or_none()
    return None if valor is None else str(valor)


def ler_marcas_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    linhas = tx.execute(
        text(
            "SELECT marca_id FROM core.organizacao_loja_marca WHERE loja_id = :l ORDER BY marca_id"
        ),
        {"l": loja_id},
    )
    return [uuid.UUID(str(r[0])) for r in linhas]


def ler_locais_da_loja(tx: Connection, loja_id: uuid.UUID) -> list[uuid.UUID]:
    linhas = tx.execute(
        text(
            "SELECT local_estoque_id FROM core.organizacao_local_estoque_loja "
            "WHERE loja_id = :l ORDER BY local_estoque_id"
        ),
        {"l": loja_id},
    )
    return [uuid.UUID(str(r[0])) for r in linhas]


def ler_empresa_da_loja(tx: Connection, loja_id: uuid.UUID) -> uuid.UUID | None:
    valor = tx.execute(
        text("SELECT empresa_id FROM core.organizacao_loja WHERE id = :l"), {"l": loja_id}
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def existe_empresa(tx: Connection, empresa_id: uuid.UUID) -> bool:
    sql = text("SELECT 1 FROM core.organizacao_empresa WHERE id = :i")
    return tx.execute(sql, {"i": empresa_id}).first() is not None


def existe_marca(tx: Connection, marca_id: uuid.UUID) -> bool:
    sql = text("SELECT 1 FROM core.organizacao_marca WHERE id = :i")
    return tx.execute(sql, {"i": marca_id}).first() is not None


def ler_marcas_por_loja(tx: Connection) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
    linhas = tx.execute(text("SELECT loja_id, marca_id FROM core.organizacao_loja_marca"))
    achadas: dict[uuid.UUID, set[uuid.UUID]] = {}
    for loja, marca in linhas:
        achadas.setdefault(uuid.UUID(str(loja)), set()).add(uuid.UUID(str(marca)))
    return {loja: frozenset(marcas) for loja, marcas in achadas.items()}


def ler_lojas_da_conta(tx: Connection) -> list[tuple[uuid.UUID, uuid.UUID]]:
    linhas = tx.execute(text("SELECT id, empresa_id FROM core.organizacao_loja ORDER BY id"))
    return [(uuid.UUID(str(a)), uuid.UUID(str(b))) for a, b in linhas]
