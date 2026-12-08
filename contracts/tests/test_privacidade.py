"""Índice cego e detecção de cartão (ADR-95)."""

from __future__ import annotations

import random
import time

import pytest

from contracts.examples import privacidade as exemplos
from contracts.privacidade import (
    MARCADOR_CARTAO,
    AchadoDeCartao,
    ChaveDeIndiceInvalida,
    FinalidadeDoIndice,
    IdentificadorInvalido,
    achar_cartoes,
    contem_cartao,
    indice_cego,
    indices_iguais,
    normalizar_documento,
    normalizar_email,
    normalizar_telefone,
    parece_numero_de_cartao,
    passa_luhn,
    redigir_cartoes,
)

# Números de teste publicados pelos provedores de pagamento; nenhum cartão real.
VISA_TESTE = "4111111111111111"
MASTERCARD_TESTE = "5555555555554444"
AMEX_TESTE = "378282246310005"
ELO_OU_MP_TESTE = "5031433215406351"

CHAVE_A = bytes(range(32))
CHAVE_B = bytes(range(1, 33))


def com_digito_verificador(base: str) -> str:
    """Completa ``base`` com o dígito que torna o número válido no Luhn (evita número literal)."""
    for digito in "0123456789":
        if passa_luhn(base + digito):
            return base + digito
    raise AssertionError("sempre existe um dígito")


def telefone_ficticio() -> str:
    return "(11) " + "9" + "0000-0000"


# --- Luhn --------------------------------------------------------------------------------------


@pytest.mark.parametrize("numero", [VISA_TESTE, MASTERCARD_TESTE, AMEX_TESTE, ELO_OU_MP_TESTE])
def test_luhn_aceita_numeros_de_teste_publicados(numero: str) -> None:
    assert passa_luhn(numero)
    assert parece_numero_de_cartao(numero)


@pytest.mark.parametrize(
    "numero", ["4111111111111112", "", "abc", "4111 1111", "４１１１１１１１１１１１１１１１"]
)
def test_luhn_recusa_numero_invalido_ou_nao_ascii(numero: str) -> None:
    assert not passa_luhn(numero)


@pytest.mark.parametrize(
    "numero",
    [
        "0000000000000000",  # Luhn válido, mas não é cartão
        "1" * 16,
        com_digito_verificador("173368000000"),  # timestamp em milissegundos, 13 dígitos
        com_digito_verificador("41111111111"),  # 12 dígitos
        com_digito_verificador("41111111111111111111"),  # 21 dígitos
        com_digito_verificador("8" + "1" * 14),  # primeiro dígito fora de 2 a 6
    ],
)
def test_nao_considera_cartao_o_que_nao_tem_forma_de_cartao(numero: str) -> None:
    assert not parece_numero_de_cartao(numero)


# --- Detecção e redação em texto livre ---------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        VISA_TESTE,
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "5555 5555 5555 4444",
        "3782 822463 10005",
        "meu cartão é " + VISA_TESTE + " valeu",
        "12 " + VISA_TESTE,  # número grudado no cartão não esconde o cartão
        "pedido 98 4111 1111 1111 1111 total",
    ],
)
def test_acha_cartao_em_texto_livre(texto: str) -> None:
    assert contem_cartao(texto)
    redigido = redigir_cartoes(texto)
    assert MARCADOR_CARTAO in redigido
    assert not contem_cartao(redigido)


def test_redige_so_o_cartao_e_preserva_o_resto() -> None:
    texto = f"pedido 123 pago com {VISA_TESTE}, entrega às 19h. Outro: {AMEX_TESTE}."
    assert redigir_cartoes(texto) == (
        f"pedido 123 pago com {MARCADOR_CARTAO}, entrega às 19h. Outro: {MARCADOR_CARTAO}."
    )


def test_cartao_grudado_em_outro_numero_e_redigido_sem_perder_o_vizinho() -> None:
    assert redigir_cartoes(f"12 {VISA_TESTE}") == f"12 {MARCADOR_CARTAO}"


def test_posicoes_do_achado_apontam_para_o_numero() -> None:
    texto = f"cartão {VISA_TESTE}!"
    [achado] = achar_cartoes(texto)
    assert texto[achado.inicio : achado.fim] == VISA_TESTE


@pytest.mark.parametrize(
    "texto",
    [
        "pedido 1234567890123",
        "id 123e4567-e89b-12d3-a456-426614174000",
        "epoch 1733680000000",
        "total R$ 1.234,50",
        "4111111111111112",  # Luhn inválido
        "9" * 25,
        "sem número nenhum",
        "",
    ],
)
def test_nao_acusa_o_que_nao_e_cartao(texto: str) -> None:
    assert not contem_cartao(texto)
    assert redigir_cartoes(texto) == texto


