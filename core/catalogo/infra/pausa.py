"""SQL da pausa pela equipe. Recebe a transação de quem chama; nunca confirma (ADR-82).

Quem escreve já travou o ponteiro do catálogo do escopo (`repositorio.ler_vigente`), que é a fila
única entre pausas, publicações e a venda.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Row, text

from contracts.catalogo import EscopoDoCatalogo
from contracts.conta import LojaRef, MarcaRef
from contracts.disponibilidade import (
    ItemDaRevisao,
    ItemPausado,
    ReciboDaAlteracao,
    RevisaoDaAlteracao,
)
from core.catalogo.infra.repositorio import Escopo

_ONDE = "tenant_id = :t AND marca_id = :m AND loja_id = :l"
# A lista com o recibo, quando já foi aplicada.
_LISTAS = (
    "SELECT l.marca_id, l.loja_id, l.revisao, l.chave, l.pessoa_id, l.acao, l.itens, l.apps, "
    "l.versao_esperada, l.criada_em, l.valida_ate, l.envio_operacao, l.enviada_em, "
    "r.via, r.versao AS versao_aplicada, r.aplicado_em, r.ordem "
    "FROM core.catalogo_pausa_lista l LEFT JOIN core.catalogo_pausa_recibo r "
    "ON r.tenant_id = l.tenant_id AND r.marca_id = l.marca_id AND r.loja_id = l.loja_id "
    "AND r.revisao = l.revisao "
)


@dataclass(frozen=True, slots=True)
class ListaGravada:
    revisao: RevisaoDaAlteracao
    chave: str
    pessoa: uuid.UUID
    envio_operacao: uuid.UUID | None
    enviada_em: datetime | None
    recibo: ReciboDaAlteracao | None


def ler_por_chave(tx: Connection, conta: str, chave: str) -> ListaGravada | None:
    linha = tx.execute(
        text(_LISTAS + "WHERE l.tenant_id = :t AND l.chave = :c"), {"t": conta, "c": chave}
    ).one_or_none()
    return None if linha is None else _lista(conta, linha)


def ler_lista(tx: Connection, escopo: Escopo, revisao: int) -> ListaGravada | None:
    linha = tx.execute(
        text(
            _LISTAS + "WHERE l.tenant_id = :t AND l.marca_id = :m AND l.loja_id = :l "
            "AND l.revisao = :r"
        ),
        escopo.parametros(r=revisao),
    ).one_or_none()
    return None if linha is None else _lista(escopo.conta, linha)


def ultima_lista_da_pessoa(tx: Connection, escopo: Escopo, pessoa: uuid.UUID) -> int | None:
    numero = tx.execute(
        text(
            f"SELECT max(revisao) FROM core.catalogo_pausa_lista WHERE {_ONDE} AND pessoa_id = :p"
        ),
        escopo.parametros(p=pessoa),
    ).scalar_one()
    return None if numero is None else int(numero)


def listas_mais_novas(tx: Connection, conta: str, pessoa: uuid.UUID) -> list[ListaGravada]:
    """A última lista da pessoa em cada escopo da conta."""
    linhas = tx.execute(
        text(
            "SELECT DISTINCT ON (marca_id, loja_id) * FROM ("
            + _LISTAS
            + "WHERE l.tenant_id = :t AND l.pessoa_id = :p) x "
            "ORDER BY marca_id, loja_id, revisao DESC"
        ),
        {"t": conta, "p": pessoa},
    )
    return [_lista(conta, linha) for linha in linhas]


def ultimo_recibo(tx: Connection, conta: str, pessoa: uuid.UUID) -> ReciboDaAlteracao | None:
    linha = tx.execute(
        text(
            _LISTAS + "WHERE l.tenant_id = :t AND l.pessoa_id = :p AND r.revisao IS NOT NULL "
            "ORDER BY r.ordem DESC LIMIT 1"
        ),
        {"t": conta, "p": pessoa},
    ).one_or_none()
    return None if linha is None else _lista(conta, linha).recibo


def numerar_lista(tx: Connection, escopo: Escopo) -> tuple[int, int]:
    """Número da próxima lista do escopo e a versão atual das pausas."""
    linha = tx.execute(
        text(
            "INSERT INTO core.catalogo_pausa_escopo AS e "
            "(tenant_id, marca_id, loja_id, ultima_lista) VALUES (:t, :m, :l, 1) "
            "ON CONFLICT (tenant_id, marca_id, loja_id) "
            "DO UPDATE SET ultima_lista = e.ultima_lista + 1 "
            "RETURNING e.ultima_lista, e.versao"
        ),
        escopo.parametros(),
    ).one()
    return int(linha.ultima_lista), int(linha.versao)


def inserir_lista(
    tx: Connection, escopo: Escopo, lista: RevisaoDaAlteracao, *, chave: str, pessoa: uuid.UUID
) -> bool:
    """`False`: a chave já existe na conta (outro escopo a gravou)."""
    gravada = tx.execute(
        text(
            "INSERT INTO core.catalogo_pausa_lista (tenant_id, marca_id, loja_id, revisao, chave, "
            "pessoa_id, acao, itens, apps, versao_esperada, criada_em, valida_ate) "
            "VALUES (:t, :m, :l, :r, :c, :p, :a, CAST(:i AS jsonb), CAST(:ap AS jsonb), :v, "
            ":cr, :va) ON CONFLICT (tenant_id, chave) DO NOTHING RETURNING revisao"
        ),
        escopo.parametros(
            r=lista.revisao,
            c=chave,
            p=pessoa,
            a=lista.acao.value,
            i=json.dumps([i.model_dump(mode="json") for i in lista.itens]),
            ap=json.dumps([a.model_dump(mode="json") for a in lista.apps]),
            v=lista.versao_esperada,
            cr=lista.criada_em,
            va=lista.valida_ate,
        ),
    ).scalar_one_or_none()
    return gravada is not None


def registrar_envio(
    tx: Connection, escopo: Escopo, revisao: int, operacao: uuid.UUID, em: datetime
) -> None:
    tx.execute(
        text(
            "UPDATE core.catalogo_pausa_lista SET envio_operacao = :o, enviada_em = :em "
            f"WHERE {_ONDE} AND revisao = :r"
        ),
        escopo.parametros(r=revisao, o=operacao, em=em),
    )


def pausas(tx: Connection, escopo: Escopo) -> tuple[int, tuple[ItemPausado, ...]]:
    """Versão e itens num comando só: os dois são do mesmo instante."""
    linhas = tx.execute(
        text(
            "SELECT e.versao, p.item_id, p.nome, p.grupo, p.variacao, p.pausado_por, "
            "p.pausado_em FROM core.catalogo_pausa_escopo e LEFT JOIN core.catalogo_pausa p "
            "ON p.tenant_id = e.tenant_id AND p.marca_id = e.marca_id AND p.loja_id = e.loja_id "
            "WHERE e.tenant_id = :t AND e.marca_id = :m AND e.loja_id = :l ORDER BY p.item_id"
        ),
        escopo.parametros(),
    ).all()
    if not linhas:
        return 0, ()
    return int(linhas[0].versao), tuple(
        ItemPausado(
            item=p.item_id,
            nome=p.nome,
            grupo=p.grupo,
            variacao=p.variacao,
            pausado_por=str(p.pausado_por),
            pausado_em=p.pausado_em.astimezone(UTC),
        )
        for p in linhas
        if p.item_id is not None
    )


def pausar(
    tx: Connection,
    escopo: Escopo,
    itens: Sequence[ItemDaRevisao],
    *,
    pessoa: uuid.UUID,
    em: datetime,
) -> None:
    """Item já pausado fica como está: não troca quem pausou nem quando."""
    tx.execute(
        text(
            "INSERT INTO core.catalogo_pausa (tenant_id, marca_id, loja_id, item_id, nome, grupo, "
            "variacao, pausado_por, pausado_em) VALUES (:t, :m, :l, :i, :n, :g, :v, :p, :em) "
            "ON CONFLICT DO NOTHING"
        ),
        [
            escopo.parametros(
                i=item.item, n=item.nome, g=item.grupo, v=item.variacao, p=pessoa, em=em
            )
            for item in itens
        ],
    )


def voltar(tx: Connection, escopo: Escopo, ids: Sequence[str]) -> None:
    tx.execute(
        text(
            f"DELETE FROM core.catalogo_pausa WHERE {_ONDE} AND item_id = ANY(CAST(:ids AS text[]))"
        ),
        escopo.parametros(ids=list(ids)),
    )


def avancar_versao(tx: Connection, escopo: Escopo) -> int:
    versao = tx.execute(
        text(
            f"UPDATE core.catalogo_pausa_escopo SET versao = versao + 1 WHERE {_ONDE} "
            "RETURNING versao"
        ),
        escopo.parametros(),
    ).scalar_one()
    return int(versao)


def inserir_recibo(tx: Connection, escopo: Escopo, recibo: ReciboDaAlteracao) -> None:
    tx.execute(
        text(
            "INSERT INTO core.catalogo_pausa_recibo "
            "(tenant_id, marca_id, loja_id, revisao, via, versao, aplicado_em) "
            "VALUES (:t, :m, :l, :r, :via, :v, :em)"
        ),
        escopo.parametros(
            r=recibo.revisao, via=recibo.via.value, v=recibo.versao, em=recibo.aplicado_em
        ),
    )


def _lista(conta: str, linha: Row[Any]) -> ListaGravada:
    escopo = EscopoDoCatalogo(
        marca=MarcaRef(tenant_id=conta, id=str(linha.marca_id)),
        loja=LojaRef(tenant_id=conta, id=str(linha.loja_id)),
    )
    revisao = RevisaoDaAlteracao.model_validate(
        {
            "escopo": escopo,
            "pessoa": str(linha.pessoa_id),
            "revisao": linha.revisao,
            "acao": linha.acao,
            "itens": linha.itens,
            "apps": linha.apps,
            "versao_esperada": linha.versao_esperada,
            "criada_em": linha.criada_em.astimezone(UTC),
            "valida_ate": linha.valida_ate.astimezone(UTC),
        }
    )
    recibo = None
    if linha.via is not None:
        recibo = ReciboDaAlteracao.model_validate(
            {
                "escopo": escopo,
                "pessoa": revisao.pessoa,
                "revisao": revisao.revisao,
                "acao": revisao.acao,
                "itens": tuple(i.item for i in revisao.itens),
                "via": linha.via,
                "versao": linha.versao_aplicada,
                "aplicado_em": linha.aplicado_em.astimezone(UTC),
            }
        )
    return ListaGravada(
        revisao=revisao,
        chave=linha.chave,
        pessoa=linha.pessoa_id,
        envio_operacao=linha.envio_operacao,
        enviada_em=None if linha.enviada_em is None else linha.enviada_em.astimezone(UTC),
        recibo=recibo,
    )
