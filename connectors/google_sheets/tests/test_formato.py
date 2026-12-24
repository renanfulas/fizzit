"""Aceite do formato: o que vira carga, e o que recusa a carga inteira."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from connectors.google_sheets.tests.simulado import (
    COLUNAS,
    SUCO,
    TORTA_G,
    TORTA_P,
    Celula,
    Crua,
    Numero,
    fonte,
    planilha,
)
from contracts.catalogo import (
    LIMITE_DE_ERROS,
    LIMITE_DE_ITENS,
    CampoDaCarga,
    CargaDeCatalogo,
    CargaRecusada,
    MotivoDaRecusa,
)

Erro = tuple[int | None, CampoDaCarga | None, MotivoDaRecusa]
C, M = CampoDaCarga, MotivoDaRecusa


def carga(corpo: bytes) -> CargaDeCatalogo:
    lida = fonte(corpo).ler()
    assert isinstance(lida, CargaDeCatalogo), lida
    return lida


def recusa(corpo: bytes) -> CargaRecusada:
    lida = fonte(corpo).ler()
    assert isinstance(lida, CargaRecusada)
    return lida


def erros(corpo: bytes) -> list[Erro]:
    recusada = recusa(corpo)
    assert recusada.total_de_erros == len(recusada.erros)
    return [(e.linha, e.campo, e.motivo) for e in recusada.erros]


def com(coluna: int, celula: Celula, linha: Sequence[Celula] = TORTA_P) -> tuple[Celula, ...]:
    return (*linha[:coluna], celula, *linha[coluna + 1 :])


@pytest.mark.parametrize(
    ("celula", "centavos"),
    [
        ("12,50", 1250),
        ("R$ 12,50", 1250),
        ("R$12,50", 1250),
        ("R$\u00a012,50", 1250),
        ("  12,50 ", 1250),
        ("1.234,50", 123450),
        ("R$ 1.234.567,89", 123456789),
        ("1234,50", 123450),
        ("0,05", 5),
        ("12", 1200),
        ("12,5", 1250),
        (Numero("12.5", "12,5"), 1250),
        (Numero("12.5", "R$ 12,50"), 1250),
        (Numero("1234.5", "1.234,50"), 123450),
        (Numero("12", "12"), 1200),
        (Numero("0.29", "0,29"), 29),
        (Numero("1.15", "1,15"), 115),
        (Numero("90071992547409.93", "90.071.992.547.409,93"), None),
    ],
)
def test_preco_vira_centavos_inteiros(celula: Celula, centavos: int | None) -> None:
    corpo = planilha(com(2, celula), SUCO)
    if centavos is None:
        assert erros(corpo) == [(3, C.PRECO, M.INVALIDO)]
        return
    lido = carga(corpo).itens[0].preco.centavos
    assert type(lido) is int and lido == centavos


@pytest.mark.parametrize(
    "celula",
    [
        "a combinar",
        "12.50",
        "1.234",
        "1,234",
        "1,234.50",
        "12,500",
        "1.23,50",
        "1234.567,00",
        "01,50",
        "12,",
        ",50",
        "0",
        "0,00",
        "-5,00",
        "+5,00",
        "1e3",
        "NaN",
        "12,50 un",
        "10,00 a 12,00",
        "US$ 12,50",
        "€ 12,50",
        "R$ R$ 12,50",
        "1 234,50",
        "\u0661\u0662,50",
        "\uff11\uff12,50",
        "9" * 30,
        # O que a planilha mostra não é o valor que ela guarda.
        Numero("12.5", "13"),
        Numero("12.499", "12,50"),
        Numero("12.299999999999999", "12,30"),
        Numero("0.125", "12,50%"),
        Numero("46154", "12.5"),
        Numero("1250", "1.250"),
        Numero("-5", "5,00"),
        Numero("0", "0,00"),
        Numero("1e+21", "1E+21"),
        Crua({"effectiveValue": {"boolValue": True}, "formattedValue": "VERDADEIRO"}),
        Crua(
            {
                "effectiveValue": {"errorValue": {"type": "REF", "message": "x"}},
                "formattedValue": "#REF!",
            }
        ),
    ],
)
def test_preco_ambiguo_ou_malformado_recusa_a_carga(celula: Celula) -> None:
    assert erros(planilha(SUCO, com(2, celula))) == [(4, C.PRECO, M.INVALIDO)]


@pytest.mark.parametrize("vazia", [None, "", "  ", "\u00a0"])
@pytest.mark.parametrize(
    ("coluna", "campo"), [(0, C.ID), (1, C.NOME), (2, C.PRECO), (3, C.DISPONIBILIDADE)]
)
def test_campo_obrigatorio_vazio(coluna: int, campo: CampoDaCarga, vazia: Celula) -> None:
    assert erros(planilha(com(coluna, vazia), SUCO)) == [(3, campo, M.AUSENTE)]


@pytest.mark.parametrize(
    ("coluna", "celula", "campo"),
    [
        (0, "id com espaço", C.ID),
        (0, "ação", C.ID),
        (0, "a" * 129, C.ID),
        (0, Numero("46023", "1-2"), C.ID),
        (0, Numero("7", "007"), C.ID),
        (0, Numero("7891234567", "7,89E+09"), C.ID),
        (1, "a" * 121, C.NOME),
        (1, "Torta\u200b", C.NOME),
        (1, Crua({"effectiveValue": {"errorValue": {"type": "N_A"}}}), C.NOME),
        (3, "talvez", C.DISPONIBILIDADE),
        (3, "sim", C.DISPONIBILIDADE),
        (3, Crua({"effectiveValue": {"boolValue": False}}), C.DISPONIBILIDADE),
        (6, "a" * 121, C.CATEGORIA),
        (7, "a" * 501, C.DESCRICAO),
    ],
)
def test_campo_invalido(coluna: int, celula: Celula, campo: CampoDaCarga) -> None:
    assert erros(planilha(com(coluna, celula), SUCO)) == [(3, campo, M.INVALIDO)]


def test_texto_e_normalizado_e_id_numerico_e_aceito() -> None:
    linha = (Numero("7891", "7891"), " Cafe\u0301\u00a0 com\nleite ", "5,00", "DISPONIVEL")
    item = carga(planilha(linha)).itens[0]
    assert (item.id, item.nome) == ("7891", "Café com leite")


def test_grupo_e_variacao_vem_juntos() -> None:
    corpo = planilha(com(5, None), com(4, None, TORTA_G))
    assert erros(corpo) == [(3, C.VARIACAO, M.AUSENTE), (4, C.GRUPO, M.AUSENTE)]


def test_repeticao_aponta_todas_as_linhas_mesmo_com_outro_erro_nelas() -> None:
    corpo = planilha(TORTA_P, com(2, "?", com(5, "pequena", TORTA_G)), ("P", *SUCO[1:]))
    assert erros(corpo) == [
        (3, C.ID, M.REPETIDO),
        (3, C.VARIACAO, M.REPETIDO),
        (4, C.PRECO, M.INVALIDO),
        (4, C.VARIACAO, M.REPETIDO),
        (5, C.ID, M.REPETIDO),
    ]


def test_um_erro_em_qualquer_ordem_recusa_tudo() -> None:
    ruim = com(2, "a combinar", TORTA_G)
    assert erros(planilha(TORTA_P, SUCO, ruim)) == [(5, C.PRECO, M.INVALIDO)]
    assert erros(planilha(ruim, SUCO, TORTA_P)) == [(3, C.PRECO, M.INVALIDO)]


def test_linha_em_branco_nao_e_item_e_nao_muda_a_numeracao() -> None:
    assert len(carga(planilha(TORTA_P, (), (None, " "), SUCO, ())).itens) == 2
    assert erros(planilha((), com(2, "x"), ())) == [(4, C.PRECO, M.INVALIDO)]


def test_colunas_em_qualquer_ordem_e_opcionais_ausentes() -> None:
    corpo = planilha(
        ("disponível", "7,50", "Suco", "S"), colunas=("DISPONIBILIDADE", "Preco", " Nome ", "ID")
    )
    item = carga(corpo).itens[0]
    assert (item.id, item.nome, item.preco.centavos) == ("S", "Suco", 750)


@pytest.mark.parametrize(
    "colunas",
    [
        (*COLUNAS, "observação"),
        (*COLUNAS, "nome"),
        (*COLUNAS, Numero("1", "1")),
        (),
    ],
    ids=["desconhecida", "repetida", "numero", "sem-cabecalho"],
)
def test_cabecalho_desconhecido(colunas: Sequence[Celula]) -> None:
    lidos = erros(planilha(SUCO, colunas=colunas))
    assert (2, None, M.FORMATO_INCOMPATIVEL) in lidos
    assert {linha for linha, _, _ in lidos} == {2}


def test_coluna_obrigatoria_ausente_diz_qual() -> None:
    lidos = erros(planilha(("S", "Suco", "disponível"), colunas=("id", "nome", "disponibilidade")))
    assert lidos == [(2, None, M.FORMATO_INCOMPATIVEL), (2, C.PRECO, M.AUSENTE)]


def test_conteudo_fora_das_colunas_nao_e_ignorado() -> None:
    corpo = planilha((*SUCO, None, None, None, None, "solto"), TORTA_P)
    assert erros(corpo) == [(3, None, M.FORMATO_INCOMPATIVEL)]


@pytest.mark.parametrize(
    "formato",
    [
        ("formato", "catalogo-2", "moeda", "BRL"),
        ("formato", None, "moeda", "BRL"),
        ("formato", "catalogo-1", "moeda", "BRL", "outra coisa"),
        ("formato", "catalogo-1", "BRL"),
        COLUNAS,
        (),
    ],
)
def test_primeira_linha_de_outro_formato(formato: Sequence[Celula]) -> None:
    assert erros(planilha(SUCO, formato=formato)) == [(1, None, M.FORMATO_INCOMPATIVEL)]


@pytest.mark.parametrize(
    ("moeda", "motivo"),
    [(None, M.AUSENTE), ("XXX", M.INVALIDO), ("R$", M.INVALIDO), ("brl", M.INVALIDO)],
)
def test_moeda_nunca_e_presumida(moeda: Celula, motivo: MotivoDaRecusa) -> None:
    corpo = planilha(SUCO, com(2, "x"), formato=("formato", "catalogo-1", "moeda", moeda))
    assert erros(corpo) == [(1, C.MOEDA, motivo), (4, C.PRECO, M.INVALIDO)]


def test_localidade_que_troca_virgula_por_ponto_e_recusada() -> None:
    """Nela, "12,50" digitado pode ter virado 1250 antes de o conector ler."""
    corpo = planilha(com(2, Numero("1250", "1250")), localidade="en_US")
    assert erros(corpo) == [(None, C.PRECO, M.FORMATO_INCOMPATIVEL)]


def test_limite_de_itens() -> None:
    linhas = [(f"i{n}", f"Item {n}", "1,00", "disponível") for n in range(LIMITE_DE_ITENS + 1)]
    assert len(carga(planilha(*linhas[:-1])).itens) == LIMITE_DE_ITENS
    assert erros(planilha(*linhas)) == [(None, None, M.LIMITE_EXCEDIDO)]


def test_lista_de_erros_e_limitada_e_o_total_conta_todos() -> None:
    linhas = [(f"i{n}", None, "x", "disponível") for n in range(LIMITE_DE_ERROS)]
    recusada = recusa(planilha(*linhas))
    assert len(recusada.erros) == LIMITE_DE_ERROS
    assert recusada.total_de_erros == 2 * LIMITE_DE_ERROS
    assert recusada.erros[0].linha == 3


def test_recusa_nao_repete_conteudo_de_celula() -> None:
    corpo = planilha(
        ("segredo-1 x", "segredo-2\u200b", "segredo-3", "segredo-4"),
        SUCO,
        colunas=(*COLUNAS[:4], "segredo-5"),
    )
    assert "segredo" not in repr(recusa(corpo))
    corpo = planilha(("segredo-1 x", "segredo-2\u200b", "segredo-3", "segredo-4"))
    recusada = recusa(corpo)
    assert len(recusada.erros) == 4 and "segredo" not in repr(recusada)
