"""Ensaios de seleção e resumo do pedido em memória, com cliente de canal simulado."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from typing import Any

import pytest

from connectors.chatwoot.tests import apoio_transporte as chatwoot
from contracts.canal import Envio, RecusadoPeloProvedor
from contracts.catalogo import ItensConsultados, SemCatalogo
from contracts.conta import MarcaRef
from contracts.examples.pedido import REVISAO
from contracts.fakes.catalogo import AUTOR_FICTICIO, CatalogoFalso, carga_ficticia, item_ficticio
from contracts.fakes.pedido import LojaFalsa, PedidoFalso, Roteiro, cenario_ficticio, pedido_falso
from contracts.pedido import (
    AcaoDoPedido,
    ComandoAplicado,
    ComandoNegado,
    EstadoDoPedido,
    ItemPedido,
    ModalidadeDoPedido,
    MotivoDaNegativa,
    OrigemDoComando,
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
        "Entrega\n"
        "Total · R$ 48,00"
    )


@pytest.mark.parametrize(("emojis", "unidades"), [(34, 4096), (35, 4097)])
def test_resumo_inteiro_no_limite_do_canal(emojis: int, unidades: int) -> None:
    canal, cliente = chatwoot.transporte()
    envio = chatwoot.envio()
    agora = envio.ultima_entrada_em
    assert agora is not None
    dados = deepcopy(REVISAO)
    dados["cliente"] = envio.destinatario.id_no_canal
    dados["criada_em"] = agora
    dados["valida_ate"] = agora + timedelta(minutes=30)
    preco = dados["preco"]
    linha = preco["linhas"][0]
    preco["linhas"] = []
    for i in range(1, 46):
        item = f"torta-{i:02}"
        # Trocar um A por um emoji mantém len(texto) e soma uma unidade UTF-16.
        sinal = "\U0001f370" if i <= emojis else "A"
        nome = f"Porção individual de torta de cenoura com cobertura {i:02} {sinal}"
        origem = linha["origem"] | {"id": item}
        preco["linhas"].append(linha | {"item": item, "nome": nome, "origem": origem})
    preco["total"]["centavos"] = 45 * 2 * 1250 - 500 + 600
    revisao = RevisaoDoPedido.model_validate(dados)
    texto = resumir_revisao(
        revisao.escopo,
        revisao,
        _situacao_do_rascunho(revisao),
        cliente=revisao.cliente,
        agora=agora,
    )
    assert texto is not None
    assert len(texto) == 4062
    assert len(texto.encode("utf-16-le")) // 2 == unidades
    assert texto.splitlines()[-4:] == [
        "Cupom de estreia · -R$ 5,00",
        "Entrega no bairro · R$ 6,00",
        "Entrega",
        "Total · R$ 1.126,00",
    ]
    mensagem = Envio.model_validate(
        envio.model_dump() | {"conteudo": {"tipo": "texto", "corpo": texto}}
    )
    if unidades == 4096:
        canal.enviar(mensagem)
        assert [corpo for _, corpo, _ in cliente.posts] == [texto]
    else:
        with pytest.raises(RecusadoPeloProvedor) as erro:
            canal.enviar(mensagem)
        assert (erro.value.codigo, erro.value.definitivo) == ("texto-acima-do-limite", True)
        assert cliente.posts == []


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


def test_troca_de_destino_com_a_mesma_taxa_exige_mostrar_o_novo_endereco() -> None:
    c = cenario_ficticio()
    novo_destino = "endereco-0002"
    loja = LojaFalsa(
        itens=c.itens,
        validade_da_revisao=timedelta(minutes=30),
        prazo_de_aceite=timedelta(minutes=10),
        prazo_de_pagamento=timedelta(minutes=15),
        taxas={c.destino: c.taxa, novo_destino: c.taxa},
        limite_por_cliente=10,
        limite_por_loja=10,
        limite_de_correcoes=10,
    )
    fake = PedidoFalso({c.escopo: loja}, c.inicio)
    fake.exigir_destino_mostrado()
    r = Roteiro(fake, c)
    primeira = fake.comandos.revisar(r.pedir())
    assert isinstance(primeira, RevisaoCriada)
    r.mostrar_destino()

    segunda = fake.comandos.revisar(
        r.pedir("rev-2", versao_esperada=primeira.atual.versao, destino=novo_destino)
    )
    assert isinstance(segunda, RevisaoCriada)
    assert primeira.revisao.destino == c.destino
    assert segunda.revisao.destino == novo_destino
    assert segunda.revisao.destino != primeira.revisao.destino
    assert segunda.revisao.preco == primeira.revisao.preco

    def resumo(revisao: RevisaoDoPedido) -> str | None:
        return resumir_revisao(
            c.escopo, revisao, segunda.atual, cliente=c.cliente.id, agora=c.inicio
        )

    assert resumo(primeira.revisao) is None
    texto = resumo(segunda.revisao)
    assert texto is not None
    assert texto.splitlines()[0] == f"Pedido · revisão {segunda.revisao.revisao}"
    assert c.destino not in texto and novo_destino not in texto

    # Roteiro.fazer mostraria automaticamente o destino antes de confirmar.
    confirmar = r.comando(AcaoDoPedido.CONFIRMAR, origem=OrigemDoComando.LINK)
    negado = fake.comandos.executar(confirmar)
    assert isinstance(negado, ComandoNegado)
    assert negado.motivo is MotivoDaNegativa.DESTINO_NAO_MOSTRADO
    assert r.atual() == segunda.atual
    r.mostrar_destino()
    aplicado = fake.comandos.executar(confirmar)
    assert isinstance(aplicado, ComandoAplicado)
    assert aplicado.atual.estado is EstadoDoPedido.AGUARDANDO_ACEITE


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


def _vigente(**mudancas: Any) -> dict[str, Any]:
    """Os argumentos de um resumo que aparece; cada caso estraga um só."""
    c = cenario_ficticio()
    fake = pedido_falso(c)
    criada = fake.comandos.revisar(Roteiro(fake, c).pedir(**mudancas))
    assert isinstance(criada, RevisaoCriada)
    return {
        "escopo": c.escopo,
        "revisao": criada.revisao,
        "atual": criada.atual,
        "cliente": c.cliente.id,
        "agora": c.inicio,
    }


def _resumir(dados: dict[str, Any]) -> str | None:
    return resumir_revisao(
        dados["escopo"],
        dados["revisao"],
        dados["atual"],
        cliente=dados["cliente"],
        agora=dados["agora"],
    )


@pytest.mark.parametrize(
    "falha", ["marca", "loja", "pedido", "revisao", "prazo", "antes_de_criar", "sem_fuso"]
)
def test_cada_conferencia_do_resumo_recusa_sozinha(falha: str) -> None:
    dados = _vigente()
    assert _resumir(dados) is not None
    escopo, atual, agora = dados["escopo"], dados["atual"], dados["agora"]
    if falha == "marca":
        marca = MarcaRef(tenant_id=escopo.marca.tenant_id, id="outra-marca")
        dados["escopo"] = escopo.model_copy(update={"marca": marca})
    elif falha == "loja":
        loja = atual.loja.model_copy(update={"id": "outra-loja"})
        dados["atual"] = atual.model_copy(update={"loja": loja})
    elif falha == "pedido":
        pedido = atual.pedido.model_copy(update={"id": "outro-pedido"})
        dados["atual"] = atual.model_copy(update={"pedido": pedido})
    elif falha == "revisao":
        dados["atual"] = atual.model_copy(update={"revisao": atual.revisao + 1})
    elif falha == "prazo":
        prazo = atual.prazo + timedelta(seconds=1)
        dados["atual"] = atual.model_copy(update={"prazo": prazo})
    elif falha == "antes_de_criar":
        dados["agora"] = dados["revisao"].criada_em - timedelta(microseconds=1)
    else:
        dados["agora"] = agora.replace(tzinfo=None)
    assert _resumir(dados) is None


@pytest.mark.parametrize(
    ("modalidade", "linha"),
    [(ModalidadeDoPedido.RETIRADA, "Retirada na loja"), (ModalidadeDoPedido.ENTREGA, "Entrega")],
)
def test_resumo_diz_como_o_pedido_chega(modalidade: ModalidadeDoPedido, linha: str) -> None:
    retirada = modalidade is ModalidadeDoPedido.RETIRADA
    dados = _vigente(modalidade=modalidade, **({"destino": None} if retirada else {}))
    texto = _resumir(dados)
    assert texto is not None
    assert texto.splitlines()[-2] == linha


def test_selecao_recusa_mais_linhas_do_que_o_pedido_aceita(monkeypatch: pytest.MonkeyPatch) -> None:
    """A consulta já traz no máximo esse número de itens: a regra vale se os limites mudarem."""
    c = cenario_ficticio()
    catalogo = CatalogoFalso((c.escopo,))
    catalogo.publicacao.publicar(
        carga_ficticia(
            c.escopo, item_ficticio("P", "Prato P", 900), item_ficticio("G", "Prato G", 1200)
        ),
        esperada=None,
        autor=AUTOR_FICTICIO,
    )
    consultados = catalogo.consulta.obter(c.escopo, ("P", "G"))
    assert isinstance(consultados, ItensConsultados)
    propostos = tuple(ItemProposto(candidatos=(i,), quantidade=1) for i in ("P", "G"))
    assert itens_do_pedido(c.escopo, consultados, propostos) is not None
    monkeypatch.setattr("packs.restaurante.pedido.LIMITE_DE_LINHAS", 1)
    assert itens_do_pedido(c.escopo, consultados, propostos) is None
