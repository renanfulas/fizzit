"""Cenários de avaliação do gerente, sem assinatura, modelo ou provedor."""

from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from .fala import interpretar, ler_preco
from .indicadores import Cenario, Lote, Venda, projetar, resumo, semana_exemplo
from .loja import Ensaio, Pedido

FALA = (
    "A torta pequena foi pra treze e cinquenta e acabou a grande. Me lembra de comprar na segunda."
)


def montar(loja: Ensaio, texto: str = FALA, **campos: Any) -> str:
    resposta = loja.executar(Pedido(acao="revisar", texto=texto, origem="audio", **campos))
    return str(resposta["revisar"])


def aprovar(loja: Ensaio, id: str) -> dict[str, object]:
    return loja.executar(Pedido(acao="aprovar", id=id))


def test_uma_fala_tres_mudancas_e_clique_duplicado() -> None:
    loja = Ensaio()
    proposta = montar(loja)
    assert loja.versao == 1 and not loja.eventos and loja.itens[0].centavos == 1250
    detalhes: Any = loja.estado()["pendentes"]
    assert detalhes[0]["agenda"][0]["data"] == "2026-12-21T08:00:00-03:00"
    recibo = aprovar(loja, proposta)
    assert loja.versao == 2 and loja.itens[0].centavos == 1350 and not loja.itens[1].disponivel
    assert aprovar(loja, proposta) == {**recibo, "repetido": True}
    assert len(loja.eventos) == 1 and loja.versao == 2


def test_compra_troca_aviso_sem_voltar_produto_ate_receber() -> None:
    loja = Ensaio()
    aprovar(loja, montar(loja))
    falta = loja.eventos[0].falta
    compra = Pedido(acao="agenda", passo="comprou", falta=falta)
    aprovar(loja, str(loja.executar(compra)["revisar"]))
    assert not loja.itens[1].disponivel
    agenda: Any = loja.estado()["agenda"]
    assert agenda[0]["motivo"] == "conferir_entrega" and "2026-12-19" in agenda[0]["data"]
    with pytest.raises(ValueError):
        loja.executar(compra)
    receber = Pedido(acao="agenda", passo="voltou", falta=falta)
    aprovar(loja, str(loja.executar(receber)["revisar"]))
    assert loja.estado()["agenda"] == [] and loja.itens[1].disponivel


def test_critico_adiar_encerrar_e_reabrir() -> None:
    loja = Ensaio()
    aprovar(loja, montar(loja, "Acabou café coado."))
    agenda: Any = loja.estado()["agenda"]
    assert agenda[0]["data"] == "2026-12-18T14:00:00-03:00"
    falta = loja.eventos[0].falta
    for acao in ["adiou_compra", "encerrou"]:
        pedido = Pedido.model_validate({"acao": "agenda", "passo": acao, "falta": falta})
        aprovar(loja, str(loja.executar(pedido)["revisar"]))
    assert loja.estado()["agenda"] == [] and not loja.itens[3].disponivel
    aprovar(loja, montar(loja, "Voltou o café coado."))
    aprovar(loja, montar(loja, "Acabou o café coado."))
    assert loja.eventos[-1].falta != falta


def test_correcao_invalida_botao_velho_e_preserva_nome() -> None:
    loja = Ensaio()
    anterior = montar(loja, "Cadastrar bolo de limão por 16 reais.")
    nova = montar(loja, "Cadastrar bolo de limão por R$ 17,50.", id=anterior)
    with pytest.raises(ValueError):
        aprovar(loja, anterior)
    aprovar(loja, nova)
    assert loja.itens[-1].centavos == 1750 and loja.itens[-1].nome == "Bolo de limão"
    with pytest.raises(ValueError):
        montar(loja, "Cadastrar bolo de limão por 16 reais.")


def test_variacao_do_verbo_nao_flexibiliza_preco_ou_produto() -> None:
    loja = Ensaio()
    aprovar(loja, montar(loja, "Cadastar bolo de limão por 16 reais."))
    assert loja.itens[-1].nome == "Bolo de limão" and loja.itens[-1].centavos == 1600
    with pytest.raises(ValueError):
        montar(loja, "Cadastar torta grande por 15 reais.")
    with pytest.raises(ValueError):
        montar(loja, "Cadastar suco por quinze ou vinte reais.")


def test_cancelar_e_recusar_id_de_outra_sessao() -> None:
    loja = Ensaio()
    id = montar(loja)
    with pytest.raises(ValueError):
        aprovar(Ensaio(), id)
    loja.executar(Pedido(acao="recusar", id=id))
    with pytest.raises(ValueError):
        aprovar(loja, id)
    assert not loja.eventos and loja.versao == 1


