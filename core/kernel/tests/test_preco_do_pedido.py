from __future__ import annotations

from datetime import UTC, datetime

import pytest

from contracts.catalogo import (
    Disponibilidade,
    EscopoDoCatalogo,
    ItemDeCatalogo,
    ItensConsultados,
    SemCatalogo,
)
from contracts.conta import LojaRef, MarcaRef
from contracts.dinheiro import CENTAVOS_MAXIMO, Moeda, Money
from contracts.pedido import (
    AtorDoComando,
    ComandoNegado,
    ErroDePedido,
    ItemPedido,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoValor,
    PedidoDeRevisao,
    PedidoRef,
    PrecoDecomposto,
    TaxaDePreco,
    TipoDeAtor,
    TipoDeOrigem,
    TipoDeTaxa,
)
from core.kernel.dominio.preco_do_pedido import precificar

CONTA = "conta-aaaaaaaaaaaaaaaag"
ESCOPO = EscopoDoCatalogo(
    loja=LojaRef(tenant_id=CONTA, id="loja-um"),
    marca=MarcaRef(tenant_id=CONTA, id="marca-um"),
)


def _pedido(*, entrega: bool = False) -> PedidoDeRevisao:
    return PedidoDeRevisao(
        chave="revisao-um",
        pedido=PedidoRef(tenant_id=CONTA, id="pedido-um"),
        escopo=ESCOPO,
        cliente="contato-um",
        itens=(ItemPedido(item="P", quantidade=2), ItemPedido(item="G", quantidade=1)),
        modalidade=ModalidadeDoPedido.ENTREGA if entrega else ModalidadeDoPedido.RETIRADA,
        destino="destino-um" if entrega else None,
        versao_esperada=None,
        valida_ate=datetime(2027, 1, 15, 12, 30, tzinfo=UTC),
        ator=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id="contato-um"),
    )


def _item(id_: str, centavos: int, *, esgotado: bool = False) -> ItemDeCatalogo:
    return ItemDeCatalogo(
        id=id_,
        nome=f"Item {id_}",
        preco=Money(centavos=centavos, moeda=Moeda.BRL),
        disponibilidade=Disponibilidade.ESGOTADO if esgotado else Disponibilidade.DISPONIVEL,
    )


def _consulta() -> ItensConsultados:
    return ItensConsultados(escopo=ESCOPO, versao=8, itens=(_item("G", 2200), _item("P", 1250)))


def _taxa(centavos: int, tipo: TipoDeTaxa = TipoDeTaxa.ENTREGA) -> TaxaDePreco:
    return TaxaDePreco(
        tipo=tipo,
        nome="Entrega",
        valor=Money(centavos=centavos, moeda=Moeda.BRL),
        origem=OrigemDoValor(tipo=TipoDeOrigem.TABELA_DE_TAXA, id="faixa-um", versao="4"),
    )


def test_preco_recalcula_as_linhas_na_ordem_do_pedido_e_guarda_a_origem() -> None:
    preco = precificar(_pedido(), _consulta(), taxa_de_entrega=_taxa(600))
    assert isinstance(preco, PrecoDecomposto)
    assert [(linha.item, linha.nome, linha.quantidade) for linha in preco.linhas] == [
        ("P", "Item P", 2),
        ("G", "Item G", 1),
    ]
    assert tuple(linha.origem for linha in preco.linhas) == tuple(
        OrigemDoValor(tipo=TipoDeOrigem.CATALOGO, id=item, versao="8") for item in ("P", "G")
    )
    assert preco.total == Money(centavos=4700, moeda=Moeda.BRL)
    assert preco.taxas == ()
    assert preco.ajustes == ()


def test_aponta_todos_os_itens_indisponiveis_sem_montar_preco_parcial() -> None:
    consulta = ItensConsultados(
        escopo=ESCOPO, versao=8, itens=(_item("G", 2200, esgotado=True),), nao_encontrados=("P",)
    )
    assert precificar(_pedido(), consulta, taxa_de_entrega=None) == ComandoNegado(
        motivo=MotivoDaNegativa.INDISPONIVEL, itens=("P", "G")
    )


def test_sem_catalogo_nega_todos_os_itens() -> None:
    assert precificar(_pedido(), SemCatalogo(escopo=ESCOPO), taxa_de_entrega=None) == ComandoNegado(
        motivo=MotivoDaNegativa.INDISPONIVEL, itens=("P", "G")
    )


def test_catalogo_de_outra_loja_nao_informa_itens_nem_preco() -> None:
    outro_escopo = EscopoDoCatalogo(
        loja=LojaRef(tenant_id=CONTA, id="loja-dois"), marca=ESCOPO.marca
    )
    outra_consulta = _consulta().model_copy(update={"escopo": outro_escopo})
    assert precificar(_pedido(), outra_consulta, taxa_de_entrega=None) == ComandoNegado(
        motivo=MotivoDaNegativa.NAO_ENCONTRADO
    )


@pytest.mark.parametrize("centavos", [0, 600])
def test_entrega_guarda_ate_taxa_gratis_com_origem(centavos: int) -> None:
    taxa = _taxa(centavos)
    preco = precificar(_pedido(entrega=True), _consulta(), taxa_de_entrega=taxa)
    assert isinstance(preco, PrecoDecomposto)
    assert preco.taxas == (taxa,)
    assert preco.total == Money(centavos=4700 + centavos, moeda=Moeda.BRL)


@pytest.mark.parametrize("taxa", [None, _taxa(600, TipoDeTaxa.SERVICO)])
def test_entrega_exige_taxa_de_entrega_declarada(taxa: TaxaDePreco | None) -> None:
    assert precificar(_pedido(entrega=True), _consulta(), taxa_de_entrega=taxa) == ComandoNegado(
        motivo=MotivoDaNegativa.CONFIGURACAO_AUSENTE
    )


def test_total_fora_da_faixa_aborta_a_precificacao() -> None:
    consulta = _consulta().model_copy(
        update={"itens": (_item("P", CENTAVOS_MAXIMO), _item("G", 1))}
    )
    with pytest.raises(ErroDePedido, match="preço da revisão inválido"):
        precificar(_pedido(), consulta, taxa_de_entrega=None)
