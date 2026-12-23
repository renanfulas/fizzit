"""Cadastro com pontuação não é cartão: CPF, telefone e CEP fecham a corrida de grupos (ADR-114)."""

from __future__ import annotations

import random
import re
from collections.abc import Callable

import pytest

from contracts import privacidade
from contracts.examples import privacidade as exemplos
from contracts.privacidade import (
    MARCADOR_CARTAO,
    achar_cartoes,
    contem_cartao,
    parece_numero_de_cartao,
    redigir_cartoes,
)
from contracts.tests.test_privacidade import (
    AMEX_TESTE,
    DDDS_QUE_EXISTEM,
    LARGURA_TOTAL,
    MASTERCARD_TESTE,
    ORCAMENTO_SEGUNDOS,
    PANS_DE_TESTE_PUBLICADOS,
    VISA_TESTE,
    _pedaco_qualquer,
    _tempo_de_redacao,
    agrupado,
    campos_de_cadastro_da_referencia,
    cobre,
    com_digito_verificador,
    impresso,
    referencia_do_texto,
)

INVISIVEL = "\u200b"


def preenchido(mascara: str, sorteio: random.Random) -> str:
    """Troca cada ``N`` da máscara por um dígito sorteado."""
    return re.sub("N", lambda _: sorteio.choice("0123456789"), mascara)


# Valem no meio da linha e, por isso, também sozinhos nela.
NA_LINHA = (
    "NNN.NNN.NNN-NN",
    "11 9NNNN-NNNN",
    "(11) 9NNNN-NNNN",
    "(11)9NNNN-NNNN",
    "55 11 9NNNN-NNNN",
    "+5511 9NNNN-NNNN",
    "+55 (11) 9NNNN-NNNN",
)
# Só valem sozinhos na linha.
LINHA_INTEIRA = (
    "NNNNN-NNN",
    "NN.NNN-NNN",
    "9NNNN-NNNN",
    "11-9NNNN-NNNN",
    "11 9NNNN NNNN",
    "11 9 NNNN-NNNN",
    "11 3NNN-NNNN",
    "(11) 3NNN-NNNN",
    "(11) 3NNN NNNN",
    "55 (11) 3NNN-NNNN",
    "+55 11 3NNN-NNNN",
)
QUEBRAS = ("\n", "\n", "\r\n", "\r", "\n\n", " \n", "\n\t ", "\u2028", "\x85")


def _vizinhos(sorteio: random.Random) -> list[str]:
    """Grupos que não formam cartão sozinhos (até 12 dígitos) nem forma impressa (sem 4 nem 6)."""
    grupos: list[str] = []
    while len("".join(grupos)) < 10:
        grupos.append(preenchido("N" * sorteio.choice((1, 2, 3, 5)), sorteio))
    return grupos if len("".join(grupos)) <= 12 else grupos[:-1]


def _confere_que_fecha(
    mascara: str, monta: Callable[[list[str], str, list[str], random.Random], str]
) -> None:
    """Com o campo, o texto fica intacto; com um invisível dentro dele, que desfaz o campo e não
    separa grupo, parte dos mesmos textos sairia redigida."""
    sorteio = random.Random(mascara)
    sairiam = 0
    for _ in range(1500):
        antes, campo, depois = _vizinhos(sorteio), preenchido(mascara, sorteio), _vizinhos(sorteio)
        estado = sorteio.getstate()
        texto = monta(antes, campo, depois, sorteio)
        assert redigir_cartoes(texto) == texto, ascii(texto)
        sorteio.setstate(estado)
        sairiam += contem_cartao(monta(antes, campo[:-1] + INVISIVEL + campo[-1], depois, sorteio))
    assert sairiam > 15  # de 19 a 606, conforme a máscara: o sorteio exercita a regra


@pytest.mark.parametrize("mascara", [*NA_LINHA, *LINHA_INTEIRA])
def test_campo_sozinho_na_linha_fecha_a_corrida(mascara: str) -> None:
    def monta(antes: list[str], campo: str, depois: list[str], sorteio: random.Random) -> str:
        partes = [*antes, campo, *depois]
        return "".join(parte + sorteio.choice(QUEBRAS) for parte in partes)

    _confere_que_fecha(mascara, monta)


