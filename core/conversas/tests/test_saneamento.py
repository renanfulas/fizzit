"""Saneamento de dado pessoal em texto de conversa.

Telefone, e-mail, CPF e CNPJ são montados em tempo de execução: o repositório não guarda dado
pessoal nem fictício em formato real (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import pytest

from core.conversas.api import TipoDado, cnpj_valido, cpf_valido, sanear_texto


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


def test_telefone_colado_em_letra_nao_e_tratado_como_numero_solto() -> None:
    assert sanear_texto(f"ref{TELEFONE_PURO}x").texto == f"ref{TELEFONE_PURO}x"


def test_entrada_enorme_termina_rapido() -> None:
    texto = ("1 " * 50_000) + "fim"
    assert sanear_texto(texto).texto.endswith("fim")
