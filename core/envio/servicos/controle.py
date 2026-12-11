"""Controle bot/humano com versão e a admissão da resposta do bot (C0.6; ADR-54, ADR-58, ADR-96).

Tomada (`assumir`), devolução (`devolver_ao_bot`), registro da resposta (`responder`) e admissão
de envio pela outbox (`ConferenteDoControle`) travam a mesma linha de `core.envio_controle`: a
versão lida por um passa pela serialização dos outros (ADR-54). Só a operação `conversacional`
carrega a versão de controle e cai na transferência; o aviso `transacional` segue as ADR-50 e
ADR-68 e não passa por aqui (ADR-58). O status do Chatwoot não muda o controle (ADR-96, cond. 4).

Toda função recebe a transação da etapa, aberta pelo ponto de entrada, e nunca a confirma (ADR-82).
Nada aqui loga.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection

from core.base.api import ChaveDaConta, conta_da_transacao
from core.efeitos import api as efeitos
from core.envio.dominio.controle import (
    ACAO_RESPOSTA,
    AGREGADO_CONVERSA,
    Controle,
    EstadoDoControle,
    PedidoDeResposta,
    RespostaRecusada,
    RespostaRegistrada,
)
from core.envio.infra import repositorio

__all__ = [
    "ConferenteDoControle",
    "assumir",
    "devolver_ao_bot",
    "estado_do_controle",
    "responder",
]

_REVISAO_DA_CONVERSA = 0
"""A conversa não tem revisão comercial: a operação conversacional registra revisão 0 e usa a
versão de controle como versão do agregado."""


def _id(conversa_id: object) -> uuid.UUID:
    if not isinstance(conversa_id, uuid.UUID):
        raise TypeError("conversa_id precisa ser UUID")
    return conversa_id


def estado_do_controle(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """Quem está no controle e a versão, sem trava; sem registro, bot na versão 0. Só lê."""
    conversa_id = _id(conversa_id)
    linha = repositorio.ler(tx, conta_da_transacao(tx), conversa_id)
    if linha is None:
        return EstadoDoControle(conversa_id=conversa_id, controle=Controle.BOT, versao=0)
    return EstadoDoControle(conversa_id=conversa_id, controle=Controle(linha[0]), versao=linha[1])


def _trocar(tx: Connection, conversa_id: uuid.UUID, para: Controle) -> EstadoDoControle:
    conversa_id = _id(conversa_id)
    conta = conta_da_transacao(tx)
    controle, versao = repositorio.travar(tx, conta, conversa_id)
    if controle == para.value:
        return EstadoDoControle(conversa_id=conversa_id, controle=para, versao=versao)
    nova = repositorio.trocar(tx, conta, conversa_id, para.value)
    return EstadoDoControle(conversa_id=conversa_id, controle=para, versao=nova)


def assumir(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """O humano toma a conversa: sobe a versão e passa a `HUMANO`, com a trava da linha (a mesma
    da admissão de envio). Já com o humano, devolve o estado sem mudar a versão."""
    return _trocar(tx, conversa_id, Controle.HUMANO)


def devolver_ao_bot(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """Volta ao bot com versão nova; já com o bot, devolve o estado sem mudar a versão."""
    return _trocar(tx, conversa_id, Controle.BOT)


def responder(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoDeResposta
) -> RespostaRegistrada | RespostaRecusada:
    """Registra a resposta do bot na outbox, na transação de escrita do turno (etapa 3).

    Com a trava da linha do controle: versão atual diferente da do pedido dá
    `RespostaRecusada("controle_mudou")`; humano no controle dá
    `RespostaRecusada("humano_no_controle")`; nos dois casos nada vai para a outbox.
    """
    if type(pedido) is not PedidoDeResposta:
        raise TypeError("pedido precisa ser PedidoDeResposta")
    conta = conta_da_transacao(tx)
    controle, versao = repositorio.travar(tx, conta, pedido.conversa_id)
    if versao != pedido.versao_controle:
        return RespostaRecusada("controle_mudou")
    if controle != Controle.BOT.value:
        return RespostaRecusada("humano_no_controle")
    registrada = efeitos.registrar_operacao(
        tx,
        chave,
        efeitos.PedidoDeOperacao(
            origem=pedido.origem,
            acao=ACAO_RESPOSTA,
            classe=efeitos.ClasseDoEfeito.CONVERSACIONAL,
            agregado=efeitos.RefAgregado(tipo=AGREGADO_CONVERSA, id=pedido.conversa_id),
            revisao=_REVISAO_DA_CONVERSA,
            versao=pedido.versao_controle,
            precondicoes={},
            versao_controle=pedido.versao_controle,
            destinatario=pedido.destinatario,
            carga=pedido.carga,
        ),
    )
    return RespostaRegistrada(operacao_id=registrada.operacao_id)


class ConferenteDoControle:
    """`core.efeitos.api.ConferenteDePrecondicoes` para o agregado `AGREGADO_CONVERSA`.

    Na transação de admissão do despachante, com a mesma trava da linha do controle, devolve
    `None` se o controle está com o bot na versão da conferência e `"controle_mudou"` em qualquer
    outro caso (outro agregado, classe transacional, sem versão, humano ou versão nova). O
    `bootstrap/` o registra só para esse tipo de agregado.
    """

    def __repr__(self) -> str:
        return "ConferenteDoControle()"

    def conferir(self, tx: Connection, conferencia: efeitos.Conferencia) -> str | None:
        if (
            conferencia.agregado.tipo != AGREGADO_CONVERSA
            or conferencia.classe is not efeitos.ClasseDoEfeito.CONVERSACIONAL
            or conferencia.versao_controle is None
        ):
            return "controle_mudou"
        controle, versao = repositorio.travar(tx, conta_da_transacao(tx), conferencia.agregado.id)
        if controle != Controle.BOT.value or versao != conferencia.versao_controle:
            return "controle_mudou"
        return None
