"""A decisão do gerente sobre a mensagem que escalou: reenviar ou descartar (issue #137, ADR-131).

Só mensagens (`ACAO_RESPOSTA`): efeito de outro módulo, como cobrança ou estorno, tem regra própria
e não passa por aqui. Toda função recebe a transação da etapa e nunca a confirma (ADR-82).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Connection

from core.autorizacao import api as autorizacao
from core.efeitos import api as efeitos
from core.envio.dominio.controle import ACAO_RESPOSTA
from core.organizacao import api as organizacao

__all__ = ["descartar_escalado", "listar_escalados", "reenviar_escalado"]


def _alvo(tx: Connection) -> autorizacao.Escopo:
    """A mensagem não diz de que loja é. Com uma loja só, é dela; com várias, só decide quem
    responde pela conta inteira."""
    lojas = organizacao.lojas_da_conta(tx)
    if len(lojas) == 1:
        return autorizacao.Escopo.loja(lojas[0][0])
    return autorizacao.Escopo.conta()


def listar_escalados(tx: Connection, pessoa_id: uuid.UUID) -> list[efeitos.OperacaoEscalada]:
    """As mensagens da conta que esperam decisão. Levanta `PermissionError` para quem não decide.
    Só lê; não traz o texto nem dado do cliente."""
    if not autorizacao.pode(tx, pessoa_id, autorizacao.Acao.REENVIAR_ENVIO, _alvo(tx)):
        raise PermissionError("só o gerente vê os envios escalados")
    return efeitos.listar_escaladas(tx, acao=ACAO_RESPOSTA)


def reenviar_escalado(
    tx: Connection, pessoa_id: uuid.UUID, operacao_id: uuid.UUID, *, desde: datetime
) -> autorizacao.Decisao:
    """Devolve a mensagem à fila, se a pessoa pode, e grava quem decidiu na mesma transação.

    Na recusa nada muda e a auditoria dela só fica se quem chama confirmar a transação
    (`autorizacao.acessar`). Levanta `EscaladaMudou` ou `EfeitosTravados`: aí nada fica, nem a
    auditoria, porque nada foi decidido. A mensagem ainda passa pelas conferências de todo envio:
    com uma pessoa no controle da conversa, ela não sai.
    """
    decisao = _acessar(tx, pessoa_id, autorizacao.Acao.REENVIAR_ENVIO, operacao_id)
    if decisao.permitido:
        efeitos.reenviar_escalada(tx, operacao_id, acao=ACAO_RESPOSTA, desde=desde)
    return decisao


def descartar_escalado(
    tx: Connection, pessoa_id: uuid.UUID, operacao_id: uuid.UUID, *, desde: datetime
) -> autorizacao.Decisao:
    """Encerra a mensagem sem enviar; o resto é como em `reenviar_escalado`."""
    decisao = _acessar(tx, pessoa_id, autorizacao.Acao.DESCARTAR_ENVIO, operacao_id)
    if decisao.permitido:
        efeitos.descartar_escalada(tx, operacao_id, acao=ACAO_RESPOSTA, desde=desde)
    return decisao


def _acessar(
    tx: Connection, pessoa_id: uuid.UUID, acao: autorizacao.Acao, operacao_id: uuid.UUID
) -> autorizacao.Decisao:
    return autorizacao.acessar(tx, pessoa_id, acao, _alvo(tx), objeto_id=operacao_id)
