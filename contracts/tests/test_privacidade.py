"""Índice cego e detecção de cartão (ADR-95)."""

from __future__ import annotations

import itertools
import random
import time
import uuid

import pytest

from contracts import privacidade
from contracts.examples import privacidade as exemplos
from contracts.privacidade import (
    FAIXAS_DE_BANDEIRA,
    MARCADOR_CARTAO,
    AchadoDeCartao,
    ChaveDeIndiceInvalida,
    FaixaDeBandeira,
    FinalidadeDoIndice,
    IdentificadorInvalido,
    achar_cartoes,
    comprimentos_da_bandeira,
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
# Os sete números de teste públicos que o scanner do repositório isenta (ADR-95).
PANS_DE_TESTE_PUBLICADOS = (
    VISA_TESTE,
    "4242424242424242",
    MASTERCARD_TESTE,
    AMEX_TESTE,
    "6011111111111117",
    ELO_OU_MP_TESTE,
    "4509953566233704",
)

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


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_luhn_aceita_numeros_de_teste_publicados(numero: str) -> None:
    assert passa_luhn(numero)
    assert parece_numero_de_cartao(numero)


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_numeros_de_teste_publicados_continuam_redigidos(numero: str) -> None:
    for texto in (numero, agrupado(numero), agrupado(numero, "-"), agrupado(numero, " ")):
        assert redigir_cartoes(f"cartão {texto} ok") == f"cartão {MARCADOR_CARTAO} ok"


# --- Tabela de comprimento por bandeira (IIN) ----------------------------------------------------


def pan_da_faixa(faixa: FaixaDeBandeira, comprimento: int, sorteio: random.Random) -> str:
    """PAN fictício com prefixo sorteado dentro da faixa, no comprimento pedido e Luhn válido."""
    prefixo = str(sorteio.randint(int(faixa.inicio), int(faixa.fim))).zfill(len(faixa.inicio))
    corpo = prefixo + "".join(
        sorteio.choice("0123456789") for _ in range(comprimento - len(prefixo) - 1)
    )
    return com_digito_verificador(corpo)


@pytest.mark.parametrize(
    ("numero", "esperado"),
    [
        ("4", {13, 16, 18, 19}),  # Visa (18 pela braintree/credit-card-type)
        ("51", {16}),
        ("55", {16}),  # Mastercard
        ("2221", {16}),
        ("2720", {16}),  # Mastercard série 2
        ("34", {15}),
        ("37", {15}),  # American Express
        ("300", set(range(14, 20))),
        ("305", set(range(14, 20))),
        ("36", set(range(14, 20))),
        ("38", set(range(14, 20))),  # Diners
        ("3528", set(range(16, 20))),
        ("3589", set(range(16, 20))),  # JCB
        ("3088", set(range(16, 20))),
        ("3349", set(range(16, 20))),  # JCB antiga na rede Discover
        ("2131", set(range(16, 20))),  # JCB antiga
        ("6011", set(range(13, 20))),
        ("62", set(range(13, 20))),
        ("65", set(range(13, 20))),  # Discover, UnionPay e Maestro (6 inteiro)
        ("50", set(range(13, 20))),  # Aura e Maestro
        ("2200", set(range(16, 20))),  # Mir
        ("2205", {16}),  # BORICA
        ("3150", {19}),  # China T-Union (31 fora das faixas JCB)
        ("1", {15}),  # UATP
    ],
)
def test_comprimentos_da_bandeira_pelo_prefixo(numero: str, esperado: set[int]) -> None:
    assert comprimentos_da_bandeira(numero + "0" * 12) == frozenset(esperado)


@pytest.mark.parametrize(
    "prefixo",
    [
        "0",
        "7",
        "8",
        "9",
        "20",
        "2100",
        "2206",
        "2220",
        "2721",
        "306",
        "3200",
        "33",
        "3500",
        "3527",
        "3590",
    ],
)
def test_prefixo_fora_da_tabela_nao_e_cartao(prefixo: str) -> None:
    assert comprimentos_da_bandeira(prefixo + "0" * 12) == frozenset()
    for comprimento in range(13, 20):
        numero = com_digito_verificador(prefixo + "3" * (comprimento - len(prefixo) - 1))
        assert not parece_numero_de_cartao(numero), numero


@pytest.mark.parametrize(
    ("base", "comprimento"),
    [
        ("4", 14),
        ("4", 15),
        ("4", 17),  # Visa só 13, 16, 18 e 19
        ("55", 13),
        ("55", 15),
        ("55", 19),  # Mastercard só 16
        ("2221", 13),
        ("2720", 19),
        ("37", 16),
        ("34", 14),  # Amex só 15
        ("36", 13),  # Diners a partir de 14
        ("3528", 15),  # JCB a partir de 16
        ("31", 16),  # T-Union só 19
        ("2205", 19),  # BORICA só 16
        ("1", 16),  # UATP só 15
    ],
)
def test_comprimento_incompativel_com_a_bandeira_nao_e_cartao(base: str, comprimento: int) -> None:
    numero = com_digito_verificador(base + "3" * (comprimento - len(base) - 1))
    assert passa_luhn(numero)
    assert not parece_numero_de_cartao(numero)
    assert not contem_cartao(f"id {numero}")


def test_docstrings_descrevem_a_tabela_iin() -> None:
    assert "IIN" in _doc_do_modulo()
    assert "bandeira" in (parece_numero_de_cartao.__doc__ or "")
    # As duas decisões que seguiam pendentes foram tomadas (ADR-102 e ADR-103).
    assert "Decisões pendentes" not in _doc_do_modulo()
    resolvidas = _doc_do_modulo().split("Decisões resolvidas")[1].split("O custo")[0]
    assert "ADR-102" in resolvidas and "7 a 9" in resolvidas
    assert "ADR-103" in resolvidas and "14 a 23" in resolvidas
    assert "ADR-111" in resolvidas and "4-6-5" in resolvidas
    assert "faixa incerta incluída" in _doc_do_modulo()


def test_tabela_tem_fonte_e_so_comprimentos_de_cartao() -> None:
    for faixa in FAIXAS_DE_BANDEIRA:
        assert faixa.bandeira and faixa.fonte
        assert len(faixa.inicio) == len(faixa.fim) and faixa.inicio <= faixa.fim
        assert faixa.inicio[0] in "123456"
        assert faixa.comprimentos and faixa.comprimentos <= frozenset(range(13, 20))
    bandeiras = {faixa.bandeira for faixa in FAIXAS_DE_BANDEIRA}
    for esperada in ("Visa", "Mastercard", "American Express", "Diners", "Discover", "JCB"):
        assert esperada in bandeiras
    for esperada in ("Maestro", "UnionPay", "Elo", "Hipercard", "Aura", "China T-Union", "BORICA"):
        assert esperada in bandeiras


# Lista independente da tabela (revisão de segurança do PR #31): bandeiras ativas nas fontes
# citadas (Wikipedia "Payment card number", braintree/credit-card-type, faixas da rede Discover),
# com prefixo e comprimentos. É o guarda contra lacuna: o fuzz por faixa só sorteia dentro da
# tabela e nunca acharia bandeira que ficou de fora. Primeiro dígito 7 a 9 (GPN, UnionPay e RuPay
# 81-82, Troy 9792, Humo, Uzcard 8600) fica fora, como na versão anterior (decisão pendente).
_13_19 = tuple(range(13, 20))
_14_19 = tuple(range(14, 20))
_16_19 = tuple(range(16, 20))
BANDEIRAS_ATIVAS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("Visa", "4", (13, 16, 18, 19)),
    ("Visa Electron", "4026", (16,)),
    ("Visa Electron", "417500", (16,)),
    ("Dankort co-branded Visa", "4571", (16,)),
    ("Mastercard", "51", (16,)),
    ("Mastercard", "55", (16,)),
    ("Mastercard", "2221", (16,)),
    ("Mastercard", "2720", (16,)),
    ("Diners EUA e Canadá", "54", (16,)),
    ("American Express", "34", (15,)),
    ("American Express", "37", (15,)),
    ("Diners", "300", _14_19),
    ("Diners", "305", _14_19),
    ("Diners", "3095", _14_19),
    ("Diners", "36", _14_19),
    ("Diners", "38", _14_19),
    ("Diners", "39", _14_19),
    ("Discover", "6011", _16_19),
    ("Discover", "644", _16_19),
    ("Discover", "649", _16_19),
    ("Discover", "65", _16_19),
    ("Discover", "622126", _16_19),
    ("Discover", "624000", _16_19),
    ("Discover", "628200", _16_19),
    ("JCB", "3528", _16_19),
    ("JCB", "3589", _16_19),
    ("JCB", "2131", _16_19),
    ("JCB na rede Discover", "3088", _16_19),
    ("JCB na rede Discover", "3094", _16_19),
    ("JCB na rede Discover", "3096", _16_19),
    ("JCB na rede Discover", "3102", _16_19),
    ("JCB na rede Discover", "3112", _16_19),
    ("JCB na rede Discover", "3120", _16_19),
    ("JCB na rede Discover", "3158", _16_19),
    ("JCB na rede Discover", "3159", _16_19),
    ("JCB na rede Discover", "3337", _16_19),
    ("JCB na rede Discover", "3349", _16_19),
    ("UnionPay", "62", (14, 15, 16, 17, 18, 19)),
    ("China T-Union", "31", (19,)),
    ("Maestro", "5018", _13_19),
    ("Maestro", "5020", _13_19),
    ("Maestro", "5038", _13_19),
    ("Maestro", "5893", _13_19),
    ("Maestro", "6304", _13_19),
    ("Maestro", "6759", _13_19),
    ("Maestro", "6761", _13_19),
    ("Maestro", "6763", _13_19),
    ("Maestro UK", "676770", _13_19),
    ("Maestro", "493698", _13_19),
    ("Dankort", "5019", (16,)),
    ("Mir", "2200", _16_19),
    ("Mir", "2204", _16_19),
    ("BORICA", "2205", (16,)),
    ("Elo", "401178", (16,)),
    ("Elo", "504175", (16,)),
    ("Elo", "506699", (16,)),
    ("Elo", "509000", (16,)),
    ("Elo", "627780", (16,)),
    ("Elo", "636368", (16,)),
    ("Elo", "650031", (16,)),
    ("Elo", "655058", (16,)),
    ("Hipercard", "606282", (16,)),
    ("Hipercard", "384100", (16,)),
    ("Hiper", "637095", (16,)),
    ("Hiper", "63737423", (16,)),
    ("Aura", "50", _16_19),
    ("Verve", "506099", (16, 18, 19)),
    ("Verve", "507865", (16, 18, 19)),
    ("Verve", "650002", (16, 18, 19)),
    ("RuPay", "60", (16,)),
    ("RuPay", "65", (16,)),
    ("RuPay", "508", (16,)),
    ("RuPay", "353", (16,)),
    ("RuPay", "356", (16,)),
    ("Troy", "65", (16,)),
    ("InterPayment", "636", _16_19),
    ("InstaPayment", "637", (16,)),
    ("InstaPayment", "639", (16,)),
    ("LankaPay", "357111", (16,)),
    ("UkrCard", "60400100", _16_19),
    ("NPS Pridnestrovie", "6054740", (16,)),
    ("Uzcard", "5614", (16,)),
    ("GPN", "50", (16, 18, 19)),
    ("GPN", "56", (16, 18, 19)),
    ("GPN", "58", (16, 18, 19)),
    ("GPN", "6", (16, 18, 19)),
    ("UATP", "1", (15,)),
)


