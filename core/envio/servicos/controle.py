"""Controle bot/humano com versão e a admissão da resposta do bot (C0.6; ADR-54, ADR-58, ADR-96).

Tomada (`assumir`), devolução (`devolver_ao_bot`), fim do atendimento (`encerrar_atendimento`),
registro da resposta (`responder`) ou da nota (`registrar_nota`) e admissão de envio pela outbox
(`ConferenteDoControle`) travam a mesma linha de `core.envio_controle`: a versão lida por um passa
pela serialização dos outros (ADR-54). Só a operação `conversacional` carrega a versão de controle e
cai na transferência; o aviso `transacional` segue as ADR-50 e ADR-68 e não passa por aqui (ADR-58).
O status do Chatwoot não muda o controle (ADR-96, cond. 4).

Toda função recebe a transação da etapa, aberta pelo ponto de entrada, e nunca a confirma (ADR-82).
Nada aqui loga.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Connection

from contracts.canal import CapacidadesDoCanal, Conteudo, ConversaNoCanal, IdentidadeNoCanal
from contracts.conta import ContaDivergente
from core.base.api import ChaveDaConta, conta_da_transacao
from core.efeitos import api as efeitos
from core.envio.dominio.carga import carga_do_envio
from core.envio.dominio.controle import (
    ACAO_NOTA,
    ACAO_RESPOSTA,
    AGREGADO_CONVERSA,
    CONFERE_A_CONVERSA,
    Controle,
    EstadoDoControle,
    NotaARegistrar,
    PedidoDeResposta,
    RespostaRecusada,
    RespostaRegistrada,
)
from core.envio.infra import repositorio

__all__ = [
    "ConferenteDoControle",
    "assumir",
    "bot_no_controle",
    "conversas_com_resposta_em_aberto",
    "devolver_ao_bot",
    "encerrar_atendimento",
    "estado_do_controle",
    "montar_resposta",
    "registrar_nota",
    "responder",
    "resposta_em_aberto",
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


def bot_no_controle(tx: Connection, conversa_id: uuid.UUID, versao: int) -> bool:
    """O bot ainda está no controle, na versão que o turno leu? Trava a linha até o fim da
    transação: quem assumir depois espera, e quem assumiu antes é visto (ADR-54)."""
    controle, atual = repositorio.travar(tx, conta_da_transacao(tx), _id(conversa_id))
    return controle == Controle.BOT.value and atual == versao


def _trocar(
    tx: Connection, conversa_id: uuid.UUID, para: Controle, *, sempre: bool = False
) -> EstadoDoControle:
    conversa_id = _id(conversa_id)
    conta = conta_da_transacao(tx)
    controle, versao = repositorio.travar(tx, conta, conversa_id)
    if controle == para.value and not sempre:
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


def encerrar_atendimento(tx: Connection, conversa_id: uuid.UUID) -> EstadoDoControle:
    """Uma pessoa encerrou o atendimento (ADR-115): a conversa é do bot, sempre com versão nova. O
    encerramento fecha o que veio antes dele, então a resposta que esperava na outbox não sai, mesmo
    que o bot já estivesse no controle."""
    return _trocar(tx, conversa_id, Controle.BOT, sempre=True)


def montar_resposta(
    *,
    conversa_id: uuid.UUID,
    origem: str,
    destinatario: uuid.UUID,
    versao_controle: int,
    capacidades: CapacidadesDoCanal,
    para: IdentidadeNoCanal,
    conteudo: Conteudo,
    ultima_entrada_em: datetime | None,
    conversa: ConversaNoCanal | None,
    ultima_vista: str | None,
) -> PedidoDeResposta:
    """O pedido da resposta do bot, com a última mensagem vista fixada na carga (ADR-110).

    `ultima_vista` é a lida na etapa 1 do turno (`Reivindicacao.ultima_vista`). Canal que declara a
    conferência a exige: sem ela a resposta sairia por cima de um humano, e o pedido não se monta
    (`ValueError`). Canal que não declara recusaria um envio com ela, então ela fica de fora."""
    confere = capacidades.confere_antes_de_enviar is True
    if confere and (ultima_vista is None or conversa is None):
        raise ValueError("canal que confere exige a conversa e a última mensagem vista")
    return PedidoDeResposta(
        conversa_id=conversa_id,
        origem=origem,
        destinatario=destinatario,
        versao_controle=versao_controle,
        carga=carga_do_envio(
            para=para,
            conteudo=conteudo,
            ultima_entrada_em=ultima_entrada_em,
            conversa=conversa,
            ultima_vista=ultima_vista if confere else None,
        ),
        confere=confere,
    )


def conversas_com_resposta_em_aberto(tx: Connection, *, limite: int = 1000) -> list[uuid.UUID]:
    """Conversas da conta com resposta que confere a conversa e ainda não terminou. Um turno novo
    espera por ela: se ela cair porque o cliente escreveu, uma resposta só considera tudo."""
    return efeitos.agregados_em_aberto(
        tx, tipo=AGREGADO_CONVERSA, precondicao=CONFERE_A_CONVERSA, limite=limite
    )


def resposta_em_aberto(tx: Connection, conversa_id: uuid.UUID) -> bool:
    """Como `conversas_com_resposta_em_aberto`, para uma conversa."""
    return bool(
        efeitos.agregados_em_aberto(
            tx,
            tipo=AGREGADO_CONVERSA,
            precondicao=CONFERE_A_CONVERSA,
            agregado_id=_id(conversa_id),
            limite=1,
        )
    )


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
    return _registrar(
        tx,
        chave,
        pedido,
        acao=ACAO_RESPOSTA,
        precondicoes={CONFERE_A_CONVERSA: True} if pedido.confere else {},
    )


def registrar_nota(
    tx: Connection, chave: ChaveDaConta, pedido: NotaARegistrar
) -> RespostaRegistrada | RespostaRecusada:
    """Registra a nota privada do turno na outbox, na transação do `Copiloto.aplicar` (ADR-125).

    Conversacional como a resposta, com as mesmas recusas e a mesma conferência na admissão
    (ADR-58). Vai sem `CONFERE_A_CONVERSA` e em fila própria: pendente, não segura o turno seguinte
    nem a resposta ao cliente. Conversa de outra conta levanta `ContaDivergente`."""
    if type(pedido) is not NotaARegistrar:
        raise TypeError("pedido precisa ser NotaARegistrar")
    conta, da_nota = conta_da_transacao(tx), pedido.conversa.canal.tenant_id
    if da_nota != conta:
        raise ContaDivergente(conta, da_nota)
    return _registrar(tx, chave, pedido, acao=ACAO_NOTA, precondicoes={})


def _registrar(
    tx: Connection,
    chave: ChaveDaConta,
    pedido: PedidoDeResposta | NotaARegistrar,
    *,
    acao: str,
    precondicoes: dict[str, bool],
) -> RespostaRegistrada | RespostaRecusada:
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
            acao=acao,
            classe=efeitos.ClasseDoEfeito.CONVERSACIONAL,
            agregado=efeitos.RefAgregado(tipo=AGREGADO_CONVERSA, id=pedido.conversa_id),
            revisao=_REVISAO_DA_CONVERSA,
            versao=pedido.versao_controle,
            precondicoes=precondicoes,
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