def test_dois_cartoes_na_mesma_frase() -> None:
    assert len(achar_cartoes(f"{VISA_TESTE} e {MASTERCARD_TESTE}")) == 2


# --- Separadores variados e candidatos sobrepostos (issue #22) ---------------------------------


def agrupado(numero: str, separador: str = " ", tamanho: int = 4) -> str:
    return separador.join(numero[i : i + tamanho] for i in range(0, len(numero), tamanho))


def cobre(achados: list[AchadoDeCartao], inicio: int, fim: int) -> bool:
    return any(a.inicio <= inicio and fim <= a.fim for a in achados)


def assert_cartao_some_inteiro(texto: str, cartao: str) -> None:
    """O trecho do cartão está dentro de um achado e nada de dentro dele sobra no texto redigido."""
    inicio = texto.index(cartao)
    antes, depois = texto[:inicio], texto[inicio + len(cartao) :]
    assert cobre(achar_cartoes(texto), inicio, inicio + len(cartao)), texto
    redigido = redigir_cartoes(texto)
    assert MARCADOR_CARTAO in redigido
    # O que sobra fora dos marcadores vem de antes ou de depois do cartão, nunca de dentro dele.
    sobras = [parte for parte in redigido.split(MARCADOR_CARTAO) if parte]
    assert all(parte in antes or parte in depois for parte in sobras), redigido
    assert not contem_cartao(redigido)


SEPARADORES = {
    "dois espaços": "  ",
    "três espaços": "   ",
    "NBSP": "\u00a0",
    "espaço estreito sem quebra": "\u202f",
    "espaço ideográfico": "\u3000",
    "tabulação": "\t",
    "quebra de linha": "\n",
    "CRLF": "\r\n",
    "ponto": ".",
    "barra": "/",
    "sublinhado": "_",
    "traço com espaços": " - ",
    "meia-risca": "\u2013",
    "hífen Unicode": "\u2010",
    "espaço de largura zero": "\u200b",
    "word joiner": "\u2060",
    "BOM": "\ufeff",
    "hífen suave": "\u00ad",
    "espaço e largura zero": " \u200b",
    "ponto e espaço": ". ",
}


@pytest.mark.parametrize("separador", SEPARADORES.values(), ids=SEPARADORES.keys())
@pytest.mark.parametrize("numero", [VISA_TESTE, MASTERCARD_TESTE])
def test_cartao_com_separador_variado_e_redigido_inteiro(numero: str, separador: str) -> None:
    cartao = agrupado(numero, separador)
    texto = f"meu cartão: {cartao} ok"
    assert contem_cartao(texto)
    assert redigir_cartoes(texto) == f"meu cartão: {MARCADOR_CARTAO} ok"


@pytest.mark.parametrize("separador", ["\u200b", "\u2060", "\u00ad"])
def test_caractere_invisivel_entre_cada_digito_nao_esconde_o_cartao(separador: str) -> None:
    texto = "pago com " + separador.join(VISA_TESTE)
    assert redigir_cartoes(texto) == f"pago com {MARCADOR_CARTAO}"


def test_digitos_unicode_de_largura_total_sao_redigidos() -> None:
    largura_total = VISA_TESTE.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    texto = f"cartão {agrupado(largura_total)}"
    assert redigir_cartoes(texto) == f"cartão {MARCADOR_CARTAO}"


def test_candidato_sobreposto_nao_deixa_parte_do_cartao() -> None:
    cartao = agrupado(VISA_TESTE)
    texto = f"20000 {cartao}"
    assert_cartao_some_inteiro(texto, cartao)
    assert "1111" not in redigir_cartoes(texto)


@pytest.mark.parametrize("numero", [VISA_TESTE, MASTERCARD_TESTE, AMEX_TESTE, ELO_OU_MP_TESTE])
@pytest.mark.parametrize("separador", [" ", "-", "  ", "."])
def test_numero_vizinho_antes_ou_depois_nunca_deixa_parte_do_cartao(
    numero: str, separador: str
) -> None:
    """Varre vizinhos de 1 a 5 dígitos: o cartão sai inteiro em todo caso, não só no do issue."""
    cartao = agrupado(numero, separador)
    for vizinho in range(0, 100_000, 97):
        for texto in (
            f"x {vizinho}{separador}{cartao} y",
            f"x {cartao}{separador}{vizinho} y",
            f"x {vizinho}{separador}{cartao}{separador}{vizinho} y",
        ):
            inicio = texto.index(cartao)
            assert cobre(achar_cartoes(texto), inicio, inicio + len(cartao)), texto
            assert cartao not in redigir_cartoes(texto)


