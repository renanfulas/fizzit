"""Seleção e apresentação do pedido a partir de dados já conferidos pelo servidor."""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from contracts.catalogo import Disponibilidade, EscopoDoCatalogo, ItensConsultados, SemCatalogo
from contracts.pedido import (
    LIMITE_DE_LINHAS,
    EstadoDoPedido,
    ItemPedido,
    ModalidadeDoPedido,
    RevisaoDoPedido,
    SituacaoDoPedido,
)
from contracts.proposta import ItemProposto
from contracts.reconciliacao import IdDoDestinatario
from packs.restaurante.pack import formatar_nome_do_item, formatar_preco

_MODALIDADES = {
    ModalidadeDoPedido.RETIRADA: "Retirada na loja",
    ModalidadeDoPedido.ENTREGA: "Entrega",
}


def itens_do_pedido(
    escopo: EscopoDoCatalogo,
    consultados: ItensConsultados | SemCatalogo,
    propostos: tuple[ItemProposto, ...],
) -> tuple[ItemPedido, ...] | None:
    """Devolve IDs e quantidades ou recusa a lista inteira.

    O servidor passa a escolha do cliente e os itens que ele pode vender no escopo do turno.
    A disponibilidade consultada é informativa. O kernel revalida antes de reservar.
    """
    if isinstance(consultados, SemCatalogo) or escopo != consultados.escopo or not propostos:
        return None
    disponiveis = {
        item.id for item in consultados.itens if item.disponibilidade is Disponibilidade.DISPONIVEL
    }
    quantidades: dict[str, int] = {}
    for proposto in propostos:
        if len(proposto.candidatos) != 1 or proposto.quantidade is None:
            return None
        item = proposto.candidatos[0]
        if item not in disponiveis:
            return None
        quantidades[item] = quantidades.get(item, 0) + proposto.quantidade
    if len(quantidades) > LIMITE_DE_LINHAS:
        return None
    try:
        return tuple(ItemPedido(item=item, quantidade=qtd) for item, qtd in quantidades.items())
    except ValidationError:
        return None


def resumir_revisao(
    escopo: EscopoDoCatalogo,
    revisao: RevisaoDoPedido,
    atual: SituacaoDoPedido,
    *,
    cliente: IdDoDestinatario,
    agora: datetime,
) -> str | None:
    """Monta o resumo para confirmar a revisão vigente. A confirmação é uma ação do kernel."""
    if (
        revisao.escopo != escopo
        or revisao.cliente != cliente
        or atual.loja != escopo.loja
        or atual.pedido != revisao.pedido
        or atual.estado is not EstadoDoPedido.RASCUNHO
        or atual.revisao != revisao.revisao
        or atual.versao != revisao.versao
        or atual.prazo != revisao.valida_ate
        or agora.utcoffset() is None
        or not revisao.criada_em <= agora < revisao.valida_ate
    ):
        return None
    preco = revisao.preco
    linhas = [f"Pedido · revisão {revisao.revisao}"]
    for linha in preco.linhas:
        nome = formatar_nome_do_item(linha.nome, linha.variacao)
        linhas.append(
            f"{linha.quantidade} × {nome} · {formatar_preco(linha.unitario)} cada · "
            f"{formatar_preco(linha.total)}"
        )
    linhas.extend(f"{parcela.nome} · {formatar_preco(parcela.valor)}" for parcela in preco.ajustes)
    linhas.extend(f"{taxa.nome} · {formatar_preco(taxa.valor)}" for taxa in preco.taxas)
    linhas.append(_MODALIDADES[revisao.modalidade])
    linhas.append(f"Total · {formatar_preco(preco.total)}")
    return "\n".join(linhas)
