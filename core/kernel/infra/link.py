"""Link, tabela da página e pedido de confirmação, na transação do chamador (ADR-136).

As funções da página só tocam `kernel_pagina` e `kernel_confirmacao`: o processo público não
alcança o resto do banco.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from contracts.pedido import AcaoDoPedido, PedidoRef, ReciboDoComando
from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
)
from core.kernel.dominio.link import PaginaDoPedido, RespostaDaConfirmacao


@dataclass(frozen=True, slots=True)
class LinkGravado:
    """`motivo_do_fim` nulo: vivo, se `valido_ate` ainda não passou."""

    id: UUID
    pedido: PedidoRef
    resumo: str
    valido_ate: datetime
    geracao: UUID | None
    motivo_do_fim: str | None


_COLUNAS = "id, pedido_id, resumo, valido_ate, geracao, motivo_do_fim"


def _link(conta: str, linha: Any) -> LinkGravado:
    return LinkGravado(
        linha.id,
        PedidoRef(tenant_id=conta, id=str(linha.pedido_id)),
        str(linha.resumo),
        linha.valido_ate,
        linha.geracao,
        linha.motivo_do_fim,
    )


# --- Link ----------------------------------------------------------------------------------------


def _ler(tx: Connection, filtro: str, valores: dict[str, Any]) -> LinkGravado | None:
    conta = conta_da_transacao(tx)
    linha = tx.execute(
        text(f"SELECT {_COLUNAS} FROM core.kernel_link WHERE tenant_id = :conta AND {filtro}"),
        {"conta": conta, **valores},
    ).one_or_none()
    return None if linha is None else _link(conta, linha)


def ler_vivo(tx: Connection, pedido: PedidoRef) -> LinkGravado | None:
    """O link não encerrado do pedido, mesmo que a validade já tenha passado."""
    if conta_da_transacao(tx) != pedido.tenant_id:
        return None
    return _ler(tx, "pedido_id = :pedido AND encerrado_em IS NULL", {"pedido": pedido.id})


def ler_por_resumo(tx: Connection, resumo: str) -> LinkGravado | None:
    return _ler(tx, "resumo = :resumo", {"resumo": resumo})


def ler_por_id(tx: Connection, id_: UUID) -> LinkGravado | None:
    return _ler(tx, "id = :id", {"id": id_})


def listar_vivos(
    tx: Connection, *, vencidos_ate: datetime | None = None, limite: int | None = None
) -> tuple[LinkGravado, ...]:
    """Pela ordem do pedido, para duas limpezas travarem na mesma ordem."""
    conta = conta_da_transacao(tx)
    linhas = tx.execute(
        text(
            f"SELECT {_COLUNAS} FROM core.kernel_link WHERE tenant_id = :conta "
            "AND encerrado_em IS NULL "
            "AND (CAST(:ate AS timestamptz) IS NULL OR valido_ate <= :ate) "
            "ORDER BY pedido_id LIMIT :limite"
        ),
        {"conta": conta, "ate": vencidos_ate, "limite": limite},
    )
    return tuple(_link(conta, linha) for linha in linhas)


def inserir(
    tx: Connection,
    chave: ChaveDaConta,
    pedido: PedidoRef,
    referencia: str,
    *,
    resumo: str,
    valido_ate: datetime,
    geracao: UUID | None,
    agora: datetime,
) -> UUID:
    conta, id_ = exigir_chave_da_transacao(tx, chave), novo_id()
    tx.execute(
        text(
            "INSERT INTO core.kernel_link (tenant_id, id, pedido_id, resumo, link_cifrado, "
            "valido_ate, geracao, criado_em) "
            "VALUES (:conta, :id, :pedido, :resumo, :cifrado, :ate, :geracao, :agora)"
        ),
        {
            "conta": conta,
            "id": id_,
            "pedido": pedido.id,
            "resumo": resumo,
            "cifrado": cifrar(chave, referencia.encode(), associado=_associado(id_)),
            "ate": valido_ate,
            "geracao": geracao,
            "agora": agora,
        },
    )
    return id_


def abrir_link(tx: Connection, chave: ChaveDaConta, link: LinkGravado) -> str:
    """O link inteiro, só para pôr de novo na conversa do pedido."""
    cifrado = tx.execute(
        text("SELECT link_cifrado FROM core.kernel_link WHERE tenant_id = :conta AND id = :id"),
        {"conta": exigir_chave_da_transacao(tx, chave), "id": link.id},
    ).scalar_one()
    return decifrar(chave, bytes(cifrado), associado=_associado(link.id)).decode()


def estender(tx: Connection, link: LinkGravado, ate: datetime) -> None:
    tx.execute(
        text(
            "UPDATE core.kernel_link SET valido_ate = :ate "
            "WHERE tenant_id = :conta AND id = :id AND valido_ate < :ate"
        ),
        {"conta": link.pedido.tenant_id, "id": link.id, "ate": ate},
    )


def encerrar(tx: Connection, link: LinkGravado, motivo: str, agora: datetime) -> None:
    """Apaga o link guardado e a página dele. O resumo fica, para reconhecer quem ainda o usa."""
    valores = {"conta": link.pedido.tenant_id, "id": link.id, "motivo": motivo, "agora": agora}
    tx.execute(
        text(
            "UPDATE core.kernel_link SET link_cifrado = NULL, encerrado_em = :agora, "
            "motivo_do_fim = :motivo "
            "WHERE tenant_id = :conta AND id = :id AND encerrado_em IS NULL"
        ),
        valores,
    )
    tx.execute(
        text("DELETE FROM core.kernel_pagina WHERE tenant_id = :conta AND resumo = :resumo"),
        {"conta": link.pedido.tenant_id, "resumo": link.resumo},
    )


def _associado(id_: UUID) -> bytes:
    return b"\x1f".join((b"core.kernel_link", id_.bytes, b"link_cifrado"))


# --- Página --------------------------------------------------------------------------------------


def gravar_pagina(
    tx: Connection, resumo: str, valido_ate: datetime, pagina: PaginaDoPedido, agora: datetime
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.kernel_pagina "
            "(tenant_id, resumo, valido_ate, conteudo, atualizada_em) "
            "VALUES (:conta, :resumo, :ate, CAST(:conteudo AS jsonb), :agora) "
            "ON CONFLICT (tenant_id, resumo) DO UPDATE SET valido_ate = excluded.valido_ate, "
            "conteudo = excluded.conteudo, atualizada_em = excluded.atualizada_em"
        ),
        {
            "conta": conta_da_transacao(tx),
            "resumo": resumo,
            "ate": valido_ate,
            "conteudo": pagina.model_dump_json(),
            "agora": agora,
        },
    )


def ler_pagina(tx: Connection, resumo: str, agora: datetime) -> PaginaDoPedido | None:
    conteudo = tx.execute(
        text(
            "SELECT conteudo FROM core.kernel_pagina "
            "WHERE tenant_id = :conta AND resumo = :resumo AND valido_ate > :agora"
        ),
        {"conta": conta_da_transacao(tx), "resumo": resumo, "agora": agora},
    ).scalar_one_or_none()
    return None if conteudo is None else PaginaDoPedido.model_validate(conteudo)


# --- Pedido de confirmação -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConfirmacaoGravada:
    id: UUID
    resumo: str
    revisao: int
    versao: int
    selado: bytes | None
    criada_em: datetime
    resposta: RespostaDaConfirmacao
    motivo: str | None


def inserir_confirmacao(
    tx: Connection,
    id_: UUID,
    *,
    resumo: str,
    revisao: int,
    versao: int,
    selado: bytes,
    agora: datetime,
) -> bool:
    """`False`: já há um igual esperando."""
    return (
        tx.execute(
            text(
                "INSERT INTO core.kernel_confirmacao "
                "(tenant_id, id, resumo, revisao, versao, selado, criada_em) "
                "VALUES (:conta, :id, :resumo, :revisao, :versao, :selado, :agora) "
                "ON CONFLICT (tenant_id, resumo, revisao, versao) WHERE resposta = 'esperando' "
                "DO NOTHING"
            ),
            {
                "conta": conta_da_transacao(tx),
                "id": id_,
                "resumo": resumo,
                "revisao": revisao,
                "versao": versao,
                "selado": selado,
                "agora": agora,
            },
        ).rowcount
        == 1
    )


def espera_resposta(tx: Connection, resumo: str, revisao: int, versao: int) -> bool:
    return bool(
        tx.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM core.kernel_confirmacao WHERE tenant_id = :conta "
                "AND resumo = :resumo AND revisao = :revisao AND versao = :versao "
                "AND resposta = 'esperando')"
            ),
            {
                "conta": conta_da_transacao(tx),
                "resumo": resumo,
                "revisao": revisao,
                "versao": versao,
            },
        ).scalar_one()
    )


def ler_confirmacao(
    tx: Connection, id_: UUID, *, travar: bool = False
) -> ConfirmacaoGravada | None:
    linha = tx.execute(
        text(
            "SELECT id, resumo, revisao, versao, selado, criada_em, resposta, motivo "
            "FROM core.kernel_confirmacao WHERE tenant_id = :conta AND id = :id"
            + (" FOR UPDATE" if travar else "")
        ),
        {"conta": conta_da_transacao(tx), "id": id_},
    ).one_or_none()
    if linha is None:
        return None
    return ConfirmacaoGravada(
        linha.id,
        str(linha.resumo),
        int(linha.revisao),
        int(linha.versao),
        None if linha.selado is None else bytes(linha.selado),
        linha.criada_em,
        RespostaDaConfirmacao(linha.resposta),
        linha.motivo,
    )


def listar_esperando(tx: Connection, limite: int) -> tuple[UUID, ...]:
    return tuple(
        tx.execute(
            text(
                "SELECT id FROM core.kernel_confirmacao WHERE tenant_id = :conta "
                "AND resposta = 'esperando' ORDER BY criada_em, id LIMIT :limite"
            ),
            {"conta": conta_da_transacao(tx), "limite": limite},
        ).scalars()
    )


def ha_esperando_desde(tx: Connection, antes: datetime) -> bool:
    return bool(
        tx.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM core.kernel_confirmacao WHERE tenant_id = :conta "
                "AND resposta = 'esperando' AND criada_em <= :antes)"
            ),
            {"conta": conta_da_transacao(tx), "antes": antes},
        ).scalar_one()
    )


def responder(
    tx: Connection,
    id_: UUID,
    resposta: RespostaDaConfirmacao,
    *,
    acao: AcaoDoPedido | None,
    motivo: str | None,
    agora: datetime,
) -> None:
    """Uma vez só, e o que estava selado sai."""
    mudou = tx.execute(
        text(
            "UPDATE core.kernel_confirmacao SET resposta = :resposta, acao = :acao, "
            "motivo = :motivo, respondida_em = :agora, selado = NULL "
            "WHERE tenant_id = :conta AND id = :id AND resposta = 'esperando'"
        ),
        {
            "conta": conta_da_transacao(tx),
            "id": id_,
            "resposta": resposta.value,
            "acao": None if acao is None else acao.value,
            "motivo": motivo,
            "agora": agora,
        },
    ).rowcount
    if mudou != 1:
        raise RuntimeError("pedido de confirmação respondido com a trava em mãos")


def ler_ultima_resposta(
    tx: Connection, resumo: str, revisao: int, versao: int
) -> tuple[AcaoDoPedido, RespostaDaConfirmacao, str | None] | None:
    """A do último toque que provou ter o link, sobre esta revisão e esta versão."""
    linha = tx.execute(
        text(
            "SELECT acao, resposta, motivo FROM core.kernel_confirmacao "
            "WHERE tenant_id = :conta AND resumo = :resumo AND revisao = :revisao "
            "AND versao = :versao AND resposta <> 'esperando' AND acao IS NOT NULL "
            "ORDER BY respondida_em DESC, id DESC LIMIT 1"
        ),
        {
            "conta": conta_da_transacao(tx),
            "resumo": resumo,
            "revisao": revisao,
            "versao": versao,
        },
    ).one_or_none()
    if linha is None:
        return None
    return AcaoDoPedido(linha.acao), RespostaDaConfirmacao(linha.resposta), linha.motivo


def ler_recibo_da_confirmacao(
    tx: Connection, pedido: PedidoRef, revisao: int
) -> ReciboDoComando | None:
    """A confirmação que valeu nesta revisão, qualquer que tenha sido a chave dela."""
    transicao = tx.execute(
        text(
            "SELECT transicao FROM core.kernel_pedido_recibo WHERE tenant_id = :conta "
            "AND pedido_id = :pedido AND revisao = :revisao "
            "AND transicao ->> 'acao' = 'confirmar'"
        ),
        {"conta": conta_da_transacao(tx), "pedido": pedido.id, "revisao": revisao},
    ).scalar_one_or_none()
    return None if transicao is None else ReciboDoComando.model_validate(transicao)
