"""Regras do link que não tocam no banco, e o comando dele contra o fake do contrato."""

from __future__ import annotations

import pickle
import random
import re
import string
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from contracts.fakes.pedido import LojaFalsa, PedidoFalso, Roteiro, cenario_ficticio
from contracts.pagador import Pagador
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoAplicado,
    ComandoNegado,
    EstadoDoPedido,
    MotivoDaNegativa,
    PedidoRef,
    TipoDeAtor,
)
from core.base.api import redigir_links
from core.envio.api import ReferenciasDaEquipe
from core.kernel import api
from core.kernel.dominio.link import comando_do_link

CONTA = "conta-aaaaaaaaaaaaaaaag"
SEGREDO = b"segredo-ficticio-so-do-link-0001"
RAIZ = Path(__file__).resolve().parents[3]


def test_referencia_da_equipe_nao_serve_de_link_nem_o_contrario() -> None:
    """Mesmo que a instalação erre e use o mesmo segredo nos dois canais."""
    links, equipe = api.ReferenciasDoLink(SEGREDO), ReferenciasDaEquipe(SEGREDO)
    fake = _fake()
    r = Roteiro(fake, cenario_ficticio())
    r.levar_a(EstadoDoPedido.AGUARDANDO_ACEITE)
    da_equipe = equipe.emitir(r.comando(AcaoDoPedido.ACEITAR))
    assert links.conta(da_equipe) is None
    resolvida = equipe.resolver(
        links.emitir(CONTA),
        origem_autenticada=True,
        identidade_autenticada="pessoa-0001",
        acao_esperada=AcaoDoPedido.ACEITAR,
        agora=datetime(2027, 1, 15, tzinfo=UTC),
    )
    assert resolvida is None


def test_link_tem_acaso_de_sobra_e_uma_escrita_so() -> None:
    links = api.ReferenciasDoLink(SEGREDO)
    emitidos = {links.emitir(CONTA) for _ in range(500)}
    assert len(emitidos) == 500
    link = emitidos.pop()
    assert re.fullmatch(r"[A-Za-z0-9_-]+", link)
    assert links.conta(link) == CONTA
    for variante in (link + "=", link + "A", link[:-1], " " + link, link.upper(), "", "x" * 9999):
        assert links.conta(variante) is None


def test_segredo_curto_e_recusado_e_nao_aparece() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        api.ReferenciasDoLink(b"curto")
    links = api.ReferenciasDoLink(SEGREDO)
    assert SEGREDO.decode() not in repr(links) + repr(vars(type(links)))
    with pytest.raises(TypeError):
        pickle.dumps(links)


def test_politica_nao_tem_valor_padrao() -> None:
    with pytest.raises(TypeError):
        api.PoliticaDoLink()  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        api.PoliticaDoLink(validade=timedelta(), prazo_da_confirmacao=timedelta(minutes=1))


def test_chave_da_confirmacao_nasce_de_pedido_e_revisao() -> None:
    pedido = PedidoRef(tenant_id=CONTA, id="pedido-0001")
    outro = PedidoRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="pedido-0001")
    # Mudar esta conta faz um banco restaurado confirmar com outra chave.
    assert api.chave_da_confirmacao(pedido, 1) == api.chave_da_confirmacao(pedido, 1)
    chaves = {
        api.chave_da_confirmacao(pedido, 1),
        api.chave_da_confirmacao(pedido, 2),
        api.chave_da_confirmacao(outro, 1),
        api.chave_da_confirmacao(PedidoRef(tenant_id=CONTA, id="pedido-0002"), 1),
    }
    assert len(chaves) == 4


def _fake() -> PedidoFalso:
    c = cenario_ficticio()
    loja = LojaFalsa(
        itens=c.itens,
        validade_da_revisao=timedelta(minutes=30),
        prazo_de_aceite=timedelta(minutes=10),
        prazo_de_pagamento=timedelta(minutes=15),
        taxas={c.destino: c.taxa},
        limite_por_cliente=10,
        limite_por_loja=10,
        limite_de_correcoes=10,
    )
    fake = PedidoFalso(dict.fromkeys(c.escopos, loja), c.inicio)
    fake.exigir_destino_mostrado()
    return fake