@pytest.mark.parametrize(
    ("bandeira", "prefixo", "comprimentos"),
    BANDEIRAS_ATIVAS,
    ids=[f"{b}-{p}" for b, p, _ in BANDEIRAS_ATIVAS],
)
def test_bandeira_ativa_das_fontes_e_cartao(
    bandeira: str, prefixo: str, comprimentos: tuple[int, ...]
) -> None:
    sorteio = random.Random(f"{bandeira}{prefixo}")
    for comprimento in comprimentos:
        for _ in range(5):
            miolo = "".join(
                sorteio.choice("0123456789") for _ in range(comprimento - len(prefixo) - 1)
            )
            pan = com_digito_verificador(prefixo + miolo)
            assert parece_numero_de_cartao(pan), (bandeira, pan)
            assert redigir_cartoes(f"cartão {agrupado(pan)} ok") == f"cartão {MARCADOR_CARTAO} ok"


@pytest.mark.parametrize("faixa", FAIXAS_DE_BANDEIRA, ids=lambda f: f"{f.bandeira}-{f.inicio}")
def test_pan_de_toda_faixa_e_comprimento_e_redigido_inteiro(faixa: FaixaDeBandeira) -> None:
    """Fuzz: todo PAN de bandeira conhecida que a versão anterior redigia continua redigido."""
    sorteio = random.Random(f"{faixa.bandeira}{faixa.inicio}")
    for comprimento in sorted(faixa.comprimentos):
        for _ in range(20):
            pan = pan_da_faixa(faixa, comprimento, sorteio)
            if pan.count(pan[0]) == len(pan):
                continue
            # Critério da versão anterior: 13 a 19 dígitos, primeiro de 2 a 6, Luhn. UATP
            # (primeiro dígito 1) é detecção nova, que a versão anterior não tinha.
            assert 13 <= len(pan) <= 19 and passa_luhn(pan)
            assert pan[0] in "23456" or faixa.bandeira == "UATP"
            assert parece_numero_de_cartao(pan), pan
            separador = sorteio.choice([" ", "-", ".", " ", "\n", "​", "  "])
            formatado = sorteio.choice([pan, agrupado(pan, separador)])
            vizinho = str(sorteio.randint(0, 99_999))
            for texto in (
                f"cartão {formatado} ok",
                f"x {vizinho} {formatado} y",
                f"x {formatado}{separador}{vizinho} y",
                f"pedido{formatado}abc",
            ):
                assert_cartao_some_inteiro(texto, formatado)


# --- Telefone com DDI 55 (decisão IIN, ADR-95) ---------------------------------------------------


def _wa_ids(sorteio: random.Random) -> list[str]:
    return [
        "55" + "11" + "".join(sorteio.choice("0123456789") for _ in range(9)) for _ in range(10_000)
    ]


def test_wa_id_brasileiro_nunca_e_redigido() -> None:
    """``5511XXXXXXXXX`` tem 13 dígitos e começa por 55: Mastercard só existe com 16."""
    sorteio = random.Random(55)
    redigidos = [wa_id for wa_id in _wa_ids(sorteio) if redigir_cartoes(wa_id) != wa_id]
    assert redigidos == []


def test_telefone_brasileiro_com_mascara_nunca_e_redigido() -> None:
    sorteio = random.Random(11)
    for _ in range(10_000):
        meio = "".join(sorteio.choice("0123456789") for _ in range(4))
        fim = "".join(sorteio.choice("0123456789") for _ in range(4))
        ddd = sorteio.choice(["11", "21", "31", "41", "51", "61", "71", "81", "91", "99"])
        telefone = f"+55 {ddd} 9{meio}-{fim}"
        assert redigir_cartoes(f"meu número é {telefone}") == f"meu número é {telefone}"


def test_wa_id_com_luhn_valido_nao_e_cartao() -> None:
    wa_id = wa_id_ficticio_com_luhn()
    assert passa_luhn(wa_id)
    assert not parece_numero_de_cartao(wa_id)
    assert redigir_cartoes(wa_id) == wa_id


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
        com_digito_verificador("4" + "1" * 19),  # 21 dígitos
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
    # Revisão do PR #27: caracteres que aparecem como traço ou espaço em branco.
    "sinal de menos": "\u2212",
    "preenchimento hangul": "\u3164",
    "preenchimento inicial hangul": "\u115f",
    "braille em branco": "\u2800",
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


def test_largura_total_e_recusada_pela_forma_mas_achada_no_texto() -> None:
    """``parece_numero_de_cartao`` só aceita ASCII; ``achar_cartoes`` converte antes (docstring)."""
    largura_total = VISA_TESTE.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    assert not parece_numero_de_cartao(largura_total)
    assert contem_cartao(largura_total)
    assert "largura total" in (parece_numero_de_cartao.__doc__ or "")


@pytest.mark.parametrize("separador", ["\u2212", "\u3164", "\u115f", "\u2800"])
def test_separadores_disfarcados_nao_criam_falso_positivo(separador: str) -> None:
    """Os separadores novos não juntam o que já não juntava por outro motivo."""
    for texto in (
        f"total R$ 12,50 {separador} 3,00",
        f"versão 2{separador}13{separador}4",
        f"id 123e4567{separador}e89b{separador}12d3",
        f"pedido 4111{separador}1111{separador}1111{separador}1112",  # Luhn inválido
        "CNPJ 00.000." + f"000/0000-00{separador}{'4' * 25}",
    ):
        assert redigir_cartoes(texto) == texto, texto


def _cvv_que_vaza() -> str:
    for cvv in range(1000):
        if not passa_luhn(VISA_TESTE + f"{cvv:03d}"):
            return f"{cvv:03d}"
    raise AssertionError("sempre existe CVV que quebra o Luhn de 19 dígitos")


# O que segue sem detecção, além dos limites aceitos da ADR-111 (``LIMITES_ACEITOS``, abaixo). Se um
# destes passar a ser detectado, atualize o docstring do módulo e o changelog junto com este teste.
RISCOS_RESIDUAIS = {
    "colado a mais de 23 dígitos": VISA_TESTE + "1230" + "123" + "4",
    # Decisão IIN: prefixo fora da tabela ou comprimento fora da bandeira não é cartão.
    "bandeira fora da tabela": agrupado(com_digito_verificador("2100" + "3" * 11)),
    "comprimento fora da bandeira": com_digito_verificador("5" + "3" * 17),
    # Forma visual (ADR-111): só 4-4-4-4, 4-6-5 e 4-6-4, com o mesmo separador de até seis.
    "separador de sete caracteres": agrupado(VISA_TESTE, "*" * 7),
    "separadores incomuns diferentes": "4111*1111+1111*1111",
    "separador com dígito": agrupado(VISA_TESTE, "%20"),
    "PAN de 13 em grupos de 4 com separador incomum": agrupado(
        com_digito_verificador("4" + "2" * 11), "*"
    ),
    "PAN de 19 em grupos de 4 com separador incomum": agrupado(
        com_digito_verificador("62" + "3" * 16), "*"
    ),
    "um dígito colado antes do primeiro grupo": "9" + agrupado(VISA_TESTE),
    "8-8 com CVV colado": agrupado(VISA_TESTE, " ", 8) + _cvv_que_vaza(),
    "8-8 com vírgula": agrupado(VISA_TESTE, ", ", 8),
    "Amex em 4-4-4-3 com CVV colado": agrupado(AMEX_TESTE) + "1234",
    "linha em branco com espaços entre as metades": (
        agrupado(VISA_TESTE[:8]) + " \n\n " + agrupado(VISA_TESTE[8:])
    ),
    "mais de dez dígitos colados depois do último grupo": agrupado(VISA_TESTE) + "12271234567",
}


@pytest.mark.parametrize("texto", RISCOS_RESIDUAIS.values(), ids=RISCOS_RESIDUAIS.keys())
def test_riscos_residuais_documentados_continuam_sem_deteccao(texto: str) -> None:
    assert not contem_cartao(texto)
    riscos = _doc_do_modulo().split("Risco residual")[1]
    for trecho in ("bandeira desconhecida", "8-8", "4-4-4-3", "linha em branco"):
        assert trecho in riscos


def _doc_do_modulo() -> str:
    return privacidade.__doc__ or ""


# --- Cartão colado ao CVV ou à validade (ADR-103, issue #116) ---------------------------------


def _sufixos(sorteio: random.Random, maximo: int) -> list[str]:
    """Sufixos colados de 1 a ``maximo`` dígitos (CVV, validade, os dois juntos, ruído)."""
    return ["".join(sorteio.choice("0123456789") for _ in range(t)) for t in range(1, maximo + 1)]


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_cartao_colado_a_todo_cvv_e_redigido_inteiro(numero: str) -> None:
    """Os mil CVVs de 3 dígitos, inclusive os que quebram o Luhn de 19 (antes vazavam ~90%)."""
    for cvv in range(1000):
        texto = f"cartão {numero}{cvv:03d} ok"
        assert redigir_cartoes(texto) == f"cartão {MARCADOR_CARTAO} ok", texto


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_cartao_colado_a_validade_e_ao_cvv_e_redigido_inteiro(numero: str) -> None:
    sorteio = random.Random(numero)
    for _ in range(200):
        validade = f"{sorteio.randint(1, 12):02d}{sorteio.randint(26, 35)}"
        cvv = "".join(sorteio.choice("0123456789") for _ in range(23 - len(numero) - 4))
        for colado in (numero + validade, numero + validade + cvv, numero + cvv[:3] + validade):
            if len(colado) > 23:
                continue
            texto = f"pago com {colado}."
            assert redigir_cartoes(texto) == f"pago com {MARCADOR_CARTAO}.", texto


@pytest.mark.parametrize("faixa", FAIXAS_DE_BANDEIRA, ids=lambda f: f"{f.bandeira}-{f.inicio}")
def test_pan_de_toda_faixa_colado_a_digitos_e_redigido_inteiro(faixa: FaixaDeBandeira) -> None:
    """Toda faixa e comprimento, com sufixo colado até completar 23 dígitos: nada do PAN sobra."""
    sorteio = random.Random(f"colado-{faixa.bandeira}{faixa.inicio}")
    for comprimento in sorted(faixa.comprimentos):
        for _ in range(3):
            pan = pan_da_faixa(faixa, comprimento, sorteio)
            for sufixo in _sufixos(sorteio, 23 - comprimento):
                texto = f"x {pan}{sufixo} y"
                assert redigir_cartoes(texto) == f"x {MARCADOR_CARTAO} y", texto


