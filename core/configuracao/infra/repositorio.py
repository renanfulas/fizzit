"""SQL de `configuracao`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Toda consulta filtra pela conta da sessão além da RLS, para usar o índice (ADR-18, ADR-42).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from contracts.catalogo import AutorDaPublicacao
from core.configuracao.dominio.modelos import (
    ConfiguracaoDoCopiloto,
    TipoDeVerificacao,
    VersoesFixadas,
)

_ONDE = "tenant_id = :t AND marca_id = :m AND loja_id = :l"


@dataclass(frozen=True, slots=True)
class Escopo:
    """Conta da transação, marca e loja."""

    conta: str
    marca: uuid.UUID
    loja: uuid.UUID

    def parametros(self, **outros: object) -> dict[str, object]:
        return {"t": self.conta, "m": self.marca, "l": self.loja, **outros}


def inserir_candidata(
    tx: Connection,
    escopo: Escopo,
    ident: uuid.UUID,
    conteudo: ConfiguracaoDoCopiloto,
    versoes: VersoesFixadas,
    autor: AutorDaPublicacao,
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.configuracao_candidata (tenant_id, id, marca_id, loja_id, modelo, "
            "prompt, pack, versao_do_pack, politica, conteudo, autor_tipo, autor_id) VALUES "
            "(:t, :i, :m, :l, :modelo, :prompt, :pack, :versao_do_pack, :politica, "
            "CAST(:c AS jsonb), :at, :ai)"
        ),
        escopo.parametros(
            i=ident, c=conteudo.model_dump_json(), at=autor.tipo, ai=autor.id, **asdict(versoes)
        ),
    )


def existe_candidata(tx: Connection, escopo: Escopo, ident: uuid.UUID) -> bool:
    achada = tx.execute(
        text(f"SELECT 1 FROM core.configuracao_candidata WHERE {_ONDE} AND id = :i"),
        escopo.parametros(i=ident),
    )
    return achada.first() is not None


def inserir_verificacao(
    tx: Connection,
    conta: str,
    candidata: uuid.UUID,
    tipo: TipoDeVerificacao,
    *,
    aprovada: bool,
    evidencia: str,
    autor: AutorDaPublicacao,
) -> bool:
    """Falso se a candidata já tem veredito deste tipo."""
    nova = tx.execute(
        text(
            "INSERT INTO core.configuracao_verificacao "
            "(tenant_id, candidata_id, tipo, aprovada, evidencia, autor_tipo, autor_id) "
            "VALUES (:t, :i, :tipo, :a, :e, :at, :ai) "
            "ON CONFLICT (tenant_id, candidata_id, tipo) DO NOTHING RETURNING 1"
        ),
        {
            "t": conta,
            "i": candidata,
            "tipo": tipo.value,
            "a": aprovada,
            "e": evidencia,
            "at": autor.tipo,
            "ai": autor.id,
        },
    )
    return nova.first() is not None


def ler_verificacoes(
    tx: Connection, conta: str, candidata: uuid.UUID
) -> Mapping[TipoDeVerificacao, tuple[bool, str]]:
    """Veredito e evidência por tipo."""
    linhas = tx.execute(
        text(
            "SELECT tipo, aprovada, evidencia FROM core.configuracao_verificacao "
            "WHERE tenant_id = :t AND candidata_id = :i"
        ),
        {"t": conta, "i": candidata},
    )
    return {TipoDeVerificacao(li.tipo): (bool(li.aprovada), str(li.evidencia)) for li in linhas}


def ler_vigente(tx: Connection, escopo: Escopo, *, travar: bool = False) -> int | None:
    """Versão vigente, ou `None`. `travar` segura as outras publicações até o fim da transação."""
    versao = tx.execute(
        text(
            f"SELECT versao FROM core.configuracao_vigente WHERE {_ONDE}"
            + (" FOR UPDATE" if travar else "")
        ),
        escopo.parametros(),
    ).scalar_one_or_none()
    return None if versao is None else int(versao)


def avancar(tx: Connection, escopo: Escopo, atual: int | None) -> int | None:
    """Move o ponteiro de `atual`, já travado, para a versão seguinte e a devolve.

    `None` se `atual` é `None` e outra transação publicou a primeira versão antes.
    """
    if atual is None:
        sql = (
            "INSERT INTO core.configuracao_vigente (tenant_id, marca_id, loja_id, versao) "
            "VALUES (:t, :m, :l, 1) ON CONFLICT DO NOTHING RETURNING versao"
        )
    else:
        sql = (
            f"UPDATE core.configuracao_vigente SET versao = versao + 1 WHERE {_ONDE} "
            "RETURNING versao"
        )
    versao = tx.execute(text(sql), escopo.parametros()).scalar_one_or_none()
    return None if versao is None else int(versao)


def inserir_publicacao(
    tx: Connection,
    escopo: Escopo,
    versao: int,
    candidata: uuid.UUID,
    autor: AutorDaPublicacao,
    restaura: int | None,
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.configuracao_publicacao (tenant_id, marca_id, loja_id, versao, "
            "candidata_id, autor_tipo, autor_id, restaura) "
            "VALUES (:t, :m, :l, :v, :i, :at, :ai, :r)"
        ),
        escopo.parametros(v=versao, i=candidata, at=autor.tipo, ai=autor.id, r=restaura),
    )


def ler_publicada(tx: Connection, escopo: Escopo, versao: int) -> Row[Any] | None:
    return tx.execute(
        text(
            "SELECT p.versao, p.candidata_id, p.autor_tipo, p.autor_id, p.publicada_em, "
            "p.restaura, c.modelo, c.prompt, c.pack, c.versao_do_pack, c.politica, c.conteudo "
            "FROM core.configuracao_publicacao p JOIN core.configuracao_candidata c "
            "ON c.tenant_id = p.tenant_id AND c.id = p.candidata_id "
            "WHERE p.tenant_id = :t AND p.marca_id = :m AND p.loja_id = :l AND p.versao = :v"
        ),
        escopo.parametros(v=versao),
    ).one_or_none()