def test_comando_do_link_no_fake_do_contrato_confirma_uma_vez() -> None:
    fake = _fake()
    r = Roteiro(fake, cenario_ficticio())
    r.levar_a(EstadoDoPedido.RASCUNHO)

    def tocar(email: str) -> ComandoAplicado | ComandoNegado:
        return fake.comandos.executar(
            comando_do_link(
                AcaoDoPedido.CONFIRMAR,
                r.pedido,
                r.c.escopo.loja,
                revisao=1,
                versao=1,
                cliente=AtorDoComando(tipo=TipoDeAtor.CLIENTE, id=r.c.cliente.id),
                valida_ate=fake.agora() + timedelta(hours=1),
                pagador=Pagador(email=email),
            )
        )

    antes = tocar("um@example.com")
    assert isinstance(antes, ComandoNegado)
    assert antes.motivo is MotivoDaNegativa.DESTINO_NAO_MOSTRADO
    r.mostrar_destino()
    primeira, segunda = tocar("um@example.com"), tocar("dois@example.com")
    assert isinstance(primeira, ComandoAplicado) and isinstance(segunda, ComandoAplicado)
    assert segunda.repetido and primeira.recibo == segunda.recibo
    assert fake.email_gravado(r.pedido) == "um@example.com"


def test_todo_teste_com_o_fake_do_pedido_exige_o_destino_mostrado() -> None:
    faltam = [
        str(arquivo.relative_to(RAIZ))
        for pasta in ("core", "evals/core", "bootstrap")
        for arquivo in (RAIZ / pasta).rglob("*.py")
        if "PedidoFalso(" in (codigo := arquivo.read_text(encoding="utf-8"))
        and ".exigir_destino_mostrado()" not in codigo
    ]
    assert faltam == []


# --- O link colado de volta ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "molde",
    [
        "{link}",
        "não abre https://pagar.example.com/p/{link}",
        "https://pagar.example.com/p/{link}?utm=x#fim, e agora?",
        "olha:\n(https://pagar.example.com/p/{link})\nobrigado",
        "{link}{link} dois",
        "maiúsculas {maiusculo}",
        "quebrou {metade1}\n{metade2} assim",
        "sem o começo {cauda} aqui",
        "fzlink1 \n> {corpo1}\n> {corpo2}\n> {corpo3}",
        "fzlink1\n>{corpo1}\n>{corpo2}\n>{corpo3}",
        "fzli\nnk1{corpo1}\n{corpo2}\n{corpo3}",
        "> fzli\n> nk1{corpo1}\n> {corpo2}\n> {corpo3}",
        "fz\u200blink1{corpo1}\u200b{corpo2}{corpo3}",
        "{metade1} (continua) {metade2}",
        "link: {metade1}\nresto: {metade2}",
    ],
)
def test_link_colado_sai_do_texto(molde: str) -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    corpo = link[7:]
    texto = molde.format(
        link=link,
        maiusculo=link.upper(),
        metade1=link[:50],
        metade2=link[50:],
        cauda=corpo,
        corpo1=corpo[:40],
        corpo2=corpo[40:80],
        corpo3=corpo[80:],
    )
    limpo = redigir_links(texto)
    assert "[link de pagamento]" in limpo
    for inicio in range(0, len(corpo) - 12):
        assert corpo[inicio : inicio + 12].lower() not in limpo.lower()


def _corpos(quantos: int) -> list[str]:
    acaso = random.Random(20270101)
    alfabeto = string.ascii_letters + string.digits + "-_"
    return ["".join(acaso.choices(alfabeto, k=96)) for _ in range(quantos)]


def _sobras(tamanho: int, separador: str) -> list[int]:
    """Caracteres do corpo que ficam no texto, por link partido."""
    sobras = []
    for corpo in _corpos(300):
        pedacos = [corpo[i : i + tamanho] for i in range(0, len(corpo), tamanho)]
        limpo = redigir_links("paguei fzlink1 " + separador.join(pedacos)).split()
        sobras.append(sum(len(p) for p in pedacos if p in limpo))
    return sobras


