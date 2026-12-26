"""Casos fictícios da planilha, com validação e publicação atômica em memória."""

from pathlib import Path

import pytest

from .loja import Ensaio, Pedido
from .planilha import LIMITE_CSV, Colunas, _rotulo, colunas_csv, ler_csv

MODELO = Path(__file__).with_name("modelo-cardapio.csv").read_bytes()
CABECALHO = b"codigo;nome;unidade;preco;disponivel\n"


def test_modelo_utf8_valida_nome_preco_e_disponibilidade() -> None:
    cafe, suco, bolo = ler_csv(b"\xef\xbb\xbf" + MODELO)
    assert (cafe.centavos, cafe.unidade) == (750, "Xícara")
    assert not suco.disponivel
    assert (bolo.id, bolo.nome, bolo.centavos) == ("BL", "Bolo de limão", 1600)


def test_ler_preco_com_virgula_em_celula_delimitada_por_aspas() -> None:
    texto = 'codigo,nome,unidade,preco,disponivel\r\nCF,Café,Xícara,"7,5",TRUE\r\n'
    (cafe,) = ler_csv(texto.encode())
    assert cafe.centavos == 750 and cafe.disponivel


def test_celulas_coladas_reconhecem_titulos_fora_da_ordem_e_valor_formatado() -> None:
    tabela = (
        "Produto\tPreço (R$)\tSKU\tAtivo\tUnidade de venda\tObservação\n"
        "Café coado\tR$ 7,50\tCF\tdisponível\tXícara\tquente\n"
    ).encode()
    (cafe,) = ler_csv(tabela)
    assert (cafe.id, cafe.nome, cafe.centavos) == ("CF", "Café coado", 750)
    assert cafe.disponivel


def test_titulos_ambiguos_pedem_selecao_explicita_da_coluna() -> None:
    tabela = (
        "SKU\tNome\tUnidade\tPreço\tValor\tEm linha\nCF\tCafé coado\tXícara\t5,00\tR$ 7,50\ttrue\n"
    ).encode()
    selecao = colunas_csv(tabela)
    assert selecao["sugestoes"] == {"codigo": 0, "nome": 1, "unidade": 2}
    with pytest.raises(ValueError, match="selecione as colunas"):
        ler_csv(tabela)
    mapa = Colunas(codigo=0, nome=1, unidade=2, preco=4, disponivel=5)
    (cafe,) = ler_csv(tabela, mapa)
    assert cafe.centavos == 750
    with pytest.raises(ValueError, match="não está"):
        ler_csv(tabela, mapa.model_copy(update={"preco": 6}))


def test_previa_do_cabecalho_trata_texto_indevido_como_coluna_sem_rotulo() -> None:
    tabela = CABECALHO.rstrip(b"\n") + b";=1+1\n"
    colunas = colunas_csv(tabela)["colunas"]
    assert isinstance(colunas, list)
    assert colunas[-1:] == ["Coluna 6"]


@pytest.mark.parametrize(
    ("corpo", "mensagem"),
    [
        (b"errado;nome;unidade;preco;disponivel\n", "cabeçalho"),
        (b"\xff", "UTF-8"),
        (b"x" * (LIMITE_CSV + 1), "64 KB"),
        (CABECALHO, "pelo menos"),
        (CABECALHO + b"CF;Cafe;copo;7,50\n", "cinco colunas"),
        (CABECALHO + b"CF;Cafe;copo;1.000,50;sim\n", "separador de milhar"),
        (CABECALHO + b"CF;Cafe;copo;7,555;sim\n", "preço"),
        (CABECALHO + b"CF;Cafe;copo;0;sim\n", "maior que zero"),
        (CABECALHO + b"CF;=1+1;copo;7;sim\n", "sem fórmulas"),
        (CABECALHO + b"CF;Cafe;copo;7;talvez\n", "disponibilidade"),
        (CABECALHO + b"CF;Cafe;copo;7;sim\ncf;Outro cafe;copo;8;sim\n", "código repetido"),
        (CABECALHO + b"T;Torta;unidade;7;sim\n", "código válido"),
        (CABECALHO + b'CF;"Cafe;copo;7;sim\n', "aspas"),
    ],
)
def test_arquivo_invalido_rejeita_o_lote(corpo: bytes, mensagem: str) -> None:
    with pytest.raises(ValueError, match=mensagem):
        ler_csv(corpo)


def test_carregar_preserva_loja_ate_decisao_e_ausencia_nao_remove() -> None:
    loja = Ensaio()
    antes = loja.itens
    revisao = str(loja.importar_planilha(ler_csv(MODELO))["revisar"])
    assert loja.itens == antes and loja.versao == 1
    loja.executar(Pedido(acao="aprovar", id=revisao))
    depois = {i.id: i for i in loja.itens}
    assert loja.versao == 2 and len(loja.itens) == 6
    assert depois["CF"].centavos == 750
    assert not depois["SL"].disponivel and len(loja.eventos) == 1
    assert depois["BL"].centavos == 1600
    assert antes[-1] == depois["PQ"]


def test_mudanca_por_voz_invalida_publicacao_antiga() -> None:
    loja = Ensaio()
    revisao = str(loja.importar_planilha(ler_csv(MODELO))["revisar"])
    voz = str(loja.executar(Pedido(acao="revisar", texto="O café coado custa 9 reais."))["revisar"])
    loja.executar(Pedido(acao="aprovar", id=voz))
    with pytest.raises(ValueError, match="loja mudou"):
        loja.executar(Pedido(acao="aprovar", id=revisao))
    atual = {i.id: i for i in loja.itens}
    assert atual["CF"].centavos == 900
    assert "BL" not in atual and atual["SL"].disponivel


@pytest.mark.parametrize("valor", ["<b id=aprovar>Copo</b>", "Copo > 300 ml"])
def test_nome_e_unidade_nao_aceitam_marcacao(valor: str) -> None:
    with pytest.raises(ValueError, match="menor e maior"):
        _rotulo(valor)
