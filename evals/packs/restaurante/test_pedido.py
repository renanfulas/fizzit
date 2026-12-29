"""Ensaios de seleção e resumo do pedido em memória. Nenhum envio ou cobrança."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta

import pytest

from contracts.catalogo import ItensConsultados, SemCatalogo
from contracts.examples.pedido import REVISAO
from contracts.fakes.catalogo import AUTOR_FICTICIO, CatalogoFalso, carga_ficticia, item_ficticio
from contracts.fakes.pedido import Roteiro, cenario_ficticio, pedido_falso
from contracts.pedido import (
    AcaoDoPedido,
    EstadoDoPedido,
    ItemPedido,
    RevisaoCriada,
    RevisaoDoPedido,
    SituacaoDoPedido,
)
from contracts.proposta import ItemProposto
from packs.restaurante.pedido import itens_do_pedido, resumir_revisao


def test_selecao_sem_catalogo_publicado_nao_monta_pedido() -> None:
    escopo = cenario_ficticio().escopo
    catalogo = CatalogoFalso((escopo,))
    consultados = catalogo.consulta.obter(escopo, ("P",))
    assert isinstance(consultados, SemCatalogo)
    escolhas = (ItemProposto(candidatos=("P",), quantidade=1),)
    assert itens_do_pedido(escopo, consultados, escolhas) is None


def test_selecao_recusa_a_lista_inteira_quando_falta_escolha_ou_estoque() -> None:
    c = cenario_ficticio()
    pequeno = item_ficticio("P", "Prato pequeno", 900)
    grande = item_ficticio("G", "Prato grande", 1200, esgotado=True)
    catalogo = CatalogoFalso((c.escopo, c.outra_loja))
    catalogo.publicacao.publicar(
        carga_ficticia(c.escopo, pequeno, grande), esperada=None, autor=AUTOR_FICTICIO
    )
    consultados = catalogo.consulta.obter(c.escopo, ("P", "G", "X"))
    assert isinstance(consultados, ItensConsultados)
    valido = ItemProposto(candidatos=("P",), quantidade=2)

    assert itens_do_pedido(c.escopo, consultados, (valido, valido)) == (
        ItemPedido(item="P", quantidade=4),
    )
    assert itens_do_pedido(c.outra_loja, consultados, (valido,)) is None
    assert itens_do_pedido(c.outra_conta, consultados, (valido,)) is None
    assert itens_do_pedido(c.escopo, consultados, ()) is None
    for candidatos in (("P", "G"), ("G",), ("X",), ("sem-consulta",)):
        outro = ItemProposto(candidatos=candidatos, quantidade=1)
        assert itens_do_pedido(c.escopo, consultados, (valido, outro)) is None
    sem_quantidade = ItemProposto(candidatos=("P",))
    assert itens_do_pedido(c.escopo, consultados, (sem_quantidade,)) is None
    limite = ItemProposto(candidatos=("P",), quantidade=999)
    assert itens_do_pedido(c.escopo, consultados, (limite, valido)) is None


def _situacao_do_rascunho(revisao: RevisaoDoPedido) -> SituacaoDoPedido:
    return SituacaoDoPedido(
        pedido=revisao.pedido,
        loja=revisao.escopo.loja,
        revisao=revisao.revisao,
        estado=EstadoDoPedido.RASCUNHO,
        versao=revisao.versao,
        prazo=revisao.valida_ate,
        atualizado_em=revisao.criada_em,
    )


def test_resumo_mostra_o_preco_gravado_e_todas_as_parcelas() -> None:
    revisao = RevisaoDoPedido.model_validate(REVISAO)
    assert resumir_revisao(
        revisao.escopo,
        revisao,
        _situacao_do_rascunho(revisao),
        cliente=revisao.cliente,
        agora=revisao.criada_em,
    ) == (
        "Pedido · revisão 2\n"
        "2 × Torta pequena · R$ 12,50 cada · R$ 25,00\n"
        "1 × Torta grande · R$ 22,00 cada · R$ 22,00\n"
        "Cupom de estreia · -R$ 5,00\n"
        "Entrega no bairro · R$ 6,00\n"
        "Total · R$ 48,00"
    )


def test_resumo_distingue_variacoes_gravadas_com_o_mesmo_nome() -> None:
    dados = deepcopy(REVISAO)
    linhas = dados["preco"]["linhas"]
    linhas[0].update(nome="Pizza", variacao="P")
    linhas[1].update(nome="Pizza", variacao="G")
    revisao = RevisaoDoPedido.model_validate(dados)

    texto = resumir_revisao(
        revisao.escopo,
        revisao,
        _situacao_do_rascunho(revisao),
        cliente=revisao.cliente,
        agora=revisao.criada_em,
    )
    assert texto is not None
    assert texto.splitlines()[1:3] == [
        "2 × Pizza (P) · R$ 12,50 cada · R$ 25,00",
        "1 × Pizza (G) · R$ 22,00 cada · R$ 22,00",
    ]


def test_nova_revisao_substitui_o_resumo_anterior() -> None:
    c = cenario_ficticio()
    fake = pedido_falso(c)
    r = Roteiro(fake, c)
    primeira = fake.comandos.revisar(r.pedir())
    assert isinstance(primeira, RevisaoCriada)
    segunda = fake.comandos.revisar(
        r.pedir("rev-2", versao_esperada=primeira.atual.versao, itens=(r.pedir().itens[0],))
    )
    assert isinstance(segunda, RevisaoCriada)
    assert (
        resumir_revisao(
            c.escopo, primeira.revisao, segunda.atual, cliente=c.cliente.id, agora=c.inicio
        )
        is None
    )
    texto = resumir_revisao(
        c.escopo, segunda.revisao, segunda.atual, cliente=c.cliente.id, agora=c.inicio
    )
    assert texto is not None and texto.endswith("Total · R$ 31,00")
    assert (
        fake.comandos.executar(
            r.comando(
                AcaoDoPedido.CONFIRMAR,
                revisao=primeira.revisao.revisao,
                versao_esperada=primeira.atual.versao,
            )
        ).tipo
        == "negado"
    )


@pytest.mark.parametrize("falha", ["escopo", "cliente", "versao", "vencimento", "estado"])
def test_resumo_nao_aparece_se_a_revisao_nao_pode_ser_confirmada(falha: str) -> None:
    c = cenario_ficticio()
    fake = pedido_falso(c)
    r = Roteiro(fake, c)
    criada = fake.comandos.revisar(r.pedir())
    assert isinstance(criada, RevisaoCriada)
    escopo = c.outra_loja if falha == "escopo" else c.escopo
    cliente = c.outro_cliente.id if falha == "cliente" else c.cliente.id
    agora = criada.revisao.valida_ate if falha == "vencimento" else c.inicio + timedelta(seconds=1)
    atual = criada.atual
    if falha == "estado":
        fake.comandos.executar(r.comando(AcaoDoPedido.CONFIRMAR))
        atual = r.atual()
        assert atual.estado is EstadoDoPedido.AGUARDANDO_ACEITE
    elif falha == "versao":
        atual = atual.model_copy(update={"versao": atual.versao + 1})
    assert resumir_revisao(escopo, criada.revisao, atual, cliente=cliente, agora=agora) is None
