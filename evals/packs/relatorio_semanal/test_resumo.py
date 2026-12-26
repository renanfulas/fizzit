"""Cenários de borda da prévia, com fatos sem dados pessoais."""

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from .cenario import AGORA, CAFE, ESTORNO, ESTORNOS, INICIO, LOJA, OUTRA, VENDAS, venda
from .resumo import Estorno, Loja, Resumo, Venda, montar
from .visualizacao import renderizar


def semana(
    *,
    loja: Loja = LOJA,
    vendas: tuple[Venda, ...] = VENDAS,
    estornos: tuple[Estorno, ...] = ESTORNOS,
    valores: bool = True,
) -> Resumo:
    return montar(loja, vendas, estornos, inicio=INICIO, agora=AGORA, mostrar_valores=valores)


def test_soma_fatos_unicos_no_recorte_de_conta_e_loja() -> None:
    resumo = semana()
    assert [(item.nome, item.unidades, item.situacao) for item in resumo.itens] == [
        ("Café coado", 24, "Vendeu"),
        ("Suco de laranja", 6, "Vendeu"),
        ("Bolo de fubá", 0, "Dados incompletos"),
        ("Pão de queijo", 0, "Sem venda"),
        ("Torta grande", 0, "Indisponível"),
    ]
    financeiro = resumo.financeiro
    assert financeiro is not None
    assert financeiro.model_dump() == {
        "moeda": "BRL",
        "recebido": 16500,
        "estornado": 500,
        "liquido": 16000,
        "liquido_anterior": 10000,
    }
    assert semana(vendas=tuple(reversed(VENDAS)), estornos=tuple(reversed(ESTORNOS))) == resumo


def test_outra_conta_nao_pode_fornecer_venda_para_estorno() -> None:
    venda_externa = Venda.model_validate({**CAFE.model_dump(), "escopo": OUTRA})
    with pytest.raises(ValueError, match="Estorno sem venda"):
        semana(vendas=(venda_externa,))


def test_perfil_equipe_nao_recebe_valores_no_resumo_nem_no_html() -> None:
    resumo = semana(valores=False)
    assert resumo.financeiro is None
    html = renderizar(resumo)
    assert "R$" not in html
    assert "Prévia da equipe" in html
    assert "30 unidades registradas" in html


def test_dia_sem_conciliacao_nao_aparece_como_falta_de_venda() -> None:
    loja = LOJA.model_copy(update={"dias_conciliados": LOJA.dias_conciliados - {INICIO}})
    resumo = semana(loja=loja)
    assert resumo.dias_conciliados == 6
    assert resumo.financeiro is None
    assert {item.situacao for item in resumo.itens} == {"Dados incompletos", "Vendeu"}
    html = renderizar(resumo)
    assert "6 de 7 dias" in html
    assert "R$" not in html


def test_semana_anterior_incompleta_suprime_so_comparacao() -> None:
    incompleta = LOJA.dias_conciliados - {INICIO - timedelta(days=1)}
    resumo = semana(loja=LOJA.model_copy(update={"dias_conciliados": incompleta}))
    assert resumo.financeiro is not None
    assert resumo.financeiro.liquido == 16000
    assert resumo.financeiro.liquido_anterior is None
    assert "Comparação indisponível" in renderizar(resumo)


def test_semana_corta_em_meia_noite_da_loja() -> None:
    inicio_utc = datetime(2026, 12, 7, 3, tzinfo=UTC)
    fim_utc = datetime(2026, 12, 14, 3, tzinfo=UTC)
    segundo = timedelta(seconds=1)
    instantes = (inicio_utc - segundo, inicio_utc, fim_utc - segundo, fim_utc)
    vendas = tuple(
        Venda.model_validate({**CAFE.model_dump(), "instante": instante, "origem": f"v-{indice}"})
        for indice, instante in enumerate(instantes)
    )
    resumo = semana(vendas=vendas, estornos=())
    assert resumo.itens[0].unidades == 48
    assert resumo.financeiro is not None
    assert resumo.financeiro.recebido == 24000
    assert resumo.financeiro.liquido_anterior == 12000


@pytest.mark.parametrize(
    ("inicio", "agora"),
    [(date(2026, 12, 8), AGORA), (INICIO, datetime(2026, 12, 14, 2, 59, tzinfo=UTC))],
)
def test_so_aceita_semana_fechada_no_fuso(inicio: date, agora: datetime) -> None:
    with pytest.raises(ValueError, match="já encerrada"):
        montar(LOJA, VENDAS, ESTORNOS, inicio=inicio, agora=agora, mostrar_valores=True)


def test_nao_aceita_venda_sem_fuso() -> None:
    with pytest.raises(ValidationError):
        Venda.model_validate({**CAFE.model_dump(), "instante": datetime(2026, 12, 7)})


def test_reentrega_com_valor_divergente_falha() -> None:
    with pytest.raises(ValueError, match="mesma origem"):
        semana(vendas=(CAFE, CAFE.model_copy(update={"centavos": 12500})))


def test_estorno_de_venda_antiga_nesta_semana() -> None:
    anterior = venda("v-antiga", "cafe", -3, 1, 500)
    estorno = ESTORNO.model_copy(update={"origem_venda": anterior.origem})
    resumo = semana(vendas=(anterior,), estornos=(estorno,))
    assert resumo.financeiro is not None
    assert resumo.financeiro.liquido == -500
    assert resumo.financeiro.liquido_anterior == 500
    assert "−R$ 5,00" in renderizar(resumo)
    assert "sem vendas pagas" in renderizar(resumo)


def test_soma_dos_estornos_parciais_nao_pode_exceder_o_pagamento() -> None:
    primeiro = ESTORNO.model_copy(update={"centavos": 11000})
    segundo = ESTORNO.model_copy(update={"origem": "e-parcial", "centavos": 2000})
    with pytest.raises(ValueError, match="excedem o valor"):
        semana(estornos=(primeiro, segundo))


def test_estorno_futuro_nao_muda_semana_encerrada() -> None:
    futuro = ESTORNO.model_copy(update={"instante": AGORA, "origem": "e-futuro", "centavos": 15000})
    assert semana(estornos=(ESTORNO, futuro)) == semana()


def test_disponibilidade_parcial_cobre_apenas_os_dias_observados() -> None:
    resumo = semana()
    bolo = next(item for item in resumo.itens if item.nome == "Bolo de fubá")
    assert bolo.situacao == "Dados incompletos"
    assert (bolo.dias_disponivel, bolo.dias_observados) == (2, 2)
    assert "2 de 7 observados" in renderizar(resumo)


def test_html_preserva_nomes_como_texto() -> None:
    loja = LOJA.model_copy(update={"nome": "<Loja & Cia>"})
    html = renderizar(semana(loja=loja))
    assert "<Loja" not in html
    assert "&lt;Loja &amp; Cia&gt;" in html