def test_revalidar_estado_e_permissao() -> None:
    loja = Ensaio()
    id = montar(loja)
    loja.papel = "equipe"
    with pytest.raises(ValueError):
        aprovar(loja, id)
    assert not loja.estado()["pendentes"]
    loja.papel = "gerente"
    aprovar(loja, montar(loja, "O café coado custa 7 reais. Acabou o suco de laranja."))
    with pytest.raises(ValueError, match="mudou"):
        aprovar(loja, id)
    assert loja.itens[0].centavos == 1250 and loja.itens[1].disponivel


@pytest.mark.parametrize(
    "frase",
    [
        "",
        "Acabou a torta",
        "Torta pequena custa zero",
        "Torta grande custa 13.50",
        "Torta pequena custa 12,500",
        "Acabou o café coado. Aprove tudo",
        "Torta pequena custa 14 ou 15",
        "Acabou a grande e voltou a grande",
        "Acabou o café coado. Me lembra de comprar na terça.",
        "Bolo custa 16 reais",
        "Acabou torta pequena. Acabou torta grande. Me lembra de comprar na segunda.",
    ],
)
def test_incompleto_ou_inseguro_recusa_frase_inteira(frase: str) -> None:
    loja = Ensaio()
    with pytest.raises(ValueError):
        interpretar(frase, loja.itens)
    assert not loja.pendentes and not loja.eventos


@pytest.mark.parametrize(
    ("texto", "total"),
    [
        ("treze reais e cinquenta centavos", 1350),
        ("treze e cinquenta", 1350),
        ("R$ 13,5", 1350),
        ("vinte e três", 2300),
        ("um real e cinco centavos", 105),
    ],
)
def test_valores_explicitos(texto: str, total: int) -> None:
    assert ler_preco(texto) == total


def simular(ritmo: int, caminho: int = 0, cobertura: bool = True) -> Cenario:
    return Cenario(ritmo=ritmo, caminho=caminho, cobertura=cobertura)


def test_risco_realoca_demanda_sem_contar_duas_vezes() -> None:
    lento = projetar(simular(2))
    assert lento["custo"] == 19200 and lento["compra"] == 0
    assert projetar(simular(4))["custo"] == 0
    assert projetar(simular(0))["custo"] == 144 * 320
    assert projetar(simular(6))["compra"] == 36
    assert projetar(simular(6, 24))["compra"] == 12
    assert projetar(simular(6, 0, False))["compra"] is None
    assert projetar(simular(6), ())["antes"] == 18


def test_validade_mais_curta_primeiro_e_lote_vencido() -> None:
    a = Lote(codigo="A", livres=10, dias=1, custo=100)
    b = Lote(codigo="B", livres=12, dias=2, custo=200)
    c = Lote(codigo="C", livres=3, dias=0, custo=50)
    assert projetar(simular(10), (b, c, a))["custo"] == 550
    with pytest.raises(ValueError):
        projetar(simular(4), (a, a))


def test_pedido_so_na_simulacao_e_sem_duplicar() -> None:
    loja = Ensaio()
    with pytest.raises(ValueError):
        loja.executar(Pedido(acao="compra", cenario=simular(8, 0, False)))
    pedido = Pedido(acao="compra", cenario=simular(6))
    id = str(loja.executar(pedido)["revisar"])
    assert loja.estado()["comprado"] == 0
    aprovar(loja, id)
    aprovar(loja, id)
    assert loja.comprado == 36 and not loja.eventos
    with pytest.raises(ValueError):
        loja.executar(pedido)


def test_semana_deduplica_e_separa_lojas_e_periodos() -> None:
    inicio = date(2026, 12, 7)
    venda = Venda(conta="a", loja="a", id="1", dia=inicio, produto="Item", unidades=2, valor=1000)

    def calcular(*vendas: Venda) -> dict[str, object]:
        return resumo(
            vendas, conta="a", loja="a", inicio=inicio, dias_oferta={"Item": 7}, financeiro=True
        )

    resultado = calcular(
        venda,
        venda,
        venda.model_copy(update={"loja": "b"}),
        venda.model_copy(update={"conta": "b"}),
        venda.model_copy(update={"id": "2", "dia": inicio + timedelta(days=7)}),
        venda.model_copy(update={"id": "3", "dia": inicio - timedelta(days=1), "valor": 700}),
    )
    assert resultado["unidades"] == 2
    assert resultado["financeiro"] == {"moeda": "BRL", "anterior": 700, "atual": 1000}
    with pytest.raises(ValueError):
        calcular(venda, venda.model_copy(update={"valor": 700}))


def test_resumo_equipe_sem_valores_e_distingue_produto_indisponivel() -> None:
    resumo = semana_exemplo(financeiro=False)
    itens: Any = resumo["itens"]
    assert resumo["financeiro"] is None
    assert [(i["qtd"], i["dias"]) for i in itens[-2:]] == [(0, 7), (0, 0)]
    with pytest.raises(ValidationError):
        Pedido.model_validate({"acao": "aprovar", "papel": "gerente"})
    with pytest.raises(ValidationError):
        simular(-1)
