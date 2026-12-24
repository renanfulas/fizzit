"""SQL de `entrada`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Tabelas (`migrations/core/202612091100_claude_entrada_quarentena.sql` e
`202612101400_claude_entrada_id_evento_cifrado.sql`), todas com RLS forçada:

- `core.entrada_evento`: deduplicação durável da admissão na conta, por `(tenant_id, namespace,
  id_evento_indice)`; nenhum conteúdo. Também os registros do atendente já vistos na leitura, no
  namespace `atendente:<canal>` (ADR-115).
- `core.entrada_quarentena`: na pseudo-conta da quarentena (`motivo` `sem_rota`) ou, para a
  mensagem que a interpretação recusou, na própria conta (`motivo` `interpretacao`, ADR-100,
  `202612111010_claude_entrada_quarentena_da_conta.sql`); o conteúdo só em `conteudo_cifrado`.
- `core.entrada_quarentena_descarte`: registro sem conteúdo do que venceu, com o mesmo `motivo`.

O id do evento só entra cifrado (`id_evento_cifrado`) e pelo índice cego (`id_evento_indice`),
calculados na aplicação (`infra/id_evento.py`, ADR-98). Nenhum parâmetro leva corpo nem id do
evento em claro. O `tenant_id` gravado é sempre a conta da transação (lida por quem chama com
`conta_da_transacao`).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import Text

from core.entrada.infra.id_evento import IdDoEvento

# Trava consultiva da quarentena de uma célula, por transação: serializa as gravações da mesma
# célula para que dois `gravar` concorrentes não passem juntos do limite de backlog. Chave de dois
# inteiros, a classe fixa e um inteiro derivado da pseudo-conta da célula (issue #46, B6): uma
# célula não espera a outra. O inteiro sai de um SHA-256 calculado aqui, não do `hashtext` do
# banco, que não é API estável entre versões maiores do Postgres (issue #88, I2).
_CLASSE_DA_TRAVA_DA_CELULA = 0x656E7463

# Trava consultiva da quarentena de interpretação de uma conta (ADR-100), por transação: chave de
# dois inteiros, a classe fixa e o `hashtext` da conta, para que uma conta não espere a outra.
_CLASSE_DA_TRAVA_DA_CONTA = 0x656E7472


def _resumo_por_indices(
    tx: Connection, tabela: str, conta: str, namespace: str, indices: Sequence[str]
) -> bytes | None:
    valor = tx.execute(
        text(
            f"SELECT resumo FROM core.{tabela} WHERE tenant_id = :t AND namespace = :n "
            "AND id_evento_indice = ANY(:x) LIMIT 1"
        ).bindparams(bindparam("x", type_=ARRAY(Text))),
        {"t": conta, "n": namespace, "x": list(indices)},
    ).scalar_one_or_none()
    return None if valor is None else bytes(valor)


def resumos_por_indice(
    tx: Connection, conta: str, namespace: str, indices: Sequence[str]
) -> dict[str, bytes]:
    """`resumo` de cada evento já admitido na conta, pelo índice em que está gravado."""
    if not indices:
        return {}
    linhas = tx.execute(
        text(
            "SELECT id_evento_indice, resumo FROM core.entrada_evento "
            "WHERE tenant_id = :t AND namespace = :n AND id_evento_indice = ANY(:x)"
        ).bindparams(bindparam("x", type_=ARRAY(Text))),
        {"t": conta, "n": namespace, "x": list(indices)},
    )
    return {str(indice): bytes(resumo) for indice, resumo in linhas}


def travar_evento(tx: Connection, ids: IdDoEvento) -> None:
    """Trava consultiva do evento na transação (derivada da menor versão viva do índice)."""
    tx.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": ids.trava})


def registrar_evento(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    namespace: str,
    conexao: str,
    id_cifrado: bytes,
    ids: IdDoEvento,
    resumo: bytes,
    recebido_em: datetime,
) -> bytes | None:
    """Registra o evento admitido e devolve `None`; se o evento já existia em **qualquer** versão
    viva do índice, nada grava e devolve o `resumo` do registro anterior (ADR-98).

    A trava consultiva do evento serializa duas admissões do mesmo evento em processos que
    escrevem versões diferentes do índice durante a rotação.
    """
    travar_evento(tx, ids)
    anterior = _resumo_por_indices(tx, "entrada_evento", conta, namespace, ids.vivos)
    if anterior is not None:
        return anterior
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_evento (tenant_id, id, namespace, conexao, "
            "id_evento_cifrado, id_evento_indice, resumo, recebido_em) "
            "VALUES (:t, :i, :n, :c, :e, :x, :h, :r) "
            "ON CONFLICT (tenant_id, namespace, id_evento_indice) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": namespace,
            "c": conexao,
            "e": id_cifrado,
            "x": ids.escrita,
            "h": resumo,
            "r": recebido_em,
        },
    ).scalar_one_or_none()
    if valor is not None:
        return None
    repetido = _resumo_por_indices(tx, "entrada_evento", conta, namespace, (ids.escrita,))
    return repetido if repetido is not None else resumo


def chave_da_trava_da_celula(conta: str) -> int:
    """Inteiro de 32 bits com sinal da trava da quarentena da pseudo-conta `conta`."""
    resumo = hashlib.sha256(b"entrada/trava-da-quarentena\x1f" + conta.encode()).digest()
    return int.from_bytes(resumo[:4], "big", signed=True)


def travar_quarentena(tx: Connection, conta: str) -> None:
    """Serializa as gravações da quarentena da célula da pseudo-conta `conta` (só dela)."""
    tx.execute(
        text("SELECT pg_advisory_xact_lock(:k, :c)"),
        {"k": _CLASSE_DA_TRAVA_DA_CELULA, "c": chave_da_trava_da_celula(conta)},
    )


def travar_quarentena_da_conta(tx: Connection, conta: str) -> None:
    """Serializa as gravações da quarentena de interpretação da conta (backlog e deduplicação)."""
    tx.execute(
        text("SELECT pg_advisory_xact_lock(:k, hashtext(:t))"),
        {"k": _CLASSE_DA_TRAVA_DA_CONTA, "t": conta},
    )


def resumo_na_quarentena(
    tx: Connection, conta: str, namespace: str, indices: Sequence[str]
) -> bytes | None:
    """`resumo` do item do evento na quarentena (qualquer versão viva do índice), ou `None`."""
    return _resumo_por_indices(tx, "entrada_quarentena", conta, namespace, indices)


def item_na_quarentena(
    tx: Connection, conta: str, namespace: str, indices: Sequence[str]
) -> tuple[uuid.UUID, bytes] | None:
    """`(id, resumo)` do item do evento na quarentena (qualquer versão viva do índice) ou `None`."""
    linha = tx.execute(
        text(
            "SELECT id, resumo FROM core.entrada_quarentena WHERE tenant_id = :t "
            "AND namespace = :n AND id_evento_indice = ANY(:x) LIMIT 1"
        ).bindparams(bindparam("x", type_=ARRAY(Text))),
        {"t": conta, "n": namespace, "x": list(indices)},
    ).one_or_none()
    return None if linha is None else (linha.id, bytes(linha.resumo))


def contar_backlog(
    tx: Connection, conta: str, ate: int, namespace: str | None = None, conexao: str | None = None
) -> int:
    """Itens na quarentena da conta (do namespace e da conexão, se dados), contando no máximo
    `ate`."""
    filtro = ""
    parametros: dict[str, Any] = {"t": conta, "ate": ate}
    if namespace is not None:
        filtro += " AND namespace = :n"
        parametros["n"] = namespace
    if conexao is not None:
        filtro += " AND conexao = :c"
        parametros["c"] = conexao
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
    id_cifrado: bytes,
    indice: str,
    cifrado: bytes,
    resumo: bytes,
    recebido_em: datetime,
    expira_em: datetime,
    motivo: str = "sem_rota",
) -> bool:
    """Grava o item cifrado; `False` se o evento (índice de escrita) já estava lá."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_quarentena (tenant_id, id, namespace, conexao, "
            "id_evento_cifrado, id_evento_indice, conteudo_cifrado, resumo, recebido_em, "
            "expira_em, motivo) VALUES (:t, :i, :n, :c, :e, :ix, :x, :h, :r, :v, :m) "
            "ON CONFLICT (tenant_id, namespace, id_evento_indice) DO NOTHING RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": namespace,
            "c": conexao,
            "e": id_cifrado,
            "ix": indice,
            "x": cifrado,
            "h": resumo,
            "r": recebido_em,
            "v": expira_em,
            "m": motivo,
        },
    ).scalar_one_or_none()
    return valor is not None