@pytest.mark.parametrize("invisivel", ["\u200b", "\u2060", "\u00ad", "\ufeff"])
def test_invisivel_no_meio_do_cartao_colado_nao_esconde(invisivel: str) -> None:
    """Invisível não separa (docstring): a sequência colada é medida sem ele."""
    cvv = _cvv_que_vaza()
    for texto in (
        VISA_TESTE + invisivel + cvv,
        VISA_TESTE[:6] + invisivel + VISA_TESTE[6:] + cvv,
        invisivel.join(VISA_TESTE + cvv),
    ):
        assert redigir_cartoes(f"a {texto} b") == f"a {MARCADOR_CARTAO} b", repr(texto)


def test_cartao_colado_em_digitos_de_largura_total_e_redigido() -> None:
    largura_total = str.maketrans("0123456789", "０１２３４５６７８９")
    texto = (VISA_TESTE + _cvv_que_vaza()).translate(largura_total)
    assert redigir_cartoes(f"cartão {texto}") == f"cartão {MARCADOR_CARTAO}"


def test_cartao_colado_com_vizinho_separado_sai_inteiro() -> None:
    cartao = VISA_TESTE + _cvv_que_vaza()
    for vizinho in range(0, 100_000, 997):
        for texto in (f"x {vizinho} {cartao} y", f"x {cartao} {vizinho} y"):
            inicio = texto.index(cartao)
            assert cobre(achar_cartoes(texto), inicio, inicio + len(cartao)), texto


@pytest.mark.parametrize(
    "texto",
    [
        com_digito_verificador("81" + "1" * 13) + "123",  # primeiro dígito 7 a 9 (ADR-102)
        com_digito_verificador("9792" + "1" * 11) + "1230",  # Troy
        com_digito_verificador("7" + "1" * 14) + "12",  # GPN
        "4" * 20,  # todos iguais
        "1" + "2" * 12 + "3",  # 14 dígitos, prefixo UATP só com 15
        VISA_TESTE[:12] + "7",  # 13 dígitos: abaixo de 14 não se testam prefixos
    ],
)
def test_colado_sem_prefixo_de_cartao_fica_intacto(texto: str) -> None:
    assert redigir_cartoes(texto) == texto


def test_bandeira_de_primeiro_digito_7_a_9_continua_fora() -> None:
    sorteio = random.Random(102)
    for primeiro in "789":
        for _ in range(500):
            corpo = primeiro + "".join(sorteio.choice("0123456789") for _ in range(14))
            texto = com_digito_verificador(corpo) + "".join(
                sorteio.choice("0123456789") for _ in range(sorteio.randint(1, 7))
            )
            assert not contem_cartao(texto), texto


def test_forma_do_cartao_nao_muda_com_a_deteccao_colada() -> None:
    """``parece_numero_de_cartao`` (campo estruturado no cassete) continua exigindo o PAN exato."""
    assert not parece_numero_de_cartao(VISA_TESTE + "123")
    assert not parece_numero_de_cartao(VISA_TESTE + "1230")
    assert parece_numero_de_cartao(VISA_TESTE)


def test_redacao_colada_continua_so_para_texto_livre() -> None:
    """O exemplo de payload redige só o campo de texto; ids e telefone seguem intactos."""
    payload = dict(exemplos.PAYLOAD_DO_PROVEDOR)
    payload["text"] = f"meu cartão {VISA_TESTE}{_cvv_que_vaza()}"
    # Id numérico de 19 dígitos cujo prefixo de 16 tem forma de cartão: em texto livre seria
    # redigido; como campo estruturado, passa intacto.
    payload["order_id"] = com_digito_verificador("4" + "0" * 14) + "123"
    assert contem_cartao(payload["order_id"])
    redigido = exemplos.redigir_payload(payload)
    assert redigido["text"] == f"meu cartão {MARCADOR_CARTAO}"
    assert redigido["order_id"] == payload["order_id"]
    assert {k: v for k, v in redigido.items() if k != "text"} == {
        k: v for k, v in payload.items() if k != "text"
    }
    assert "13 a 19" in (achar_cartoes.__doc__ or "")
    assert "texto livre" in (achar_cartoes.__doc__ or "")


def referencia_com_colados(grupos: list[str], separador: str) -> list[tuple[int, int]]:
    """Força bruta da regra da ADR-103: janelas da v1 mais toda sequência colada de 14 a 23 dígitos
    que tenha prefixo de 13 a 19 com forma de cartão. ``separador`` é visível (não cola grupos)."""
    inicios = []
    posicao = 0
    for grupo in grupos:
        inicios.append(posicao)
        posicao += len(grupo) + len(separador)
    janelas = [
        (inicios[i], inicios[j] + len(grupos[j]))
        for i in range(len(grupos))
        for j in range(i, len(grupos))
        if parece_numero_de_cartao("".join(grupos[i : j + 1]))
    ]
    janelas += [
        (inicios[i], inicios[i] + len(g))
        for i, g in enumerate(grupos)
        if 14 <= len(g) <= 23 and any(parece_numero_de_cartao(g[:p]) for p in range(13, 20))
    ]
    return unir(janelas)