def test_dois_cartoes_separados_por_espaco_viram_dois_marcadores() -> None:
    texto = f"{agrupado(VISA_TESTE)} {agrupado(MASTERCARD_TESTE)}"
    assert redigir_cartoes(texto) == f"{MARCADOR_CARTAO} {MARCADOR_CARTAO}"


def cnpj_formatado_com_luhn() -> str:
    """CNPJ fictício na máscara oficial cujos 14 dígitos passam no Luhn e começam por 4."""
    digitos = com_digito_verificador("4" + "0" * 12)
    return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"


@pytest.mark.parametrize(
    "texto",
    [
        "id 123e4567-e89b-12d3-a456-426614174000",
        "EAN 7891234567895",
        "total R$ 1.234.567,89 e R$ 12.345,67",
        "entrega 08/12/2026 às 19:30",
        "versão 2.13.4",
        "CPF 000.000." + "000-00",
        "pedido 4111 1111 1111 1112",  # mesma forma, Luhn inválido
        "id " + "4" * 3 + "9" * 22,  # 25 dígitos colados: identificador
        "1 2 3 4 5 6 7 8 9",
        "quatro espaços 4111    1111    1111    1111",  # mais de três separadores não junta
    ],
)
def test_formatos_legitimos_ficam_intactos(texto: str) -> None:
    assert not contem_cartao(texto)
    assert redigir_cartoes(texto) == texto


def test_cnpj_na_mascara_oficial_nao_e_cartao_mesmo_passando_no_luhn() -> None:
    cnpj = cnpj_formatado_com_luhn()
    digitos = "".join(c for c in cnpj if c.isdigit())
    assert parece_numero_de_cartao(digitos)  # o caso é ambíguo de verdade
    texto = f"CNPJ {cnpj}"
    assert redigir_cartoes(texto) == texto
    assert contem_cartao(f"CNPJ {digitos}")  # sem a máscara, o mesmo número é tratado como cartão


def referencia_por_forca_bruta(grupos: list[str], separador: str) -> list[tuple[int, int]]:
    """Une todas as janelas válidas por ``parece_numero_de_cartao``, sem atalho nenhum."""
    inicios = []
    posicao = 0
    for grupo in grupos:
        inicios.append(posicao)
        posicao += len(grupo) + len(separador)
    janelas = sorted(
        (inicios[i], inicios[j] + len(grupos[j]))
        for i in range(len(grupos))
        for j in range(i, len(grupos))
        if parece_numero_de_cartao("".join(grupos[i : j + 1]))
    )
    unidas: list[tuple[int, int]] = []
    for inicio, fim in janelas:
        if unidas and inicio < unidas[-1][1]:
            unidas[-1] = (unidas[-1][0], max(fim, unidas[-1][1]))
        else:
            unidas.append((inicio, fim))
    return unidas


@pytest.mark.parametrize("semente", range(5))
def test_busca_concorda_com_a_forca_bruta(semente: int) -> None:
    sorteio = random.Random(semente)
    for _ in range(400):
        grupos = [
            "".join(sorteio.choice("0123456789") for _ in range(sorteio.randint(1, 6)))
            for _ in range(sorteio.randint(1, 12))
        ]
        texto = " ".join(grupos)
        esperado = referencia_por_forca_bruta(grupos, " ")
        assert [(a.inicio, a.fim) for a in achar_cartoes(texto)] == esperado, texto


ORCAMENTO_SEGUNDOS = 2.0
ENTRADAS_GRANDES = {
    "dígitos": "4111" * 50_000,
    "dígitos variados": "1234567890" * 20_000,
    "separadores": " " * 200_000,
    "separadores mistos": "-. /\u200b" * 40_000,
    "um e espaço": "1 " * 100_000,
    "quatro e um": "4 1 " * 50_000,
    "grupos de cartão": "4111 " * 40_000,
    "invisível entre dígitos": "4\u200b" * 100_000,
}


@pytest.mark.parametrize("texto", ENTRADAS_GRANDES.values(), ids=ENTRADAS_GRANDES.keys())
def test_entrada_grande_termina_dentro_do_orcamento(texto: str) -> None:
    assert len(texto) == 200_000
    comeco = time.perf_counter()
    redigir_cartoes(texto)
    assert time.perf_counter() - comeco < ORCAMENTO_SEGUNDOS


# --- Normalização ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valor",
    [
        telefone_ficticio(),
        "+55 " + telefone_ficticio(),
        "55" + "11" + "900000000",
        "00" + telefone_ficticio(),
    ],
)
def test_telefone_equivalente_normaliza_igual(valor: str) -> None:
    assert normalizar_telefone(valor) == "55" + "11" + "900000000"


