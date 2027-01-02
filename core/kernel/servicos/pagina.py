"""A linha da página, sempre na transação que muda o pedido, a cobrança ou a resposta (ADR-136)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Connection

from contracts.pedido import (
    AcaoDoPedido,
    EstadoDoPedido,
    MotivoDaNegativa,
    PedidoRef,
    RevisaoDoPedido,
    SituacaoDoPedido,
)
from core.base.api import ChaveDaConta, conta_da_transacao
from core.kernel.dominio.link import (
    EstadoDoPagamentoNaPagina,
    LinhaNaPagina,
    PagamentoNaPagina,
    PaginaDoPedido,
    RespostaDaConfirmacao,
    Retorno,
    ValorNaPagina,
)
from core.kernel.infra import link as repositorio
from core.kernel.infra import pedido as pedidos
from core.organizacao import api as organizacao

if TYPE_CHECKING:
    from core.kernel.servicos.pedido import PortasDoPedido

_MOTIVOS = frozenset(MotivoDaNegativa)


def atualizar_pagina(
    tx: Connection,
    chave: ChaveDaConta,
    pedido: PedidoRef,
    *,
    agora: datetime,
    portas: PortasDoPedido,
) -> bool:
    """Refaz a página do link vivo do pedido. `False`: não há link vivo.

    Quem chama já mudou o que a página mostra, nesta transação. A validade do link acompanha o prazo
    do pedido, que é o da cobrança; link já vencido não volta.
    """
    if conta_da_transacao(tx) != pedido.tenant_id:
        return False
    pedidos.travar_pedido(tx, pedido)
    link = repositorio.ler_vivo(tx, pedido)
    if link is None or link.valido_ate <= agora:
        return False
    gravado = pedidos.ler_pedido(tx, pedido)
    if gravado is None:
        raise RuntimeError("link sem o pedido dele")
    atual = gravado.situacao
    revisao = _revisao(tx, chave, pedido, atual.revisao)
    valido_ate = link.valido_ate if atual.prazo is None else max(link.valido_ate, atual.prazo)
    repositorio.estender(tx, link, valido_ate)
    confirmacao, correcao = _retornos(tx, link.resumo, atual)
    preco = revisao.preco
    pagina = PaginaDoPedido(
        loja=_exigir(organizacao.nome_da_loja(tx, UUID(atual.loja.id))),
        recebedor=_exigir(ler_recebedor(tx, chave, atual)),
        revisao=atual.revisao,
        versao=atual.versao,
        estado=atual.estado,
        prazo=atual.prazo,
        modalidade=revisao.modalidade,
        destino_mudou=_destino_mudou(tx, chave, revisao),
        linhas=tuple(
            LinhaNaPagina(nome=x.nome, variacao=x.variacao, quantidade=x.quantidade, total=x.total)
            for x in preco.linhas
        ),
        ajustes=tuple(ValorNaPagina(nome=x.nome, valor=x.valor) for x in preco.ajustes),
        taxas=tuple(ValorNaPagina(nome=x.nome, valor=x.valor) for x in preco.taxas),
        total=preco.total,
        pagamento=_pagamento(portas.ler_pagamento(tx, pedido, agora), atual),
        exige_email=_exige_email(tx, revisao, atual, agora, portas),
        pede_outro_email=gravado.email_recusado and atual.estado is EstadoDoPedido.ACEITO,
        confirmacao=confirmacao,
        correcao=correcao,
    )
    repositorio.gravar_pagina(tx, link.resumo, valido_ate, pagina, agora)
    return True


def ler_recebedor(tx: Connection, chave: ChaveDaConta, atual: SituacaoDoPedido) -> str | None:
    """O nome cadastral da empresa da loja, ou `None` se ela não o cadastrou."""
    empresa = organizacao.empresa_da_loja(tx, UUID(atual.loja.id))
    return None if empresa is None else organizacao.ler_nome_cadastral(tx, chave, empresa)


def _exigir(nome: str | None) -> str:
    if nome is None:
        raise RuntimeError("link vivo sem o nome da loja ou de quem recebe")
    return nome


def _revisao(
    tx: Connection, chave: ChaveDaConta, pedido: PedidoRef, numero: int
) -> RevisaoDoPedido:
    lida = pedidos.ler_revisao(tx, chave, pedido, numero)
    if lida is None:
        raise RuntimeError("pedido sem uma revisão dele")
    return lida


def _destino_mudou(tx: Connection, chave: ChaveDaConta, vigente: RevisaoDoPedido) -> bool:
    """Alguma revisão anterior, que o cliente pode ter visto, ia para outro lugar."""
    agora = (vigente.modalidade, vigente.destino)
    anteriores = (
        _revisao(tx, chave, vigente.pedido, numero) for numero in range(vigente.revisao - 1, 0, -1)
    )
    return any((x.modalidade, x.destino) != agora for x in anteriores)


def _exige_email(
    tx: Connection,
    revisao: RevisaoDoPedido,
    atual: SituacaoDoPedido,
    agora: datetime,
    portas: PortasDoPedido,
) -> bool:
    """Só no rascunho, o único estado com botão de confirmar.

    Fora dele, a leitura da venda viria depois da trava da reserva, na ordem contrária à do comando.
    """
    if atual.estado is not EstadoDoPedido.RASCUNHO:
        return False
    itens = tuple(x.item for x in revisao.preco.linhas)
    dados = portas.ler_venda(tx, revisao.escopo, itens, revisao.destino, agora)
    return dados is not None and dados.exige_email


def _pagamento(lido: PagamentoNaPagina | None, atual: SituacaoDoPedido) -> PagamentoNaPagina | None:
    """O Pix só aparece no pedido que espera pagamento, diga a cobrança o que disser."""
    e = EstadoDoPagamentoNaPagina
    if lido is None or lido.estado is not e.ABERTO:
        return None if lido is None else PagamentoNaPagina(estado=lido.estado)
    if atual.estado is not EstadoDoPedido.ACEITO:
        return PagamentoNaPagina(estado=e.ENCERRADO)
    return lido


def _retornos(
    tx: Connection, resumo: str, atual: SituacaoDoPedido
) -> tuple[Retorno | None, Retorno | None]:
    """O da confirmação e o da correção do e-mail.

    Pedido confirmado diz `feito` pelo recibo, mesmo antes da resposta ao toque: nunca negado nem
    vencido.
    """
    confirmada = repositorio.ler_recibo_da_confirmacao(tx, atual.pedido, atual.revisao) is not None
    confirmacao = Retorno(resposta=RespostaDaConfirmacao.FEITO) if confirmada else None
    ultima = repositorio.ler_ultima_resposta(tx, resumo, atual.revisao, atual.versao)
    if ultima is None:
        return confirmacao, None
    acao, resposta, motivo = ultima
    retorno = Retorno(
        resposta=resposta, motivo=MotivoDaNegativa(motivo) if motivo in _MOTIVOS else None
    )
    if acao is AcaoDoPedido.CORRIGIR_EMAIL:
        return confirmacao, retorno
    return confirmacao or retorno, None
