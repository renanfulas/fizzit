"""SQL da entrada por leitura (C0.20). Recebe a transação de quem chama; nunca confirma nem desfaz
(ADR-82).

Tabelas em `migrations/core/202612221000_claude_entrada_leitura.sql`: `core.entrada_varredura` (uma
linha por canal) e `core.entrada_leitura` (uma por conversa). O id da última mensagem vista só entra
cifrado. O `tenant_id` gravado é sempre a conta da transação (lida por quem chama com
`conta_da_transacao`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import Text

from core.base.api import ChaveDaConta, CifraIlegivel, cifrar, decifrar, novo_id

_SEPARADOR = b"\x1f"
_ESTADO = "id, conversa, devida_em, falhas, espera_alertada, ultima_vista_cifrada"


def hora_do_banco(tx: Connection) -> datetime:
    """O relógio que grava `admitido_em`, um só para todos os processos."""
    valor = tx.execute(text("SELECT clock_timestamp()")).scalar_one()
    if not isinstance(valor, datetime):
        raise TypeError("o banco precisa devolver data com fuso")
    return valor


# -- varredura (uma linha por canal) ----------------------------------------------------------


def garantir_varredura(tx: Connection, conta: str, canal_id: str, agora: datetime) -> RowMapping:
    """`partida`, `marca` e `rodada` do canal; na primeira vez, grava `agora` como partida."""
    chaves = {"t": conta, "c": canal_id}
    tx.execute(
        text(
            "INSERT INTO core.entrada_varredura (tenant_id, id, canal_id, partida, marca) "
            "VALUES (:t, :i, :c, :a, :a) ON CONFLICT (tenant_id, canal_id) DO NOTHING"
        ),
        {**chaves, "i": novo_id(), "a": agora},
    )
    return (
        tx.execute(
            text(
                "SELECT partida, marca, rodada FROM core.entrada_varredura "
                "WHERE tenant_id = :t AND canal_id = :c"
            ),
            chaves,
        )
        .mappings()
        .one()
    )


def fechar_rodada(
    tx: Connection,
    conta: str,
    canal_id: str,
    rodada: int,
    *,
    marca: datetime | None,
    completa_em: datetime | None,
) -> bool:
    """Fecha a rodada e avança a marca (nunca para trás); `False` se outra rodada fechou antes.

    Trava a linha do canal até o fim da transação: duas rodadas nunca gravam ao mesmo tempo."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_varredura SET rodada = rodada + 1, "
            "marca = GREATEST(marca, CAST(:m AS timestamptz)), "
            "completa_em = COALESCE(CAST(:k AS timestamptz), completa_em), "
            "parada_alertada_em = CASE WHEN CAST(:k AS timestamptz) IS NULL "
            "THEN parada_alertada_em END "
            "WHERE tenant_id = :t AND canal_id = :c AND rodada = :r"
        ),
        {"t": conta, "c": canal_id, "r": rodada, "m": marca, "k": completa_em},
    )
    return bool(resultado.rowcount)