def unir(janelas: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """União das janelas que se sobrepõem, em ordem."""
    unidas: list[tuple[int, int]] = []
    for inicio, fim in sorted(janelas):
        if unidas and inicio < unidas[-1][1]:
            unidas[-1] = (unidas[-1][0], max(fim, unidas[-1][1]))
        else:
            unidas.append((inicio, fim))
    return unidas


def _grupos_com_colados(sorteio: random.Random) -> list[str]:
    """Grupos curtos e longos (até 25 dígitos) em volta de um PAN de bandeira, às vezes colado."""
    faixa = sorteio.choice(FAIXAS_DE_BANDEIRA)
    pan = pan_da_faixa(faixa, sorteio.choice(sorted(faixa.comprimentos)), sorteio)
    antes = "".join(sorteio.choice("0123456789") for _ in range(sorteio.randint(0, 3)))
    depois = "".join(sorteio.choice("0123456789") for _ in range(sorteio.randint(0, 6)))
    fluxo = antes + pan + depois
    grupos = []
    posicao = 0
    while posicao < len(fluxo):
        tamanho = sorteio.choice((1, 2, 3, 4, 4, 6, 14, 16, 19, 20, 23, 25))
        grupos.append(fluxo[posicao : posicao + tamanho])
        posicao += tamanho
    return grupos


SEPARADORES_DO_FUZZ = (" ", "-", ".", "/", "_", "  ", " - ", "\u00a0", "\n", "\u2212", "\u2800")


@pytest.mark.parametrize("semente", range(6))
def test_busca_colada_concorda_com_a_forca_bruta(semente: int) -> None:
    sorteio = random.Random(116_000 + semente)
    for _ in range(400):
        grupos = _grupos_com_colados(sorteio)
        separador = sorteio.choice(SEPARADORES_DO_FUZZ)
        texto = separador.join(grupos)
        esperado = unir(
            referencia_com_colados(grupos, separador) + janelas_da_forma_impressa(texto)
        )
        assert [(a.inicio, a.fim) for a in achar_cartoes(texto)] == esperado, repr(texto)


@pytest.mark.parametrize("semente", range(6))
def test_nenhum_trecho_que_a_v1_redigia_deixa_de_ser_redigido(semente: int) -> None:
    """Superconjunto: toda janela da regra anterior (força bruta da v1, conferida contra ela por
    ``test_busca_concorda_com_a_forca_bruta``) está dentro de um achado da regra nova, com os
    separadores suportados e grupos colados."""
    sorteio = random.Random(216_000 + semente)
    for _ in range(400):
        grupos = _grupos_com_colados(sorteio)
        separador = sorteio.choice(SEPARADORES_DO_FUZZ)
        texto = separador.join(grupos)
        achados = achar_cartoes(texto)
        for inicio, fim in referencia_por_forca_bruta(grupos, separador):
            assert cobre(achados, inicio, fim), repr(texto)


# --- Forma visual do cartão impresso (ADR-111, issue #116) ------------------------------------


# Referência independente da implementação: anda caractere a caractere a partir de cada posição, com
# Luhn e bandeira refeitos aqui. Só a tabela de faixas é a mesma (dado publicado, com guarda próprio
# em ``BANDEIRAS_ATIVAS``).
INVISIVEIS_DO_TESTE = "\u200b\u2060\u00ad\ufeff\ufe0f"
COMUNS_DO_TESTE = " \t\r\n\x85\u2028\u00a0\u202f\u3000-./_\u2010\u2013\u2212\u3164\u115f\u2800"


def cartao_pela_referencia(digitos: str) -> bool:
    """Luhn somado dígito a dígito e bandeira procurada faixa por faixa."""
    soma = 0
    for distancia, caractere in enumerate(reversed(digitos)):
        valor = int(caractere) * (1 + distancia % 2)
        soma += valor // 10 + valor % 10
    return (
        soma % 10 == 0
        and len(set(digitos)) > 1
        and any(
            len(digitos) in faixa.comprimentos
            and int(faixa.inicio) <= int(digitos[: len(faixa.inicio)]) <= int(faixa.fim)
            for faixa in FAIXAS_DE_BANDEIRA
        )
    )


def _sem_invisiveis(trecho: list[str]) -> str:
    return "".join(c for c in trecho if c not in INVISIVEIS_DO_TESTE)


def janelas_da_forma_impressa(texto: str) -> list[tuple[int, int]]:
    """Trechos na forma do cartão impresso, com o que estiver colado antes e depois dos grupos.

    Lê o texto duas vezes: sem os invisíveis (que não separam) e com eles (dois números que só um
    invisível separa continuam sendo dois números)."""
    todos = list(enumerate(texto))
    visiveis = [(i, c) for i, c in todos if c not in INVISIVEIS_DO_TESTE]
    leituras = [visiveis] if len(visiveis) == len(todos) else [visiveis, todos]
    return [janela for leitura in leituras for janela in _formas_impressas(leitura)]


def _formas_impressas(leitura: list[tuple[int, str]]) -> list[tuple[int, int]]:
    letras = [c for _, c in leitura]
    e_digito = [c.isdecimal() for c in letras]
    janelas = []
    for comeco in range(len(letras)):
        for forma in ([4, 4, 4, 4], [4, 6, 5], [4, 6, 4]):
            posicao, digitos, separadores, separados = comeco, "", [], True
            for tamanho in forma:
                if digitos:
                    antes = posicao
                    while posicao < len(letras) and not e_digito[posicao]:
                        posicao += 1
                    separados = separados and posicao > antes
                    separadores.append(_sem_invisiveis(letras[antes:posicao]))
                if not all((e_digito[posicao : posicao + tamanho] + [False] * tamanho)[:tamanho]):
                    break
                digitos += "".join(str(int(c)) for c in letras[posicao : posicao + tamanho])
                posicao += tamanho
            else:
                inicio, fim = comeco, posicao
                while inicio > 0 and e_digito[inicio - 1]:
                    inicio -= 1
                while fim < len(letras) and e_digito[fim]:
                    fim += 1
                iguais = len(set(separadores)) == 1 and len(separadores[0]) <= 6
                comuns = all(len(s) <= 3 and set(s) <= set(COMUNS_DO_TESTE) for s in separadores)
                if (
                    separados
                    and (iguais or comuns)
                    and _colado_antes_vale(letras, inicio, comeco - inicio)
                    and fim - posicao <= 10
                    and cartao_pela_referencia(digitos)
                ):
                    janelas.append((leitura[inicio][0], leitura[fim - 1][0] + 1))
    return janelas


def _colado_antes_vale(letras: list[str], inicio: int, quantos: int) -> bool:
    """CVV (3, 4), validade (4, 6), os dois (7 a 10); ou o ano de ``12/27`` (2), com CVV (5)."""
    if quantos in (2, 5):
        vao = list(itertools.takewhile(lambda c: not c.isdecimal(), letras[:inicio][::-1]))
        mes = list(itertools.takewhile(str.isdecimal, letras[: inicio - len(vao)][::-1]))
        return _sem_invisiveis(vao) in ("/", "-", ".") and len(mes) in (1, 2)
    return quantos in (0, 3, 4, 6, 7, 8, 9, 10)


GRUPOS_IMPRESSOS = {14: (4, 6, 4), 15: (4, 6, 5), 16: (4, 4, 4, 4)}


def impresso(numero: str, separador: str = " ") -> str:
    """Número nos grupos do cartão impresso (4-6-4, 4-6-5 ou 4-4-4-4, pelo tamanho)."""
    partes, resto = [], numero
    for tamanho in GRUPOS_IMPRESSOS[len(numero)]:
        partes.append(resto[:tamanho])
        resto = resto[tamanho:]
    return separador.join(partes)


def digitos_sorteados(sorteio: random.Random, quantos: int) -> str:
    return "".join(sorteio.choice("0123456789") for _ in range(quantos))


def dados_do_cartao(sorteio: random.Random) -> list[str]:
    """CVV de 3 e 4 dígitos, validade ``MMAA`` e ``MMAAAA`` e os dois juntos, nas duas ordens."""
    cvv = digitos_sorteados(sorteio, 3)
    mes, ano = f"{sorteio.randint(1, 12):02d}", str(sorteio.randint(26, 39))
    return [
        cvv,
        cvv + "7",
        mes + ano,
        mes + "20" + ano,
        mes + ano + cvv,
        cvv + mes + ano,
        mes + ano + cvv + "7",
        mes + "20" + ano + cvv,
        mes + "20" + ano + cvv + "7",
    ]


# Mesmo separador repetido, de um a seis caracteres, fora dos que já juntavam grupos.
SEPARADORES_REPETIDOS = {
    "vírgula": ",",
    "vírgula e espaço": ", ",
    "dois-pontos": ":",
    "ponto e vírgula": ";",
    "asterisco": "*",
    "mais": "+",
    "aspas": "'",
    "barra vertical": " | ",
    "letra": "x",
    "quatro espaços": " " * 4,
    "seis espaços": " " * 6,
    "espaço e CRLF": " \r\n ",
    "linha em branco": "\r\n\r\n",
    "HTML": "<br>",
    "HTML de seis": "<br />",
    "entidade HTML": "&nbsp;",
    "array JSON": '", "',
    "citação de e-mail": "\n> ",
    "asterisco com invisível": "*\u200b",
    "seis visíveis e um invisível": "***\u2060***",
}


@pytest.mark.parametrize(
    "separador", SEPARADORES_REPETIDOS.values(), ids=SEPARADORES_REPETIDOS.keys()
)
@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_separador_repetido_nao_esconde_o_cartao(numero: str, separador: str) -> None:
    sorteio = random.Random(f"{numero}{separador}")
    cartao = impresso(numero, separador)
    for texto in [cartao] + [cartao + d for d in dados_do_cartao(sorteio)]:
        assert redigir_cartoes(f"a [{texto}] b") == f"a [{MARCADOR_CARTAO}] b", repr(texto)
    for dado in dados_do_cartao(sorteio):
        assert redigir_cartoes(f"a [{dado}{cartao}] b") == f"a [{MARCADOR_CARTAO}] b", dado


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_cartao_impresso_com_todo_cvv_colado_sai_inteiro(numero: str) -> None:
    """Os mil CVVs, depois do último grupo e antes do primeiro (antes vazavam em cerca de 95%)."""
    cartao = impresso(numero)
    for cvv in range(1000):
        for texto in (f"{cartao}{cvv:03d}", f"{cvv:03d}{cartao}"):
            assert redigir_cartoes(f"cartão {texto} ok") == f"cartão {MARCADOR_CARTAO} ok", texto


@pytest.mark.parametrize(
    ("bandeira", "prefixo", "comprimentos"),
    BANDEIRAS_ATIVAS,
    ids=[f"{b}-{p}" for b, p, _ in BANDEIRAS_ATIVAS],
)
def test_bandeira_ativa_com_cvv_validade_e_separador_repetido(
    bandeira: str, prefixo: str, comprimentos: tuple[int, ...]
) -> None:
    """Toda bandeira da lista independente: número inteiro com CVV e validade colados (qualquer
    comprimento, até 23 dígitos) e, de 14 a 16, os grupos impressos com cada forma de colar."""
    sorteio = random.Random(f"visual-{bandeira}{prefixo}")
    for comprimento in comprimentos:
        pan = com_digito_verificador(
            prefixo + digitos_sorteados(sorteio, comprimento - len(prefixo) - 1)
        )
        dados = dados_do_cartao(sorteio)
        textos = [pan + dado for dado in dados if len(pan + dado) <= 23]
        assert textos, "toda bandeira tem ao menos o CVV colado"
        if comprimento in GRUPOS_IMPRESSOS:
            for separador in (" ", "-", ".", "\n", " - ", *SEPARADORES_REPETIDOS.values()):
                cartao = impresso(pan, separador)
                dado = sorteio.choice(dados)
                textos += [cartao, cartao + dado, dado + cartao]
        for texto in textos:
            assert redigir_cartoes(f"x {texto} y") == f"x {MARCADOR_CARTAO} y", repr(texto)


def test_validade_com_barra_colada_aos_grupos() -> None:
    """``12/27`` colado: o mês gruda no último grupo ou o ano gruda no primeiro."""
    for numero in PANS_DE_TESTE_PUBLICADOS:
        cartao = impresso(numero)
        assert redigir_cartoes(f"a {cartao}12/27 b") == f"a {MARCADOR_CARTAO}/27 b"
        assert redigir_cartoes(f"a {cartao}12312/27 b") == f"a {MARCADOR_CARTAO}/27 b"
        assert redigir_cartoes(f"a {cartao}12/27123 b") == f"a {MARCADOR_CARTAO}/27123 b"
        for mes, ano in (("12/", "27"), ("1/", "27"), ("12-", "27"), ("12/", "2027")):
            for cvv in ("", "123"):
                texto = f"a {mes}{ano}{cvv}{cartao} b"
                assert cobre(achar_cartoes(texto), 2 + len(mes), len(texto) - 2), texto


def test_separadores_comuns_diferentes_com_cvv_colado() -> None:
    """Os separadores comuns não precisam ser iguais entre si, nem com dado colado."""
    for separadores in ((" ", "-", "."), ("\n", " ", " - "), ("/", "\u00a0", "\u2013")):
        grupos = impresso(VISA_TESTE).split(" ")
        cartao = "".join(g + s for g, s in zip(grupos, (*separadores, ""), strict=True))
        assert redigir_cartoes(f"a {cartao}123 b") == f"a {MARCADOR_CARTAO} b", repr(cartao)
        assert redigir_cartoes(f"a 1227{cartao} b") == f"a {MARCADOR_CARTAO} b", repr(cartao)


def test_forma_impressa_em_largura_total_e_com_invisivel_no_grupo() -> None:
    cvv = _cvv_que_vaza()
    largura_total = str.maketrans("0123456789", "０１２３４５６７８９")
    for texto in (
        (impresso(VISA_TESTE, "*") + cvv).translate(largura_total),
        "\u200b".join(impresso(VISA_TESTE, "*") + cvv),
        "\u2060".join(impresso(AMEX_TESTE) + cvv),
    ):
        assert redigir_cartoes(f"a {texto} b") == f"a {MARCADOR_CARTAO} b", repr(texto)


def test_luhn_e_bandeira_continuam_exigidos_na_forma_impressa() -> None:
    for grupos in (
        VISA_TESTE[:-1] + "2",  # Luhn inválido
        com_digito_verificador("9792" + "1" * 11),  # primeiro dígito 7 a 9 (ADR-102)
        com_digito_verificador("2100" + "3" * 11),  # prefixo fora da tabela
        "4" * 16,  # todos iguais
        com_digito_verificador("55" + "1" * 12),  # Mastercard não tem 15
    ):
        for separador in (" ", "*", ", ", "<br>"):
            cartao = impresso(grupos, separador)
            assert redigir_cartoes(f"x {cartao} y") == f"x {cartao} y"
            # Com CVV colado, o acaso pode formar outro cartão com parte dos dígitos, nunca este.
            assert not cobre(achar_cartoes(f"x {cartao}000 y"), 2, 2 + len(cartao) + 3), cartao


# Limites aceitos pela pessoa que orienta o projeto (ADR-111): estes casos continuam passando, não
# bloqueiam entrega e não viram issue. O teste documenta o comportamento.
LIMITES_ACEITOS = {
    "dividido por palavras": f"{VISA_TESTE[:8]} e depois {VISA_TESTE[8:]}",
    "grupos divididos por uma palavra": f"{impresso(VISA_TESTE)[:9]} e {impresso(VISA_TESTE)[10:]}",
    "uma palavra entre os grupos": impresso(VISA_TESTE, " ponto "),
    "dois cartões colados": VISA_TESTE + MASTERCARD_TESTE,
    "CVV colado antes do número inteiro": "123" + VISA_TESTE,
    "validade colada antes do número inteiro": "1227" + VISA_TESTE,
}


@pytest.mark.parametrize("texto", LIMITES_ACEITOS.values(), ids=LIMITES_ACEITOS.keys())
def test_limites_aceitos_continuam_passando(texto: str) -> None:
    assert redigir_cartoes(texto) == texto
    limites = _doc_do_modulo().split("Limites aceitos")[1]
    for trecho in ("dividido por palavras", "dois cartões colados", "antes do número inteiro"):
        assert trecho in limites


def test_limite_aceito_lista_de_quatro_precos_com_virgula() -> None:
    """Falso positivo aceito (ADR-111): poucas listas de quatro preços (4,4% com valor uniforme)."""
    sorteio = random.Random(111)
    total = 20_000
    redigidas = 0
    for _ in range(total):
        precos = ", ".join(str(sorteio.randint(1000, 9999)) for _ in range(4))
        redigido = redigir_cartoes(f"preços {precos} reais")
        assert redigido in (f"preços {precos} reais", f"preços {MARCADOR_CARTAO} reais")
        redigidas += redigido != f"preços {precos} reais"
    assert 0.03 < redigidas / total < 0.055
    assert "quatro preços" in _doc_do_modulo()


def _textos_legitimos(sorteio: random.Random) -> dict[str, str]:
    """Um exemplo sorteado de cada formato comum que nunca pode virar marcador."""

    def n(quantos: int) -> str:
        return digitos_sorteados(sorteio, quantos)

    fixo = f"{sorteio.randint(2, 5)}{n(3)}-{n(4)}"
    celular = f"9{n(4)}-{n(4)}"
    hora = f"{sorteio.randint(0, 23):02d}:{sorteio.randint(0, 59):02d}"
    data = f"{sorteio.randint(1, 28):02d}/{sorteio.randint(1, 12):02d}/20{sorteio.randint(20, 39)}"
    return {
        "EAN": f"produto 789{n(10)}, 789{n(10)} e 789{n(10)}",
        "CPF": f"CPF {n(3)}.{n(3)}.{n(3)}-{n(2)}, {n(11)}",
        "CNPJ com máscara": f"CNPJ {n(2)}.{n(3)}.{n(3)}/{n(4)}-{n(2)}, matriz",
        "telefone": f"+55 11 {celular} ou (11) {fixo}, 5511{n(9)}",
        "telefones em lista": f"{fixo}, {fixo}, {celular}, {celular}",
        "celular e fixo": f"{celular} / {fixo}",
        "valores": f"R$ 1.{n(3)},{n(2)}, R$ {n(2)},{n(2)} e R$ {n(4)},{n(2)}; {n(4)},{n(2)}",
        "três preços": f"{n(4)}, {n(4)}, {n(4)}",
        "horários": f"{hora}, {hora}, {hora}, {hora} às {hora}:00",
        "datas": f"{data}, {data} {hora}, 2026-12-{sorteio.randint(10, 31)}T{hora}:00Z",
        "CEP": f"CEP {n(5)}-{n(3)}, {n(5)}-{n(3)}, {n(8)}",
        "anos": ", ".join(str(ano) for ano in range(2015, 2041)),
        "dimensões": f"{n(4)}x{n(4)}x{n(4)}",
        "ids de 6 com vírgula": ", ".join(n(6) for _ in range(8)),
        "ids de 5 com vírgula": ", ".join(n(5) for _ in range(8)),
    }


def test_textos_legitimos_comuns_ficam_intactos() -> None:
    sorteio = random.Random(1111)
    for _ in range(1500):
        for nome, texto in _textos_legitimos(sorteio).items():
            assert redigir_cartoes(texto) == texto, (nome, texto)


def test_uuid_quase_sempre_fica_intacto() -> None:
    """UUID tem grupos de 4 entre um de 8 e um de 12: a forma visual não pode subir o 0,1%."""
    sorteio = random.Random(4)
    redigidos = 0
    for _ in range(20_000):
        texto = f"id {uuid.UUID(int=sorteio.getrandbits(128), version=4)}"
        redigidos += redigir_cartoes(texto) != texto
    assert redigidos / 20_000 < 0.0025


SEPARADORES_DO_FUZZ_VISUAL = (
    *(" ", " ", "-", ".", "/", "\n", " - ", "\u00a0", "\u2212", ". "),
    *("*", ", ", ",", ":", "x", "<br>", "    ", '", "', "\r\n\r\n", "<br />", " e ", "*******"),
    *("\u200b", "*\u200b", "\u2060 "),
)


def _texto_com_forma_visual(sorteio: random.Random) -> str:
    """PAN nos grupos impressos ou em grupos quaisquer, com dado colado, vizinhos e separadores
    repetidos, misturados ou trocados no meio."""
    faixa = sorteio.choice(FAIXAS_DE_BANDEIRA)
    pan = pan_da_faixa(faixa, sorteio.choice(sorted(faixa.comprimentos)), sorteio)
    antes = digitos_sorteados(sorteio, sorteio.choice((0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 10, 11)))
    depois = digitos_sorteados(sorteio, sorteio.choice((0, 0, 0, 1, 2, 3, 4, 7, 8, 10, 11)))
    if len(pan) in GRUPOS_IMPRESSOS and sorteio.random() < 0.8:
        grupos = impresso(pan).split(" ")
    else:
        grupos = agrupado(pan, " ", sorteio.choice((4, 4, 5, 19))).split(" ")
    grupos[0] = antes + grupos[0]
    grupos[-1] += depois
    if sorteio.random() < 0.3:
        grupos.insert(0, digitos_sorteados(sorteio, sorteio.choice((1, 2, 4, 6))))
    if sorteio.random() < 0.3:
        grupos.append(digitos_sorteados(sorteio, sorteio.choice((2, 3, 4, 6))))
    repetido = sorteio.choice(SEPARADORES_DO_FUZZ_VISUAL)
    troca = sorteio.choice((0.0, 0.0, 0.3, 1.0))
    texto = grupos[0]
    for grupo in grupos[1:]:
        outro = sorteio.choice(SEPARADORES_DO_FUZZ_VISUAL)
        texto += (outro if sorteio.random() < troca else repetido) + grupo
    return sorteio.choice(("", "cartão ", "R$ 10,")) + texto + sorteio.choice(("", " ok", "."))


def referencia_do_texto(texto: str) -> list[tuple[int, int]]:
    """As três regras lidas do texto cru, de novo com os achados encobertos até não achar mais nada:
    é o que garante que redigir outra vez não muda o texto."""
    achados: list[tuple[int, int]] = []
    while novos := _uma_leitura_do_texto(texto):
        achados += novos
        for inicio, fim in novos:
            texto = texto[:inicio] + "~" * (fim - inicio) + texto[fim:]
    return unir(achados)


def dentro_de_e2e(texto: str, inicio: int) -> bool:
    """O número que começa em ``inicio`` é o de um E2E do Pix completo: ``E`` ou ``D``, 8 dígitos,
    data e hora que existem, 11 alfanuméricos ASCII, e nem letra nem dígito dos lados."""
    letra, corpo = texto[max(inicio - 1, 0) : inicio], texto[inicio : inicio + 31]
    vizinhos = texto[max(inicio - 2, 0) : max(inicio - 1, 0)] + texto[inicio + 31 : inicio + 32]
    if letra not in ("E", "D") or any(c.isalnum() for c in vizinhos):
        return False
    if len(corpo) != 31 or not (corpo.isascii() and corpo.isalnum() and corpo[:20].isdecimal()):
        return False
    ano, mes, dia, hora, minuto = (int(corpo[a:b]) for a, b in itertools.pairwise(range(10, 21, 2)))
    dias = [31, 29 if ano % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return (
        corpo[8:10] == "20"
        and 1 <= mes <= 12
        and 1 <= dia <= dias[mes - 1]
        and hora <= 23
        and minuto <= 59
    )


_TODOS = "123456789"
DDDS_QUE_EXISTEM = frozenset(
    dezena + unidade
    for dezena, unidades in zip(
        _TODOS,
        (_TODOS, "12478", "1234578", _TODOS, "1345", _TODOS, "134579", _TODOS, _TODOS),
        strict=True,
    )
    for unidade in unidades
)
# Tudo o que pode vir antes do número: ``+55`` e DDD, com o caractere que segue o DDD.
_ATE_O_DDD = {
    ddi + abre + ddd + fecha: fecha
    for ddi in ("", "55", "55 ", "+55", "+55 ")
    for ddd in DDDS_QUE_EXISTEM
    for abre, fecha in (("(", ")"), ("(", ") "), ("", " "), ("", "-"))
}


def _mascara(trecho: str) -> str:
    return "".join("N" if c in "0123456789" else c for c in trecho)


def _sem_ddd(trecho: str) -> list[tuple[str, str]]:
    """O que separa o DDD do número, e o número; vazio se o trecho não começa por DDD que existe."""
    prefixos = [trecho[:n] for n in range(3, 10) if trecho[:n] in _ATE_O_DDD]
    return [(_ATE_O_DDD[prefixo], trecho[len(prefixo) :]) for prefixo in prefixos]


def _e_linha_de_cadastro(linha: str) -> bool:
    if _mascara(linha) in ("NNN.NNN.NNN-NN", "NNNNN-NNN", "NN.NNN-NNN"):
        return True
    if _mascara(linha) == "NNNNN-NNNN" and linha[0] == "9":
        return True
    fixo = ("NNNN-NNNN", "NNNN NNNN")
    celular = {nove + resto for nove in ("N", "N ") for resto in fixo}
    return any(
        _mascara(numero) in fixo or (_mascara(numero) in celular and numero[0] == "9")
        for _, numero in _sem_ddd(linha)
    )


def _e_cadastro_na_linha(trecho: str) -> bool:
    return _mascara(trecho) == "NNN.NNN.NNN-NN" or any(
        depois_do_ddd != "-" and _mascara(numero) == "NNNNN-NNNN" and numero[0] == "9"
        for depois_do_ddd, numero in _sem_ddd(trecho)
    )


def campos_de_cadastro_da_referencia(texto: str) -> list[tuple[int, int]]:
    """CPF, telefone e CEP com pontuação (ADR-114), pela máscara e sem expressão regular: linha a
    linha e, para CPF e celular com DDD, a partir de cada começo de palavra."""
    campos = []
    comeco = 0
    for i, caractere in enumerate(texto + "\n"):
        if caractere in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029":
            linha = texto[comeco:i]
            if _e_linha_de_cadastro(linha.strip()):
                inicio = comeco + len(linha) - len(linha.lstrip())
                campos.append((inicio, inicio + len(linha.strip())))
            comeco = i + 1
        if i > 0 and not texto[i - 1].isspace():
            continue
        for fim in range(i + 13, min(i + 20, len(texto)) + 1):
            depois = texto[fim : fim + 1]
            if (depois in ("", ",", ";") or depois.isspace()) and _e_cadastro_na_linha(
                texto[i:fim]
            ):
                campos.append((i, fim))
    return unir(campos)


def _uma_leitura_do_texto(texto: str) -> list[tuple[int, int]]:
    """Janelas da C0.17, sequência colada (ADR-103), forma impressa (ADR-111) e campo de cadastro
    (ADR-114). Não usa nada de ``contracts.privacidade`` além da tabela de faixas."""
    campos = campos_de_cadastro_da_referencia(texto)

    def corta(janela: tuple[int, int], campo: tuple[int, int]) -> bool:
        return janela[0] < campo[1] and campo[0] < janela[1]

    grupos: list[tuple[int, int]] = []
    for i, caractere in enumerate(texto):
        if caractere.isdecimal():
            if grupos and grupos[-1][1] == i:
                grupos[-1] = (grupos[-1][0], i + 1)
            else:
                grupos.append((i, i + 1))
    juntam, colam = [], []
    for (_, fim), (inicio, _) in itertools.pairwise(grupos):
        visiveis = _sem_invisiveis(list(texto[fim:inicio]))
        juntam.append(len(visiveis) <= 3 and all(c in COMUNS_DO_TESTE for c in visiveis))
        colam.append(not visiveis)
    janelas = janelas_da_forma_impressa(texto)
    for i in range(len(grupos)):
        digitos = ""
        for j in range(i, len(grupos)):
            if j > i and not juntam[j - 1]:
                break
            digitos += texto[slice(*grupos[j])]
            janela = (grupos[i][0], grupos[j][1])
            if (
                13 <= len(digitos) <= 19
                and not any(corta(janela, campo) for campo in campos)
                and cartao_pela_referencia(digitos)
            ):
                janelas.append(janela)
        j = i
        while j < len(colam) and colam[j]:
            j += 1
        # A sequência inteira colada por invisíveis (só do começo dela) e cada trecho sozinho.
        inteira = [] if i and colam[i - 1] else [(i, j)]
        for primeiro, ultimo in [*inteira, (i, i)]:
            digitos = "".join(texto[slice(*g)] for g in grupos[primeiro : ultimo + 1])
            if (
                14 <= len(digitos) <= 23
                and any(
                    cartao_pela_referencia(digitos[:p])
                    for p in range(13, min(len(digitos), 19) + 1)
                )
                and not dentro_de_e2e(texto, grupos[primeiro][0])
            ):
                janelas.append((grupos[primeiro][0], grupos[ultimo][1]))
    # O campo que uma janela corta sai inteiro.
    return unir(janelas + [c for c in campos if any(corta(janela, c) for janela in janelas)])


@pytest.mark.parametrize("semente", range(6))
def test_forma_visual_concorda_com_a_referencia_independente(semente: int) -> None:
    """Fuzz diferencial: o achado é exatamente a união das regras refeitas do zero; do que a versão
    anterior achava, só se perde a janela de grupos que atravessa um campo de cadastro (ADR-114)."""
    sorteio = random.Random(111_000 + semente)
    achou = 0
    for _ in range(1500):
        texto = _texto_com_forma_visual(sorteio)
        esperado = referencia_do_texto(texto)
        assert [(a.inicio, a.fim) for a in achar_cartoes(texto)] == esperado, repr(texto)
        redigido = redigir_cartoes(texto)
        assert redigir_cartoes(redigido) == redigido, repr(texto)
        achou += bool(janelas_da_forma_impressa(texto))
    assert achou > 300  # o gerador exercita a regra nova de verdade


@pytest.mark.parametrize("semente", range(4))
def test_redigir_de_novo_nao_muda_cadeia_longa_com_invisiveis(semente: int) -> None:
    """Cadeia de 24 dígitos ou mais cortada por invisíveis: a janela achada no meio deixa um resto
    mais curto, que sozinho teria forma de cartão. Ele sai na primeira redação, não na segunda."""
    sorteio = random.Random(222_000 + semente)
    restos = 0
    for _ in range(4000):
        cadeia = digitos_sorteados(sorteio, sorteio.randint(0, 6))
        for _ in range(2):
            faixa = sorteio.choice(FAIXAS_DE_BANDEIRA)
            cadeia += pan_da_faixa(faixa, sorteio.choice(sorted(faixa.comprimentos)), sorteio)
            cadeia += sorteio.choice(("", "\u200b")) + digitos_sorteados(sorteio, 3)
        texto = "x " + agrupado(cadeia, "\u200b", sorteio.choice((4, 16, 19))) + " y"
        redigido = redigir_cartoes(texto)
        assert redigir_cartoes(redigido) == redigido, repr(texto)
        restos += redigido.count(MARCADOR_CARTAO) > 1
    assert restos > 100


def test_dois_cartoes_separados_so_por_invisivel_saem_os_dois() -> None:
    """Invisível não separa os grupos de um cartão, mas dois números que ele separa são lidos também
    um a um: o limite "dois cartões colados" (ADR-111) é só o de dígitos sem nada no meio."""
    colados = ("", "123", "1227", "1227123")
    for invisivel in ("\u200b", "\u2060\ufeff", "\u200b" * 7):
        for sep_a, sep_b in itertools.product(("", " ", "|", "    ", "<br>"), repeat=2):
            for dado_a, dado_b in itertools.product(colados, repeat=2):
                for a, b in ((VISA_TESTE, AMEX_TESTE), (AMEX_TESTE, MASTERCARD_TESTE)):
                    um, outro = impresso(a, sep_a) + dado_a, impresso(b, sep_b) + dado_b
                    redigido = redigir_cartoes(f"x {um}{invisivel}{outro} y")
                    assert not any(c.isdecimal() for c in redigido), (um, outro)
                    assert redigir_cartoes(redigido) == redigido


def test_cartao_com_cvv_seguido_de_invisivel_e_outro_numero_sai() -> None:
    """Cartão com CVV colado, um invisível e um telefone somam mais de 23 dígitos, mas o cartão é um
    trecho à parte; o telefone fica."""
    telefone = "55" + "11" + "900000000"
    for numero in PANS_DE_TESTE_PUBLICADOS:
        for cartao in (numero + "1227", impresso(numero) + "1227", impresso(numero, "*") + "1227"):
            assert redigir_cartoes(f"x {cartao}\u200b{telefone} y") == (
                f"x {MARCADOR_CARTAO}\u200b{telefone} y"
            ), cartao


# --- Identificador de transação do Pix (E2E): não é cartão -------------------------------------


ALFANUMERICOS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Códigos de instituição (ISPB) com e sem prefixo de bandeira; nenhum identifica cliente.
ISPBS = ("60701190", "60746948", "18236120", "31872495", "10573521", "00000000", "90400888")


def e2e_do_pix(sorteio: random.Random, ispb: str, letra: str = "E") -> str:
    data = (
        f"20{sorteio.randint(24, 39)}{sorteio.randint(1, 12):02d}{sorteio.randint(1, 28):02d}"
        f"{sorteio.randint(0, 23):02d}{sorteio.randint(0, 59):02d}"
    )
    return letra + ispb + data + "".join(sorteio.choices(ALFANUMERICOS, k=11))


@pytest.mark.parametrize("letra", ["E", "D"])
@pytest.mark.parametrize("ispb", [*ISPBS, "sorteado"])
def test_e2e_do_pix_fica_intacto(ispb: str, letra: str) -> None:
    """Sem a exceção, até metade dos E2E de alguns códigos saía como cartão (sequência colada)."""
    sorteio = random.Random(f"{ispb}{letra}")
    teriam_saido = 0
    for _ in range(1000):
        codigo = digitos_sorteados(sorteio, 8) if ispb == "sorteado" else ispb
        e2e = e2e_do_pix(sorteio, codigo, letra)
        for texto in (e2e, f"ID da transação: {e2e}\nObrigado", f"({e2e}).", f"\u200b{e2e}\u200b"):
            assert redigir_cartoes(texto) == texto, texto
        teriam_saido += contem_cartao(e2e[1:])
    # O mesmo número sem a letra continua com a regra da sequência colada.
    assert teriam_saido > 0 or ispb in ("00000000", "90400888")


def e2e_com_forma_de_cartao(sorteio: random.Random) -> str:
    """E2E completo cujos primeiros 16 dígitos têm forma de cartão."""
    while True:
        e2e = e2e_do_pix(sorteio, "60701190")
        if parece_numero_de_cartao(e2e[1:17]) and e2e[21].isalpha():
            return e2e


def test_quase_e2e_com_forma_de_cartao_continua_redigido() -> None:
    """A exceção vale só para o E2E inteiro; qualquer desvio volta à regra da sequência colada."""
    sorteio = random.Random(32)
    for _ in range(50):
        e2e = e2e_com_forma_de_cartao(sorteio)
        assert redigir_cartoes(e2e) == e2e
        redigido = e2e[0] + MARCADOR_CARTAO + e2e[21:]
        for texto, esperado in (
            (e2e[:-1], redigido[:-1]),  # um caractere a menos
            (e2e + "a", redigido + "a"),  # um a mais
            (e2e + "é", redigido + "é"),
            ("x" + e2e, "x" + redigido),  # letra ou dígito antes
            ("7" + e2e, "7" + redigido),
            ("e" + e2e[1:], "e" + redigido[1:]),  # outra letra
            ("F" + e2e[1:], "F" + redigido[1:]),
            (e2e[:-1] + "-", redigido[:-1] + "-"),  # sufixo fora de alfanumérico
            (e2e[:-1] + "é", redigido[:-1] + "é"),
            (e2e[1:], redigido[1:]),  # sem a letra
        ):
            assert redigir_cartoes(texto) == esperado, texto


@pytest.mark.parametrize(
    "data",
    [
        "209913011230",
        "209900101230",
        "209902301230",
        "209912322359",
        "209912012460",
        "199912011230",
        "210012011230",
    ],
)
def test_e2e_com_data_que_nao_existe_continua_redigido(data: str) -> None:
    for ispb in range(60_000_000, 60_000_100):
        if parece_numero_de_cartao(f"{ispb}{data[:8]}"):
            assert contem_cartao(f"ID E{ispb}{data}abcdefghijk")
            break
    else:
        raise AssertionError("sempre existe um código que fecha o Luhn")


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_letra_colada_ao_cartao_com_validade_nao_vira_e2e(numero: str) -> None:
    for letra in "ED":
        for colado in ("1227", "1227123", "123"):
            for depois in (" ok", "", ".", " clienteteste"):
                texto = f"cartão {letra}{numero}{colado}{depois}"
                esperado = f"cartão {letra}{MARCADOR_CARTAO}{depois}"
                assert redigir_cartoes(texto) == esperado, texto


def test_e2e_cortado_por_outro_achado_perde_a_excecao_na_primeira_redacao() -> None:
    """Se o fim do E2E forma cartão com os grupos seguintes, o que sobra já não é um E2E completo:
    sai na primeira redação, para redigir de novo não mudar o texto."""
    sorteio = random.Random(33)
    for separador in (" ", "*", "<br>"):
        for _ in range(20):
            e2e = e2e_com_forma_de_cartao(sorteio)[:-5] + "z" + VISA_TESTE[:4]
            texto = e2e + separador + separador.join((VISA_TESTE[4:8],) * 3)
            redigido = redigir_cartoes(texto)
            assert redigido == f"E{MARCADOR_CARTAO}{e2e[21:-4]}{MARCADOR_CARTAO}", texto
            assert redigir_cartoes(redigido) == redigido


def test_e2e_cortado_so_na_releitura_tambem_sai_na_primeira_redacao() -> None:
    """O cartão em grupos corta uma cadeia de 24 dígitos; o resto dela, achado ao reler, entra no
    fim do E2E, e só uma segunda releitura vê o número que ficou sem a exceção."""
    sorteio = random.Random(34)
    invisivel = "\u200b"
    for _ in range(20):
        e2e = e2e_com_forma_de_cartao(sorteio)[:-11] + "z" + VISA_TESTE[:10]
        cadeia = e2e + invisivel + VISA_TESTE[10:] + "1227" + invisivel
        assert redigir_cartoes(e2e) == e2e
        redigido = redigir_cartoes(cadeia + agrupado(VISA_TESTE))
        assert redigido == f"E{MARCADOR_CARTAO}z{MARCADOR_CARTAO}{invisivel}{MARCADOR_CARTAO}"
        assert redigir_cartoes(redigido) == redigido


def _e2e_ou_quase(sorteio: random.Random) -> str:
    """E2E inteiro ou com um caractere tirado, posto ou trocado, para o fuzz."""
    e2e = e2e_do_pix(sorteio, sorteio.choice(ISPBS[:5]), sorteio.choice("ED"))
    posicao = sorteio.randrange(len(e2e))
    novo = sorteio.choice(ALFANUMERICOS + "\u200b ")
    return sorteio.choice(
        (
            e2e,
            e2e,
            e2e[:28] + VISA_TESTE[:4],
            e2e[:posicao] + e2e[posicao + 1 :],
            e2e[:posicao] + novo + e2e[posicao:],
            e2e[:posicao] + novo + e2e[posicao + 1 :],
        )
    )


def _pedaco_qualquer(sorteio: random.Random) -> str:
    """Número solto, separador repetido, palavra curta ou cartão, para juntar sem critério."""
    separadores = (*SEPARADORES_DO_FUZZ_VISUAL, "\u2060", "\u200b" * 7, "|", "\t", ";", "\u2013")
    escolha = sorteio.random()
    if escolha < 0.3:
        return digitos_sorteados(sorteio, sorteio.randint(1, 24))
    if escolha < 0.65:
        return sorteio.choice(separadores) * sorteio.randint(1, 4)
    if escolha < 0.75:
        return sorteio.choice(("cvv ", "x", "R$ ", "tel +55 ", "é "))
    if escolha < 0.82:
        return _e2e_ou_quase(sorteio)
    faixa = sorteio.choice(FAIXAS_DE_BANDEIRA)
    pan = pan_da_faixa(faixa, sorteio.choice(sorted(faixa.comprimentos)), sorteio)
    if len(pan) in GRUPOS_IMPRESSOS and sorteio.random() < 0.7:
        return impresso(pan, sorteio.choice(separadores))
    return pan


@pytest.mark.parametrize("semente", range(6))
def test_redigir_de_novo_nao_muda_texto_com_separadores_misturados(semente: int) -> None:
    """Fuzz de idempotência com separadores invisíveis, repetidos e mistos; de quebra, o achado é o
    da referência independente."""
    sorteio = random.Random(333_000 + semente)
    for _ in range(2500):
        texto = "".join(_pedaco_qualquer(sorteio) for _ in range(sorteio.randint(1, 7)))
        redigido = redigir_cartoes(texto)
        assert redigir_cartoes(redigido) == redigido, ascii(texto)
        achados = [(a.inicio, a.fim) for a in achar_cartoes(texto)]
        assert achados == referencia_do_texto(texto), ascii(texto)


# --- Campo estruturado fica fora da redação (revisão do PR #27, achado 1) --------------------


def wa_id_ficticio_com_luhn() -> str:
    """Telefone E.164 brasileiro fictício (13 dígitos, começa por 5) que passa no Luhn."""
    return com_digito_verificador("55" + "11" + "9" + "0000" + "000")


def test_telefone_estrangeiro_ainda_pode_parecer_cartao() -> None:
    """Com 13 dígitos e começando por 4 (Visa de 13), cerca de 1 em 10 passa: por isso a redação
    continua sem valer para campo de id, mesmo depois da tabela IIN."""
    telefone = com_digito_verificador("49" + "1" + "5" + "0000" + "0000")
    assert parece_numero_de_cartao(telefone)
    assert redigir_cartoes(telefone) == MARCADOR_CARTAO


def test_docstrings_restringem_a_redacao_a_texto_livre() -> None:
    for doc in (_doc_do_modulo(), redigir_cartoes.__doc__ or "", achar_cartoes.__doc__ or ""):
        assert "texto livre" in doc
        assert "wa_id" in doc
        assert "nunca" in doc.lower()
        assert "DDI 55" not in doc  # 13 dígitos começando por 55 nunca têm forma de cartão


def test_exemplo_de_payload_redige_so_o_texto_livre() -> None:
    payload = exemplos.PAYLOAD_DO_PROVEDOR
    redigido = exemplos.redigir_payload(payload)
    assert redigido == exemplos.PAYLOAD_REDIGIDO
    assert redigido["from"] == payload["from"]  # id intacto
    assert redigir_cartoes(payload["from"]) != payload["from"]  # o erro que o exemplo evita
    assert MARCADOR_CARTAO in redigido["text"]


def test_exemplo_de_wa_id_brasileiro_com_luhn_fica_intacto() -> None:
    wa_id = exemplos.WA_ID_BRASILEIRO_COM_LUHN
    assert wa_id.startswith("55") and len(wa_id) == 13 and passa_luhn(wa_id)
    assert redigir_cartoes(wa_id) == wa_id


def test_vizinho_que_forma_outro_cartao_sai_junto() -> None:
    """Caso sobreposto que ainda existe com a tabela: 4 dígitos 55xx + 12 do PAN = Mastercard."""
    texto, esperado = exemplos.BORDAS["vizinho sobreposto"]
    assert redigir_cartoes(texto) == esperado == MARCADOR_CARTAO
    [achado] = achar_cartoes(texto)
    assert (achado.inicio, achado.fim) == (0, len(texto))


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
    """CNPJ fictício na máscara oficial, 14 dígitos com Luhn válido começando por 36 (Diners)."""
    digitos = com_digito_verificador("36" + "0" * 11)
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
        "sete espaços " + agrupado(VISA_TESTE, " " * 7),  # colunas: passa de seis caracteres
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
    """Regra anterior à ADR-103 (a da C0.17): une todas as janelas válidas por
    ``parece_numero_de_cartao``, sem atalho nenhum."""
    inicios = []
    posicao = 0
    for grupo in grupos:
        inicios.append(posicao)
        posicao += len(grupo) + len(separador)
    return unir(
        [
            (inicios[i], inicios[j] + len(grupos[j]))
            for i in range(len(grupos))
            for j in range(i, len(grupos))
            if parece_numero_de_cartao("".join(grupos[i : j + 1]))
        ]
    )


@pytest.mark.parametrize("semente", range(5))
def test_busca_concorda_com_a_forca_bruta(semente: int) -> None:
    sorteio = random.Random(semente)
    for _ in range(400):
        grupos = [
            "".join(sorteio.choice("0123456789") for _ in range(sorteio.randint(1, 6)))
            for _ in range(sorteio.randint(1, 12))
        ]
        texto = " ".join(grupos)
        esperado = unir(referencia_por_forca_bruta(grupos, " ") + janelas_da_forma_impressa(texto))
        assert [(a.inicio, a.fim) for a in achar_cartoes(texto)] == esperado, texto


@pytest.mark.parametrize("semente", range(5))
def test_busca_concorda_com_a_forca_bruta_perto_de_cartoes(semente: int) -> None:
    """Grupos tirados de PANs de bandeira com ruído em volta: exercita a tabela nas janelas."""
    sorteio = random.Random(1000 + semente)
    for _ in range(300):
        faixa = sorteio.choice(FAIXAS_DE_BANDEIRA)
        pan = pan_da_faixa(faixa, sorteio.choice(sorted(faixa.comprimentos)), sorteio)
        ruido = "".join(sorteio.choice("0123456789") for _ in range(sorteio.randint(0, 8)))
        fluxo = ruido[: len(ruido) // 2] + pan + ruido[len(ruido) // 2 :]
        grupos = []
        posicao = 0
        while posicao < len(fluxo):
            tamanho = sorteio.randint(1, 6)
            grupos.append(fluxo[posicao : posicao + tamanho])
            posicao += tamanho
        texto = " ".join(grupos)
        esperado = unir(referencia_por_forca_bruta(grupos, " ") + janelas_da_forma_impressa(texto))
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
    "prefixos de bandeira": "6011 " * 40_000,
    "wa_id repetido": ("55" + "11" + "900000000 ") * 14_285 + "0" * 10,
    "invisível entre dígitos": "4\u200b" * 100_000,
    # ADR-103: sequências coladas de 14 a 23 dígitos testam até sete prefixos cada.
    "colados de 19 com prefixo": (VISA_TESTE + "123 ") * 10_000,
    "colados de 23 com prefixo": ("6011" + "1" * 19 + " ") * 8_333 + "0" * 8,
    "colados de 23 sem Luhn": ("4" + "1" * 22 + "-") * 8_333 + "0" * 8,
    "colados de 24": ("4" + "1" * 23 + " ") * 8_000,
    "colado com invisível": ("4" + "\u200b1" * 11 + " ") * 8_333 + "0" * 8,
    # ADR-111: forma visual com separador repetido e dígitos colados antes ou depois.
    "impresso com asterisco": "4111*" * 40_000,
    "impresso em JSON": '"4111", ' * 25_000,
    "impresso com seis separadores": "4111######" * 20_000,
    "impresso 4-6-5": "3782*822463*" * 16_666 + "0" * 8,
    "impresso com CVV colado": (agrupado(VISA_TESTE) + "123\n") * 8_695 + "0" * 15,
    "impresso com invisível": "4111*\u200b1111\u2060" * 18_181 + "0" * 9,
    "cadeia com invisível e cartão no meio": (
        "\u200b".join((VISA_TESTE, "1" * 9)) + "\u200b9\u200b8" * 5 + " "
    )
    * 4_255
    + "0" * 15,
    "asteriscos": "*" * 200_000,
    "dois dígitos longe um do outro": "4" + "\u200b" * 199_998 + "4",
    "E2E do Pix": ("E60701190" + "202612011230" + "abcdefg" + "4111 ") * 6_060 + "0" * 20,
    "E2E cortado por cartão": (
        ("E60701190" + "202612011230" + "abcdefg" + "4111 1111 1111 1111 ") * 4_166 + "0" * 32
    ),
    "misturado": "".join(random.Random(111).choices("41 -*,\u200b\n<é", k=200_000)),
    # ADR-114: campo de cadastro, inteiro ou quase, em milhares de linhas ou numa só.
    "linhas de CEP": "10005-123\n" * 20_000,
    "Amex que corta o CEP": "3782 822463\n10005-123\n\n\n" * 8_333 + "0" * 8,
    "celulares na mesma linha": ("11 9" + "0000-0000 ") * 14_285 + "0" * 10,
    "começo de telefone": "+55 (11) " * 22_222 + "00",
    "começo de CPF": "123.456.789-0" * 15_384 + "0" * 8,
    "recuo longo antes do CEP": (" " * 9_991 + "10005-123") * 20,
}


def _tempo_de_redacao(texto: str) -> float:
    melhor = float("inf")
    for _ in range(3):
        comeco = time.perf_counter()
        redigir_cartoes(texto)
        melhor = min(melhor, time.perf_counter() - comeco)
    return melhor


@pytest.mark.parametrize(
    "unidade",
    [
        VISA_TESTE + "123 ",
        "6011" + "1" * 19 + " ",
        "4\u200b",
        "4111 ",
        "4" + "\u200b1" * 11 + " ",
        "4111*",
        "3782*822463*",
        "4111\u200b*",
    ],
)
def test_custo_cresce_linear_com_o_texto(unidade: str) -> None:
    """Quadruplicar o texto custa perto de 4 vezes, não 16 (sem retrocesso nem janela quadrática).
    Limite folgado (10x) para não oscilar em máquina carregada; quadrático daria cerca de 16x."""
    pequeno = unidade * (50_000 // len(unidade))
    grande = unidade * (200_000 // len(unidade))
    assert _tempo_de_redacao(grande) < 10 * _tempo_de_redacao(pequeno) + 0.05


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


@pytest.mark.parametrize(
    "valor",
    [
        "abc" + chr(43) + "55 (11) 9" + "0000-0000",
        chr(43) + "55 (11) 9" + "0000-0000x",
        chr(43) + "55 (11) 9" + "0000-0000/",
        chr(43) + "55 (11) 9" + "0000+0000",
        chr(43) + "55 (11) 9" + "0000-0000🧪",
        chr(43) + "55 (11) 9" + "0000\t0000",
        chr(43) + "55 (11) 9" + "0000–0000",
    ],
)
def test_telefone_com_letra_ou_simbolo_invalido_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido) as erro:
        normalizar_telefone(valor)
    assert valor not in str(erro.value)


def test_digitos_circundados_nao_colidem_com_telefone_ascii() -> None:
    telefone_ascii = chr(43) + "1 212 555 " + "0100"
    telefone_circundado = chr(43) + "①②①②⑤⑤⑤⓪①⓪⓪"
    assert normalizar_telefone(telefone_ascii) == "1" + "212" + "555" + "0100"
    with pytest.raises(IdentificadorInvalido) as erro:
        normalizar_telefone(telefone_circundado)
    assert telefone_circundado not in str(erro.value)


def test_digitos_superscritos_nao_colidem_com_telefone_ascii() -> None:
    telefone_ascii = chr(43) + "1 212 555 " + "0100"
    telefone_superscrito = chr(43) + "¹²¹²⁵⁵⁵⁰¹⁰⁰"
    assert normalizar_telefone(telefone_ascii) == "1" + "212" + "555" + "0100"
    with pytest.raises(IdentificadorInvalido) as erro:
        normalizar_telefone(telefone_superscrito)
    assert telefone_superscrito not in str(erro.value)


def test_telefone_aceita_espaco_de_compatibilidade_reduzido_por_nfkc() -> None:
    telefone = chr(43) + "55\u00a0(11) 9" + "0000-0000"
    assert normalizar_telefone(telefone) == "55" + "11" + "900000000"


SINAIS_DE_MAIS_DE_COMPATIBILIDADE = {
    "sobrescrito": "\u207a",
    "subscrito": "\u208a",
    "alternativo hebraico": "\ufb29",
    "pequeno": "\ufe62",
    "largura completa": "\uff0b",
}


def test_lista_de_sinais_de_mais_cobre_tudo_que_nfkc_dobra_para_mais() -> None:
    import sys
    import unicodedata

    dobram_para_mais = {
        chr(ponto)
        for ponto in range(sys.maxunicode + 1)
        if chr(ponto) != "+" and "+" in unicodedata.normalize("NFKC", chr(ponto))
    }
    assert dobram_para_mais == set(SINAIS_DE_MAIS_DE_COMPATIBILIDADE.values())


@pytest.mark.parametrize(
    "sinal", SINAIS_DE_MAIS_DE_COMPATIBILIDADE.values(), ids=SINAIS_DE_MAIS_DE_COMPATIBILIDADE
)
@pytest.mark.parametrize("posicao", ["prefixo", "meio", "fim"])
def test_sinal_de_mais_de_compatibilidade_e_recusado_sem_eco(sinal: str, posicao: str) -> None:
    ascii_ = "1 212 555 " + "0100"
    valor = {
        "prefixo": sinal + ascii_,
        "meio": "1 212 555" + sinal + "0100",
        "fim": chr(43) + ascii_ + sinal,
    }[posicao]
    with pytest.raises(IdentificadorInvalido) as erro:
        normalizar_telefone(valor)
    assert valor not in str(erro.value)
    assert valor not in repr(erro.value)
    assert sinal not in str(erro.value)
    assert erro.value.__cause__ is None
    assert erro.value.__context__ is None
    assert all(sinal not in str(parte) and valor not in str(parte) for parte in erro.value.args)
    with pytest.raises(IdentificadorInvalido):
        indice_cego(FinalidadeDoIndice.TELEFONE, valor, chave=b"k" * 32)


def test_sinal_de_mais_ascii_continua_prefixo_internacional() -> None:
    assert normalizar_telefone(chr(43) + "1 212 555 " + "0100") == "1" + "212" + "555" + "0100"


@pytest.mark.parametrize(
    "separador",
    # Espaços que NFKC reduz a espaço ASCII e hífens que reduz a hífen ASCII.
    ["\u00a0", "\u2009", "\u202f", "\u3000", "\ufe63", "\uff0d"],
)
def test_separadores_de_compatibilidade_continuam_aceitos(separador: str) -> None:
    valor = chr(43) + "1" + separador + "212" + separador + "555" + separador + "0100"
    assert normalizar_telefone(valor) == "1" + "212" + "555" + "0100"


def test_parenteses_de_compatibilidade_continuam_aceitos() -> None:
    valor = chr(43) + "55 \uff0811\uff09 9" + "0000\ufe630000"
    assert normalizar_telefone(valor) == "55" + "11" + "900000000"


def test_digitos_unicode_com_sinal_de_mais_ascii_continuam_aceitos() -> None:
    largura_total = chr(43) + "１ ２１２ ５５５ " + "０１００"
    arabe_indico = chr(43) + "١ ٢١٢ ٥٥٥ " + "٠١٠٠"
    assert normalizar_telefone(largura_total) == "1" + "212" + "555" + "0100"
    assert normalizar_telefone(arabe_indico) == "1" + "212" + "555" + "0100"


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


def test_documento_aceita_so_separadores_documentados_e_invisiveis_permitidos() -> None:
    cnpj = "0" * 2 + "." + "0" * 3 + "." + "0" * 3 + "/" + "0" * 4 + "-" + "0" * 2
    assert normalizar_documento(cnpj) == "0" * 14
    assert normalizar_documento("0" * 2 + "\u200b" + cnpj[2:]) == "0" * 14


@pytest.mark.parametrize(
    "valor",
    [
        "x00000000000",
        "00000000000x",
        "00000000000@",
        "00000000000🧪",
        "00000000000\t",
        "00000000000–",
        "12ABC" + "34501DE35",
    ],
)
def test_documento_com_letra_ou_simbolo_invalido_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido) as erro:
        normalizar_documento(valor)
    assert valor not in str(erro.value)


LARGURA_TOTAL = str.maketrans("0123456789", "０１２３４５６７８９")
ARABE_INDICO = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


@pytest.mark.parametrize("tabela", [LARGURA_TOTAL, ARABE_INDICO], ids=["largura total", "árabe"])
def test_digitos_unicode_dao_o_mesmo_indice_do_ascii(tabela: dict[int, str]) -> None:
    telefone = telefone_ficticio()
    documento = "000.000." + "000-00"
    assert normalizar_telefone(telefone.translate(tabela)) == normalizar_telefone(telefone)
    assert normalizar_documento(documento.translate(tabela)) == "0" * 11
    assert indice_cego(
        FinalidadeDoIndice.TELEFONE, telefone.translate(tabela), chave=CHAVE_A
    ) == indice_cego(FinalidadeDoIndice.TELEFONE, telefone, chave=CHAVE_A)


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("+1 212 555 " + "0100", "1212555" + "0100"),
        ("+44 20 7946 " + "0000", "44207946" + "0000"),
        ("+55 " + telefone_ficticio(), "55" + "11" + "900000000"),
    ],
)
def test_mais_explicito_nunca_ganha_55(valor: str, esperado: str) -> None:
    assert normalizar_telefone(valor) == esperado