@pytest.mark.parametrize("mascara", NA_LINHA)
def test_cpf_e_celular_com_ddd_fecham_a_corrida_no_meio_da_linha(mascara: str) -> None:
    def monta(antes: list[str], campo: str, depois: list[str], sorteio: random.Random) -> str:
        return " ".join([*antes, campo + sorteio.choice(("", "", ",", ";")), *depois])

    _confere_que_fecha(mascara, monta)


def _cadastro(sorteio: random.Random, mascaras: tuple[str, ...]) -> list[str]:
    campos = [preenchido(mascara, sorteio) for mascara in mascaras]
    campos += [str(sorteio.randint(1, 4999)), str(sorteio.randint(1, 250))]  # número e apartamento
    sorteio.shuffle(campos)
    return campos


def test_cadastro_pontuado_em_linhas_nunca_e_redigido() -> None:
    """Celular, CPF, CEP, número e apartamento em qualquer ordem: antes, 30% perdiam um pedaço."""
    sorteio = random.Random(114)
    for _ in range(5000):
        celular = sorteio.choice(("11 9NNNN-NNNN", "(11) 9NNNN-NNNN", "9NNNN-NNNN"))
        texto = "\n".join(_cadastro(sorteio, (celular, "NNN.NNN.NNN-NN", "NNNNN-NNN")))
        assert redigir_cartoes(texto) == texto, texto


def test_exemplo_de_cadastro_seria_cartao_se_os_campos_se_juntassem() -> None:
    linhas = f"{exemplos.CPF_FICTICIO}\n{exemplos.CEP_FICTICIO}"
    assert parece_numero_de_cartao(re.sub("[^0-9]", "", linhas))
    assert redigir_cartoes(linhas) == linhas


# --- O que continua achado ---------------------------------------------------------------------


@pytest.mark.parametrize("numero", PANS_DE_TESTE_PUBLICADOS)
def test_cartao_ao_lado_ou_entre_campos_continua_achado(numero: str) -> None:
    sorteio = random.Random(numero)
    for _ in range(300):
        inteiro = sorteio.choice(
            (numero, numero + "123", agrupado(numero, " ", 8), agrupado(numero, "\n", 8))
        )
        partes = impresso(numero, sorteio.choice((" ", "-", "\n", "\n\n", "*")))
        for cartao in (inteiro, partes, partes + "123", partes + "1227123"):
            antes, depois = (
                preenchido(sorteio.choice(NA_LINHA + LINHA_INTEIRA), sorteio) for _ in range(2)
            )
            texto = f"{antes}\n{cartao}\n{depois}"
            inicio = len(antes) + 1
            assert cobre(achar_cartoes(texto), inicio, inicio + len(cartao)), texto
            if cartao == inteiro:  # a forma impressa ainda pode juntar 4 dígitos do telefone
                assert redigir_cartoes(texto) == f"{antes}\n{MARCADOR_CARTAO}\n{depois}"
            ao_lado = preenchido(sorteio.choice(NA_LINHA), sorteio)
            for texto, inicio in (
                (f"{ao_lado} {cartao}", len(ao_lado) + 1),
                (f"{cartao} {ao_lado}", 0),
            ):
                assert cobre(achar_cartoes(texto), inicio, inicio + len(cartao)), texto


def _amex_terminado_em(final: str, sorteio: random.Random) -> str:
    """Amex fictício cujos últimos cinco dígitos começam por ``final``."""
    while True:
        numero = com_digito_verificador(preenchido("37NNNNNNNN" + final + "NNN", sorteio))
        if len(numero) == 15 and numero[10] == final:
            return numero


@pytest.mark.parametrize("cvv", ["-123", "-1234"])
@pytest.mark.parametrize("final", ["1", "9"])
def test_amex_com_cvv_depois_de_hifen_continua_achado(final: str, cvv: str) -> None:
    """``NNNNN-NNN`` e ``9NNNN-NNNN`` no fim do Amex têm a forma do CEP e do celular sem DDD."""
    sorteio = random.Random(final + cvv)
    for _ in range(100):
        numero = _amex_terminado_em(final, sorteio)
        a, b, c = numero[:4], numero[4:10], numero[10:]
        # Numa linha só, inteiro ou em grupos: não há campo, e o CVV fica como antes.
        for cartao in (f"{a} {b} {c}", f"{a}{b} {c}", f"{a} {b}{c}"):
            redigido = redigir_cartoes(f"cartão {cartao}{cvv} ok")
            assert redigido.startswith(f"cartão {MARCADOR_CARTAO}"), cartao
            assert cobre(achar_cartoes(f"{cartao}{cvv}"), 0, len(cartao))
        # Em linhas, a última é um campo: a forma impressa o atravessa e leva o CVV junto.
        campo = cvv == "-123" or final == "9"
        em_linhas = [f"{a}\n{b}\n{c}", f"{a} {b}\n{c}", f"{a}\r\n\r\n{b}\r\n\r\n{c}"]
        # ``NNNNN-NNNN`` que não começa por 9 não é campo: nem em 10 e 5 dígitos o Amex se perde.
        for cartao in em_linhas if campo else [*em_linhas, f"{a}{b}\n{c}"]:
            texto = f"{cartao}{cvv}"
            assert cobre(achar_cartoes(texto), 0, len(texto) if campo else len(cartao)), texto