@pytest.mark.parametrize("separador", [" ", "\n", "\n> "])
@pytest.mark.parametrize("tamanho", range(8, 12))
def test_link_partido_de_8_a_11_deixa_no_maximo_um_pedaco(tamanho: int, separador: str) -> None:
    assert max(_sobras(tamanho, separador)) <= tamanho


@pytest.mark.parametrize("tamanho", [6, 7])
def test_link_partido_de_6_e_7_quase_nunca_deixa_mais_de_dois(tamanho: int) -> None:
    sobras = _sobras(tamanho, " ")
    assert sum(s <= 2 * tamanho for s in sobras) >= 0.98 * len(sobras)


@pytest.mark.parametrize(
    "item", ["{n}. ", "{n}) ", "({n}) ", "{n}: ", "{n}- ", "{n} - ", "{n} ", "{n}\u00ba ", "a) "]
)
@pytest.mark.parametrize("tamanho", [4, 6, 8, 11])
def test_lista_numerada_nao_deixa_mais_que_o_link_partido_por_espaco(
    tamanho: int, item: str
) -> None:
    for corpo in _corpos(300):
        pedacos = [corpo[i : i + tamanho] for i in range(0, 96, tamanho)]
        lista = "".join(f"\n{item.format(n=n)}{p}" for n, p in enumerate(pedacos, 1))
        na_lista = redigir_links("fzlink1" + lista).split()
        corrido = redigir_links("fzlink1 " + " ".join(pedacos)).split()
        assert sum(len(p) for p in pedacos if p in na_lista) <= sum(
            len(p) for p in pedacos if p in corrido
        ), na_lista


@pytest.mark.parametrize(
    "item",
    [
        "{n}.",
        "{n})",
        "({n})",
        "{n}:",
        "{n}-",
        "a)",
        "a.",
        "[{n}]",
        "#{n} ",
        "*{n}.*",
        "{n}\ufe0f\u20e3",
        "{n}\u00ba) ",
        "{n}.) ",
        "{n}/32 ",
        "00{n}. ",
    ],
)
@pytest.mark.parametrize("tamanho", [6, 8, 12, 16, 24, 32, 48])
def test_marcador_colado_ao_pedaco_nao_deixa_o_link_passar(tamanho: int, item: str) -> None:
    for corpo in _corpos(100):
        pedacos = [corpo[i : i + tamanho] for i in range(0, 96, tamanho)]
        lista = "".join(f"\n{item.format(n=n)}{p}" for n, p in enumerate(pedacos, 1))
        na_lista = redigir_links("fzlink1" + lista)
        corrido = redigir_links("fzlink1 " + " ".join(pedacos))
        assert sum(len(p) for p in pedacos if p in na_lista) <= max(
            sum(len(p) for p in pedacos if p in corrido), tamanho
        ), na_lista


@pytest.mark.parametrize(
    "item",
    [
        ">{n}.",
        "-{n}.",
        "\u2022{n}.",
        '"{n}.',
        "{n},",
        "{n};",
        "{n}=",
        "{n}|",
        "{n}/",
        "{n}\u2013",
        "{n}\u00aa",
        "{n}.{n}.",
        '{n}."',
        "{n}.(",
        "a:",
        "ii)",
        "parte{n}:",
        "{n}2345.",
        "{n}.\u200b",
        "\u2022",
        "\u2460",
        ">>",
        "=>",
        "{n}.-",
        "{n}_",
        "{n}-",
        "-",
        "--",
    ],
)
@pytest.mark.parametrize("tamanho", [8, 12, 16, 32])
def test_nenhum_prefixo_colado_ao_pedaco_deixa_o_link_passar(tamanho: int, item: str) -> None:
    for corpo in _corpos(100):
        pedacos = [corpo[i : i + tamanho] for i in range(0, 96, tamanho)]
        lista = "".join(f"\n{item.format(n=n)}{p}" for n, p in enumerate(pedacos, 1))
        na_lista = redigir_links("fzlink1" + lista)
        corrido = redigir_links("fzlink1 " + " ".join(pedacos))
        assert sum(len(p) for p in pedacos if p in na_lista) <= max(
            sum(len(p) for p in pedacos if p in corrido), tamanho
        ), na_lista


