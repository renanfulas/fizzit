"""Exercícios do público, da revisão e das condições de uma campanha fictícia."""

from dataclasses import replace
from datetime import timedelta

import pytest

from .cenario import CAMPANHA, COMPRAS, CONTATOS, DIA, LOJA, MARCA, exemplo
from .publico import Campanha, Compra, Contato, Marca, Revisao, conferir, preparar
from .tela import pagina


def preparar_exemplo(
    compras: tuple[Compra, ...] = COMPRAS, contatos: tuple[Contato, ...] = CONTATOS
) -> Revisao:
    return preparar(CAMPANHA, DIA, contatos, compras, estoque_livre=28)


def test_publico_fica_disjunto_e_livre_de_contatos_inelegiveis() -> None:
    revisao = preparar_exemplo()
    assert revisao.oferta and revisao.controle
    assert not (set(revisao.oferta) & set(revisao.controle))
    assert set(revisao.oferta + revisao.controle) == {p.id for p in CONTATOS[:24]}
    assert dict(revisao.exclusoes) == {
        "Sem adesão": 1,
        "Descadastrado": 1,
        "Frequência atingida": 1,
        "Fora do ciclo de compra": 1,
    }
    assert revisao.maximo_gasto == len(revisao.oferta) * 130
    assert revisao.campanha.margem_por_resgate == 330
    assert conferir(revisao, revisao)


def test_reentrega_e_ordem_nao_mudam_grupos() -> None:
    assert (
        preparar_exemplo(compras=tuple(reversed(COMPRAS)) + COMPRAS[:3], contatos=CONTATOS[::-1])
        == preparar_exemplo()
    )


def test_descadastro_invalida_revisao_e_preserva_o_controle() -> None:
    base, revogada, _ = exemplo()
    assert len(revogada.oferta) == len(base.oferta) - 1
    assert set(revogada.oferta) < set(base.oferta)
    assert revogada.controle == base.controle
    assert revogada.maximo_gasto == base.maximo_gasto - 130
    assert not conferir(base, revogada)
    assert conferir(revogada, revogada)


def test_esgotar_depois_da_revisao_bloqueia_campanha() -> None:
    base, _, esgotada = exemplo()
    assert esgotada.oferta == base.oferta
    assert "Estoque livre insuficiente" in esgotada.bloqueios[0]
    assert not conferir(base, esgotada)


@pytest.mark.parametrize(
    "campanha", [replace(CAMPANHA, teto_gasto=0), replace(CAMPANHA, margem_minima=331)]
)
def test_orcamento_e_margem_impedem_usar_revisao(campanha: Campanha) -> None:
    revisao = preparar(campanha, DIA, CONTATOS, COMPRAS, estoque_livre=28)
    assert len(revisao.bloqueios) == 1
    assert not conferir(revisao, revisao)


def test_atualizar_preco_muda_termos_da_revisao() -> None:
    campanha = replace(CAMPANHA, preco_cheio=800)
    atual = preparar(campanha, DIA, CONTATOS, COMPRAS, estoque_livre=28)
    assert not atual.bloqueios
    assert not conferir(preparar_exemplo(), atual)


def test_nova_compra_no_dia_da_revisao_ja_retira_do_ciclo() -> None:
    contato = preparar_exemplo().oferta[0]
    compra = Compra(LOJA, "compra-hoje", contato, "suco", DIA)
    assert contato not in preparar_exemplo(compras=COMPRAS + (compra,)).oferta


def test_somente_compras_pagas_distintas_do_produto_da_loja() -> None:
    alvo = COMPRAS[0].contato
    vendas = tuple(
        replace(compra, estornada=True)
        if compra.contato == alvo and compra.dia == DIA - timedelta(days=7)
        else compra
        for compra in COMPRAS
    )
    extras = (
        replace(COMPRAS[0], origem="outra-loja", loja=replace(LOJA, loja="sul")),
        replace(COMPRAS[0], origem="outro-produto", produto="cafe"),
        replace(COMPRAS[1], origem="mesmo-dia"),
    )
    atual = preparar_exemplo(compras=vendas + extras)
    assert alvo not in atual.oferta + atual.controle


def test_outra_conta_e_marca_nao_afetam_o_publico() -> None:
    pessoa = CONTATOS[0]
    exteriores = (
        Contato(Marca("empresa-bbbb", MARCA.marca), pessoa.id, "revogado"),
        Contato(Marca(MARCA.conta, "outra-marca"), pessoa.id, "revogado"),
    )
    assert preparar_exemplo(contatos=CONTATOS + exteriores) == preparar_exemplo()


def test_origens_inconsistentes_bloqueiam_revisao() -> None:
    with pytest.raises(ValueError, match="origem de compra"):
        preparar_exemplo(compras=COMPRAS + (replace(COMPRAS[0], produto="cafe"),))
    with pytest.raises(ValueError, match="estados de consentimento"):
        preparar_exemplo(contatos=CONTATOS + (replace(CONTATOS[0], whatsapp="revogado"),))


def test_sem_grupo_de_controle_nao_pode_usar_revisao() -> None:
    alvo = preparar_exemplo().oferta[0]
    revisao = preparar_exemplo(contatos=tuple(p for p in CONTATOS if p.id == alvo))
    assert not revisao.controle
    assert not conferir(revisao, revisao)


def test_previa_publica_apenas_agregados() -> None:
    html = pagina(*exemplo())
    assert "cliente-01" not in html
    assert 'id="descadastro"' in html
    assert "R$ 6,50" in html
    assert "perdeu a validade" in html
