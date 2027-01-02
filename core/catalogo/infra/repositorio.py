"""SQL de `catalogo`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Toda consulta filtra pela conta da sessão além da RLS, para usar o índice (ADR-18, ADR-42). Versão
publicada é imutável: ler o ponteiro e depois os itens daquela versão nunca mistura duas cargas.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Row, text

from contracts.catalogo import AutorDaPublicacao, ItemDeCatalogo, chave_de_texto
from core.catalogo.dominio.listagem import chave_da_busca, ordenar, sem_cartao

_ONDE = "tenant_id = :t AND marca_id = :m AND loja_id = :l"
_COLUNAS = (
    "item_id, ordem, nome, centavos, moeda, disponibilidade, grupo, variacao, categoria, "
    "descricao, busca_chave, grupo_chave, categoria_chave"
)
# Item pausado pela equipe sai como esgotado em toda consulta (ADR-143). Só na leitura: gravado nos
# itens, uma volta de versão traria a pausa, ou a desfaria.
_COLUNAS_LIDAS = _COLUNAS.replace(
    "disponibilidade",
    "CASE WHEN EXISTS (SELECT 1 FROM core.catalogo_pausa p WHERE p.tenant_id = i.tenant_id "
    "AND p.marca_id = i.marca_id AND p.loja_id = i.loja_id AND p.item_id = i.item_id) "
    "THEN 'esgotado' ELSE i.disponibilidade END AS disponibilidade",
)


@dataclass(frozen=True, slots=True)
class Escopo:
    """Conta da transação, marca e loja já conferidas."""

    conta: str
    marca: uuid.UUID
    loja: uuid.UUID

    def parametros(self, **outros: object) -> dict[str, object]:
        return {"t": self.conta, "m": self.marca, "l": self.loja, **outros}


def ler_vigente(tx: Connection, escopo: Escopo, *, travar: bool = False) -> int | None:
    """Versão vigente, ou `None`. `travar` segura as outras publicações até o fim da transação."""
    versao = tx.execute(
        text(
            f"SELECT versao FROM core.catalogo_vigente WHERE {_ONDE}"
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
            "INSERT INTO core.catalogo_vigente (tenant_id, marca_id, loja_id, versao) "
            "VALUES (:t, :m, :l, 1) ON CONFLICT DO NOTHING RETURNING versao"
        )
    else:
        sql = f"UPDATE core.catalogo_vigente SET versao = versao + 1 WHERE {_ONDE} RETURNING versao"
    versao = tx.execute(text(sql), escopo.parametros()).scalar_one_or_none()
    return None if versao is None else int(versao)


def contar_itens(tx: Connection, escopo: Escopo, versao: int) -> int | None:
    """Itens guardados da versão, ou `None` se ela não existe no escopo ou já perdeu os itens.

    Conta as linhas, não a trilha: a versão antiga continua na trilha depois da limpeza.
    """
    itens = tx.execute(
        text(f"SELECT count(*) FROM core.catalogo_item WHERE {_ONDE} AND versao = :v"),
        escopo.parametros(v=versao),
    ).scalar_one()
    return int(itens) or None


def ultimo_resumo(tx: Connection, escopo: Escopo) -> bytes | None:
    """Resumo da última carga que a sincronia publicou no escopo, ou `None`."""
    resumo = tx.execute(
        text(
            f"SELECT resumo_da_carga FROM core.catalogo_publicacao WHERE {_ONDE} "
            "AND resumo_da_carga IS NOT NULL ORDER BY versao DESC LIMIT 1"
        ),
        escopo.parametros(),
    ).scalar_one_or_none()
    return None if resumo is None else bytes(resumo)


def apagar_itens_ate(tx: Connection, escopo: Escopo, versao: int) -> None:
    """Apaga os itens das versões até `versao`. A trilha em `catalogo_publicacao` fica."""
    tx.execute(
        text(f"DELETE FROM core.catalogo_item WHERE {_ONDE} AND versao <= :v"),
        escopo.parametros(v=versao),
    )


def inserir_publicacao(
    tx: Connection,
    escopo: Escopo,
    versao: int,
    *,
    itens: int,
    autor: AutorDaPublicacao,
    restaura: int | None,
    resumo: bytes | None,
) -> datetime:
    """Grava a linha da trilha e devolve a hora da publicação, em UTC."""
    em: datetime = tx.execute(
        text(
            "INSERT INTO core.catalogo_publicacao "
            "(tenant_id, marca_id, loja_id, versao, itens, autor_tipo, autor_id, restaura, "
            "resumo_da_carga) VALUES (:t, :m, :l, :v, :n, :at, :ai, :r, :h) "
            "RETURNING publicado_em"
        ),
        escopo.parametros(v=versao, n=itens, at=autor.tipo, ai=autor.id, r=restaura, h=resumo),
    ).scalar_one()
    return em.astimezone(UTC)


def inserir_itens(
    tx: Connection, escopo: Escopo, versao: int, itens: Sequence[ItemDeCatalogo]
) -> None:
    """Grava os itens da carga, já sem número de cartão nos textos."""
    tx.execute(
        text(
            f"INSERT INTO core.catalogo_item (tenant_id, marca_id, loja_id, versao, {_COLUNAS}) "
            "VALUES (:t, :m, :l, :v, :item_id, :ordem, :nome, :centavos, :moeda, "
            ":disponibilidade, :grupo, :variacao, :categoria, :descricao, :busca_chave, "
            ":grupo_chave, :categoria_chave)"
        ),
        [
            escopo.parametros(
                v=versao,
                item_id=item.id,
                ordem=ordem,
                nome=item.nome,
                centavos=item.preco.centavos,
                moeda=item.preco.moeda.value,
                disponibilidade=item.disponibilidade.value,
                grupo=item.grupo,
                variacao=item.variacao,
                categoria=item.categoria,
                descricao=item.descricao,
                busca_chave=chave_da_busca(item),
                grupo_chave=_chave(item.grupo),
                categoria_chave=_chave(item.categoria),
            )
            for ordem, item in ordenar(map(sem_cartao, itens))
        ],
    )


def copiar_itens(tx: Connection, escopo: Escopo, *, de: int, para: int) -> None:
    tx.execute(
        text(
            f"INSERT INTO core.catalogo_item (tenant_id, marca_id, loja_id, versao, {_COLUNAS}) "
            f"SELECT tenant_id, marca_id, loja_id, :para, {_COLUNAS} "
            f"FROM core.catalogo_item WHERE {_ONDE} AND versao = :de"
        ),
        escopo.parametros(de=de, para=para),
    )


def ler_itens(
    tx: Connection, escopo: Escopo, versao: int, ids: Sequence[str], *, publicado: bool = False
) -> dict[str, ItemDeCatalogo]:
    """`publicado`: a disponibilidade como a carga a trouxe, sem a pausa."""
    colunas = _COLUNAS if publicado else _COLUNAS_LIDAS
    linhas = tx.execute(
        text(
            f"SELECT {colunas} FROM core.catalogo_item i "
            f"WHERE {_ONDE} AND versao = :v AND item_id = ANY(CAST(:ids AS text[]))"
        ),
        escopo.parametros(v=versao, ids=list(ids)),
    )
    return {str(linha.item_id): _item(linha) for linha in linhas}


def listar(
    tx: Connection,
    escopo: Escopo,
    versao: int,
    *,
    palavras: Sequence[str],
    grupo: str | None,
    categoria: str | None,
    apos: int,
    limite: int,
) -> list[tuple[int, ItemDeCatalogo]]:
    """Itens depois da posição `apos`, na ordem. `strpos` compara texto literal, sem curinga."""
    linhas = tx.execute(
        text(
            f"SELECT {_COLUNAS_LIDAS} FROM core.catalogo_item i "
            f"WHERE {_ONDE} AND versao = :v AND ordem > :apos "
            "AND (CAST(:g AS text) IS NULL OR grupo_chave = :g) "
            "AND (CAST(:c AS text) IS NULL OR categoria_chave = :c) "
            "AND NOT EXISTS (SELECT 1 FROM unnest(CAST(:p AS text[])) AS palavra "
            "WHERE strpos(i.busca_chave, palavra) = 0) "
            "ORDER BY ordem LIMIT :n"
        ),
        escopo.parametros(
            v=versao, apos=apos, g=_chave(grupo), c=_chave(categoria), p=list(palavras), n=limite
        ),
    )
    return [(int(linha.ordem), _item(linha)) for linha in linhas]


def _chave(texto: str | None) -> str | None:
    return None if texto is None else chave_de_texto(texto)


def _item(linha: Row[Any]) -> ItemDeCatalogo:
    return ItemDeCatalogo.model_validate(
        {
            "id": linha.item_id,
            "nome": linha.nome,
            "preco": {"centavos": linha.centavos, "moeda": linha.moeda},
            "disponibilidade": linha.disponibilidade,
            "grupo": linha.grupo,
            "variacao": linha.variacao,
            "categoria": linha.categoria,
            "descricao": linha.descricao,
        }
    )