def test_numero_maior_que_contem_a_forma_de_um_campo_nao_e_campo() -> None:
    """O campo no meio da linha exige espaço antes e espaço, vírgula ou ponto e vírgula depois."""
    n = AMEX_TESTE
    for cartao in (
        f"{n[:4]}-{n[4:7]}.{n[7:10]}.{n[10:13]}-{n[13:]}",
        f"{n[:3]}.{n[3:6]}.{n[6:9]}-{n[9:11]}-{n[11:]}",
        f"{n[:3]}.{n[3:6]}.{n[6:9]}-{n[9:]}",
    ):
        assert redigir_cartoes(f"cartão {cartao} ok") == f"cartão {MARCADOR_CARTAO} ok", cartao


def test_so_ddd_que_existe_forma_telefone() -> None:
    sorteio = random.Random(67)
    assert len(DDDS_QUE_EXISTEM) == 67
    for ddd in (f"{n:02d}" for n in range(100)):
        n = com_digito_verificador(preenchido(f"4NNNN{ddd}9NNNNNNN", sorteio))
        for quebra in ("\n", " "):
            texto = f"{n[:5]}{quebra}{n[5:7]} {n[7:12]}-{n[12:]}"
            assert contem_cartao(texto) == (ddd not in DDDS_QUE_EXISTEM), texto


def test_digito_de_outro_sistema_ou_invisivel_nao_forma_campo() -> None:
    """Na dúvida, vale a regra do cartão: o mesmo texto em ASCII é um dos limites abaixo."""
    ultima = f"{AMEX_TESTE[10:]}-123"
    for disfarce in (ultima.translate(LARGURA_TOTAL), f"100{INVISIVEL}05-123", ultima + INVISIVEL):
        assert contem_cartao(f"{AMEX_TESTE[:10]}\n{disfarce}"), ascii(disfarce)
    assert not contem_cartao(f"{AMEX_TESTE[:10]}\n{ultima}")


# --- Limites -----------------------------------------------------------------------------------


# Cartão cortado de um jeito incomum em que uma das linhas, sozinha, tem a forma de um campo. Se um
# destes passar a ser achado, atualize o docstring do módulo e o changelog.
LIMITES_DO_CADASTRO = {
    "Amex em 10 e 5, CVV com hífen na última linha": f"{AMEX_TESTE[:10]}\n{AMEX_TESTE[10:]}-123",
    "última linha com a forma de um CEP": f"{VISA_TESTE[:8]}\n{VISA_TESTE[8:13]}-{VISA_TESTE[13:]}",
    "última linha com a forma de um telefone": "4111 11\n11 1111 1111",
}


@pytest.mark.parametrize("texto", LIMITES_DO_CADASTRO.values(), ids=LIMITES_DO_CADASTRO.keys())
def test_cartao_com_linha_na_forma_de_campo_passa(texto: str) -> None:
    assert redigir_cartoes(texto) == texto
    assert contem_cartao(texto.replace("\n", " "))  # na mesma linha não há campo, e ele sai
    riscos = " ".join((privacidade.__doc__ or "").split("Risco residual")[1].split())
    assert "forma de um campo de cadastro" in riscos


def test_limites_do_cartao_que_vira_campo_na_mesma_linha() -> None:
    """Os dois últimos dígitos viram o DDD do celular, ou 11 dígitos têm a forma de um CPF."""
    pares = agrupado(VISA_TESTE, " ", 2)
    assert redigir_cartoes(pares) == MARCADOR_CARTAO
    texto = f"{pares} 99999-0000"
    assert redigir_cartoes(texto) == texto
    n = VISA_TESTE
    texto = f"{n[:5]} {n[5:8]}.{n[8:11]}.{n[11:14]}-{n[14:]}"
    assert redigir_cartoes(texto) == texto
    assert redigir_cartoes(texto.replace("-", ".")) == MARCADOR_CARTAO