def test_palavra_com_acento_e_pontuacao_depois_do_link_cortado_fica() -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    for resto in (
        "não abre, informação: ração e maçã.",
        "Ótimo! Pode mandar (de novo)? Obrigação nenhuma...",
        "são R$ 25,90 às 18h, 2x sem juros",
    ):
        assert redigir_links(f"{link[:60]} {resto}") == f"[link de pagamento] {resto}"


@pytest.mark.parametrize("item", ["1. refrigerante", "1) hamburguer-artesanal", "1. 5511999990000"])
def test_item_de_lista_do_cliente_depois_do_link_cortado_fica(item: str) -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    assert redigir_links(f"{link[:60]} {item}") == f"[link de pagamento] {item}"


@pytest.mark.parametrize(
    "fala",
    [
        "sem sal, sem ovo, com mel, 2 un, às",
        "não, só R$ 25,90 e",
        "manda 100",
    ],
)
@pytest.mark.parametrize("estranho", ["18h30", "300ml", "CocaCola"])
def test_frase_curta_antes_de_um_trecho_estranho_fica(fala: str, estranho: str) -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    limpo = redigir_links(f"{link[:60]} {fala} {estranho}")
    assert limpo.startswith(f"[link de pagamento] {fala} "), limpo


@pytest.mark.parametrize("comeco", ["-", "_", "41-", "7_"])
def test_link_partido_em_dois_conta_o_comeco_separado(comeco: str) -> None:
    corpo = ("Ab1x" * 24)[:60] + comeco + ("Cd2y" * 12)
    link = "fzlink1" + corpo[:96]
    limpo = redigir_links(f"{link[:67]} {link[67:]} 300ml")
    assert limpo == "[link de pagamento] 300ml"


def test_numero_depois_do_link_cortado_fica() -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    for resto in ("1. pizza 2) suco", "2 extraordinariamente", "mesa 12: obrigado"):
        assert redigir_links(f"{link[:60]} {resto}") == f"[link de pagamento] {resto}"


def test_palavras_e_numeros_depois_do_link_cortado_ficam() -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    resto = "Quero 2 pizzas, por favor. Rua das Flores 100, bem-vindo"
    assert redigir_links(f"{link[:60]} {resto}") == f"[link de pagamento] {resto}"


def test_palavras_antes_de_um_token_estranho_ficam() -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    for resto in ("sem camarao 300ml", "tirar cebola WhatsApp"):
        limpo = redigir_links(f"{link[:60]} {resto}")
        assert limpo.startswith(f"[link de pagamento] {resto.rsplit(' ', 1)[0]} ")


@pytest.mark.parametrize("separador", [" - ", "\n- ", "\u2026 ", " | "])
def test_link_partido_com_marcador_de_lista_sai(separador: str) -> None:
    for corpo in _corpos(100):
        pedacos = [corpo[i : i + 8] for i in range(0, 96, 8)]
        limpo = redigir_links("fzlink1 " + separador.join(pedacos))
        assert sum(len(p) for p in pedacos if p in limpo) <= 8, limpo


def test_palavra_depois_do_link_cortado_ou_invisivel_fica() -> None:
    link = api.ReferenciasDoLink(SEGREDO).emitir(CONTA)
    assert redigir_links(f"{link[:20]}\u200b{link[20:]} infelizmente nada") == (
        "[link de pagamento] infelizmente nada"
    )
    assert redigir_links(f"{link[:60]} não abre, infelizmente") == (
        "[link de pagamento] não abre, infelizmente"
    )


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "quero 2 pizzas e o link de pagamento, por favor",
        "o pedido 20270104120001 já saiu?",
        "https://exemplo.example.com/cardapio?id=abc123",
        "a" * 5000,
        "kkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkk",
    ],
)
def test_texto_comum_fica_inteiro(texto: str) -> None:
    assert redigir_links(texto) == texto


def test_texto_hostil_nao_trava_a_redacao() -> None:
    inicio = time.monotonic()
    for texto in (
        "fzlink1" * 9000,
        "Aa1" * 20000,
        "fzlink1 " * 8000,
        "x" * 60000 + "fzlink1",
        "f" * 60000,
        "f z l i n k " * 5000,
        "fzlink1" + " >" * 30000,
    ):
        redigir_links(texto)
    assert time.monotonic() - inicio < 2
