"""SQL do envelope e da captura (C0.6). Recebe a transação de quem chama; nunca confirma nem desfaz
(ADR-82).

Tabelas em `migrations/core/202612101200_claude_entrada_envelope.sql`,
`202612101400_claude_entrada_id_evento_cifrado.sql`,
`202612101410_claude_entrada_envelope_ilegivel.sql` e
`202612221000_claude_entrada_leitura.sql` (contato) e
`202612260400_claude_entrada_escolha.sql` (opção). Nenhum parâmetro leva remetente, id da
mensagem, id do evento, opção ou texto em claro. O `tenant_id` gravado é
sempre a conta da transação (lida por quem chama com `conta_da_transacao`).

Fila: pendente é `consumido_em IS NULL AND ilegivel_em IS NULL`.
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
    "recebido_em, atrasado, traceparent, contato_cifrado, opcao_id_cifrado"
)
_PENDENTE = "consumido_em IS NULL AND ilegivel_em IS NULL"


@dataclass(frozen=True, repr=False)
class EnvelopeCifrado:
    """Linha a gravar: os campos pessoais já cifrados. `repr` sem nenhum campo.

    `dispensado`: grava já fora da fila (um humano respondeu à mensagem antes de ela entrar)."""

    ident: uuid.UUID
    namespace: str
    id_evento: bytes
    id_evento_indice: str
    canal_id: str
    conversa: str
    remetente: bytes
    id_mensagem: bytes
    texto: bytes | None
    midias: tuple[str, ...]
    recebido_em: datetime
    atrasado: bool
    traceparent: str | None = None
    contato: bytes | None = None
    dispensado: bool = False
    opcao_id: bytes | None = None

    def __repr__(self) -> str:
        return "EnvelopeCifrado(<oculto>)"


def inserir(tx: Connection, conta: str, linha: EnvelopeCifrado) -> bool:
    """Grava o envelope; `False` se o evento (índice de escrita) já tinha envelope."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_envelope (tenant_id, id, namespace, id_evento_cifrado, "
            "id_evento_indice, canal_id, conversa, remetente_cifrado, id_mensagem_cifrado, "
            "texto_cifrado, midias, recebido_em, atrasado, traceparent, contato_cifrado, "
            "opcao_id_cifrado, consumido_em) "
            "VALUES (:t, :i, :n, :e, :ix, :c, :v, :r, :m, :x, :md, :rc, :a, :tp, :ct, :op, "
            "CASE WHEN CAST(:d AS boolean) THEN clock_timestamp() END) "
            "ON CONFLICT (tenant_id, namespace, id_evento_indice) DO NOTHING RETURNING id"
        ).bindparams(bindparam("md", type_=ARRAY(Text))),
        {
            "t": conta,
            "i": linha.ident,
            "n": linha.namespace,
            "e": linha.id_evento,
            "ix": linha.id_evento_indice,
            "c": linha.canal_id,
            "v": linha.conversa,
            "r": linha.remetente,
            "m": linha.id_mensagem,
            "x": linha.texto,
            "md": list(linha.midias),
            "rc": linha.recebido_em,
            "a": linha.atrasado,
            "tp": linha.traceparent,
            "ct": linha.contato,
            "op": linha.opcao_id,
            "d": linha.dispensado,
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


def conversas_pendentes(
    tx: Connection,
    conta: str,
    limite: int,
    excluir_canais: Sequence[str] = (),
    excluir_conversas: Sequence[str] = (),
) -> Sequence[RowMapping]:
    """`canal_id` e `conversa` com envelope pendente, pela ordem do pendente mais antigo. As que
    esperam releitura e as excluídas (pares `(canal, conversa)`) saem **antes** do limite."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM (SELECT DISTINCT ON (canal_id, conversa) "
                "canal_id, conversa, admitido_em, id FROM core.entrada_envelope e "
                f"WHERE tenant_id = :t AND {_PENDENTE} "
                "AND NOT EXISTS (SELECT 1 FROM core.entrada_leitura l "
                "WHERE l.tenant_id = e.tenant_id AND l.canal_id = e.canal_id "
                "AND l.conversa = e.conversa AND l.reler_desde IS NOT NULL) "
                "AND (canal_id, conversa) NOT IN "
                "(SELECT c, v FROM unnest(CAST(:ec AS text[]), CAST(:ev AS text[])) AS x(c, v)) "
                "ORDER BY canal_id, conversa, admitido_em, id) AS mais_antigo "
                "ORDER BY admitido_em, id LIMIT :l"
            ).bindparams(bindparam("ec", type_=ARRAY(Text)), bindparam("ev", type_=ARRAY(Text))),
            {"t": conta, "l": limite, "ec": list(excluir_canais), "ev": list(excluir_conversas)},
        )
        .mappings()
        .all()
    )


def conversas_atrasadas(
    tx: Connection, conta: str, antes_de: datetime, limite: int
) -> Sequence[RowMapping]:
    """Conversas cujo pendente mais antigo tem `recebido_em < antes_de`, das mais antigas."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM core.entrada_envelope "
                f"WHERE tenant_id = :t AND {_PENDENTE} "
                "GROUP BY canal_id, conversa HAVING min(recebido_em) < :a "
                "ORDER BY min(recebido_em), canal_id, conversa LIMIT :l"
            ),
            {"t": conta, "a": antes_de, "l": limite},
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
                f"AND {_PENDENTE} ORDER BY admitido_em, id LIMIT :l"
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


def _marcar(tx: Connection, conta: str, coluna: str, ids: Sequence[uuid.UUID]) -> int:
    resultado: Any = tx.execute(
        text(
            f"UPDATE core.entrada_envelope SET {coluna} = clock_timestamp() "
            f"WHERE tenant_id = :t AND id = ANY(:ids) AND {_PENDENTE}"
        ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))),
        {"t": conta, "ids": list(ids)},
    )
    return int(resultado.rowcount)