def test_cadastro_sem_pontuacao_ainda_e_redigido_as_vezes() -> None:
    """Onze ou oito dígitos seguidos não formam campo: seriam também o fim de um cartão cortado."""
    sorteio = random.Random(1140)
    total = 5000
    redigidos = sum(
        contem_cartao("\n".join(_cadastro(sorteio, ("119NNNNNNNN", "NNNNNNNNNNN", "NNNNNNNN"))))
        for _ in range(total)
    )
    assert 0.05 < redigidos / total < 0.11
    assert "sem pontuação" in (privacidade.__doc__ or "")
    for corte in (4, 5):  # Amex em 4 e 11 e Visa em 5 e 11: o resto tem 11 dígitos, como o celular
        numero = AMEX_TESTE if corte == 4 else VISA_TESTE
        assert redigir_cartoes(f"{numero[:corte]}\n{numero[corte:]}") == MARCADOR_CARTAO


# --- Idempotência e custo ----------------------------------------------------------------------


def test_campo_cortado_pela_forma_impressa_sai_inteiro() -> None:
    """Se sobrasse ``-411``, a linha deixaria de ser um campo e, ao redigir de novo, o resto se
    juntaria aos números de baixo num segundo cartão."""
    texto = f"3782 822463\n10005-{VISA_TESTE[:3]}\n1 1111 1111 1111"
    redigido = redigir_cartoes(texto)
    assert redigido == f"{MARCADOR_CARTAO}\n1 1111 1111 1111"
    assert redigir_cartoes(redigido) == redigido
    assert redigir_cartoes("11 90000-" + impresso(VISA_TESTE)) == MARCADOR_CARTAO


def test_campo_cortado_so_na_releitura_tambem_sai_inteiro() -> None:
    """O Visa colado por invisíveis esconde o começo do Amex, que só aparece ao reler."""
    texto = f"90000{INVISIVEL}{VISA_TESTE}{INVISIVEL}37{INVISIVEL}82 822463\n10005-123"
    redigido = redigir_cartoes(texto)
    assert redigido == f"90000{INVISIVEL}{MARCADOR_CARTAO}{INVISIVEL}{MARCADOR_CARTAO}"
    assert redigir_cartoes(redigido) == redigido


@pytest.mark.parametrize("semente", range(6))
def test_campos_e_cartoes_misturados_concordam_com_a_referencia(semente: int) -> None:
    """Fuzz diferencial e de idempotência com campos, cartões e números soltos em linhas."""
    sorteio = random.Random(114_000 + semente)
    com_campo = cortados = 0
    for _ in range(1200):
        texto = ""
        for _ in range(sorteio.randint(2, 6)):
            escolha = sorteio.random()
            if escolha < 0.5:
                texto += preenchido(sorteio.choice(NA_LINHA + LINHA_INTEIRA), sorteio)
            elif escolha < 0.6:
                grupos = impresso(sorteio.choice((AMEX_TESTE, MASTERCARD_TESTE)))
                texto += grupos.replace(" ", sorteio.choice((" ", "\n"))) + "-123"
            else:
                texto += _pedaco_qualquer(sorteio)
            texto += sorteio.choice((*QUEBRAS, " ", " ", ", ", "-", INVISIVEL))
        achados = [(a.inicio, a.fim) for a in achar_cartoes(texto)]
        assert achados == referencia_do_texto(texto), ascii(texto)
        redigido = redigir_cartoes(texto)
        assert redigir_cartoes(redigido) == redigido, ascii(texto)
        campos = campos_de_cadastro_da_referencia(texto)
        com_campo += bool(campos)
        cortados += any(cobre(achar_cartoes(texto), *campo) for campo in campos)
    assert com_campo > 800 and cortados > 50  # o gerador exercita a regra


@pytest.mark.parametrize(
    "unidade", ["1", ".", " ", "\n", " \t\r\n", "10005-123\n", " " * 999 + "1"]
)
def test_um_milhao_de_caracteres_hostis_cabe_no_orcamento(unidade: str) -> None:
    texto = unidade * (1_000_000 // len(unidade))
    assert _tempo_de_redacao(texto) < ORCAMENTO_SEGUNDOS
