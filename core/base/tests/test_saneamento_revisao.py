"""Correções da revisão de segurança do #115 (PR #154): B1, B2, N1, N2 e N3.

Dado sintético montado em partes (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import random
import re
import time

import pytest

from contracts.examples import saneamento as casos
from contracts.privacidade import contem_cartao
from core.base.api import TipoDado, sanear_texto
from core.base.tests import saneador_v1_congelado as anterior

SEGREDO = "[segredo]"
ORCAMENTO_SEGUNDOS = 1.0
# O preenchimento hangul entre dígitos é custo linear do contrato `achar_cartoes` (cerca de 1 s a
# 200 mil caracteres, mais em CI): mesmo orçamento de 3 s de `test_saneamento_novo_escopo.py`.
ORCAMENTO_DO_CARTAO_SEGUNDOS = 3.0

TELEFONE = "(11) " + "99999-" + "0000"
TELEFONE_SEM_PARENTESES = "11 " + "99999-" + "0000"
TELEFONE_FINAL = "(00) " + "94710-" + "6816"


# --- B1: o IPv6 não corta número que as regras numéricas esconderiam ----------------------------


@pytest.mark.parametrize(
    "texto",
    [
        TELEFONE + "::",
        TELEFONE_SEM_PARENTESES + ":a:b:c:d:e:f:1",
        casos.CPF_FORMATADO + TELEFONE_FINAL + "::",
        "::" + TELEFONE,
        ":a:b:" + TELEFONE + ":a:b:",
        casos.EMAIL + "::",
    ],
)
def test_ipv6_nao_corta_numero_nem_email_que_o_saneador_anterior_escondia(texto: str) -> None:
    assert sanear_texto(texto).texto == anterior.sanear_texto(texto).texto


def test_telefone_seguido_de_dois_pontos_duplos_sai_inteiro() -> None:
    assert sanear_texto(TELEFONE + "::").texto == "[telefone]::"


def test_cpf_seguido_de_ip_v6_mascara_os_dois() -> None:
    assert sanear_texto(casos.CPF_SEM_PONTUACAO + "::1").texto == "[cpf][ip]"


def test_ip_v6_depois_de_numero_curto_ainda_e_mascarado() -> None:
    assert sanear_texto("porta 12 2001:db8::1 ok").texto == "porta 12 [ip] ok"


def _planta(g: random.Random) -> str:
    def d(n: int) -> str:
        return "".join(g.choice("0123456789") for _ in range(n))

    modelos = [
        lambda: f"({d(2)}) 9{d(4)}-{d(4)}",
        lambda: f"{d(2)} 9{d(4)}-{d(4)}",
        lambda: f"+55 {d(2)} 9{d(4)} {d(4)}",
        lambda: f"{d(2)}9{d(8)}",
        lambda: f"{d(3)}.{d(3)}.{d(3)}-{d(2)}",
        lambda: "cliente" + d(g.randint(0, 3)) + "@example.com",
    ]
    return g.choice(modelos)()


CERCAS = ["::", ":a:b:", ":a:b:c:d:e:f:1", "a::", "::1", ":", "fe80::", ":0:0:", "-", "(", ")"]


def _digitos(texto: str) -> str:
    return "".join(c for c in texto if c.isdigit())


def test_telefone_cpf_e_email_cercados_de_dois_pontos_nao_vazam_mais_que_antes() -> None:
    gerador = random.Random(20261219)
    for _ in range(30_000):
        valor = _planta(gerador)
        texto = gerador.choice(CERCAS) + valor + gerador.choice(CERCAS)
        novo = sanear_texto(texto).texto
        velho = anterior.sanear_texto(texto).texto
        digitos = _digitos(valor)
        for k in range(len(digitos) - 5):
            janela = digitos[k : k + 6]
            assert janela not in _digitos(novo) or janela in _digitos(velho), (texto, novo, velho)
        if "@" in valor:
            assert "example" not in novo or "example" in velho, (texto, novo, velho)


# --- B2: JWT com custo linear -------------------------------------------------------------------


def _repetir(unidade: str, tamanho: int = 200_000) -> str:
    return (unidade * (tamanho // len(unidade) + 1))[:tamanho]


@pytest.mark.parametrize(
    "texto",
    [
        _repetir(u)
        for u in ("eyJ", "xeyJ", "eyJ-", "eyJ_", "eyJ1", "eyJa.", "eyJabcde.", "eyJabcde.abcde.")
    ],
)
def test_jwt_incompleto_repetido_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


def test_jwt_colado_a_palavra_nao_e_token() -> None:
    assert sanear_texto("xeyJTESTEABC.TESTEABC.TESTEABC").texto == "xeyJTESTEABC.TESTEABC.TESTEABC"


# Cada gatilho ou prefixo de regra nova, repetido sem o resto (não só padrão bem formado).
GATILHOS = [
    "sk-", "sk-ant-", "ghp_", "gho_", "AKIA", "ASIA", "xoxb-", "EAA", "APP_USR-", "AIza",
    "sk_live_", "pk_test_", "eyJ", "Bearer ", "bearer", "-----BEGIN ",
    "-----BEGIN " + "PRIVATE KEY-----", "-----END " + "PRIVATE KEY-----",
    "senha", "senha=", "senha:", "senha = ", 'senha="', "senha='",
    "senha=\\\"", "senha=\\\\\\\"", "token", "token_", "token-", "api_key", "api-key=", "secret=",
    "authorization", "authorization:", "authorization: Token ", "Authorization: Bearer ",
    "credencial=", "://", "https://", "http://a@", "https://a:b@", "www.", "WWW.", "?", "#",
    "@", "192.", "1.", "255.", "1.2.", "1.2.3.", "1.2.3.4", "::", ":", "a:", "::1", "1::",
    ":a:b:c:d:e:f:1", "ffff:", "::ffff:1.2.3.4", "%", "[", "]", "(", ")", "\\", '"', "'",
    "4111", "4111 ", "1 ", "1\u3164", "4111\u2800", "1\u0301", "1\u20e3", "4111\ufe58", "1::",
    "4111\u2800::", "11 99999-", "(11) ", "1:", "1,",
]  # fmt: skip


@pytest.mark.parametrize("gatilho", GATILHOS)
def test_gatilho_repetido_ate_200_mil_caracteres_termina_dentro_do_orcamento(gatilho: str) -> None:
    orcamento = ORCAMENTO_DO_CARTAO_SEGUNDOS if "\u3164" in gatilho else ORCAMENTO_SEGUNDOS
    for texto in (
        _repetir(gatilho),
        _repetir(gatilho + "a"),
        _repetir("x" + gatilho),
        gatilho + "a" * 200_000,
        "a" * 200_000 + gatilho,
    ):
        inicio = time.perf_counter()
        sanear_texto(texto)
        assert time.perf_counter() - inicio < orcamento, repr(gatilho)


# --- N1: credencial depois de Authorization com esquema qualquer --------------------------------

TOKEN_HEX = "9944b0" + "TESTE" * 4 + "ee4b"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (f"Authorization: Token {TOKEN_HEX}", f"Authorization: {SEGREDO}"),
        (f"Authorization: Bot {TOKEN_HEX}", f"Authorization: {SEGREDO}"),
        (f"Authorization: ApiKey {TOKEN_HEX}", f"Authorization: {SEGREDO}"),
        (f"authorization={TOKEN_HEX}", f"authorization={SEGREDO}"),
        (
            f"Authorization: Bearer {TOKEN_HEX} recusado",
            f"Authorization: Bearer {SEGREDO} recusado",
        ),
        (f"Authorization: Basic {TOKEN_HEX}", f"Authorization: Basic {SEGREDO}"),
        (f'{{"authorization": "Token {TOKEN_HEX}"}}', f'{{"authorization": "{SEGREDO}"}}'),
    ],
)
def test_authorization_mascara_esquema_e_credencial(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert TOKEN_HEX not in saneado.texto
    assert sanear_texto(saneado.texto).texto == saneado.texto


# --- N2: credencial de URL com `#` ou `?` -------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("postgresql://app:Abc#123@example.com/fizzit", "postgresql://example.com/fizzit"),
        (
            "postgresql://app:Abc?123@example.com/fizzit?x=1",
            "postgresql://example.com/fizzit",
        ),
        ("https://u:p#q@example.com", "https://example.com"),
        ("https://example.com/@usuario?x=1", "https://example.com/@usuario"),
    ],
)
def test_url_com_cerquilha_ou_interrogacao_na_senha_perde_a_credencial_inteira(
    texto: str, esperado: str
) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert saneado.achados.get(TipoDado.URL, 0) == 1


# --- N3: aspa escapada dentro do valor ----------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ('senha="\\"abcdef"', f'senha="{SEGREDO}"'),
        ('senha="ab\\"cd"', f'senha="{SEGREDO}"'),
        ('{"senha": "ab\\"cd", "x": 1}', f'{{"senha": "{SEGREDO}", "x": 1}}'),
        ('{\\"senha\\": \\"abcdef\\"}', f'{{\\"senha\\": \\"{SEGREDO}\\"}}'),
        (
            '{\\\\\\"senha\\\\\\": \\\\\\"abcdef\\\\\\"}',
            f'{{\\\\\\"senha\\\\\\": \\\\\\"{SEGREDO}\\\\\\"}}',
        ),
        ("{'token': 'ab\\'cd'}", f"{{'token': '{SEGREDO}'}}"),
    ],
)
def test_aspa_escapada_no_valor_nao_deixa_resto(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert "abcdef" not in saneado.texto and "cd" not in saneado.texto.replace("{", "")
    assert sanear_texto(saneado.texto).texto == saneado.texto


# --- R1: cartão que IP, segredo ou número vizinho cortariam --------------------------------------

PAN = casos.CARTAO_DE_TESTE
MARCAS = re.compile(r"\[[a-z]+\]")


def _cartao_em_grupos(tamanho: int, separador: str) -> str:
    return separador.join(PAN[i : i + tamanho] for i in range(0, len(PAN), tamanho))


def _digitos_visiveis(texto: str) -> str:
    return "".join(c for c in MARCAS.sub("", texto) if c.isdigit())


def _cartao_vazou(entrada: str, pan: str, saida: str) -> bool:
    visiveis = _digitos_visiveis(saida)
    return any(pan[k : k + 8] in visiveis for k in range(len(pan) - 7))


EXEMPLOS_DE_CARTAO_CORTADO = {
    "braille e dois-pontos no fim": _cartao_em_grupos(4, "\u2800") + "::",
    "combinante e ipv4 no fim": _cartao_em_grupos(2, "\u0301") + ".1.2.3",
    "ipv6 no começo": "::" + _cartao_em_grupos(3, "\u2800"),
    "numero colado no fim": _cartao_em_grupos(4, "\u2800") + "\u2800" + "9192.0.2.1",
    "travessao pequeno": _cartao_em_grupos(4, "\ufe58") + "::",
    "travessao duplo": "::" + _cartao_em_grupos(4, "\u2e3a") + "::1.2.3.4",
    "keycap": _cartao_em_grupos(4, "\u20e3") + "::1",
}


@pytest.mark.parametrize(
    "entrada", EXEMPLOS_DE_CARTAO_CORTADO.values(), ids=EXEMPLOS_DE_CARTAO_CORTADO
)
def test_cartao_que_ip_ou_numero_cortariam_sai_inteiro(entrada: str) -> None:
    assert contem_cartao(entrada)

    saneado = sanear_texto(entrada)

    assert not _cartao_vazou(entrada, PAN, saneado.texto), saneado.texto
    assert TipoDado.CARTAO in saneado.achados
    assert sanear_texto(saneado.texto).texto == saneado.texto


def test_cartao_sem_vizinho_continua_so_cartao() -> None:
    assert sanear_texto(_cartao_em_grupos(4, "\u2800")).texto == "[cartao]"


def test_cartao_que_as_regras_numericas_ja_escondiam_continua_como_numero() -> None:
    saneado = sanear_texto(casos.CARTAO_AGRUPADO + "::")

    assert saneado.texto.startswith("[numero]")
    assert TipoDado.CARTAO not in saneado.achados


def _luhn(prefixo: str) -> str:
    for digito in "0123456789":
        s = prefixo + digito
        invertido = s[::-1]
        soma = sum(int(c) for c in invertido[0::2]) + sum(
            (2 * int(c)) // 10 + (2 * int(c)) % 10 for c in invertido[1::2]
        )
        if soma % 10 == 0:
            return s
    raise AssertionError(prefixo)  # pragma: no cover


SEPARADORES_DE_CARTAO = [
    " ",
    "-",
    ".",
    "\u3164",
    "\u2800",
    "\u0301",
    "\ufe58",
    "\u00a0",
    "/",
    "_",
    "\u20e3",
]
VIZINHOS_DE_CARTAO = [
    "::", "::1", ":", "1.2.3", "192.0.2.1", ".1.2.3", "token=", 'senha="', "Authorization: Token ",
    "https://h.example.com/?", "www.", "a", "@", "x::ffff:", "[", "]", "eyJ", '\\"', "",
]  # fmt: skip


def test_fuzz_de_cartao_com_vizinhos_nunca_deixa_oito_digitos_visiveis() -> None:
    gerador = random.Random(5)
    com_cartao = 0
    for _ in range(30_000):
        pan = _luhn("4" + "".join(gerador.choice("0123456789") for _ in range(14)))
        tamanho = gerador.choice([1, 2, 3, 4, 5, 6])
        corpo = gerador.choice(SEPARADORES_DE_CARTAO).join(
            pan[i : i + tamanho] for i in range(0, 16, tamanho)
        )
        entrada = (
            gerador.choice(VIZINHOS_DE_CARTAO)
            + gerador.choice(VIZINHOS_DE_CARTAO)
            + corpo
            + gerador.choice(VIZINHOS_DE_CARTAO)
            + gerador.choice(VIZINHOS_DE_CARTAO)
        )
        if not contem_cartao(entrada):
            continue
        com_cartao += 1
        saida = sanear_texto(entrada).texto
        assert not _cartao_vazou(entrada, pan, saida), (entrada, saida)
    assert com_cartao > 15_000


# --- R2: IPv4 dentro de IPv6 com letra colada antes -----------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("addr::ffff:192.0.2.1", "addr::ffff:[ip]"),
        ("host::ffff:192.0.2.1", "host::ffff:[ip]"),
        ("x::ffff:192.0.2.1", "x::ffff:[ip]"),
        ("zab::192.0.2.1", "zab::[ip]"),
        ("_::ffff:192.0.2.1", "_::ffff:[ip]"),
        ("::ffff:192.0.2.1", "[ip]"),
        ("fe80::1:192.0.2.1", "[ip]"),
        ("2001:db8::192.0.2.1", "[ip]"),
        ("[::ffff:192.0.2.1]:443", "[[ip]]:443"),
        ("host:192.0.2.1", "host:[ip]"),
        ("1:2:3:4:5:6:7:8:9:192.0.2.1", "1:2:3:4:5:6:7:8:9:[ip]"),
    ],
)
def test_ipv4_dentro_de_ipv6_sempre_sai_mascarado(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert "192.0.2.1" not in saneado.texto