def marcar_consumidos(tx: Connection, conta: str, ids: Sequence[uuid.UUID]) -> int:
    """Marca como consumidos os pendentes da lista; devolve quantos mudaram."""
    return _marcar(tx, conta, "consumido_em", ids)


def dispensar(
    tx: Connection,
    conta: str,
    namespace: str,
    canal_id: str,
    conversa: str,
    *,
    respondidas: Sequence[str],
    abertas: Sequence[str],
    admitidas_antes_de: datetime,
    escritas_ate: datetime,
) -> bool:
    """Tira da fila o que um humano já respondeu na conversa; `False` se sobrou algum, porque outra
    transação o está mudando agora.

    `respondidas` e `abertas` são os índices das mensagens lidas, com e sem resposta. O que não está
    em nenhuma das duas e entrou antes de a leitura começar (`admitidas_antes_de`, relógio do banco)
    é mais antigo que tudo o que foi lido: está respondido se foi escrito até `escritas_ate`, a hora
    do último humano. O que entrou depois pode ser mais novo que a leitura, e fica.

    O ilegível sai junto: senão o operador o devolveria à fila e o bot falaria depois do humano. Não
    espera a outra transação, que pode ser o worker esperando uma linha daqui."""
    condicao = (
        "tenant_id = :t AND namespace = :n AND canal_id = :c AND conversa = :v "
        "AND consumido_em IS NULL AND (id_evento_indice = ANY(:r) "
        "OR (admitido_em < :p AND recebido_em <= :h AND id_evento_indice <> ALL(:a)))"
    )
    arrays = (bindparam("r", type_=ARRAY(Text)), bindparam("a", type_=ARRAY(Text)))
    parametros = {
        "t": conta,
        "n": namespace,
        "c": canal_id,
        "v": conversa,
        "r": list(respondidas),
        "a": list(abertas),
        "p": admitidas_antes_de,
        "h": escritas_ate,
    }
    tx.execute(
        text(
            "UPDATE core.entrada_envelope SET consumido_em = clock_timestamp(), ilegivel_em = NULL "
            "WHERE tenant_id = :t AND id IN (SELECT id FROM core.entrada_envelope "
            f"WHERE {condicao} FOR UPDATE SKIP LOCKED)"
        ).bindparams(*arrays),
        parametros,
    )
    sobrou = tx.execute(
        text(f"SELECT EXISTS (SELECT 1 FROM core.entrada_envelope WHERE {condicao})").bindparams(
            *arrays
        ),
        parametros,
    ).scalar_one()
    return not sobrou


_IDS = bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))


def registrar_falhas(
    tx: Connection, conta: str, ids: Sequence[uuid.UUID], limite_de_falhas: int
) -> int:
    """Soma uma falha de leitura a cada pendente da lista e tira da fila (marca `ilegivel_em`) os
    que chegaram a `limite_de_falhas`; devolve quantos saíram da fila."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_envelope SET falhas_de_leitura = falhas_de_leitura + 1, "
            "ilegivel_em = CASE WHEN falhas_de_leitura + 1 >= :n THEN clock_timestamp() END "
            f"WHERE tenant_id = :t AND id = ANY(:ids) AND {_PENDENTE} "
            "RETURNING ilegivel_em"
        ).bindparams(_IDS),
        {"t": conta, "ids": list(ids), "n": limite_de_falhas},
    )
    return sum(1 for linha in resultado if linha.ilegivel_em is not None)


def zerar_falhas(tx: Connection, conta: str, ids: Sequence[uuid.UUID]) -> None:
    """Leitura boa: zera as falhas dos pendentes da lista que tinham alguma."""
    tx.execute(
        text(
            "UPDATE core.entrada_envelope SET falhas_de_leitura = 0 "
            "WHERE tenant_id = :t AND id = ANY(:ids) AND falhas_de_leitura > 0"
        ).bindparams(_IDS),
        {"t": conta, "ids": list(ids)},
    )


def ilegiveis(tx: Connection, conta: str, limite: int) -> Sequence[RowMapping]:
    """Ids dos envelopes marcados ilegíveis (fora da fila), dos mais antigos."""
    return (
        tx.execute(
            text(
                "SELECT id FROM core.entrada_envelope WHERE tenant_id = :t "
                "AND ilegivel_em IS NOT NULL ORDER BY admitido_em, id LIMIT :l"
            ),
            {"t": conta, "l": limite},
        )
        .mappings()
        .all()
    )


def devolver_a_fila(tx: Connection, conta: str, ids: Sequence[uuid.UUID]) -> int:
    """Devolve à fila os ilegíveis da lista (limpa `ilegivel_em` e as falhas); devolve quantos."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_envelope SET ilegivel_em = NULL, falhas_de_leitura = 0 "
            "WHERE tenant_id = :t AND id = ANY(:ids) AND ilegivel_em IS NOT NULL"
        ).bindparams(_IDS),
        {"t": conta, "ids": list(ids)},
    )
    return int(resultado.rowcount)


def devolver_consumidos(
    tx: Connection, conta: str, canal_id: str, conversa: str, ids: Sequence[uuid.UUID]
) -> int:
    """Devolve à fila, no lugar que tinham, os consumidos da lista que são da conversa."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_envelope SET consumido_em = NULL WHERE tenant_id = :t "
            "AND canal_id = :c AND conversa = :v AND id = ANY(:ids) AND consumido_em IS NOT NULL"
        ).bindparams(_IDS),
        {"t": conta, "c": canal_id, "v": conversa, "ids": list(ids)},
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
