"""Divisor de texto da ingestão (trazido do projeto base, reescrito e com casos de borda)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.conhecimento.api import Trecho, dividir_em_trechos


def test_trechos_tem_indice_texto_e_estimativa() -> None:
    trechos = dividir_em_trechos("um texto simples para dividir", tamanho=10, sobreposicao=0)

    assert trechos
    assert [t.indice for t in trechos] == list(range(len(trechos)))
    assert all(isinstance(t, Trecho) and t.texto and t.estimativa_tokens >= 1 for t in trechos)


def test_texto_vazio_ou_so_de_espacos_nao_gera_trecho() -> None:
    assert dividir_em_trechos("") == []
    assert dividir_em_trechos(" \n\t ", tamanho=10, sobreposicao=0) == []


def test_texto_curto_vira_um_trecho_inteiro_sem_perder_quebras() -> None:
    trechos = dividir_em_trechos("  linha um\nlinha dois  ")

    assert [t.texto for t in trechos] == ["linha um\nlinha dois"]


def test_nenhum_trecho_passa_do_tamanho_e_nada_se_perde() -> None:
    palavras = [f"palavra{i}" for i in range(200)]
    trechos = dividir_em_trechos(" ".join(palavras), tamanho=60, sobreposicao=0)

    assert all(len(t.texto) <= 60 for t in trechos)
    assert " ".join(t.texto for t in trechos).split() == palavras


def test_sobreposicao_repete_a_cauda_do_trecho_anterior() -> None:
    palavras = [f"w{i:03d}" for i in range(60)]
    trechos = dividir_em_trechos(" ".join(palavras), tamanho=50, sobreposicao=15)

    assert len(trechos) > 2
    for anterior, seguinte in zip(trechos, trechos[1:], strict=False):
        assert len(seguinte.texto) <= 50
        assert anterior.texto.split()[-1] in seguinte.texto.split()
    juntos = {p for t in trechos for p in t.texto.split()}
    assert juntos == set(palavras)


def test_prefere_quebrar_em_paragrafo_antes_de_palavra() -> None:
    texto = "primeiro paragrafo curto\n\nsegundo paragrafo curto"
    trechos = dividir_em_trechos(texto, tamanho=30, sobreposicao=0)

    assert [t.texto for t in trechos] == ["primeiro paragrafo curto", "segundo paragrafo curto"]


def test_palavra_maior_que_o_tamanho_e_cortada_por_caractere() -> None:
    trechos = dividir_em_trechos("x" * 25, tamanho=10, sobreposicao=0)

    assert [len(t.texto) for t in trechos] == [10, 10, 5]
    assert "".join(t.texto for t in trechos) == "x" * 25


def test_sobreposicao_maior_que_o_tamanho_e_reduzida_e_a_divisao_termina() -> None:
    trechos = dividir_em_trechos("abcdefghijklmnopqrstuvwxyz", tamanho=5, sobreposicao=50)

    assert trechos
    assert all(len(t.texto) <= 5 for t in trechos)
    assert trechos[-1].texto.endswith("z")


def test_sobreposicao_fica_limitada_a_metade_do_tamanho() -> None:
    trechos = dividir_em_trechos("abcdefghijklmnopqrst", tamanho=10, sobreposicao=9)

    assert [t.texto for t in trechos] == ["abcdefghij", "fghijklmno", "klmnopqrst"]


def test_trecho_contido_no_anterior_por_espaco_na_borda_e_descartado() -> None:
    trechos = dividir_em_trechos("abcdefgh\tijklmnop", tamanho=6, sobreposicao=5)
    textos = [t.texto for t in trechos]

    for anterior, seguinte in zip(textos, textos[1:], strict=False):
        assert seguinte not in anterior
    assert [t.indice for t in trechos] == list(range(len(trechos)))
    juntos = "".join(textos)
    assert all(c in juntos for c in "abcdefghijklmnop")


def test_sobreposicao_quase_igual_ao_tamanho_nao_explode_em_trechos() -> None:
    trechos = dividir_em_trechos("a" * 200_000, tamanho=1000, sobreposicao=999)

    assert len(trechos) <= 200_000 // 500 + 1
    assert all(len(t.texto) <= 1000 for t in trechos)


def test_texto_longo_sem_separador_nao_trava() -> None:
    trechos = dividir_em_trechos("a" * 5000, tamanho=1000, sobreposicao=150)

    assert len(trechos) >= 5
    assert all(len(t.texto) <= 1000 for t in trechos)


def test_estimativa_de_tokens_e_ao_menos_um() -> None:
    assert dividir_em_trechos("oi")[0].estimativa_tokens == 1
    assert dividir_em_trechos("a" * 40)[0].estimativa_tokens == 10


@pytest.mark.parametrize(("tamanho", "sobreposicao"), [(0, 0), (-1, 0), (10, -1)])
def test_parametro_invalido_e_recusado(tamanho: int, sobreposicao: int) -> None:
    with pytest.raises(ValueError, match="deve ser positivo|negativa"):
        dividir_em_trechos("texto", tamanho=tamanho, sobreposicao=sobreposicao)


def test_trecho_e_imutavel_e_valida_na_fronteira() -> None:
    trecho = Trecho(indice=0, texto="ok", estimativa_tokens=1)
    with pytest.raises(ValidationError):
        trecho.texto = "outro"
    with pytest.raises(ValidationError):
        Trecho(indice=-1, texto="ok", estimativa_tokens=1)
    with pytest.raises(ValidationError):
        Trecho(indice=0, texto="", estimativa_tokens=1)
