"""SQL de `recursos`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Toda consulta filtra pela conta da sessão além da RLS, para usar o índice (ADR-18, ADR-42). Ordem
das travas: a linha da reserva, depois os recursos por local e item.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Row, text

from contracts.catalogo import AutorDaPublicacao
from core.recursos.dominio.recurso import (
    Controle,
    LinhaReservada,
    PorDisponibilidade,
    PorQuantidade,
    Recurso,
    SemControle,
)
from core.recursos.dominio.reserva import (
    EstadoDaReserva,
    MotivoDaLiberacao,
    Reserva,
    SituacaoDaCobranca,
)

_RECURSO = "local_id, item_id, modo, saldo, seguranca, esgotado, reservado, versao"
_RESERVA = (
    "id, pedido_id, revisao, loja_id, estado, expira_em, cobranca, cobranca_id, "
    "cobrancas_anteriores, motivo, encerrada_em"
)
_DO_ITEM = "tenant_id = :t AND local_id = :l AND item_id = :i"


def ler_recurso(tx: Connection, conta: str, local: uuid.UUID, item: str) -> Recurso | None:
    linha = tx.execute(
        text(f"SELECT {_RECURSO} FROM core.recursos_item WHERE {_DO_ITEM}"),
        {"t": conta, "l": local, "i": item},
    ).one_or_none()
    return None if linha is None else _recurso(linha)


def travar_recursos(
    tx: Connection, conta: str, locais: Sequence[uuid.UUID], itens: Sequence[str]
) -> list[Recurso]:
    """Recursos dos itens nos locais, travados até o fim da transação.

    A ordem é a mesma de `_descontar`, sem depender do idioma do banco: ordens diferentes dariam
    impasse entre reservar e liberar.
    """
    linhas = tx.execute(
        text(
            f"SELECT {_RECURSO} FROM core.recursos_item WHERE tenant_id = :t "
            "AND local_id = ANY(CAST(:ls AS uuid[])) AND item_id = ANY(CAST(:is AS text[])) "
            'ORDER BY local_id, item_id COLLATE "C" FOR UPDATE'
        ),
        {"t": conta, "ls": list(locais), "is": list(itens)},
    )
    return [_recurso(linha) for linha in linhas]


def gravar_controle(
    tx: Connection,
    conta: str,
    local: uuid.UUID,
    item: str,
    controle: Controle,
    *,
    esperada: int | None,
    autor: AutorDaPublicacao,
) -> Recurso | None:
    """Cria (`esperada` nula) ou troca o controle e grava a trilha; `None` se a versão é outra."""
    valores = {"t": conta, "l": local, "i": item, **_colunas(controle)}
    if esperada is None:
        sql = (
            "INSERT INTO core.recursos_item (tenant_id, local_id, item_id, modo, saldo, seguranca, "
            "esgotado) VALUES (:t, :l, :i, :modo, :saldo, :seguranca, :esgotado) "
            f"ON CONFLICT DO NOTHING RETURNING {_RECURSO}"
        )
    else:
        sql = (
            "UPDATE core.recursos_item SET modo = :modo, saldo = :saldo, seguranca = :seguranca, "
            f"esgotado = :esgotado, versao = versao + 1 WHERE {_DO_ITEM} AND versao = :v "
            f"RETURNING {_RECURSO}"
        )
        valores["v"] = esperada
    linha = tx.execute(text(sql), valores).one_or_none()
    if linha is None:
        return None
    recurso = _recurso(linha)
    tx.execute(
        text(
            "INSERT INTO core.recursos_ajuste (tenant_id, local_id, item_id, versao, modo, saldo, "
            "seguranca, esgotado, autor_tipo, autor_id) VALUES (:t, :l, :i, :v, :modo, :saldo, "
            ":seguranca, :esgotado, :at, :ai)"
        ),
        {**valores, "v": recurso.versao, "at": autor.tipo, "ai": autor.id},
    )
    return recurso


def somar_reservado(tx: Connection, conta: str, linhas: Sequence[LinhaReservada]) -> None:
    """Soma só o que ainda cabe; a condição repete no banco a decisão tomada com a trava."""
    for linha in linhas:
        mudou = tx.execute(
            text(
                "UPDATE core.recursos_item SET reservado = reservado + :q "
                f"WHERE {_DO_ITEM} AND esgotado IS NOT TRUE "
                "AND (modo <> 'quantidade' OR saldo - seguranca - reservado >= :q)"
            ),
            _da_linha(conta, linha),
        ).rowcount
        if mudou != 1:
            raise RuntimeError("recurso mudou com a trava em mãos")


def devolver(tx: Connection, conta: str, linhas: Sequence[LinhaReservada]) -> None:
    """Desconta da reserva, sem mexer no saldo."""
    _descontar(tx, conta, linhas, "")


def baixar(tx: Connection, conta: str, linhas: Sequence[LinhaReservada]) -> None:
    """Desconta da reserva e do saldo contado, que não fica negativo."""
    _descontar(
        tx,
        conta,
        linhas,
        ", saldo = CASE WHEN modo = 'quantidade' THEN greatest(saldo - :q, 0) END"
        ", versao = versao + 1",
    )


def _descontar(tx: Connection, conta: str, linhas: Sequence[LinhaReservada], mais: str) -> None:
    for linha in sorted(linhas, key=lambda x: (x.local, x.item)):
        tx.execute(
            text(
                f"UPDATE core.recursos_item SET reservado = reservado - :q{mais} WHERE {_DO_ITEM}"
            ),
            _da_linha(conta, linha),
        )


def inserir_reserva(
    tx: Connection,
    conta: str,
    *,
    ident: uuid.UUID,
    pedido: str,
    revisao: int,
    loja: uuid.UUID,
    criada_em: datetime,
    expira_em: datetime,
    linhas: Sequence[LinhaReservada],
) -> bool:
    """Grava a reserva ativa; `False` se outra transação deu ao pedido uma ativa ou consumida."""
    criadas = tx.execute(
        text(
            "INSERT INTO core.recursos_reserva "
            "(tenant_id, id, pedido_id, revisao, loja_id, criada_em, expira_em) "
            "VALUES (:t, :id, :p, :r, :l, :c, :e) "
            "ON CONFLICT (tenant_id, pedido_id) WHERE estado <> 'liberada' DO NOTHING"
        ),
        {
            "t": conta,
            "id": ident,
            "p": pedido,
            "r": revisao,
            "l": loja,
            "c": criada_em,
            "e": expira_em,
        },
    ).rowcount
    if criadas != 1:
        return False
    tx.execute(
        text(
            "INSERT INTO core.recursos_reserva_linha "
            "(tenant_id, reserva_id, item_id, local_id, quantidade) VALUES (:t, :id, :i, :l, :q)"
        ),
        [{**_da_linha(conta, linha), "id": ident} for linha in linhas],
    )
    return True


def ler_vigente(tx: Connection, conta: str, pedido: str, *, travar: bool = False) -> Reserva | None:
    """A reserva ativa ou consumida do pedido, de qualquer revisão."""
    achadas = _ler(
        tx,
        conta,
        "pedido_id = :p AND estado <> 'liberada'" + (" FOR UPDATE" if travar else ""),
        {"p": pedido},
    )
    return achadas[0] if achadas else None


def ler_por_id(tx: Connection, conta: str, ident: uuid.UUID) -> Reserva | None:
    achadas = _ler(tx, conta, "id = :id", {"id": ident})
    return achadas[0] if achadas else None


def travar_da_revisao(tx: Connection, conta: str, pedido: str, revisao: int) -> Reserva | None:
    """`ler_da_revisao`, com a linha travada até o fim da transação.

    Quem segurava a trava pode ter soltado esta reserva e feito outra: confere de novo depois de
    obtê-la, até travar a que vale agora.
    """
    while True:
        travada = ler_da_revisao(tx, conta, pedido, revisao, travar=True)
        atual = ler_da_revisao(tx, conta, pedido, revisao)
        if travada is None or atual is None or atual.id == travada.id:
            return travada


def ler_da_revisao(
    tx: Connection, conta: str, pedido: str, revisao: int, *, travar: bool = False
) -> Reserva | None:
    """A reserva ativa da revisão ou, sem ela, a última encerrada."""
    achadas = _ler(
        tx,
        conta,
        "pedido_id = :p AND revisao = :r ORDER BY (estado <> 'liberada') DESC, "
        "criada_em DESC, id DESC "
        "LIMIT 1" + (" FOR UPDATE" if travar else ""),
        {"p": pedido, "r": revisao},
    )
    return achadas[0] if achadas else None


def ler_vencidas(
    tx: Connection, conta: str, agora: datetime, limite: int, apos: Reserva | None
) -> list[Reserva]:
    onde = "estado = 'ativa' AND cobranca <> 'paga' AND expira_em <= :agora "
    valores: dict[str, object] = {"agora": agora, "n": limite}
    if apos is not None:
        onde += "AND (expira_em, id) > (:ae, :ai) "
        valores |= {"ae": apos.expira_em, "ai": apos.id}
    return _ler(tx, conta, f"{onde}ORDER BY expira_em, id LIMIT :n", valores)


def encerrar_reserva(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    para: EstadoDaReserva,
    motivo: MotivoDaLiberacao | None,
    em: datetime,
) -> None:
    _mudar(
        tx,
        "estado = :para, motivo = :m, encerrada_em = :em",
        {"t": conta, "id": ident, "para": para.value, "m": motivo, "em": em},
    )


def gravar_cobranca(
    tx: Connection,
    conta: str,
    ident: uuid.UUID,
    situacao: SituacaoDaCobranca,
    cobranca: str,
    expira_em: datetime,
) -> None:
    _mudar(
        tx,
        "cobranca = :s, cobranca_id = :c, expira_em = :e, cobrancas_anteriores = CASE "
        "WHEN cobranca_id <> :c THEN array_append(cobrancas_anteriores, cobranca_id) "
        "ELSE cobrancas_anteriores END",
        {"t": conta, "id": ident, "s": situacao.value, "c": cobranca, "e": expira_em},
    )


def _mudar(tx: Connection, mudanca: str, valores: dict[str, object]) -> None:
    mudou = tx.execute(
        text(
            f"UPDATE core.recursos_reserva SET {mudanca} "
            "WHERE tenant_id = :t AND id = :id AND estado = 'ativa'"
        ),
        valores,
    ).rowcount
    if mudou != 1:
        raise RuntimeError("reserva mudou com a trava em mãos")


def _ler(tx: Connection, conta: str, onde: str, valores: dict[str, object]) -> list[Reserva]:
    achadas = tx.execute(
        text(f"SELECT {_RESERVA} FROM core.recursos_reserva WHERE tenant_id = :t AND {onde}"),
        {"t": conta, **valores},
    ).all()
    if not achadas:
        return []
    linhas: dict[uuid.UUID, list[LinhaReservada]] = {linha.id: [] for linha in achadas}
    for linha in tx.execute(
        text(
            "SELECT reserva_id, item_id, local_id, quantidade FROM core.recursos_reserva_linha "
            "WHERE tenant_id = :t AND reserva_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"t": conta, "ids": list(linhas)},
    ):
        linhas[linha.reserva_id].append(
            LinhaReservada(str(linha.item_id), linha.local_id, int(linha.quantidade))
        )
    return [_reserva(achada, linhas[achada.id]) for achada in achadas]


def _da_linha(conta: str, linha: LinhaReservada) -> dict[str, object]:
    return {"t": conta, "l": linha.local, "i": linha.item, "q": linha.quantidade}


def _colunas(controle: Controle) -> dict[str, object]:
    colunas: dict[str, object] = {"saldo": None, "seguranca": None, "esgotado": None}
    match controle:
        case PorQuantidade(saldo=saldo, seguranca=seguranca):
            return {**colunas, "modo": "quantidade", "saldo": saldo, "seguranca": seguranca}
        case PorDisponibilidade(esgotado=esgotado):
            return {**colunas, "modo": "disponibilidade", "esgotado": esgotado}
        case SemControle():
            return {**colunas, "modo": "sem_controle"}


def _recurso(linha: Row[Any]) -> Recurso:
    controle: Controle
    if linha.modo == "quantidade":
        controle = PorQuantidade(saldo=int(linha.saldo), seguranca=int(linha.seguranca))
    elif linha.modo == "disponibilidade":
        controle = PorDisponibilidade(esgotado=bool(linha.esgotado))
    else:
        controle = SemControle()
    return Recurso(
        local=linha.local_id,
        item=str(linha.item_id),
        controle=controle,
        reservado=int(linha.reservado),
        versao=int(linha.versao),
    )


def _reserva(linha: Row[Any], linhas: Sequence[LinhaReservada]) -> Reserva:
    return Reserva(
        id=linha.id,
        pedido=str(linha.pedido_id),
        revisao=int(linha.revisao),
        loja=linha.loja_id,
        estado=EstadoDaReserva(linha.estado),
        expira_em=linha.expira_em.astimezone(UTC),
        cobranca=SituacaoDaCobranca(linha.cobranca),
        cobranca_id=linha.cobranca_id,
        cobrancas_anteriores=tuple(linha.cobrancas_anteriores),
        motivo=None if linha.motivo is None else MotivoDaLiberacao(linha.motivo),
        encerrada_em=None if linha.encerrada_em is None else linha.encerrada_em.astimezone(UTC),
        linhas=tuple(sorted(linhas, key=lambda x: x.item)),
    )