@pytest.mark.parametrize(
    "valor", ["(011) 9" + "0000-0000", "011 9" + "0000 0000", "(011) " + "3000-0000"]
)
def test_prefixo_de_tronco_zero_sai_do_formato_nacional(valor: str) -> None:
    sem_tronco = valor.replace("011", "11", 1)
    assert normalizar_telefone(valor) == normalizar_telefone(sem_tronco)
    assert normalizar_telefone(valor).startswith("55" + "11")


@pytest.mark.parametrize(
    "valor",
    [
        "Cliente.Teste@Example.COM.",  # ponto final do domínio
        "cliente.teste\u200b@example.com",  # largura zero
        "\ufeffcliente.teste@exam\u2060ple.com",  # BOM e word joiner
        "ｃｌｉｅｎｔｅ.ｔｅｓｔｅ@ｅｘａｍｐｌｅ.ｃｏｍ",  # largura total (NFKC)
        "CLIENTE.TESTE＠EXAMPLE.COM",  # arroba de largura total
    ],
)
def test_email_equivalente_normaliza_igual(valor: str) -> None:
    assert normalizar_email(valor) == "cliente.teste@example.com"


@pytest.mark.parametrize("valor", ["a@.", "a@example.com..", "\u200b@example.com"])
def test_email_que_esvazia_depois_de_normalizar_e_recusado(valor: str) -> None:
    with pytest.raises(IdentificadorInvalido):
        normalizar_email(valor)


def test_email_documenta_o_que_nao_normaliza() -> None:
    doc = normalizar_email.__doc__ or ""
    assert "não normaliza" in doc.lower() and "+etiqueta" in doc


def test_versao_alem_de_dois_bytes_levanta_value_error() -> None:
    assert indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=CHAVE_A, versao=65535)
    with pytest.raises(ValueError, match="versão"):
        indice_cego(FinalidadeDoIndice.EMAIL, "a@example.com", chave=CHAVE_A, versao=65536)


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