def marcar_parada(
    tx: Connection,
    conta: str,
    canal_id: str,
    *,
    agora: datetime,
    completa_antes_de: datetime,
    alertada_ate: datetime,
) -> uuid.UUID | None:
    """O id da varredura, se ela está parada e o último alerta é antigo; anota o alerta novo."""
    valor = tx.execute(
        text(
            "UPDATE core.entrada_varredura SET parada_alertada_em = :a "
            "WHERE tenant_id = :t AND canal_id = :c AND COALESCE(completa_em, partida) < :p "
            "AND (parada_alertada_em IS NULL OR parada_alertada_em <= :s) RETURNING id"
        ),
        {"t": conta, "c": canal_id, "a": agora, "p": completa_antes_de, "s": alertada_ate},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


# -- estado de cada conversa ------------------------------------------------------------------


def estados(
    tx: Connection, conta: str, canal_id: str, conversas: Sequence[str]
) -> dict[str, RowMapping]:
    """O estado das conversas que já têm linha, por id da conversa."""
    if not conversas:
        return {}
    linhas = tx.execute(
        text(
            f"SELECT {_ESTADO} FROM core.entrada_leitura "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = ANY(:x)"
        ).bindparams(bindparam("x", type_=ARRAY(Text))),
        {"t": conta, "c": canal_id, "x": list(conversas)},
    ).mappings()
    return {str(linha["conversa"]): linha for linha in linhas}


def devidas(
    tx: Connection, conta: str, canal_id: str, *, falhas: int, em_rodizio: bool, limite: int
) -> Sequence[RowMapping]:
    """Conversas que ainda precisam ser lidas, a que espera há mais tempo primeiro. `em_rodizio`: só
    as que já falharam `falhas` vezes seguidas, a tentada há mais tempo primeiro; senão, só as
    outras."""
    filtro, ordem = ("falhas >= :f", "tentada_em") if em_rodizio else ("falhas < :f", "devida_em")
    return (
        tx.execute(
            text(
                f"SELECT {_ESTADO} FROM core.entrada_leitura "
                "WHERE tenant_id = :t AND canal_id = :c AND devida_em IS NOT NULL "
                f"AND {filtro} ORDER BY {ordem}, id LIMIT :l"
            ),
            {"t": conta, "c": canal_id, "f": falhas, "l": limite},
        )
        .mappings()
        .all()
    )


def garantir_conversa(tx: Connection, conta: str, canal_id: str, conversa: str) -> uuid.UUID:
    """O id da linha da conversa, criada se não existe."""
    chaves = {"t": conta, "c": canal_id, "v": conversa}
    tx.execute(
        text(
            "INSERT INTO core.entrada_leitura (tenant_id, id, canal_id, conversa) "
            "VALUES (:t, :i, :c, :v) ON CONFLICT (tenant_id, canal_id, conversa) DO NOTHING"
        ),
        {**chaves, "i": novo_id()},
    )
    valor = tx.execute(
        text(
            "SELECT id FROM core.entrada_leitura "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v"
        ),
        chaves,
    ).scalar_one()
    return uuid.UUID(str(valor))


def anotar_vista(tx: Connection, conta: str, ident: uuid.UUID, vista: bytes) -> None:
    """Grava a última mensagem vista, já cifrada para esta linha."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET ultima_vista_cifrada = :u "
            "WHERE tenant_id = :t AND id = :i"
        ),
        {"t": conta, "i": ident, "u": vista},
    )


def deixar_em_dia(tx: Connection, conta: str, canal_id: str, conversa: str) -> None:
    """A conversa não está mais devida, e as falhas dela zeram."""
    tx.execute(
        text(
            "UPDATE core.entrada_leitura SET devida_em = NULL, falhas = 0 "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v AND devida_em IS NOT NULL"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    )


def deixar_devidas(
    tx: Connection, conta: str, canal_id: str, conversas: Sequence[str], agora: datetime
) -> None:
    """As conversas não couberam na rodada: ficam para a próxima, sem perder o lugar na fila."""
    if not conversas:
        return
    tx.execute(
        text(
            "INSERT INTO core.entrada_leitura (tenant_id, id, canal_id, conversa, devida_em) "
            "VALUES (:t, :i, :c, :v, :a) ON CONFLICT (tenant_id, canal_id, conversa) DO UPDATE "
            "SET devida_em = COALESCE(entrada_leitura.devida_em, EXCLUDED.devida_em)"
        ),
        [{"t": conta, "i": novo_id(), "c": canal_id, "v": v, "a": agora} for v in conversas],
    )


def anotar_falha(tx: Connection, conta: str, ident: uuid.UUID, agora: datetime) -> int:
    """Soma uma falha de leitura e deixa a conversa devida; devolve as falhas seguidas."""
    valor = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET falhas = falhas + 1, tentada_em = :a, "
            "devida_em = COALESCE(devida_em, :a) WHERE tenant_id = :t AND id = :i RETURNING falhas"
        ),
        {"t": conta, "i": ident, "a": agora},
    ).scalar_one()
    return int(valor)


def anotar_colisao(
    tx: Connection, conta: str, ident: uuid.UUID, *, agora: datetime, alertada_ate: datetime
) -> bool:
    """`True` se a colisão desta conversa precisa de alerta agora (o anterior é antigo)."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET colisao_em = :a WHERE tenant_id = :t AND id = :i "
            "AND (colisao_em IS NULL OR colisao_em <= :s)"
        ),
        {"t": conta, "i": ident, "a": agora, "s": alertada_ate},
    )
    return bool(resultado.rowcount)


def anotar_espera(tx: Connection, conta: str, ident: uuid.UUID, desde: datetime) -> bool:
    """`True` se esta espera (que começou em `desde`) ainda não tinha alerta."""
    resultado: Any = tx.execute(
        text(
            "UPDATE core.entrada_leitura SET espera_alertada = :d WHERE tenant_id = :t "
            "AND id = :i AND espera_alertada IS DISTINCT FROM :d"
        ),
        {"t": conta, "i": ident, "d": desde},
    )
    return bool(resultado.rowcount)


# -- última mensagem vista, cifrada -----------------------------------------------------------


def _associado(ident: uuid.UUID) -> bytes:
    return _SEPARADOR.join((b"core.entrada_leitura", ident.bytes, b"ultima_vista"))


def cifrar_vista(chave: ChaveDaConta, ident: uuid.UUID, id_mensagem: str) -> bytes:
    """Cifra o id da última mensagem vista para a linha `ident`."""
    return cifrar(chave, id_mensagem.encode(), associado=_associado(ident))


def abrir_vista(chave: ChaveDaConta, linha: RowMapping | None) -> str | None:
    """O id da última mensagem vista, ou `None` se a conversa nunca foi lida ou se o cifrado não
    abre (a leitura então volta até o ponto de partida, e a deduplicação absorve a repetição)."""
    if linha is None or linha["ultima_vista_cifrada"] is None:
        return None
    associado = _associado(uuid.UUID(str(linha["id"])))
    try:
        return decifrar(chave, bytes(linha["ultima_vista_cifrada"]), associado=associado).decode()
    except CifraIlegivel:
        return None
