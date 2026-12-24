"""SQL de `autorizacao`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

A conta vem da sessão, nunca de parâmetro; a RLS confere de novo no banco (ADR-18, ADR-42).
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from core.autorizacao.dominio.derivados import Cracha
from core.autorizacao.dominio.escopo import Escopo, TipoDeEscopo
from core.autorizacao.dominio.matriz import MATRIZ, Acao, Nivel, Papel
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


def e_titular_vigente(tx: Connection, cracha_id: uuid.UUID) -> bool:
    return (
        tx.execute(
            text(
                "SELECT 1 FROM core.autorizacao_cracha WHERE tenant_id = :t AND id = :i "
                "AND papel = 'titular' AND revogado_em IS NULL"
            ),
            {"t": conta_da_transacao(tx), "i": cracha_id},
        ).first()
        is not None
    )


def titulares_vigentes(tx: Connection) -> int:
    """Conta os titulares vigentes travando as linhas: duas revogações se serializam."""
    linhas = tx.execute(
        text(
            "SELECT id FROM core.autorizacao_cracha WHERE tenant_id = :t "
            "AND papel = 'titular' AND revogado_em IS NULL ORDER BY id FOR UPDATE"
        ),
        {"t": conta_da_transacao(tx)},
    ).all()
    return len(linhas)


def travar_crachas_de_quem_concede(tx: Connection, pessoa_id: uuid.UUID) -> None:
    """Segura, até o fim da transação, os crachás da pessoa que permitem gerir crachás: uma
    revogação em paralelo espera a concessão acabar (#134, B8). Só esses papéis, para não cruzar
    travas com `revogar_cracha`, que trava os titulares antes do crachá revogado."""
    papeis = [p.value for p in Papel if MATRIZ[p][Acao.GERIR_CRACHAS] is not Nivel.NENHUM]
    tx.execute(
        text(
            "SELECT id FROM core.autorizacao_cracha WHERE tenant_id = :t AND pessoa_id = :p "
            "AND papel = ANY(:papeis) AND revogado_em IS NULL ORDER BY id FOR SHARE"
        ),
        {"t": conta_da_transacao(tx), "p": pessoa_id, "papeis": papeis},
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