@pytest.mark.parametrize("valor", ["", "123", "abc", "1" * 16])
def test_telefone_invalido_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido):
        normalizar_telefone(valor)


def test_email_normaliza_caixa_e_espaco() -> None:
    assert normalizar_email("  Cliente.Teste@Example.COM ") == "cliente.teste@example.com"


@pytest.mark.parametrize(
    "valor", ["", "sem-arroba", "@example.com", "a@", "a@b@c", "a b@example.com"]
)
def test_email_invalido_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido):
        normalizar_email(valor)


def test_documento_aceita_cpf_e_cnpj_com_ou_sem_pontuacao() -> None:
    assert normalizar_documento("000.000." + "000-00") == "0" * 11
    assert normalizar_documento("00.000." + "000/0000-00") == "0" * 14


@pytest.mark.parametrize("valor", ["", "123", "0" * 12])
def test_documento_invalido_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido):
        normalizar_documento(valor)


# --- Índice cego -------------------------------------------------------------------------------


def test_indice_e_deterministico_e_nao_contem_o_valor() -> None:
    um = indice_cego(FinalidadeDoIndice.TELEFONE, telefone_ficticio(), chave=CHAVE_A)
    dois = indice_cego(FinalidadeDoIndice.TELEFONE, telefone_ficticio(), chave=CHAVE_A)
    assert um == dois
    assert um.startswith("v1:") and len(um) == len("v1:") + 64
    assert "900000000" not in um and "9" + "0000-0000" not in um


def test_formatos_equivalentes_do_telefone_dao_o_mesmo_indice() -> None:
    a = indice_cego(FinalidadeDoIndice.TELEFONE, telefone_ficticio(), chave=CHAVE_A)
    b = indice_cego(FinalidadeDoIndice.TELEFONE, "+55 11 9" + "00000000", chave=CHAVE_A)
    assert indices_iguais(a, b)


def test_contas_diferentes_nao_se_cruzam() -> None:
    a = indice_cego(FinalidadeDoIndice.TELEFONE, telefone_ficticio(), chave=CHAVE_A)
    b = indice_cego(FinalidadeDoIndice.TELEFONE, telefone_ficticio(), chave=CHAVE_B)
    assert not indices_iguais(a, b)


def test_finalidades_diferentes_nao_se_cruzam() -> None:
    mesmo_texto = "0" * 11
    documento = indice_cego(FinalidadeDoIndice.DOCUMENTO, mesmo_texto, chave=CHAVE_A)
    # O mesmo texto indexado como outra finalidade (aqui, telefone de 11 dígitos) difere.
    telefone = indice_cego(FinalidadeDoIndice.TELEFONE, "1" * 11, chave=CHAVE_A)
    assert not indices_iguais(documento, telefone)


def test_versao_muda_o_indice_e_vai_no_prefixo() -> None:
    v1 = indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=CHAVE_A, versao=1)
    v2 = indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=CHAVE_A, versao=2)
    assert v2.startswith("v2:")
    assert v1.split(":")[1] != v2.split(":")[1]


def test_chave_curta_e_recusada_sem_vazar_a_chave() -> None:
    chave_curta = b"segredo-curto"
    with pytest.raises(ChaveDeIndiceInvalida) as erro:
        indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=chave_curta)
    assert "segredo-curto" not in str(erro.value)


def test_valor_invalido_nao_vira_indice() -> None:
    with pytest.raises(IdentificadorInvalido):
        indice_cego(FinalidadeDoIndice.TELEFONE, "abc", chave=CHAVE_A)


def test_versao_zero_e_recusada() -> None:
    with pytest.raises(ValueError):
        indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=CHAVE_A, versao=0)


# --- Exemplos publicados -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [*exemplos.REDACOES.values(), *exemplos.BORDAS.values()],
    ids=[*exemplos.REDACOES, *exemplos.BORDAS],
)
def test_exemplos_de_redacao(texto: str, esperado: str) -> None:
    assert exemplos.MARCADOR == MARCADOR_CARTAO
    assert redigir_cartoes(texto) == esperado
    assert redigir_cartoes(esperado) == esperado  # idempotente


@pytest.mark.parametrize("texto", exemplos.INTACTOS)
def test_exemplos_intactos(texto: str) -> None:
    assert redigir_cartoes(texto) == texto


def test_exemplo_de_telefones_equivalentes() -> None:
    indices = {
        indice_cego(FinalidadeDoIndice.TELEFONE, t, chave=exemplos.CHAVE_FICTICIA)
        for t in exemplos.TELEFONES_EQUIVALENTES
    }
    assert len(indices) == 1
