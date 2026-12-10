"""Controle bot/humano com versão e admissão da resposta do bot (ADR-54, ADR-58, ADR-96).

Tomada (`assumir`), devolução (`devolver_ao_bot`), registro da resposta (`responder`) e a
conferência do despachante (`ConferenteDoControle`) travam a mesma linha de `core.envio_controle`
e comparam a mesma versão: a tomada e a admissão de envio são serializadas (ADR-54). Conversa sem
linha está com o bot, versão 0; quem precisa da trava cria a linha antes de travar, para que uma
tomada concorrente não passe por baixo.

O status da conversa no Chatwoot não entra aqui: é sinal até o ensaio da pergunta 5 do spike
(ADR-96, condição 4). Toda função recebe a transação da etapa e nunca confirma nem desfaz
(ADR-82). Nada aqui loga.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

from core.base.api import ChaveDaConta, conta_da_transacao, exigir_chave_da_transacao
from core.efeitos import api as efeitos
from core.envio.dominio.controle import (
    ACAO_DE_RESPOSTA,
    AGREGADO_CONVERSA,
    Controle,
    EstadoDoControle,
    PedidoDeResposta,
    RespostaRecusada,
    RespostaRegistrada,
)


def _conversa(conversa_id: object) -> uuid.UUID:
    if not isinstance(conversa_id, uuid.UUID):
        raise TypeError("conversa_id precisa ser UUID")
    return conversa_id


def _travar(tx: Connection, conta: str, conversa_id: uuid.UUID) -> EstadoDoControle:
    """Cria a linha (bot, 0) se faltar e a trava até o fim da transação."""
    tx.execute(
        text(
            "INSERT INTO core.envio_controle (tenant_id, conversa_id, controle, versao) "
            "VALUES (:t, :c, 'bot', 0) ON CONFLICT (tenant_id, conversa_id) DO NOTHING"
        ),
        {"t": conta, "c": conversa_id},
    )
    controle, versao = tx.execute(
        text(
            "SELECT controle, versao FROM core.envio_controle "
            "WHERE tenant_id = :t AND conversa_id = :c FOR UPDATE"
        ),
        {"t": conta, "c": conversa_id},
    ).one()
    return EstadoDoControle(
        conversa_id=conversa_id, controle=Controle(controle), versao=int(versao)
    )


def estado_do_controle(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """Estado atual, só lendo; conversa sem registro está com o bot, versão 0."""
    conversa_id = _conversa(conversa_id)
    linha = tx.execute(
        text(
            "SELECT controle, versao FROM core.envio_controle "
            "WHERE tenant_id = :t AND conversa_id = :c"
        ),
        {"t": conta_da_transacao(tx), "c": conversa_id},
    ).first()
    if linha is None:
        return EstadoDoControle(conversa_id=conversa_id, controle=Controle.BOT, versao=0)
    return EstadoDoControle(
        conversa_id=conversa_id, controle=Controle(linha[0]), versao=int(linha[1])
    )


def _trocar(tx: Connection, conversa_id: uuid.UUID, para: Controle) -> EstadoDoControle:
    conversa_id = _conversa(conversa_id)
    conta = conta_da_transacao(tx)
    atual = _travar(tx, conta, conversa_id)
    if atual.controle is para:
        return atual
    versao = tx.execute(
        text(
            "UPDATE core.envio_controle SET controle = :p, versao = versao + 1, "
            "atualizado_em = now() WHERE tenant_id = :t AND conversa_id = :c RETURNING versao"
        ),
        {"t": conta, "c": conversa_id, "p": para.value},
    ).scalar_one()
    return EstadoDoControle(conversa_id=conversa_id, controle=para, versao=int(versao))


def assumir(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """O humano toma a conversa: versão nova, `HUMANO`. Já com o humano, nada muda."""
    return _trocar(tx, conversa_id, Controle.HUMANO)


def devolver_ao_bot(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """A conversa volta ao bot: versão nova, `BOT`. Já com o bot, nada muda."""
    return _trocar(tx, conversa_id, Controle.BOT)


def responder(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoDeResposta
) -> RespostaRegistrada | RespostaRecusada:
    """Registra a resposta do bot na outbox se o controle segue com o bot na versão do pedido.

    Sob a trava da linha do controle: versão diferente dá `controle_mudou`; humano no controle dá
    `humano_no_controle`; nos dois casos nada vai para a outbox.
    """
    if type(pedido) is not PedidoDeResposta:
        raise TypeError("pedido precisa ser PedidoDeResposta")
    conta = exigir_chave_da_transacao(tx, chave)
    atual = _travar(tx, conta, pedido.conversa_id)
    if atual.versao != pedido.versao_controle:
        return RespostaRecusada("controle_mudou")
    if atual.controle is not Controle.BOT:
        return RespostaRecusada("humano_no_controle")
    registrada = efeitos.registrar_operacao(
        tx,
        chave,
        efeitos.PedidoDeOperacao(
            origem=pedido.origem,
            acao=ACAO_DE_RESPOSTA,
            classe=efeitos.ClasseDoEfeito.CONVERSACIONAL,
            agregado=efeitos.RefAgregado(tipo=AGREGADO_CONVERSA, id=pedido.conversa_id),
            revisao=0,
            versao=pedido.versao_controle,
            precondicoes={},
            versao_controle=pedido.versao_controle,
            destinatario=pedido.destinatario,
            carga=pedido.carga,
        ),
    )
    return RespostaRegistrada(operacao_id=registrada.operacao_id)


class ConferenteDoControle:
    """`ConferenteDePrecondicoes` de `core.efeitos` para o agregado `AGREGADO_CONVERSA`.

    Na transação de admissão do despachante, sob a mesma trava da linha do controle: `None` se o
    controle está com o bot na versão da conferência; `"controle_mudou"` em qualquer outro caso
    (humano no controle, versão outra, operação sem versão de controle, agregado de outro tipo ou
    conta diferente da transação). O `bootstrap/` o registra só para esse tipo de agregado.
    """

    def __repr__(self) -> str:
        return "ConferenteDoControle()"

    def conferir(self, tx: Connection, conferencia: efeitos.Conferencia) -> str | None:
        if (
            conferencia.agregado.tipo != AGREGADO_CONVERSA
            or conferencia.versao_controle is None
            or conferencia.conta != conta_da_transacao(tx)
        ):
            return "controle_mudou"
        atual = _travar(tx, conferencia.conta, conferencia.agregado.id)
        if atual.controle is Controle.BOT and atual.versao == conferencia.versao_controle:
            return None
        return "controle_mudou"
