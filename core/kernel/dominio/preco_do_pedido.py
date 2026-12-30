"""Compõe o preço da revisão com o catálogo e a taxa publicados no escopo do pedido."""

from __future__ import annotations

from pydantic import ValidationError

from contracts.catalogo import Disponibilidade, ItensConsultados, SemCatalogo
from contracts.dinheiro import MoedasDiferentes
from contracts.pedido import (
    ComandoNegado,
    ErroDePedido,
    LinhaDePreco,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoValor,
    PedidoDeRevisao,
    PrecoDecomposto,
    TaxaDePreco,
    TipoDeOrigem,
    TipoDeTaxa,
)


def precificar(
    pedido: PedidoDeRevisao,
    catalogo: ItensConsultados | SemCatalogo,
    *,
    taxa_de_entrega: TaxaDePreco | None,
) -> PrecoDecomposto | ComandoNegado:
    """Usa a disponibilidade efetiva do servidor e o preço de uma só versão do catálogo.

    A consulta deve conter as disponibilidades após a aplicação das pausas. A taxa, quando
    exigida, vem da configuração publicada para o destino no escopo do pedido. Inconsistência
    monetária nos dados publicados levanta `ErroDePedido`.
    """
    if catalogo.escopo != pedido.escopo:
        return ComandoNegado(motivo=MotivoDaNegativa.NAO_ENCONTRADO)

    taxas: tuple[TaxaDePreco, ...] = ()
    if pedido.modalidade is ModalidadeDoPedido.ENTREGA:
        if taxa_de_entrega is None or taxa_de_entrega.tipo is not TipoDeTaxa.ENTREGA:
            return ComandoNegado(motivo=MotivoDaNegativa.CONFIGURACAO_AUSENTE)
        taxas = (taxa_de_entrega,)

    if isinstance(catalogo, SemCatalogo):
        return ComandoNegado(
            motivo=MotivoDaNegativa.INDISPONIVEL, itens=tuple(i.item for i in pedido.itens)
        )

    disponiveis = {
        item.id: item
        for item in catalogo.itens
        if item.disponibilidade is Disponibilidade.DISPONIVEL
    }
    indisponiveis = tuple(i.item for i in pedido.itens if i.item not in disponiveis)
    if indisponiveis:
        return ComandoNegado(motivo=MotivoDaNegativa.INDISPONIVEL, itens=indisponiveis)

    linhas = tuple(
        LinhaDePreco(
            item=i.item,
            nome=disponiveis[i.item].nome,
            variacao=disponiveis[i.item].variacao,
            quantidade=i.quantidade,
            unitario=disponiveis[i.item].preco,
            origem=OrigemDoValor(
                tipo=TipoDeOrigem.CATALOGO, id=i.item, versao=str(catalogo.versao)
            ),
        )
        for i in pedido.itens
    )
    try:
        return PrecoDecomposto.compor(linhas, taxas=taxas)
    except (MoedasDiferentes, ValidationError):
        raise ErroDePedido("preço da revisão inválido") from None
