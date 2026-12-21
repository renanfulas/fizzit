"""Condições de borda da apuração fictícia da campanha."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

import pytest

from .amostra_resultado import exemplo_resultado, fatos
from .cenario import exemplo
from .publico import Marca
from .resultado import Comparacao, apurar
from .tela import pagina_resultado

REVISAO = exemplo()[0]
EXPERIMENTO, COBERTURA, VENDAS, ESTORNOS, MENSAGENS = fatos(REVISAO)


def completa() -> Comparacao:
    resultado = apurar(EXPERIMENTO, COBERTURA, VENDAS, ESTORNOS, MENSAGENS).comparacao
    assert resultado is not None
    return resultado


def test_mais_recompra_pode_vir_com_margem_menor() -> None:
    resultado = completa()
    assert (resultado.oferta.pessoas, resultado.controle.pessoas) == (18, 6)
    assert (resultado.oferta.recompraram, resultado.controle.recompraram) == (8, 2)
    assert resultado.oferta.estornado == 650
    assert resultado.oferta.custo_produto == 2610
    assert resultado.oferta.custo_mensagens == 510
    assert (resultado.oferta.entregues, resultado.oferta.falharam) == (14, 3)
    assert resultado.ganho_recompra == Fraction(1, 9)
    assert resultado.ganho_margem == Fraction(-340, 9)


def test_compras_de_quem_nao_recebeu_a_oferta_contam_para_seu_grupo() -> None:
    base = completa()
    assert len(MENSAGENS) == 17
    sem_mensagem = replace(VENDAS[0], origem="sem-envio", contato=REVISAO.oferta[-1])
    falha_entrega = replace(VENDAS[0], origem="falhou-envio", contato=REVISAO.oferta[15])
    resultado = apurar(
        EXPERIMENTO, COBERTURA, VENDAS + (sem_mensagem, falha_entrega), ESTORNOS, MENSAGENS
    ).comparacao
    assert resultado is not None
    assert resultado.oferta.pessoas == base.oferta.pessoas
    assert resultado.oferta.recompraram == base.oferta.recompraram + 2


def test_reentregas_identicas_nao_afetam_resultado() -> None:
    repetido = apurar(
        EXPERIMENTO, COBERTURA, VENDAS[1:] + VENDAS, ESTORNOS * 2, MENSAGENS * 2
    )
    assert repetido.comparacao == completa()


@pytest.mark.parametrize("dias", [1, 2])
def test_estorno_fora_do_fechamento_nao_muda_a_apuracao(dias: int) -> None:
    tardio = replace(
        ESTORNOS[0], instante=EXPERIMENTO.janela.fechamento + timedelta(days=dias - 1)
    )
    resultado = apurar(EXPERIMENTO, COBERTURA, VENDAS, (tardio,), MENSAGENS).comparacao
    assert resultado is not None
    assert resultado.oferta.recompraram == 9
    assert resultado.oferta.estornado == 0


def test_estorno_parcial_mantem_a_recompra_com_valor_liquido() -> None:
    parcial = replace(ESTORNOS[0], valor=300)
    resultado = apurar(EXPERIMENTO, COBERTURA, VENDAS, (parcial,), MENSAGENS).comparacao
    assert resultado is not None
    assert resultado.oferta.recompraram == 9
    assert resultado.oferta.estornado == 300
    assert resultado.oferta.custo_produto == completa().oferta.custo_produto


def test_compra_antes_e_no_limite_final_nao_pertence_a_janela() -> None:
    compra = VENDAS[0]
    imediatamente_antes = EXPERIMENTO.janela.inicio - timedelta(seconds=1)
    depois = (
        replace(compra, instante=imediatamente_antes),
        replace(compra, instante=EXPERIMENTO.janela.fim),
    )
    resultado = apurar(
        EXPERIMENTO, COBERTURA, VENDAS + depois, ESTORNOS, MENSAGENS
    )
    assert resultado.comparacao == completa()


def test_conta_loja_produto_e_experimento_filtram_fatos_antes_da_deduplicacao() -> None:
    compra = VENDAS[0]
    outra_loja = replace(compra.loja, loja="sul")
    outra_conta = replace(compra.loja, marca=Marca("empresa-bbbb", compra.loja.marca.marca))
    extras = (
        replace(compra, loja=outra_loja),
        replace(compra, loja=outra_conta),
        replace(compra, produto="cafe"),
    )
    resultado = apurar(
        EXPERIMENTO, COBERTURA, VENDAS + extras,
        ESTORNOS + (replace(ESTORNOS[0], loja=outra_conta, valor=700),),
        MENSAGENS + (replace(MENSAGENS[0], experimento="outro"),),
    )
    assert resultado.comparacao == completa()


@pytest.mark.parametrize("alteracao", ["inadmissivel", "repetida", "antes-da-janela"])
def test_envio_contaminado_impede_comparacao(alteracao: str) -> None:
    inicial = MENSAGENS[0]
    if alteracao == "inadmissivel":
        msg = replace(inicial, origem="teste-controle", contato=REVISAO.controle[0])
    elif alteracao == "repetida":
        msg = replace(inicial, origem="teste-repetida")
    else:
        msg = replace(
            inicial, origem="teste-antecipada", instante=inicial.instante - timedelta(seconds=1)
        )
    with pytest.raises(ValueError, match="mensagem"):
        apurar(EXPERIMENTO, COBERTURA, VENDAS, ESTORNOS, MENSAGENS + (msg,))


def test_origem_divergente_ou_estorno_excedente_gera_erro() -> None:
    conflito = replace(VENDAS[0], recebido=100)
    with pytest.raises(ValueError, match="mesma origem"):
        apurar(EXPERIMENTO, COBERTURA, VENDAS + (conflito,), ESTORNOS, MENSAGENS)
    excesso = replace(ESTORNOS[0], origem="excesso", valor=1)
    with pytest.raises(ValueError, match="supera"):
        apurar(EXPERIMENTO, COBERTURA, VENDAS, ESTORNOS + (excesso,), MENSAGENS)


def test_comparacao_indisponivel_com_amostra_ou_cobertura_insuficiente() -> None:
    minimo = replace(EXPERIMENTO, minimo_por_grupo=7)
    pendente = replace(COBERTURA, estornos_ate=EXPERIMENTO.janela.fim)
    resultado = apurar(minimo, pendente, VENDAS, ESTORNOS, MENSAGENS)
    assert resultado.comparacao is None
    assert len(resultado.pendencias) == 2


def test_previas_exibem_agregados_e_sinal_das_diferencas() -> None:
    html = pagina_resultado(*exemplo_resultado(REVISAO))
    assert "+11,11 p.p." in html
    assert "−R$ 0,38" in html
    assert "estornos ainda não foi conciliada" in html
    assert "cliente-01" not in html
