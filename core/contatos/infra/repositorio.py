"""SQL de `contatos`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Só recebe cifrado (`bytea`) e índice cego (`v<n>:<64 hex>`): nenhum parâmetro leva telefone, nome,
e-mail ou endereço em claro. Busca só por igualdade do índice, com `tenant_id` primeiro (ADR-95).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import Connection, text


@dataclass(frozen=True, repr=False)
class LinhaCifrada:
    telefone: bytes
    email: bytes | None
    nome: bytes | None
    endereco: bytes | None

    def __repr__(self) -> str:
        return "LinhaCifrada(<cifrado>)"


def inserir(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    telefone_indice: str,
    email_indice: str | None,
    linha: LinhaCifrada,
) -> uuid.UUID | None:
    """Grava o contato; `None` se a conta já tem contato com o mesmo índice de telefone."""
    valor = tx.execute(
        text(
            "INSERT INTO core.contatos_contato (tenant_id, id, telefone_cifrado, telefone_indice, "
            "email_cifrado, email_indice, nome_cifrado, endereco_cifrado) "
            "VALUES (:t, :i, :tc, :ti, :ec, :ei, :nc, :dc) "
            "ON CONFLICT (tenant_id, telefone_indice) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "tc": linha.telefone,
            "ti": telefone_indice,
            "ec": linha.email,
            "ei": email_indice,
            "nc": linha.nome,
            "dc": linha.endereco,
        },
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def id_por_telefone(tx: Connection, conta: str, telefone_indice: str) -> uuid.UUID | None:
    valor = tx.execute(
        text("SELECT id FROM core.contatos_contato WHERE tenant_id = :t AND telefone_indice = :ti"),
        {"t": conta, "ti": telefone_indice},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def ler(tx: Connection, conta: str, ident: uuid.UUID) -> LinhaCifrada | None:
    linha = tx.execute(
        text(
            "SELECT telefone_cifrado, email_cifrado, nome_cifrado, endereco_cifrado "
            "FROM core.contatos_contato WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": ident},
    ).first()
    if linha is None:
        return None
    telefone, email, nome, endereco = linha

    def _bytes(valor: object) -> bytes | None:
        return None if valor is None else bytes(valor)  # type: ignore[call-overload]

    return LinhaCifrada(bytes(telefone), _bytes(email), _bytes(nome), _bytes(endereco))
