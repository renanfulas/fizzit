"""Saneamento de dado pessoal em texto de conversa.

Telefone, e-mail, CPF e CNPJ são montados em tempo de execução: o repositório não guarda dado
pessoal nem fictício em formato real (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import random
import time

import pytest

from core.conversas.api import (
    TipoDado,
    cnpj_alfanumerico_valido,
    cnpj_valido,
    cpf_valido,
    sanear_texto,
)


def _verificador(digitos: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def montar_cpf(base: str = "390533447") -> str:
    d = [int(c) for c in base]
    d.append(_verificador(d, list(range(10, 1, -1))))
    d.append(_verificador(d, list(range(11, 1, -1))))
    return "".join(map(str, d))


def montar_cnpj(base: str = "112223330001") -> str:
    d = [int(c) for c in base]
    d.append(_verificador(d, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    d.append(_verificador(d, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    return "".join(map(str, d))


def formatar_cpf(c: str) -> str:
    return ".".join([c[:3], c[3:6], c[6:9]]) + "-" + c[9:]


def formatar_cnpj(c: str) -> str:
    return ".".join([c[:2], c[2:5], c[5:8]]) + "/" + c[8:12] + "-" + c[12:]


EMAIL = "".join(["cliente.teste", "@", "example", ".com"])
DDD, PREFIXO, FINAL = "1" * 2, "9" * 5, "8" * 4
TELEFONE_PURO = DDD + PREFIXO + FINAL
TELEFONES = [
    TELEFONE_PURO,
    f"+55{TELEFONE_PURO}",
    f"+55 {DDD} {PREFIXO}-{FINAL}",
    f"({DDD}) {PREFIXO}-{FINAL}",
    f"{DDD}.{PREFIXO}.{FINAL}",
    f"{PREFIXO}-{FINAL}",
]


def test_digitos_verificadores_montados_batem_com_o_validador() -> None:
    assert cpf_valido(montar_cpf()) and cpf_valido(formatar_cpf(montar_cpf()))
    assert cnpj_valido(montar_cnpj()) and cnpj_valido(formatar_cnpj(montar_cnpj()))
    cpf = montar_cpf()
    errado = cpf[:-1] + str((int(cpf[-1]) + 1) % 10)
    assert not cpf_valido(errado)
    assert not cpf_valido("1" * 11) and not cnpj_valido("0" * 14)
    assert not cpf_valido(cpf[:-1]) and not cnpj_valido(montar_cnpj()[:-1])


def test_email_e_mascarado_no_meio_da_frase() -> None:
    saneado = sanear_texto(f"meu email é {EMAIL}, pode escrever.")

    assert saneado.texto == "meu email é [email], pode escrever."
    assert saneado.achados == {TipoDado.EMAIL: 1}


@pytest.mark.parametrize("telefone", TELEFONES)
def test_telefone_em_varios_formatos_e_mascarado(telefone: str) -> None:
    saneado = sanear_texto(f"me liga no {telefone} depois das 18h")

    assert saneado.texto == "me liga no [telefone] depois das 18h"
    assert saneado.achados == {TipoDado.TELEFONE: 1}


def test_cpf_formatado_e_sem_pontuacao_e_mascarado() -> None:
    cpf = montar_cpf()
    saneado = sanear_texto(f"cpf {formatar_cpf(cpf)} ou {cpf}")

    assert saneado.texto == "cpf [cpf] ou [cpf]"
    assert saneado.achados == {TipoDado.CPF: 2}


def test_cnpj_formatado_e_sem_pontuacao_e_mascarado() -> None:
    cnpj = montar_cnpj()
    saneado = sanear_texto(f"cnpj {formatar_cnpj(cnpj)} ou {cnpj}")

    assert saneado.texto == "cnpj [cnpj] ou [cnpj]"
    assert saneado.achados == {TipoDado.CNPJ: 2}


def test_cpf_formatado_com_digito_errado_ainda_e_mascarado() -> None:
    cpf = montar_cpf()
    errado = cpf[:-1] + str((int(cpf[-1]) + 1) % 10)

    assert sanear_texto(formatar_cpf(errado)).texto == "[cpf]"


def test_onze_digitos_que_nao_sao_cpf_valido_viram_telefone() -> None:
    assert not cpf_valido(TELEFONE_PURO)
    assert sanear_texto(TELEFONE_PURO).achados == {TipoDado.TELEFONE: 1}


def test_varios_tipos_na_mesma_mensagem_e_contagem_sem_valores() -> None:
    cpf, cnpj = montar_cpf(), montar_cnpj()
    texto = f"{EMAIL} {formatar_cpf(cpf)} {formatar_cnpj(cnpj)} {TELEFONES[2]} e {TELEFONES[3]}"
    saneado = sanear_texto(texto)

    assert saneado.texto == "[email] [cpf] [cnpj] [telefone] e [telefone]"
    assert saneado.achados == {
        TipoDado.EMAIL: 1,
        TipoDado.CPF: 1,
        TipoDado.CNPJ: 1,
        TipoDado.TELEFONE: 2,
    }
    assert saneado.total == 5
    assert EMAIL not in repr(saneado) and cpf not in repr(saneado)


def test_numero_muito_longo_vira_marca_propria() -> None:
    saneado = sanear_texto("codigo " + "7" * 20)

    assert saneado.texto == "codigo [numero]"
    assert saneado.achados == {TipoDado.NUMERO_LONGO: 1}


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "quero 2 pizzas e 1 refrigerante",
        "pedido 1234 saiu às 19h30",
        "total R$ 45,90 em 3x",
        "o código é 1234567",
        "arroba @ sozinha e usuario@",
    ],
)
def test_texto_sem_dado_pessoal_passa_igual(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {} and saneado.total == 0


def test_sanear_e_idempotente() -> None:
    uma_vez = sanear_texto(f"{EMAIL} {TELEFONES[1]} {formatar_cpf(montar_cpf())}")
    duas_vezes = sanear_texto(uma_vez.texto)

    assert duas_vezes.texto == uma_vez.texto
    assert duas_vezes.total == 0


def test_entrada_enorme_termina_rapido() -> None:
    texto = ("1 " * 50_000) + "fim"
    assert sanear_texto(texto).texto.endswith("fim")


# M1: nenhuma regra pode ser quadrática no tamanho da entrada.
ORCAMENTO_SEGUNDOS = 1.0
_BASE64 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkrLz0="


@pytest.mark.parametrize(
    "texto",
    [
        "a" * 200_000,
        "1" * 200_000,
        (_BASE64 * 5_000)[:200_000],
        "a" * 20_000 + "@" + "b" * 20_000,
        ("a." * 100_000) + "@",
        ("a@" * 100_000),
        ("1-" * 100_000),
    ],
    ids=["letras", "digitos", "base64", "arroba-no-meio", "pontos", "arrobas", "digito-traco"],
)
def test_entrada_patologica_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


# M2: telefone colado em letra, `_` ou `+` não pode vazar.
@pytest.mark.parametrize(
    ("modelo", "esperado"),
    [
        ("me liga {t}kkkk", "me liga [telefone]kkkk"),
        ("{t}ok", "[telefone]ok"),
        ("whats{t}", "whats[telefone]"),
        ("número{t}", "número[telefone]"),
        ("nº{t}", "nº[telefone]"),
        ("_{t}", "_[telefone]"),
        ("{t}_", "[telefone]_"),
        ("ref{t}x", "ref[telefone]x"),
        ("tel+55{t}", "tel[telefone]"),
        ("++55{t}", "+[telefone]"),
        ("{d} {p}-{f}+{d} {p}-{f}", "[telefone]+[telefone]"),
    ],
)
def test_telefone_colado_em_letra_ou_simbolo_e_mascarado(modelo: str, esperado: str) -> None:
    texto = modelo.format(t=TELEFONE_PURO, d=DDD, p=PREFIXO, f=FINAL)
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert PREFIXO not in saneado.texto


# B1: separador raro ou invisível não impede a máscara.
@pytest.mark.parametrize(
    "separador",
    ["\u200b", "\u200c", "\u2060", "\ufeff", "\u2013", "\u2014", "\u00b7", ",", "*", "|"],
)
def test_separador_raro_ou_invisivel_nao_esconde_telefone(separador: str) -> None:
    texto = f"liga {DDD}{separador}{PREFIXO}{separador}{FINAL} hoje"
    saneado = sanear_texto(texto)

    assert saneado.texto == "liga [telefone] hoje"
    assert saneado.achados == {TipoDado.TELEFONE: 1}


def test_caractere_invisivel_no_meio_do_email_nao_o_esconde() -> None:
    texto = "cliente" + "\u200b" + ".teste@example" + "\u2060" + ".com"
    assert sanear_texto(texto).texto == "[email]"


# B2: e-mail com acento na parte local ou no domínio.
@pytest.mark.parametrize(
    "email",
    [
        "".join(["joão.silva", "@", "example", ".com"]),
        "".join(["cliente", "@", "padaria-são-josé", ".com.br"]),
        "".join(["ação", "@", "exemplo-ação", ".example"]),
    ],
)
def test_email_com_acento_e_mascarado_inteiro(email: str) -> None:
    saneado = sanear_texto(f"email: {email}.")

    assert saneado.texto == "email: [email]."
    assert saneado.achados == {TipoDado.EMAIL: 1}


# B3: ordem das regras e idempotência.
def test_cnpj_colado_em_email_nao_deixa_raiz_visivel() -> None:
    # Pontuação do CNPJ (`.`, `/`, `-`) é caractere de parte local: tudo vira um só e-mail.
    texto = formatar_cnpj(montar_cnpj()) + EMAIL
    saneado = sanear_texto(texto)

    assert saneado.texto == "[email]"
    assert saneado.achados == {TipoDado.EMAIL: 1}
    assert sanear_texto(f"{formatar_cnpj(montar_cnpj())} {EMAIL}").texto == "[cnpj] [email]"


def test_cpf_dentro_do_email_some_junto_com_o_email() -> None:
    texto = "joao" + montar_cpf() + "@example.com"
    assert sanear_texto(texto).texto == "[email]"


_ALFABETO = "0123456789" * 4 + "abcxyz\u00e3\u00e9@._-+/()| \t\n,*\u200b\u2013\u00b7"


def test_propriedade_sanear_duas_vezes_e_igual_a_sanear_uma_vez() -> None:
    gerador = random.Random(20261208)
    for _ in range(50_000):
        texto = "".join(gerador.choice(_ALFABETO) for _ in range(gerador.randint(0, 40)))
        uma_vez = sanear_texto(texto).texto
        assert sanear_texto(uma_vez).texto == uma_vez, repr(texto)


@pytest.mark.parametrize(
    "texto",
    [
        formatar_cnpj(montar_cnpj()) + EMAIL,
        montar_cpf() + "a@b" + ".cc",
        "1-" + TELEFONE_PURO + "@x" + ".io",
        DDD + "." + PREFIXO + "@" + FINAL + ".com",
        formatar_cpf(montar_cpf()) + "/" + FINAL + "-" + DDD,
        "+" + TELEFONE_PURO + "+" + TELEFONE_PURO,
        "a_" + TELEFONE_PURO + "_b@c" + ".de",
    ],
)
def test_casos_que_quebravam_a_idempotencia(texto: str) -> None:
    uma_vez = sanear_texto(texto).texto
    assert sanear_texto(uma_vez).texto == uma_vez
    assert PREFIXO not in uma_vez


# B6: dígito que não é decimal ASCII não derruba o validador.
@pytest.mark.parametrize("sufixo", ["\u00b2", "\u00b9", "\u2460", "\u0662"])
def test_validador_nao_levanta_com_digito_unicode(sufixo: str) -> None:
    # Caso do revisor: dígito a mais seguido de sobrescrito levantava ValueError.
    assert cpf_valido(montar_cpf() + "2" + sufixo) is False
    assert cnpj_valido(montar_cnpj() + "2" + sufixo) is False
    # Dígito que não é decimal é ignorado como pontuação; não derruba nada.
    assert isinstance(cpf_valido(montar_cpf() + sufixo), bool)
    assert isinstance(cnpj_valido(montar_cnpj() + sufixo), bool)
    assert montar_cpf() not in sanear_texto(montar_cpf() + sufixo).texto


# Item 1 do issue #20: CNPJ alfanumérico (formato em vigor). Montado em tempo de execução.
def montar_cnpj_alfa(raiz: str = "12ABC34501DE") -> str:
    v = [ord(c) - 48 for c in raiz]
    v.append(_verificador(v, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    v.append(_verificador(v, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    return raiz + str(v[12]) + str(v[13])


def _com_verificador_errado(valor: str) -> str:
    return valor[:-1] + str((int(valor[-1]) + 1) % 10)


def test_cnpj_alfanumerico_montado_bate_com_o_validador() -> None:
    puro = montar_cnpj_alfa()
    assert cnpj_alfanumerico_valido(puro)
    assert cnpj_alfanumerico_valido(formatar_cnpj(puro))
    assert cnpj_alfanumerico_valido(puro.lower())
    assert not cnpj_alfanumerico_valido(_com_verificador_errado(puro))
    assert not cnpj_alfanumerico_valido(puro[:-1])
    # com raiz numérica coincide com o validador do CNPJ numérico
    assert cnpj_alfanumerico_valido(montar_cnpj()) and cnpj_valido(montar_cnpj())


@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "ZZZZZZZZ0001", "ABCDEFGHIJKL"])
def test_cnpj_alfanumerico_na_mascara_canonica_e_mascarado(raiz: str) -> None:
    cnpj = formatar_cnpj(montar_cnpj_alfa(raiz))

    for valor in (cnpj, cnpj.lower()):
        saneado = sanear_texto(f"cnpj {valor}, ok")
        assert saneado.texto == "cnpj [cnpj], ok"
        assert saneado.achados == {TipoDado.CNPJ: 1}


def test_cnpj_alfanumerico_formatado_com_verificador_errado_passa() -> None:
    # Achado 2 da revisão do PR #26: pontuação sozinha não basta, o verificador tem de fechar.
    errado = _com_verificador_errado(formatar_cnpj(montar_cnpj_alfa()))

    assert sanear_texto(f"cnpj {errado}, ok").texto == f"cnpj {errado}, ok"


# Achado 2 da revisão do PR #26: palavra com hífen, barra ou ponto e dígitos não é CNPJ.
@pytest.mark.parametrize(
    "texto",
    [
        "ingredientes-12 frescos",
        "hamburguesas-10",
        "CAMISETAAZUL-01",
        "camisetaazul-01 tamanho M",
        "pedido ABCD12345678-90",
        "nota NF-e 1234ABCD5678-12",
        "ref ABC.DEF/GHIJKL-12",
        "lote AB.CDE.FGH/IJKL-34 ok",
    ],
)
def test_palavra_com_pontuacao_e_digitos_nao_vira_cnpj(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert TipoDado.CNPJ not in saneado.achados
    for palavra in ("ingredientes", "hamburguesas", "CAMISETAAZUL", "ABCD", "NF-e", "lote"):
        if palavra in texto:
            assert palavra in saneado.texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("ingredientes-12 frescos", "ingredientes-12 frescos"),
        ("hamburguesas-10", "hamburguesas-10"),
        ("CAMISETAAZUL-01", "CAMISETAAZUL-01"),
        ("nota NF-e 1234ABCD5678-12", "nota NF-e 1234ABCD5678-12"),
        ("datadenascimento-12/05/1990", "datadenascimento-[telefone]"),
        ("pedido#ABC123456789-01", "pedido#ABC[cpf]"),
        ("pedido ABCD12345678-90", "pedido ABCD[telefone]"),
    ],
)
def test_falsos_positivos_do_cnpj_alfanumerico(texto: str, esperado: str) -> None:
    assert sanear_texto(texto).texto == esperado


def test_data_colada_em_palavra_nao_fica_parcialmente_visivel() -> None:
    saneado = sanear_texto("datadenascimento-12/05/1990")

    assert "1990" not in saneado.texto and "05" not in saneado.texto


# Achado 3 da revisão do PR #26: dígitos colados depois do CNPJ não deixam a raiz visível.
def test_cnpj_alfanumerico_colado_a_digitos_seguintes() -> None:
    cnpj = formatar_cnpj(montar_cnpj_alfa())
    cpf = formatar_cpf(montar_cpf())

    assert sanear_texto(cnpj + TELEFONE_PURO).texto == "[cnpj][telefone]"
    assert sanear_texto(f"CNPJ {cnpj}{cpf}").texto == "CNPJ [cnpj][cpf]"
    assert sanear_texto(f"CNPJ {cnpj}{montar_cpf()}").texto == "CNPJ [cnpj][cpf]"
    assert sanear_texto("9" + cnpj).texto == "9[cnpj]"
    assert sanear_texto(cnpj + "7 fim").texto == "[cnpj]7 fim"


@pytest.mark.parametrize("separador", ["", " ", ".", "-"])
def test_cnpj_alfanumerico_depois_de_numero_nao_perde_a_raiz(separador: str) -> None:
    # O número engolia os dois primeiros caracteres do CNPJ e deixava o resto visível.
    cnpj = formatar_cnpj(montar_cnpj_alfa())
    saneado = sanear_texto(f"tel {TELEFONES[2]}{separador}{cnpj} fim")

    assert saneado.texto == f"tel [telefone]{separador}[cnpj] fim"
    assert "ABC" not in saneado.texto and PREFIXO not in saneado.texto


def test_candidato_colado_a_achado_mantem_a_idempotencia() -> None:
    # Na primeira passada a fronteira de dígito via o fim do achado; na segunda, a marca.
    errado = _com_verificador_errado(montar_cnpj_alfa("PAIWQZFYVY0V"))
    for texto in (
        montar_cpf() + montar_cnpj_alfa("R3JF7HGZIXQ2"),
        errado[:-2] + formatar_cnpj(montar_cnpj_alfa()),
        TELEFONE_PURO + montar_cnpj_alfa("ZZ9CD0KHV09V"),
    ):
        uma_vez = sanear_texto(texto).texto
        assert sanear_texto(uma_vez).texto == uma_vez, texto


def test_propriedade_idempotente_com_cnpj_alfanumerico_e_maiusculas() -> None:
    gerador = random.Random(20261209)
    pedacos = [
        formatar_cnpj(montar_cnpj_alfa()),
        montar_cnpj_alfa("AB1CD2EF3GH4"),
        formatar_cpf(montar_cpf()),
        TELEFONE_PURO,
        "@example.com",
        "hamburguesas-10",
    ]
    alfabeto = "0123456789" * 3 + "ABCDEFxyz./-@ "
    for _ in range(20_000):
        partes = [
            gerador.choice(pedacos)
            if gerador.random() < 0.3
            else "".join(gerador.choice(alfabeto) for _ in range(gerador.randint(0, 8)))
            for _ in range(gerador.randint(1, 6))
        ]
        texto = "".join(partes)
        uma_vez = sanear_texto(texto).texto
        assert sanear_texto(uma_vez).texto == uma_vez, repr(texto)


@pytest.mark.parametrize(
    "bloco",
    [
        "1 " * 6 + "{c}",
        "{c}123",
        "{c}",
        "12345678.{c}.",
        "A1" * 20 + "{c}",
        "x" * 70 + "{c}@example.com ",
    ],
)
def test_revarredura_do_cnpj_canonico_e_linear(bloco: str) -> None:
    texto = bloco.format(c=formatar_cnpj(montar_cnpj_alfa()))
    texto = (texto * (200_000 // len(texto) + 1))[:200_000]

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


def _com_espacos(cnpj: str) -> str:
    return " ".join([cnpj[:2], cnpj[2:5], cnpj[5:8], cnpj[8:12], cnpj[12:]])


def test_cnpj_alfanumerico_com_espacos_e_mascarado() -> None:
    # Item 4 do issue #28: grupos da máscara separados por um espaço, com letra, dígito na raiz e
    # verificador certo.
    for valor in (_com_espacos(montar_cnpj_alfa()), _com_espacos(montar_cnpj_alfa()).lower()):
        saneado = sanear_texto(f"cnpj {valor} ok")
        assert saneado.texto == "cnpj [cnpj] ok"
        assert saneado.achados == {TipoDado.CNPJ: 1}


@pytest.mark.parametrize(
    "texto",
    [
        _com_espacos(_com_verificador_errado(montar_cnpj_alfa())),
        # raiz sem dígito: frase de palavras curtas com dois dígitos no fim não vira CNPJ
        _com_espacos(montar_cnpj_alfa("ABCDEFGHIJKL")),
        "um bom dia hoje 12",
    ],
)
def test_cnpj_com_espacos_exige_digito_na_raiz_e_verificador(texto: str) -> None:
    assert sanear_texto(f"x {texto} y").texto == f"x {texto} y"


def test_cnpj_com_espacos_depois_de_telefone_nao_perde_a_raiz() -> None:
    cnpj = _com_espacos(montar_cnpj_alfa())
    saneado = sanear_texto(f"tel {TELEFONES[2]} {cnpj} fim")

    assert saneado.texto == "tel [telefone] [cnpj] fim"


# Achado 1 da revisão do PR #26: parte local longa com número ou documento no começo.
@pytest.mark.parametrize(
    "miolo",
    [
        TELEFONE_PURO,
        montar_cpf(),
        montar_cnpj(),
        montar_cnpj_alfa(),
        formatar_cnpj(montar_cnpj_alfa()).replace("/", "."),
    ],
    ids=["telefone", "cpf", "cnpj", "cnpj-alfa", "pontos"],
)
def test_parte_local_longa_com_documento_vira_um_so_email(miolo: str) -> None:
    texto = "escreva joao" + miolo + "x" * 60 + "@example.com agora"
    saneado = sanear_texto(texto)

    assert saneado.texto == "escreva [email] agora"
    assert saneado.achados == {TipoDado.EMAIL: 1}


def test_recuo_do_email_para_no_achado_anterior_que_nao_cabe_na_parte_local() -> None:
    telefone = TELEFONES[2]  # tem espaço: não é parte local
    saneado = sanear_texto(telefone + "x" * 70 + "@example.com")

    assert saneado.texto == "[telefone][email]"
    assert PREFIXO not in saneado.texto


def test_varios_emails_com_parte_local_longa_em_sequencia() -> None:
    bloco = "joao" + TELEFONE_PURO + "x" * 60 + "@example.com "
    saneado = sanear_texto(bloco * 3)

    assert saneado.texto == "[email] " * 3
    assert saneado.achados == {TipoDado.EMAIL: 3}


@pytest.mark.parametrize(
    "bloco",
    [
        "joao" + TELEFONE_PURO + "x" * 60 + "@example.com",
        "a" + TELEFONE_PURO + "@b.cc",
        TELEFONE_PURO + "a",
        "a1" + montar_cpf() + ".",
    ],
)
def test_parte_local_longa_repetida_em_200_mil_caracteres_e_linear(bloco: str) -> None:
    texto = (bloco * (200_000 // len(bloco) + 1))[:200_000]

    inicio = time.perf_counter()
    saneado = sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
    assert PREFIXO not in saneado.texto


def test_parte_local_de_200_mil_caracteres_com_telefone_no_inicio() -> None:
    texto = "joao" + TELEFONE_PURO + "x" * 200_000 + "@example.com"

    inicio = time.perf_counter()
    saneado = sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
    assert saneado.texto == "[email]"


# Achado 4 da revisão do PR #26: validador estrito.
def test_validador_alfanumerico_rejeita_iguais_e_pontuacao_estranha() -> None:
    cnpj = montar_cnpj_alfa()

    assert not cnpj_alfanumerico_valido("0" * 14)
    assert not cnpj_alfanumerico_valido(formatar_cnpj("0" * 14))
    for estranho in (" ", "_", "#", "é", "²", "٢"):
        assert not cnpj_alfanumerico_valido(cnpj[:6] + estranho + cnpj[6:])
    assert cnpj_alfanumerico_valido(formatar_cnpj(cnpj))
    assert not cnpj_alfanumerico_valido("É" + cnpj[1:])


@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "9ZZZZZZZZZZZ"])
def test_cnpj_alfanumerico_sem_pontuacao_com_verificador_certo_e_mascarado(raiz: str) -> None:
    for valor in (montar_cnpj_alfa(raiz), montar_cnpj_alfa(raiz).lower()):
        saneado = sanear_texto(f"doc {valor}.")
        assert saneado.texto == "doc [cnpj]."
        assert saneado.achados == {TipoDado.CNPJ: 1}


def test_cnpj_alfanumerico_sem_pontuacao_com_verificador_errado_passa() -> None:
    errado = _com_verificador_errado(montar_cnpj_alfa())

    assert sanear_texto(f"codigo {errado}").texto == f"codigo {errado}"


@pytest.mark.parametrize(
    "palavra",
    [
        "ABCDEFGHIJKLMN",
        "abcdefghijklmn",
        "ABCDEFGHIJKL12",
        # raiz sem dígito: mesmo com verificador que fecharia, sem pontuação não é mascarado
        montar_cnpj_alfa("ABCDEFGHIJKL"),
    ],
)
def test_palavra_de_catorze_letras_e_raiz_sem_digito_passam(palavra: str) -> None:
    assert sanear_texto(f"x {palavra} y").texto == f"x {palavra} y"


def test_cnpj_alfanumerico_canonico_colado_em_letra_e_mascarado() -> None:
    cnpj = formatar_cnpj(montar_cnpj_alfa())
    assert sanear_texto(f"cnpj{cnpj}").texto == "cnpj[cnpj]"
    assert sanear_texto(f"{cnpj}ok").texto == "[cnpj]ok"


ZW = chr(0x200B)  # espaço de largura zero, montado para não ficar invisível no fonte


# Revisão de segurança do PR #35 (decisão fail-closed): sem pontuação, a sequência alfanumérica
# inteira vira `[cnpj]` quando o CNPJ está colado a letra, a dígitos ou por caractere invisível.
@pytest.mark.parametrize(
    "modelo",
    [
        "cnpj{c}",
        "CNPJ{c}",
        "{c}ok",
        "{c}obrigado",
        "oi" + ZW + "{c}",
        "{c}" + ZW + "obrigado",
        "{c}1468857984010x",
        "{c}{c2}",
        "abc{c}def{c2}ghi",
    ],
)
@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AQ2BUBTBRHIX", "1A2B3C4D5E6F"])
def test_cnpj_sem_pontuacao_colado_a_letra_vira_uma_marca(modelo: str, raiz: str) -> None:
    cnpj, outro = montar_cnpj_alfa(raiz), montar_cnpj_alfa("AB1CD2EF3GH4")
    saneado = sanear_texto("x " + modelo.format(c=cnpj, c2=outro) + " y")

    assert saneado.texto == "x [cnpj] y"
    assert saneado.achados == {TipoDado.CNPJ: 1}


def test_cnpj_alfanumerico_rejeitado_volta_ao_telefone() -> None:
    texto = "AB" + TELEFONE_PURO + "1"
    assert not cnpj_alfanumerico_valido(texto)

    saneado = sanear_texto(texto)

    assert saneado.texto == "AB[telefone]"
    assert saneado.achados == {TipoDado.TELEFONE: 1}


def test_cnpj_alfanumerico_convive_com_as_outras_regras_e_e_idempotente() -> None:
    texto = " ".join(
        [formatar_cnpj(montar_cnpj_alfa()), montar_cnpj(), formatar_cpf(montar_cpf()), EMAIL]
    )
    saneado = sanear_texto(texto)

    assert saneado.texto == "[cnpj] [cnpj] [cpf] [email]"
    assert saneado.achados == {TipoDado.CNPJ: 2, TipoDado.CPF: 1, TipoDado.EMAIL: 1}
    assert sanear_texto(saneado.texto).texto == saneado.texto


def test_cnpj_alfanumerico_colado_a_email() -> None:
    cnpj = formatar_cnpj(montar_cnpj_alfa())

    assert sanear_texto(cnpj + "@example.com").texto == "[email]"
    # `/` é caractere de parte local (RFC 5322): o CNPJ colado vira parte do mesmo `[email]`.
    assert sanear_texto(cnpj + EMAIL).texto == "[email]"
    assert sanear_texto(f"{cnpj} {EMAIL}").texto == "[cnpj] [email]"


# Item 3 do issue #20: e-mail inteiro, mesmo com parte local acima de 64 caracteres.
@pytest.mark.parametrize(
    "local",
    ["a" * 65, "joao." * 30, "x" * 500, "1" * 65, "1" * 300, "ab" + "9" * 100, "a.b+c_d%e-" * 20],
    ids=["65", "pontos", "500", "65-digitos", "300-digitos", "letras-e-digitos", "misto"],
)
def test_email_com_parte_local_longa_e_mascarado_inteiro(local: str) -> None:
    saneado = sanear_texto(f"escreva para {local}@example.com agora")

    assert saneado.texto == "escreva para [email] agora"
    assert saneado.achados == {TipoDado.EMAIL: 1}


def test_email_longo_com_dominio_de_varios_rotulos() -> None:
    dominio = ".".join(["r" * 60] * 4 + ["com"])  # acima de 240 caracteres

    assert sanear_texto("x" * 80 + "@" + dominio).texto == "[email]"


def test_numero_colado_a_dominio_vira_email_e_nao_deixa_dominio() -> None:
    assert sanear_texto(TELEFONE_PURO + "@example.com").texto == "[email]"
    assert sanear_texto(f"{DDD} {PREFIXO} {FINAL}@example.com").texto == "[email]"


def test_email_longo_nao_estende_alem_do_achado_anterior() -> None:
    texto = f"{TELEFONE_PURO} {'a' * 100}@example.com"

    assert sanear_texto(texto).texto == "[telefone] [email]"


@pytest.mark.parametrize(
    "modelo", ["{x}@example.com", "{x}", "{x}@", "{x}@@{x}", "{x}.@example.com"]
)
@pytest.mark.parametrize("simbolo", ["a", "1", "a1.", "1-"])
def test_parte_local_enorme_termina_dentro_do_orcamento(modelo: str, simbolo: str) -> None:
    texto = modelo.format(x=(simbolo * 200_000)[:200_000])

    inicio = time.perf_counter()
    saneado = sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
    if modelo.endswith("@example.com"):
        assert "example" not in saneado.texto


def test_candidatos_rejeitados_em_sequencia_sao_lineares() -> None:
    texto = ("AB" + TELEFONE_PURO + "1 ") * 10_000 + "A1.B2C.3D4/E5F6-77 " * 5_000

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


# Item 6 do issue #20: parte local com apóstrofo e demais caracteres `atext` da RFC 5322.
@pytest.mark.parametrize(
    "local",
    ["o'hara", "d'ávila", "a!b#c$d%e&f'g*h+i/j=k?l^m_n`o{p|q}r~s-t", "x" * 70 + "'y"],
    ids=["apostrofo", "acento", "atext", "longa"],
)
def test_email_com_caracteres_atext_e_mascarado_inteiro(local: str) -> None:
    saneado = sanear_texto(f"email: {local}" + "@example.com, ok")

    assert saneado.texto == "email: [email], ok"
    assert saneado.achados == {TipoDado.EMAIL: 1}


def _sem_pontuacao(texto: str) -> str:
    for sep in "./- _":
        texto = texto.replace(sep, "")
    return texto.upper()


def _sem_pedaco(cnpj: str, saneado: str) -> bool:
    limpo = _sem_pontuacao(saneado)
    return not any(cnpj[i : i + 4].upper() in limpo for i in range(11))


# Item 1 do issue #28: CNPJ canônico colado depois do domínio de um e-mail ou de `@`.
@pytest.mark.parametrize(
    "modelo",
    [
        "contato@example.com{c}",
        "contato@example.com_{c}",
        "contato" + "@example.com.br{c}",
        "contato@{c}",
        "contato@example.com{c}7 fim",
    ],
)
@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "1A2B3C4D5E6F", "ABCDEFGHIJKL"])
def test_cnpj_canonico_depois_de_dominio_nao_deixa_pedaco(modelo: str, raiz: str) -> None:
    cnpj = montar_cnpj_alfa(raiz)
    saneado = sanear_texto("x " + modelo.format(c=formatar_cnpj(cnpj))).texto

    # Quando o começo do CNPJ não forma domínio (`contato@AB.1CD...`), não há e-mail: sobra
    # `contato@[cnpj]`, sem dado pessoal.
    assert saneado.startswith(("x [email]", "x contato@[cnpj]"))
    assert _sem_pedaco(cnpj, saneado), saneado
    assert sanear_texto(saneado).texto == saneado


@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "1A2B3C4D5E6F"])
def test_cnpj_sem_pontuacao_depois_de_dominio_nao_deixa_pedaco(raiz: str) -> None:
    cnpj = montar_cnpj_alfa(raiz)
    saneado = sanear_texto("x contato" + "@example.com" + cnpj + " fim").texto

    assert saneado in ("x [email] fim", "x [email][cnpj] fim")


# Item 2 do issue #28: CNPJ sem pontuação encostado num número.
@pytest.mark.parametrize(
    ("modelo", "esperado"),
    [
        ("{t}/{c}", "[telefone]/[cnpj]"),
        ("{t}_{c}", "[telefone]_[cnpj]"),
        # sem separador, telefone e CNPJ são uma só sequência alfanumérica: uma marca só
        ("{t}{c}", "[cnpj]"),
        ("{t}" + ZW + "{c}", "[cnpj]"),
        ("9{c}", "[cnpj]"),
        ("{c}7", "[cnpj]"),
        ("7{c}9", "[cnpj]"),
        ("{c}{t}", "[cnpj]"),
    ],
)
@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "1234567890AB"])
def test_cnpj_sem_pontuacao_encostado_em_numero_nao_deixa_pedaco(
    modelo: str, esperado: str, raiz: str
) -> None:
    cnpj = montar_cnpj_alfa(raiz)
    texto = modelo.format(t=TELEFONE_PURO, c=cnpj)
    saneado = sanear_texto(f"x {texto} y").texto

    assert saneado == f"x {esperado} y"
    assert sanear_texto(saneado).texto == saneado


def test_janela_aceita_por_acaso_dentro_do_telefone_nao_deixa_sobra() -> None:
    # Achado do fuzz: uma janela que começa dentro do telefone também fecha o verificador; cortar o
    # telefone ali deixava seis dígitos visíveis.
    cnpj = montar_cnpj_alfa("5P37WAZ64890")
    saneado = sanear_texto(f"x {TELEFONE_PURO}{cnpj} y").texto

    assert saneado == "x [cnpj] y"


# Revisão de segurança do PR #35, bloqueio: telefone com separador colado a CNPJ sem pontuação.
# O número era cortado no começo da sequência alfanumérica e a sobra (`(11) 98765-`, sete dígitos)
# ficava visível. A sobra agora mantém a marca do número, mesmo curta.
TELEFONE_FIXO = f"({DDD}) " + "3456" + "-" + "7890"
TELEFONES_COM_SEPARADOR = [
    f"({DDD}) {PREFIXO}-{FINAL}",
    f"{DDD} {PREFIXO}-{FINAL}",
    f"{DDD} {PREFIXO} {FINAL}",
    f"{PREFIXO}-{FINAL}",
    TELEFONE_FIXO,
    *TELEFONES,
]


def _sem_pedaco_de(valor: str, saneado: str) -> bool:
    """Nenhum trecho de 4 caracteres de `valor` (sem pontuação) aparece no texto saneado."""
    compacto = _sem_pontuacao(valor).replace("(", "").replace(")", "").replace("+", "")
    limpo = _sem_pontuacao(saneado).replace("(", "").replace(")", "").replace("+", "")
    return not any(compacto[i : i + 4] in limpo for i in range(len(compacto) - 3))


@pytest.mark.parametrize("telefone", TELEFONES_COM_SEPARADOR)
@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AB1CD2EF3GH4", "1234567890AB"])
def test_telefone_com_separador_colado_a_cnpj_nao_deixa_digito(telefone: str, raiz: str) -> None:
    cnpj = montar_cnpj_alfa(raiz)
    saneado = sanear_texto(f"tel {telefone}{cnpj} fim").texto

    assert _sem_pedaco_de(telefone, saneado), saneado
    assert _sem_pedaco(cnpj, saneado), saneado
    assert not any(c.isdigit() for c in saneado), saneado
    assert sanear_texto(saneado).texto == saneado


def test_cpf_colado_a_cnpj_sem_pontuacao_nao_deixa_digito() -> None:
    # Caso do revisor: id, espaço invisível, CPF formatado e CNPJ sem pontuação colados.
    cpf = formatar_cpf(montar_cpf())
    for raiz in ("V3IVG2EJA82T", "12ABC34501DE"):
        texto = "cnpj da1hhsu6qv0f48" + ZW + cpf + montar_cnpj_alfa(raiz)
        saneado = sanear_texto(texto).texto

        assert _sem_pedaco_de(cpf, saneado), saneado
        assert sanear_texto(saneado).texto == saneado


# Item 3 do issue #28, revisto pela decisão fail-closed: id técnico com trecho que fecha some
# inteiro, sem sobra parcial (`[cnpj]f4da7`); id técnico vai em atributo estruturado (ADR-85).
@pytest.mark.parametrize(
    "ident",
    [
        "a" + montar_cnpj_alfa(),
        montar_cnpj_alfa() + "f",
        "bd" + montar_cnpj_alfa("370E2EB6B108"),
    ],
)
def test_id_tecnico_com_trecho_de_cnpj_some_inteiro(ident: str) -> None:
    assert sanear_texto(f"trace {ident} fim").texto == "trace [cnpj] fim"


def test_trecho_que_fecha_no_meio_de_hash_nao_vira_cnpj() -> None:
    # Letras e dígitos misturados dos dois lados: não é CNPJ colado a palavra nem a número.
    ident = "e3b0c442" + montar_cnpj_alfa("98FC1C149AFB") + "f4c8996fb924"

    assert sanear_texto(f"trace {ident} fim").texto == f"trace {ident} fim"


def test_hash_hexadecimal_com_cnpj_nunca_fica_pela_metade() -> None:
    gerador = random.Random(20261210)
    for _ in range(5_000):
        ident = "".join(gerador.choice("0123456789abcdef") for _ in range(40))
        saneado = sanear_texto(f"trace {ident} fim")
        if TipoDado.CNPJ in saneado.achados:
            assert saneado.texto == "trace [cnpj] fim", ident


def test_propriedade_cnpj_alfanumerico_nao_vaza_colado_a_numero_ou_email() -> None:
    gerador = random.Random(20261211)
    alfabeto = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    modelos = [
        "{t}/{c}",
        "{t}_{c}",
        "{t}{c}",
        "{t}" + ZW + "{c}",
        "{t}{k}",
        "{t} {e}",
        "{p}{c}",
        "{p}{k}",
        "{q}{c}",
        "9{c}",
        "{c}7",
        "{c}obrigado",
        "oi" + ZW + "{c}",
        "contato@example.com{k}",
        "contato@example.com_{k}",
        "contato@{k}",
        "contato@example.com{c}",
    ]
    cpf, cpf_puro = formatar_cpf(montar_cpf()), montar_cpf()
    for _ in range(4_000):
        raiz = "".join(gerador.choice(alfabeto) for _ in range(12))
        if raiz.isdigit() or raiz.isalpha():
            continue
        cnpj = montar_cnpj_alfa(raiz)
        telefone = gerador.choice(TELEFONES_COM_SEPARADOR)
        texto = gerador.choice(modelos).format(
            t=telefone,
            c=cnpj,
            k=formatar_cnpj(cnpj),
            e=_com_espacos(cnpj),
            p=cpf,
            q=cpf_puro,
        )
        saneado = sanear_texto(f"x {texto} y").texto
        assert _sem_pedaco(cnpj, saneado), (texto, saneado)
        if "{t}" in texto or telefone in texto:
            assert _sem_pedaco_de(telefone, saneado), (texto, saneado)
        if cpf in texto or cpf_puro in texto:
            assert _sem_pedaco_de(cpf, saneado), (texto, saneado)
        assert sanear_texto(saneado).texto == saneado, texto


# Revisão de segurança do PR #35, baixa: `@dominio` colado depois de um e-mail entra na marca.
def test_dominio_colado_depois_de_email_estende_a_marca() -> None:
    texto = "cnpjzcy" + "@example.com.zyy" + "@mail.example.org9 fim"

    assert sanear_texto(texto).texto == "[email]9 fim"


# A1 da segunda revisão do PR #35: a avaliação repetida da mesma sequência era quadrática.
@pytest.mark.parametrize(
    "bloco", ["{c}x1A11111111", "{c}x111111111", "A{c}x1" + "9" * 8, "{c}1x", "x1{c}"]
)
def test_sequencia_longa_com_numeros_dentro_e_linear(bloco: str) -> None:
    texto = "z" + bloco.format(c=montar_cnpj_alfa()) * 8_000
    texto = texto[:200_000]

    inicio = time.perf_counter()
    saneado = sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
    assert "ABC34501DE" not in saneado.texto


# A2 da segunda revisão do PR #35 (decisão fail-closed): basta um lado sem trecho misto para a
# sequência virar `[cnpj]`.
@pytest.mark.parametrize(
    "modelo",
    [
        "1x{c}",
        "A1A{c}",
        "{c}1A1",
        "{c}z2w",
        "{c}ok2",
        "cnpj:{c}obrigado2",
        "pedido A1B{c}",
        "nota fiscal n2a{c}",
        # A3: caractere invisível some na normalização e cola os dois lados
        "1A" + ZW + "{c}",
        "{c}" + ZW + "x1",
    ],
)
@pytest.mark.parametrize("raiz", ["12ABC34501DE", "AQ2BUBTBRHIX", "1A2B3C4D5E6F"])
def test_cnpj_sem_pontuacao_com_trecho_misto_de_um_lado_e_mascarado(modelo: str, raiz: str) -> None:
    cnpj = montar_cnpj_alfa(raiz)
    saneado = sanear_texto("x " + modelo.format(c=cnpj) + " y").texto

    assert _sem_pedaco(cnpj, saneado), saneado
    assert "[cnpj]" in saneado
    assert sanear_texto(saneado).texto == saneado


def test_cnpj_sem_pontuacao_depois_de_email_com_trecho_misto() -> None:
    cnpj = montar_cnpj_alfa()
    saneado = sanear_texto("a" + "@b.co" + cnpj + "x1 fim").texto

    assert saneado == "[email] fim"


def test_cnpj_com_trecho_misto_dos_dois_lados_e_limite_conhecido() -> None:
    # Como no meio de um hash: letras e dígitos misturados antes e depois.
    cnpj = montar_cnpj_alfa()

    assert sanear_texto(f"x x1y{cnpj}z2w y").texto == f"x x1y{cnpj}z2w y"


# A4 da segunda revisão do PR #35: número de 8 dígitos que engole o começo do CNPJ seguinte.
@pytest.mark.parametrize("antes", ["x1y", "a1b2c3", "x" + ZW])
def test_numero_que_engole_o_comeco_do_cnpj_e_cortado(antes: str) -> None:
    cnpj = montar_cnpj_alfa()
    saneado = sanear_texto(f"x {antes}{FINAL}{FINAL}{cnpj}z2w y").texto

    assert _sem_pedaco(cnpj, saneado), saneado
    assert FINAL not in saneado
    assert sanear_texto(saneado).texto == saneado


def test_cpf_formatado_colado_a_cnpj_mantem_o_tipo() -> None:
    saneado = sanear_texto(f"doc {formatar_cpf(montar_cpf())}{montar_cnpj_alfa()} fim")

    assert saneado.texto == "doc [cpf]-[cnpj] fim"
    assert saneado.achados == {TipoDado.CPF: 1, TipoDado.CNPJ: 1}


_ALFABETO_ALFA = "0123456789" * 3 + "ABCDEFabcxyz'@._-/ \u200b"


def test_propriedade_idempotente_com_atext_e_cnpj_sem_pontuacao() -> None:
    gerador = random.Random(20261212)
    pedacos = [
        montar_cnpj_alfa(),
        montar_cnpj_alfa("AB1CD2EF3GH4"),
        formatar_cnpj(montar_cnpj_alfa()),
        _com_espacos(montar_cnpj_alfa()),
        TELEFONE_PURO,
        "@example.com",
        "o'hara",
    ]
    for _ in range(20_000):
        partes = [
            gerador.choice(pedacos)
            if gerador.random() < 0.35
            else "".join(gerador.choice(_ALFABETO_ALFA) for _ in range(gerador.randint(0, 8)))
            for _ in range(gerador.randint(1, 6))
        ]
        texto = "".join(partes)
        uma_vez = sanear_texto(texto).texto
        assert sanear_texto(uma_vez).texto == uma_vez, repr(texto)


@pytest.mark.parametrize(
    "bloco",
    [
        "12345678a",
        "1" * 30 + "{c}",
        "{c}" + "1" * 30 + "a",
        "a" * 13 + "1 ",
        "1" * 13 + "A" + "1" * 13 + "B",
        "{t}/{c}",
        "{t}{c}",
        "9{c}9",
        "x@example.com{k}",
        "x@example.com{c}",
        "ab cde fgh ijkl 12 ",
        "{e}",
        # A1 da segunda revisão do PR #35: número de 8 dígitos e trecho misto dentro da sequência
        "{c}x1A11111111",
        "{c}x111111111",
        "A{c}x1" + "9" * 8,
        "{c}1x",
        "x1{c}",
        "x1y{c}z2w" + "1" * 8,
    ],
)
def test_cnpj_sem_pontuacao_e_com_espacos_e_linear(bloco: str) -> None:
    cnpj = montar_cnpj_alfa()
    bloco = bloco.format(c=cnpj, k=formatar_cnpj(cnpj), t=TELEFONE_PURO, e=_com_espacos(cnpj))
    texto = (bloco * (200_000 // len(bloco) + 1))[:200_000]

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