def listar_da_origem(
    tx: Connection,
    conta: str,
    namespace: str,
    conexao: str,
    agora: datetime,
    limite: int,
    motivo: str = "sem_rota",
) -> Sequence[RowMapping]:
    """Itens da origem ainda no prazo (`expira_em > agora`), mesmo sem o descarte ter rodado."""
    return (
        tx.execute(
            text(
                "SELECT id, namespace, conexao, id_evento_cifrado, conteudo_cifrado, "
                "recebido_em, expira_em FROM core.entrada_quarentena "
                "WHERE tenant_id = :t AND namespace = :n AND conexao = :c AND motivo = :m "
                "AND expira_em > :agora ORDER BY recebido_em, id LIMIT :limite"
            ),
            {
                "t": conta,
                "n": namespace,
                "c": conexao,
                "m": motivo,
                "agora": agora,
                "limite": limite,
            },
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


def apagar_vencidas(
    tx: Connection, conta: str, agora: datetime, lote: int, motivo: str = "sem_rota"
) -> Sequence[RowMapping]:
    """Apaga até `lote` itens com `expira_em <= agora`; devolve id, origem, id do evento cifrado,
    índice e `recebido_em` de cada um (sem conteúdo)."""
    return (
        tx.execute(
            text(
                # CTE: o lote é escolhido uma vez só (o `IN (subconsulta com LIMIT)` pode ser
                # reavaliado pelo plano e apagar além do lote).
                "WITH alvo AS (SELECT id FROM core.entrada_quarentena WHERE tenant_id = :t "
                "AND motivo = :m AND expira_em <= :agora ORDER BY expira_em, id LIMIT :lote "
                "FOR UPDATE SKIP LOCKED) "
                "DELETE FROM core.entrada_quarentena q USING alvo "
                "WHERE q.tenant_id = :t AND q.id = alvo.id "
                "RETURNING q.id, q.namespace, q.conexao, q.id_evento_cifrado, "
                "q.id_evento_indice, q.recebido_em"
            ),
            {"t": conta, "agora": agora, "lote": lote, "m": motivo},
        )
        .mappings()
        .all()
    )


def registrar_descarte(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    namespace: str,
    conexao: str,
    id_cifrado: bytes,
    indice: str,
    recebido_em: datetime,
    descartado_em: datetime,
    motivo: str = "sem_rota",
) -> bool:
    """Grava o registro sem conteúdo; `False` se o mesmo item já tinha registro."""
    valor = tx.execute(
        text(
            "INSERT INTO core.entrada_quarentena_descarte (tenant_id, id, namespace, conexao, "
            "id_evento_cifrado, id_evento_indice, recebido_em, descartado_em, motivo) "
            "VALUES (:t, :i, :n, :c, :e, :x, :r, :d, :m) "
            "ON CONFLICT (tenant_id, namespace, id_evento_indice, recebido_em) DO NOTHING "
            "RETURNING id"
        ),
        {
            "t": conta,
            "i": ident,
            "n": namespace,
            "c": conexao,
            "e": id_cifrado,
            "x": indice,
            "r": recebido_em,
            "d": descartado_em,
            "m": motivo,
        },
    ).scalar_one_or_none()
    return valor is not None
