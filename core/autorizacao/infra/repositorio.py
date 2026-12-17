"""SQL de `autorizacao`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

A conta vem da sessão, nunca de parâmetro; a RLS confere de novo no banco (ADR-18, ADR-42).
A hierarquia (empresa da loja, lojas da conta) é leitura das tabelas de `organizacao`, que ainda
não expõe essas consultas na `api`; a leitura é só de ids.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from core.autorizacao.dominio.derivados import Cracha
from core.autorizacao.dominio.escopo import Escopo, TipoDeEscopo
from core.autorizacao.dominio.matriz import Papel
from core.base.api import conta_da_transacao, novo_id


def inserir_cracha(tx: Connection, pessoa_id: uuid.UUID, papel: Papel, escopo: Escopo) -> uuid.UUID:
    ident = novo_id()
    coluna = {
        TipoDeEscopo.EMPRESA: "empresa_id",
        TipoDeEscopo.MARCA: "marca_id",
        TipoDeEscopo.LOJA: "loja_id",
    }
    colunas = "" if escopo.tipo is TipoDeEscopo.CONTA else f", {coluna[escopo.tipo]}"
    valores = "" if escopo.tipo is TipoDeEscopo.CONTA else ", :dono"
    tx.execute(
        text(
            "INSERT INTO core.autorizacao_cracha "
            f"(tenant_id, id, pessoa_id, papel, escopo_tipo{colunas}) "
            f"VALUES (:t, :i, :p, :papel, :tipo{valores})"
        ),
        {
            "t": conta_da_transacao(tx),
            "i": ident,
            "p": pessoa_id,
            "papel": papel.value,
            "tipo": escopo.tipo.value,
            "dono": escopo.id,
        },
    )
    return ident


def revogar_cracha(tx: Connection, cracha_id: uuid.UUID) -> bool:
    return (
        tx.execute(
            text(
                "UPDATE core.autorizacao_cracha SET revogado_em = now() "
                "WHERE tenant_id = :t AND id = :i AND revogado_em IS NULL"
            ),
            {"t": conta_da_transacao(tx), "i": cracha_id},
        ).rowcount
        > 0
    )


def crachas_vigentes(tx: Connection, pessoa_id: uuid.UUID) -> list[Cracha]:
    linhas = tx.execute(
        text(
            "SELECT papel, escopo_tipo, empresa_id, marca_id, loja_id "
            "FROM core.autorizacao_cracha "
            "WHERE tenant_id = :t AND pessoa_id = :p AND revogado_em IS NULL"
        ),
        {"t": conta_da_transacao(tx), "p": pessoa_id},
    ).all()
    achados: list[Cracha] = []
    for papel, tipo, empresa_id, marca_id, loja_id in linhas:
        dono = empresa_id or marca_id or loja_id
        escopo = Escopo(TipoDeEscopo(tipo), None if dono is None else uuid.UUID(str(dono)))
        achados.append(Cracha(Papel(papel), escopo))
    return achados


def empresa_da_loja(tx: Connection, loja_id: uuid.UUID) -> uuid.UUID | None:
    valor = tx.execute(
        text("SELECT empresa_id FROM core.organizacao_loja WHERE tenant_id = :t AND id = :l"),
        {"t": conta_da_transacao(tx), "l": loja_id},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def lojas_da_conta(tx: Connection) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Pares (loja, empresa) da conta da transação."""
    linhas = tx.execute(
        text("SELECT id, empresa_id FROM core.organizacao_loja WHERE tenant_id = :t ORDER BY id"),
        {"t": conta_da_transacao(tx)},
    ).all()
    return [(uuid.UUID(str(a)), uuid.UUID(str(b))) for a, b in linhas]


def inserir_auditoria(
    tx: Connection,
    pessoa_id: uuid.UUID,
    acao: str,
    escopo: Escopo,
    objeto_id: uuid.UUID | None,
    permitido: bool,
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.autorizacao_auditoria "
            "(tenant_id, id, pessoa_id, acao, escopo_tipo, escopo_id, objeto_id, permitido) "
            "VALUES (:t, :i, :p, :a, :et, :ei, :o, :ok)"
        ),
        {
            "t": conta_da_transacao(tx),
            "i": novo_id(),
            "p": pessoa_id,
            "a": acao,
            "et": escopo.tipo.value,
            "ei": escopo.id,
            "o": objeto_id,
            "ok": permitido,
        },
    )
