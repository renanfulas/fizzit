"""Link assinado de uso único para o detalhe de um pedido (ADR-74, ADR-92).

O link complementa o login, não o substitui: quem chama `abrir` já autenticou a pessoa. A prévia
(GET) usa só `conta_do_link`, que não toca o banco; a abertura é o POST autenticado.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Connection

from core.autorizacao import api as autorizacao
from core.base.api import novo_id
from core.envio.dominio.link_da_equipe import AssinaturaDoLink, LinkLido, resumo_do_segredo
from core.envio.infra import links as repositorio

_ACAO = autorizacao.Acao.LER_PEDIDOS


@dataclass(frozen=True)
class DestinoDoLink:
    """O pedido cujo detalhe o link abre. Quem mostra a página lê o pedido **desta loja**."""

    loja_id: uuid.UUID
    pedido_id: str


@dataclass(frozen=True)
class LinkEmitido:
    """`token` é credencial: só vai à carga cifrada da mensagem ao destinatário."""

    id: uuid.UUID
    token: str = field(repr=False)


def _exigir_fuso(instante: datetime) -> None:
    if instante.utcoffset() is None:
        raise ValueError("o relógio do servidor precisa ter fuso")


def _e_da_equipe(tx: Connection, pessoa_id: uuid.UUID, loja_id: uuid.UUID) -> bool:
    return autorizacao.participa_do_canal_da_equipe(tx, pessoa_id, loja_id)


class LinksDaEquipe:
    """Emite, abre e revoga os links, com a chave de assinatura dada pela instalação.

    Toda função que recebe `tx` usa a conta da transação e nunca a confirma (ADR-82).
    """

    def __init__(self, chave: bytes) -> None:
        self._assinatura = AssinaturaDoLink(chave)

    def conta_do_link(self, token: str) -> str | None:
        """A conta de um link com assinatura válida, para abrir a sessão. Não prova que ele vale."""
        lido = self._assinatura.ler(token)
        return None if lido is None else lido.conta

    def emitir(
        self,
        tx: Connection,
        destino: DestinoDoLink,
        pessoa_id: uuid.UUID,
        *,
        agora: datetime,
        expira_em: datetime,
    ) -> LinkEmitido | None:
        """Um link para o crachá do destinatário; ``None`` se ele não é da equipe da loja.

        A validade vem da configuração de quem chama: não há valor padrão (ADR-119). Quem chama
        garante que o pedido é da loja e põe a mensagem na outbox na mesma transação.
        """
        _exigir_fuso(agora)
        _exigir_fuso(expira_em)
        if expira_em <= agora:
            raise ValueError("o link precisa vencer no futuro")
        if not _e_da_equipe(tx, pessoa_id, destino.loja_id) or not autorizacao.pode(
            tx, pessoa_id, _ACAO, autorizacao.Escopo.loja(destino.loja_id)
        ):
            return None
        link = LinkLido(repositorio.conta_da_transacao(tx), novo_id(), secrets.token_urlsafe(24))
        repositorio.inserir(
            tx,
            link.id,
            pessoa_id=pessoa_id,
            loja_id=destino.loja_id,
            pedido_id=destino.pedido_id,
            resumo=resumo_do_segredo(link.segredo),
            criado_em=agora,
            expira_em=expira_em,
        )
        return LinkEmitido(link.id, self._assinatura.montar(link))

    def abrir(
        self, tx: Connection, token: str, pessoa_id: uuid.UUID, *, agora: datetime
    ) -> DestinoDoLink | None:
        """Consome o link para a pessoa autenticada e devolve o pedido, uma vez só.

        Toda recusa devolve ``None``, sem dizer o motivo, e a que chega a um registro é
        auditada sem queimar o link. **Confirme a transação também na recusa**, senão a
        auditoria se perde.
        """
        _exigir_fuso(agora)
        lido = self._assinatura.ler(token)
        # A conta da transação é conferida antes de qualquer consulta ou auditoria.
        if lido is None or lido.conta != repositorio.conta_da_transacao(tx):
            return None
        registro = repositorio.travar(tx, lido.id)
        if registro is None:
            return None
        alvo = autorizacao.Escopo.loja(registro.loja_id)
        vale = (
            hmac.compare_digest(registro.resumo, resumo_do_segredo(lido.segredo))
            and registro.pessoa_id == pessoa_id
            and registro.consumido_em is None
            and registro.revogado_em is None
            and agora < registro.expira_em
            and _e_da_equipe(tx, pessoa_id, registro.loja_id)
        )
        if not vale:
            autorizacao.registrar_recusa(tx, pessoa_id, _ACAO, alvo, objeto_id=lido.id)
            return None
        if not autorizacao.acessar(tx, pessoa_id, _ACAO, alvo, objeto_id=lido.id).permitido:
            return None
        if not repositorio.consumir(tx, lido.id, agora):
            return None
        return DestinoDoLink(registro.loja_id, registro.pedido_id)

    def revogar(self, tx: Connection, pedido_id: str, *, agora: datetime) -> int:
        """Anula os links do pedido ainda não usados; devolve quantos. Não confere quem pede."""
        _exigir_fuso(agora)
        return repositorio.revogar_do_pedido(tx, pedido_id, agora)
