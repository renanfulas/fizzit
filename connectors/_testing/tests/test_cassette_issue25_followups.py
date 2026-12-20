"""Regressões complementares da quinta revisão de segurança da issue #25."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from connectors._testing import CasseteHTTP, sanitizar, sanitizar_url
from contracts.privacidade import contem_cartao


def _cpf_sintetico() -> str:
    digitos = [int(item) for item in "123456789"]
    soma_1 = sum(item * peso for item, peso in zip(digitos, range(10, 1, -1), strict=True))
    primeiro = (soma_1 * 10 % 11) % 10
    soma_2 = sum(
        item * peso
        for item, peso in zip(digitos + [primeiro], range(11, 1, -1), strict=True)
    )
    segundo = (soma_2 * 10 % 11) % 10
    return "".join(str(item) for item in digitos + [primeiro, segundo])


def _cnpj_sintetico() -> str:
    digitos = [int(item) for item in "123456780001"]
    pesos_1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    soma_1 = sum(item * peso for item, peso in zip(digitos, pesos_1, strict=True))
    primeiro = 0 if soma_1 % 11 < 2 else 11 - soma_1 % 11
    pesos_2 = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    soma_2 = sum(
        item * peso for item, peso in zip(digitos + [primeiro], pesos_2, strict=True)
    )
    segundo = 0 if soma_2 % 11 < 2 else 11 - soma_2 % 11
    valor = "".join(str(item) for item in digitos + [primeiro, segundo])
    return f"{valor[:2]}.{valor[2:5]}.{valor[5:8]}/{valor[8:12]}-{valor[12:]}"


def _pan_sintetico(
    iin: str = "4", comprimento: int = 16, prefixo_digitos: str | None = None
) -> str:
    prefixo = prefixo_digitos or iin + "0" * (comprimento - len(iin) - 1)
    soma = 0
    for indice, caractere in enumerate(reversed(prefixo)):
        digito = int(caractere) * (2 if indice % 2 == 0 else 1)
        soma += digito - 9 if digito > 9 else digito
    return prefixo + str((-soma) % 10)


def _assert_subprocess_termina(codigo: str, limite_segundos: float = 3.0) -> None:
    inicio = time.perf_counter()
    try:
        subprocess.run(
            [sys.executable, "-c", codigo],
            cwd=Path.cwd(),
            check=True,
            capture_output=True,
            text=True,
            timeout=limite_segundos,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"saneamento excedeu {limite_segundos:.1f}s abaixo do limite de tamanho")
    assert time.perf_counter() - inicio < limite_segundos


@pytest.mark.parametrize(
    ("email", "telefone", "pan"),
    [("pessoa" + "@example.test", "+1 (415) 555-0144", _pan_sintetico())],
)
def test_chaves_de_dict_query_e_cabecalho_com_pii_sao_redigidas(
    tmp_path: Path, email: str, telefone: str, pan: str
) -> None:
    for chave in (email, telefone, pan):
        resultado = sanitizar({chave: "valor-publico"})
        assert chave not in repr(resultado)

    url = sanitizar_url(
        "https://example.test/v1/items?" + quote(email, safe="") + "=valor-publico"
    )
    assert email not in url

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="teste-publico",
        metodo="GET",
        url="https://example.test/v1/items",
        corpo_requisicao=None,
        status=200,
        cabecalhos={"X-Contact-" + telefone: "valor-publico"},
        corpo_resposta={},
    )
    arquivo = tmp_path / "chaves-pii.json"
    cassete.salvar(arquivo)
    gravado = arquivo.read_text(encoding="utf-8")
    assert telefone not in gravado


def test_abrir_rejeita_fixture_com_pan_em_chave_sem_ecoar_valor(tmp_path: Path) -> None:
    pan = _pan_sintetico()
    arquivo = tmp_path / "pan-em-chave.json"
    arquivo.write_text(
        json.dumps(
            {
                "versao": 2,
                "respostas": [
                    {
                        "metodo": "GET",
                        "url": "https://example.test/v1/items",
                        "corpo_requisicao": {pan: "valor-publico"},
                        "status": 200,
                        "cabecalhos": {},
                        "corpo_resposta": {},
                        "contexto": "default",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="cassete contém dados") as erro:
        CasseteHTTP.abrir(arquivo)
    assert pan not in str(erro.value)


def test_chaves_que_colidem_apos_redacao_falham_sem_ecoar(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    marcador = "@" + "example.test"

    with pytest.raises(ValueError, match="colidem após sanitização") as erro:
        cassete.registrar(
            contexto="teste-publico",
            metodo="POST",
            url="https://example.test/v1/items",
            corpo_requisicao={"pessoa" + marcador: "a", "outra" + marcador: "b"},
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )

    assert "example.test" not in str(erro.value)
    assert cassete._respostas == []


@pytest.mark.parametrize(
    ("texto", "segredo"),
    [
        ("api_access_token=credencial-curta", "credencial-curta"),
        ("X-Auth-Token: credencial-curta", "credencial-curta"),
        ("x-api-key=credencial-curta", "credencial-curta"),
        ("MP_ACCESS_TOKEN=credencial-curta", "credencial-curta"),
        ("WHATSAPP_TOKEN=credencial-curta", "credencial-curta"),
        ("--password=credencial-curta", "credencial-curta"),
        ("passcode=credencial-curta", "credencial-curta"),
        ("pass_code=credencial-curta", "credencial-curta"),
        ("PHPSESSID=credencial-curta", "credencial-curta"),
        ("postgresql://app:credencial-curta" + "@" + "db.example.test/catalog", "credencial-curta"),
        ("Authorization: Token credencial-curta", "credencial-curta"),
        ("Authorization: Bot credencial-curta", "credencial-curta"),
        ("Authorization: OAuth credencial-curta", "credencial-curta"),
    ],
)
def test_atribuicoes_e_esquemas_de_autorizacao_nao_deixam_credencial(
    texto: str, segredo: str
) -> None:
    resultado = sanitizar(texto)

    assert segredo not in resultado


def test_telefone_internacional_nao_consume_digitos_do_vizinho() -> None:
    texto = "".join(("+1 (", "415) 555-", "0144 / 1234"))

    resultado = sanitizar(texto)

    assert resultado == "<redigido> / 1234"


def test_pan_completado_por_vizinho_numerico_redige_uniao_fail_closed() -> None:
    pan = _pan_sintetico(prefixo_digitos="4" + "0" * 14)
    texto = "+1 (212) 555-0144" + pan[1:] + "1234"

    # O último dígito do telefone inicia o PAN; o identificador seguinte fica.
    assert sanitizar(texto) == "<redigido>1234"


def test_pan_valido_sobreposto_ao_telefone_redige_pan_e_preserva_sufixo() -> None:
    telefone = "4155550101"
    pan = _pan_sintetico(comprimento=13, prefixo_digitos=telefone + "00")
    assert len(pan) == 13
    assert contem_cartao(pan)

    texto = "".join(("+1 (415) 555-0101 ", pan[len(telefone) :], " 001"))

    assert sanitizar(texto) == "<redigido> 001"


def test_pan_prefixo_de_grupo_contiguo_nao_consume_sufixo_identificador() -> None:
    telefone = "4155550101"
    pan = _pan_sintetico(comprimento=13, prefixo_digitos=telefone + "00")
    texto = "".join(("+1 (415) 555-0101 ", pan[len(telefone) :], "001"))
    # A janela exata válida consome `008`; o identificador `001` restante fica.
    assert contem_cartao(pan)
    assert sanitizar(texto) == "<redigido>001"


@pytest.mark.parametrize("excedentes", range(9))
def test_telefone_com_parenteses_excedentes_e_redigido(excedentes: int) -> None:
    texto = "".join(("+1 (", "415", ")" * (excedentes + 1), " 555-", "0144"))

    assert sanitizar(texto) == "<redigido>"


def test_telefone_com_parenteses_excedentes_redige_janela_pan_no_vizinho_separado() -> None:
    texto = "".join(("+1 (", "415", ")" * 9, " 555-", "0144 1234"))

    # A forma de PAN sobreposto consome `123`, embora o telefone termine antes.
    assert sanitizar(texto) == "<redigido>4"


def test_telefone_com_parenteses_excedentes_redige_janela_pan_no_vizinho_adjacente() -> None:
    texto = "".join(("+1 (", "415", ")" * 9, " 555-", "01441234"))

    assert sanitizar(texto) == "<redigido>4"


@pytest.mark.parametrize(
    ("telefone", "sufixo", "restante"),
    [
        pytest.param("0101", "12346", "46", id="cinco-digitos"),
        pytest.param("0109", "123456789012", "2", id="doze-digitos"),
        pytest.param("0144", "12345678901234567890", "890", id="vinte-digitos-id"),
    ],
)
def test_telefone_ddi_1_redige_uniao_pan_e_preserva_resto_do_sufixo(
    telefone: str, sufixo: str, restante: str
) -> None:
    texto = "".join(("+1 (", "415) 555-", telefone, sufixo))

    # A janela válida que começa no telefone consome apenas a parte ambígua;
    # a expectativa fica fixa e não depende do detector do texto de borda.
    assert sanitizar(texto) == "<redigido>" + restante


def test_pan_sobreposto_de_dezenove_digitos_prevalece_sobre_corrida_de_vinte() -> None:
    sufixo = "000000008"
    texto = "+1 (415) 555-0144" + sufixo
    # A detecção no texto de borda depende da versão do detector de cartões;
    # o cassete precisa redigir a janela exata sem delegar a decisão do limite.
    assert sanitizar(texto) == "<redigido>"


def test_pan_no_sufixo_telefone_adjacente_ainda_e_redigido() -> None:
    pan = _pan_sintetico()
    texto = "".join(("+1 (", "415) 555-", "0144", pan))

    resultado = sanitizar(texto)

    assert pan not in resultado


def test_pan_luhn_sobreposto_ao_telefone_redige_uniao_completa() -> None:
    pan = _pan_sintetico(prefixo_digitos="4155550144" + "0" * 5)
    digitos_pan = pan[-6:]
    texto = "".join(("+1 (", "415) 555-", "0144", digitos_pan))
    digitos_texto = "".join(caractere for caractere in texto if caractere.isdigit())
    assert pan in digitos_texto
    resultado = sanitizar(texto)

    assert resultado == "<redigido>"


def test_pan_com_barra_na_fronteira_do_telefone_redige_a_uniao_completa() -> None:
    pan = _pan_sintetico(comprimento=16, prefixo_digitos="4" + "0" * 14)
    texto = "+1 (212) 555-0144/" + pan[1:]

    assert contem_cartao(pan)
    assert sanitizar(texto) == "<redigido>"


def test_pan_apos_telefone_curto_que_termina_no_limite_maximo_do_ddi_redige_uniao() -> None:
    pan = _pan_sintetico(comprimento=13, prefixo_digitos="411111" + "0" * 6)
    texto = "+49 411111/" + pan[6:]

    assert pan.endswith("8")
    assert contem_cartao(pan)
    assert sanitizar(texto) == "<redigido>"


def test_pan_apos_telefone_abaixo_do_minimo_do_ddi_redige_uniao() -> None:
    pan = "411111" + "0" * 6 + "8"
    texto = "+4941111/" + pan[5:]

    assert contem_cartao(pan)
    assert sanitizar(texto) == "<redigido>"


def test_cassete_nao_persiste_pan_apos_telefone_abaixo_do_minimo_do_ddi(
    tmp_path: Path,
) -> None:
    pan = "411111" + "0" * 6 + "8"
    texto = "+4941111/" + pan[5:]
    cassete = CasseteHTTP()

    cassete.registrar(
        contexto="teste-publico",
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao={"mensagem": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "pan-apos-telefone-curto.json"
    cassete.salvar(caminho)

    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    mensagem = serializado["respostas"][0]["corpo_requisicao"]["mensagem"]
    assert mensagem == "<redigido>"
    assert pan[5:] not in caminho.read_text(encoding="utf-8")


def test_telefone_curto_sem_pan_preserva_sufixo_apos_barra() -> None:
    assert sanitizar("+49 411111/1234") == "<redigido>/1234"


def test_cassete_nao_grava_sufixo_de_pan_apos_telefone_curto(tmp_path: Path) -> None:
    pan = _pan_sintetico(comprimento=13, prefixo_digitos="411111" + "0" * 6)
    texto = "+49 411111/" + pan[6:]
    cassete = CasseteHTTP()

    cassete.registrar(
        contexto="teste-publico",
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao={"mensagem": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "pan-sobreposto.json"
    cassete.salvar(caminho)

    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    mensagem = serializado["respostas"][0]["corpo_requisicao"]["mensagem"]
    assert mensagem == "<redigido>"
    assert pan[-7:] not in caminho.read_text(encoding="utf-8")


def test_pan_apos_telefone_com_cauda_longa_nao_escapa_do_cassete(tmp_path: Path) -> None:
    pan = "411111" + "0" * 6 + "8"
    cauda = "5334506787390"
    texto = "+49 411111/" + pan[6:] + cauda
    payload = {"mensagem": texto}
    esperado = "<redigido>" + cauda
    cassete = CasseteHTTP()

    assert sanitizar(texto) == esperado

    cassete.registrar(
        contexto="teste-publico",
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao=payload,
        status=200,
        cabecalhos={},
        corpo_resposta=payload,
    )
    resposta_memoria = cassete.reproduzir(
        contexto="teste-publico",
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao=payload,
    )

    assert resposta_memoria.corpo_requisicao == {"mensagem": esperado}
    assert resposta_memoria.corpo_resposta == {"mensagem": esperado}

    caminho = tmp_path / "pan-telefone-cauda-longa.json"
    cassete.salvar(caminho)
    texto_cassete = caminho.read_text(encoding="utf-8")
    assert pan[6:] not in texto_cassete
    assert cauda in texto_cassete

    reaberto = CasseteHTTP.abrir(caminho)
    resposta_persistida = reaberto.reproduzir(
        contexto="teste-publico",
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao=payload,
    )
    assert resposta_persistida.corpo_requisicao == {"mensagem": esperado}
    assert resposta_persistida.corpo_resposta == {"mensagem": esperado}


@pytest.mark.parametrize("separador", ["/", "_", "\u115f", "\u2212"])
def test_pan_apos_separador_na_fronteira_de_telefone_ddi_no_limite(
    separador: str,
) -> None:
    pan = _pan_sintetico(comprimento=16, prefixo_digitos="4" + "0" * 14)
    # DDI 49 com 15 dígitos já chegou ao máximo; só o último 4 se sobrepõe ao PAN.
    telefone = "+" + "".join(("49", "1234567890", "124"))
    texto = telefone + separador + pan[1:]

    assert sanitizar(texto) == "<redigido>"


@pytest.mark.parametrize("separador", ["\u115f", "\u2212"])
def test_telefone_internacional_com_separador_unicode_visivel_e_redigido(
    separador: str,
) -> None:
    texto = "+1 (4" + separador + "15) 555-0144"

    assert sanitizar(texto) == "<redigido>"


@pytest.mark.parametrize(
    "texto",
    [
        "+1 (212) 555-014111111111111111",
        "+351 021 806759649826438453",
    ],
)
def test_pan_que_comeca_dentro_do_telefone_e_redigido_por_inteiro(texto: str) -> None:
    assert sanitizar(texto) == "<redigido>"


def _vetores_pan_sobreposto(
    separadores_telefone: tuple[str, ...],
    separadores_pan: tuple[str, ...],
    sufixos: tuple[str, ...] | None = None,
) -> tuple[list[tuple[str, str, int, str]], set[tuple[str, int]], set[str]]:
    sorteio = random.Random(12345)
    prefixos = (("4", 16), ("4", 13), ("51", 16), ("34", 15), ("6011", 16), ("675964", 16))
    vetores: list[tuple[str, str, int, str]] = []
    tipos_pan_vistos: set[tuple[str, int]] = set()
    separadores_vistos: set[str] = set()
    for _ in range(500):
        sobreposicao = sorteio.randint(1, 10)
        iin, comprimento = sorteio.choice(prefixos)
        pan = _pan_sintetico(iin=iin, comprimento=comprimento)
        tipos_pan_vistos.add((iin, comprimento))
        digitos_telefone = "12125550141"[:-sobreposicao] + pan[:sobreposicao]
        separadores_telefone_vetor = [
            sorteio.choice(separadores_telefone) for _ in range(10)
        ]
        separadores_vistos.update(separadores_telefone_vetor)
        telefone = "+" + "".join(
            digito + separador
            for digito, separador in zip(
                digitos_telefone[:-1], separadores_telefone_vetor, strict=True
            )
        ) + digitos_telefone[-1]
        separador_pan = sorteio.choice(separadores_pan)
        separadores_vistos.add(separador_pan)
        sufixo = sorteio.choice(sufixos) if sufixos is not None else ""
        vetores.append(
            (telefone + separador_pan + pan[sobreposicao:] + sufixo, pan, sobreposicao, sufixo)
        )
    return vetores, tipos_pan_vistos, separadores_vistos


def _indices_do_bitmap_oraculo(bitmap_base64: str) -> frozenset[int]:
    bitmap = base64.b64decode(bitmap_base64, validate=True)
    assert len(bitmap) == 63
    return frozenset(
        indice
        for indice in range(500)
        if bitmap[indice // 8] & (1 << (indice % 8))
    )


def _texto_com_cauda_pan_marcada(
    texto: str, pan: str, sobreposicao: int, sufixo: str
) -> str:
    cauda_pan = pan[sobreposicao:]
    assert texto.endswith(cauda_pan + sufixo)
    posicoes_digitos = [
        indice
        for indice, caractere in enumerate(texto)
        if caractere.isascii() and caractere.isdigit()
    ]
    inicio_cauda = posicoes_digitos[11]  # o telefone sintético tem 11 dígitos
    assert texto[inicio_cauda:].startswith(cauda_pan + sufixo)
    # Dois pontos aceitos pelo detector de cartão e ausentes dos separadores telefônicos.
    return texto[:inicio_cauda] + "".join(".." + digito for digito in cauda_pan) + sufixo


def _cauda_pan_marcada_foi_redigida(saida: str) -> bool:
    # Qualquer dígito residual da cauda mantém os dois pontos que o precedem.
    return re.search(r"\.{2,}[0-9]", saida) is None


def _indices_com_cauda_pan_redigida(
    vetores: list[tuple[str, str, int, str]],
) -> set[int]:
    redigidos: set[int] = set()
    for indice, (texto, pan, sobreposicao, sufixo) in enumerate(vetores):
        marcado = _texto_com_cauda_pan_marcada(texto, pan, sobreposicao, sufixo)
        if _cauda_pan_marcada_foi_redigida(sanitizar(marcado)):
            redigidos.add(indice)
    return redigidos


def test_oraculo_detecta_digito_residual_apos_corte_parcial() -> None:
    # Saída congelada do vetor marcado 0 em 3cfb225; o corte do telefone deixou cauda PAN.
    saida_legada = "<redigido>...0..0..0..0..0..0..0..0..3123"
    assert not _cauda_pan_marcada_foi_redigida(saida_legada)


def test_pan_sobreposto_preserva_superconjunto_legado_com_semente_fixa() -> None:
    separadores_telefone = ("", " ", "-")
    separadores_pan = ("", " ", "-", ".")
    sufixos = ("", "123", "1228")
    vetores, tipos_pan_vistos, separadores_vistos = _vetores_pan_sobreposto(
        separadores_telefone, separadores_pan, sufixos
    )

    # Hash e bitmap foram recalculados executando cassette.py e contracts.privacidade de 3cfb225
    # com dois pontos antes de cada dígito da cauda. O marcador cabe no limite de três separadores.
    hash_oraculo_marcado_3cfb225 = (
        "eed33c971321126abf8cd0708615f32e2d9665a1a28cda96bbd8687800a34e97"
    )
    bitmap_oraculo_marcado_3cfb225 = (
        "AAAAAQAAAAAAAAAAAAAAAAAAAAACAAIAAAAAAAgAAAAgAAAAAQgAAAQAAAAAAAEAAEUAAgAAAAAAAAAAAAAA"
    )
    indices_redigidos_no_baseline_3cfb225 = _indices_do_bitmap_oraculo(
        bitmap_oraculo_marcado_3cfb225
    )
    textos = "\n".join(_texto_com_cauda_pan_marcada(*vetor) for vetor in vetores)
    assert hashlib.sha256(textos.encode("utf-8")).hexdigest() == (
        hash_oraculo_marcado_3cfb225
    )
    assert len(indices_redigidos_no_baseline_3cfb225) == 13
    assert tipos_pan_vistos == {
        ("4", 16),
        ("4", 13),
        ("51", 16),
        ("34", 15),
        ("6011", 16),
        ("675964", 16),
    }
    assert separadores_vistos == set(separadores_telefone + separadores_pan)
    assert "." not in separadores_telefone

    for texto, pan, sobreposicao, _ in vetores:
        pan_marcado = pan[:sobreposicao] + "".join(
            ".." + digito for digito in pan[sobreposicao:]
        )
        assert contem_cartao(pan_marcado)
        digitos = "".join(c for c in texto if c.isascii() and c.isdigit())
        inicio_pan = 11 - sobreposicao  # DDI 1: telefone reconhecido tem 11 dígitos.
        fim_pan = inicio_pan + len(pan)
        assert digitos[inicio_pan:fim_pan] == pan
        assert inicio_pan < 11 < fim_pan
        soma_luhn = 0
        for indice_digito, caractere in enumerate(reversed(pan)):
            digito = int(caractere)
            if indice_digito % 2:
                digito *= 2
                if digito > 9:
                    digito -= 9
            soma_luhn += digito
        assert soma_luhn % 10 == 0

    indices_redigidos_no_head = _indices_com_cauda_pan_redigida(vetores)
    assert indices_redigidos_no_baseline_3cfb225 <= indices_redigidos_no_head
    assert indices_redigidos_no_head == frozenset(range(500))


def test_pan_sobreposto_preserva_oraculo_unicode_com_semente_fixa() -> None:
    separadores = (
        "",
        " ",
        "-",
        "/",
        "_",
        "\u2800",
        "\u0301",
        "\u20e3",
        "\u2014",
        "\u3164",
        "\u115f",
        "\u2212",
        "\u00a0",
        "\t",
        "\u200b",
    )
    vetores, tipos_pan_vistos, separadores_vistos = _vetores_pan_sobreposto(
        separadores, separadores
    )

    # Bitmap histórico medido sobre o corpus marcado; cauda conta como redigida somente quando
    # nenhum dígito, precedido pelos dois pontos sentinela, sobrevive na saída.
    hash_oraculo_unicode_marcado_3cfb225 = (
        "affb9884bbf36d90cc85b78c8bf4a65d2106275a4b342e856955c5e0a73ff1bb"
    )
    bitmap_oraculo_unicode_marcado_3cfb225 = (
        "///v/f////3////73///3//X//5/7///////////v//3/v//3/7v/v/v///v/////3f//6/////+v/////8P"
    )
    indices_redigidos_no_baseline_unicode_3cfb225 = _indices_do_bitmap_oraculo(
        bitmap_oraculo_unicode_marcado_3cfb225
    )
    textos = "\n".join(_texto_com_cauda_pan_marcada(*vetor) for vetor in vetores)
    assert hashlib.sha256(textos.encode("utf-8")).hexdigest() == (
        hash_oraculo_unicode_marcado_3cfb225
    )
    assert len(indices_redigidos_no_baseline_unicode_3cfb225) == 474
    assert tipos_pan_vistos == {
        ("4", 16),
        ("4", 13),
        ("51", 16),
        ("34", 15),
        ("6011", 16),
        ("675964", 16),
    }
    assert separadores_vistos == set(separadores)

    indices_redigidos_no_head = _indices_com_cauda_pan_redigida(vetores)
    assert indices_redigidos_no_baseline_unicode_3cfb225 <= indices_redigidos_no_head
    assert indices_redigidos_no_head == frozenset(range(500))


def test_pan_sobreposto_preserva_oraculo_unicode_com_sufixos_com_semente_fixa() -> None:
    separadores = (
        "",
        " ",
        "-",
        "/",
        "_",
        "\u2800",
        "\u0301",
        "\u20e3",
        "\u2014",
        "\u3164",
        "\u115f",
        "\u2212",
        "\u00a0",
        "\t",
        "\u200b",
    )
    sufixos = ("", "123", "1228")
    vetores, tipos_pan_vistos, separadores_vistos = _vetores_pan_sobreposto(
        separadores, separadores, sufixos
    )

    hash_oraculo_unicode_sufixos_marcado_3cfb225 = (
        "642cd56240667b8b196f2ef433895b6c7c2d34440086ea6a9f6eb5fc950c50cb"
    )
    bitmap_oraculo_unicode_sufixos_marcado_3cfb225 = (
        "WNyQdBGAGMigAQVSDgtBMQ7n9sElCCFIVKEPE0AKUssADQLKZQACcIPIaWAARAAErTUplESUEBAFBFUFGjQP"
    )
    indices_redigidos_no_baseline_unicode_sufixos_3cfb225 = _indices_do_bitmap_oraculo(
        bitmap_oraculo_unicode_sufixos_marcado_3cfb225
    )
    textos = "\n".join(_texto_com_cauda_pan_marcada(*vetor) for vetor in vetores)
    assert hashlib.sha256(textos.encode("utf-8")).hexdigest() == (
        hash_oraculo_unicode_sufixos_marcado_3cfb225
    )
    assert len(indices_redigidos_no_baseline_unicode_sufixos_3cfb225) == 163
    assert tipos_pan_vistos == {
        ("4", 16),
        ("4", 13),
        ("51", 16),
        ("34", 15),
        ("6011", 16),
        ("675964", 16),
    }
    assert separadores_vistos == set(separadores)

    indices_redigidos_no_head = _indices_com_cauda_pan_redigida(vetores)
    assert indices_redigidos_no_baseline_unicode_sufixos_3cfb225 <= (
        indices_redigidos_no_head
    )
    assert indices_redigidos_no_head == frozenset(range(500))


@pytest.mark.parametrize("sufixo", ["123", "1228"], ids=["cvv", "validade"])
def test_pan_sobreposto_termina_antes_de_segredo_numerico_colado(sufixo: str) -> None:
    pan = _pan_sintetico(prefixo_digitos="4" + "0" * 14)
    sobreposicao = 5
    digitos_telefone = "12125550141"[:-sobreposicao] + pan[:sobreposicao]
    telefone = (
        f"+{digitos_telefone[0]} ({digitos_telefone[1:4]}) "
        f"{digitos_telefone[4:7]}-{digitos_telefone[7:]}"
    )

    assert sanitizar(telefone + pan[sobreposicao:] + sufixo) == "<redigido>" + sufixo


@pytest.mark.parametrize("sufixo", ["abc", "_tag", "é", "ñ"])
def test_telefone_com_letra_ou_underscore_adjacente_nao_e_reconhecido(sufixo: str) -> None:
    texto = "".join(("+1 (", "415) 555-", "0144", sufixo))

    assert sanitizar(texto) == texto


def test_celular_nacional_sem_ddd_so_e_redigido_no_contexto_de_ligacao() -> None:
    assert sanitizar("ligue 98765-4321") == "ligue <redigido>"
    assert sanitizar("pedido 98765-4321") == "pedido 98765-4321"


def test_documentos_mascarados_sao_redigidos_em_campos_preservados() -> None:
    cpf = _cpf_sintetico()
    cpf_mascarado = cpf[:3] + "." + cpf[3:6] + "." + cpf[6:9] + "-" + cpf[9:]
    cnpj = _cnpj_sintetico()
    payload = {
        "from": "CPF: " + cpf_mascarado,
        "template": {"name": "CNPJ: " + cnpj},
        "id": "wamid.ficticio-0001",
    }

    resultado = sanitizar(payload)

    assert cpf_mascarado not in str(resultado)
    assert cnpj not in str(resultado)
    assert resultado["id"] == payload["id"]


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda pan: {"from": pan}, id="from"),
        pytest.param(lambda pan: {"to": pan}, id="to"),
        pytest.param(lambda pan: {"customer_id": pan}, id="customer_id"),
        pytest.param(lambda pan: {"id": pan}, id="id"),
        pytest.param(lambda pan: {"wa_id": pan}, id="wa_id"),
        pytest.param(lambda pan: {"idempotency_key": pan}, id="idempotency_key"),
        pytest.param(lambda pan: {"recipient_type": pan}, id="recipient_type"),
        pytest.param(lambda pan: {"token_type": pan}, id="token_type"),
        pytest.param(lambda pan: {"template": {"name": pan}}, id="template-name"),
        pytest.param(lambda pan: {"error": {"code": int(pan)}}, id="error-code"),
        pytest.param(lambda pan: {"language": {"code": pan}}, id="language-code"),
    ],
)
def test_pan_em_qualquer_escalar_preservado_falha_fechado(payload: object) -> None:
    pan = _pan_sintetico()
    estrutura = payload(pan)  # type: ignore[operator]

    with pytest.raises(ValueError, match="cassete contém PAN em campo estruturado") as erro:
        sanitizar(estrutura)

    assert pan not in str(erro.value)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda wamid: {"id": wamid}, id="id"),
        pytest.param(lambda wamid: {"context": {"id": wamid}}, id="context-id"),
        pytest.param(lambda wamid: {"statuses": [{"id": wamid}]}, id="statuses-id"),
        pytest.param(lambda wamid: {"idempotency_key": wamid}, id="idempotency-key"),
    ],
)
def test_wamid_real_em_escalar_preservado_falha_fechado(payload: object) -> None:
    wamid = "WAMID." + "A" * 24
    estrutura = payload(wamid)  # type: ignore[operator]

    with pytest.raises(ValueError, match="cassete contém WAMID real em campo preservado") as erro:
        sanitizar(estrutura)

    assert wamid not in str(erro.value)


def test_registrar_recusa_wamid_real_sem_reter_resposta_ou_impressao() -> None:
    wamid = "wamid." + "A" * 24
    cassete = CasseteHTTP()

    with pytest.raises(ValueError, match="cassete contém WAMID real em campo preservado") as erro:
        cassete.registrar(
            contexto="teste-publico",
            metodo="POST",
            url="https://example.test/v1/messages",
            corpo_requisicao={},
            status=200,
            cabecalhos={},
            corpo_resposta={"id": wamid},
        )

    assert wamid not in str(erro.value)
    assert cassete._respostas == []
    assert cassete._impressao_requisicoes == []


def test_wamid_sintetico_curto_continua_preservado() -> None:
    wamid = "wamid.ficticio-0001"
    payload = {"id": wamid, "context": {"id": wamid}}

    assert sanitizar(payload) == payload


def test_abrir_fixture_com_wamid_real_falha_sem_eco(tmp_path: Path) -> None:
    wamid = "wamid." + "A" * 24
    caminho = tmp_path / "wamid-real.json"
    caminho.write_text(
        json.dumps(
            {
                "versao": CasseteHTTP.VERSAO,
                "respostas": [
                    {
                        "contexto": "teste-publico",
                        "metodo": "GET",
                        "url": "https://example.test/v1/messages",
                        "corpo_requisicao": None,
                        "status": 200,
                        "cabecalhos": {},
                        "corpo_resposta": {"id": wamid},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="cassete contém WAMID real em campo preservado") as erro:
        CasseteHTTP.abrir(caminho)

    assert wamid not in str(erro.value)


@pytest.mark.parametrize(
    ("iin", "comprimento"), [("4", 16), ("51", 16), ("34", 15), ("6011", 16)]
)
def test_pan_luhn_nas_faixas_iin_aprovadas_falha_em_campo_preservado(
    iin: str, comprimento: int
) -> None:
    pan = _pan_sintetico(iin, comprimento)

    with pytest.raises(ValueError, match="cassete contém PAN em campo estruturado") as erro:
        sanitizar({"from": pan})

    assert pan not in str(erro.value)


@pytest.mark.parametrize(
    ("fabrica", "chave"),
    [
        pytest.param(lambda pan: {"profile": {"name": pan}}, "name", id="profile-name"),
        pytest.param(lambda pan: {"phone": pan}, "phone", id="phone"),
        pytest.param(lambda pan: {"email": pan}, "email", id="email"),
    ],
)
def test_pan_em_chave_pii_nao_preservada_e_redigido_por_chave(
    fabrica: Callable[[str], dict[str, Any]], chave: str
) -> None:
    pan = _pan_sintetico()
    entrada = fabrica(pan)

    resultado = sanitizar(entrada)

    assert pan not in str(resultado)
    if chave == "name":
        assert resultado["profile"]["name"] == "<redigido>"
    else:
        assert resultado[chave] == "<redigido>"


@pytest.mark.parametrize("chave", ["number", "identification"])
def test_pan_em_campos_explicitos_de_cartao_continua_falhando_fechado(chave: str) -> None:
    pan = _pan_sintetico()

    with pytest.raises(ValueError, match="cassete contém PAN em campo estruturado") as erro:
        sanitizar({chave: pan})

    assert pan not in str(erro.value)


def test_valores_legitimos_telefone_e_identificadores_nao_sao_classificados_como_pan() -> None:
    payload = {
        "id": "mensagem-sintetica-42",
        "from": "+1 (415) 555-0144",
        "customer_id": "empresa-42",
        "template": {"name": "boas_vindas_publica"},
    }

    resultado = sanitizar(payload)

    assert resultado["id"] == payload["id"]
    assert resultado["customer_id"] == payload["customer_id"]
    assert resultado["template"] == payload["template"]
    assert resultado["from"] == "<redigido>"


def test_registro_rejeita_pan_preservado_sem_reter_resposta() -> None:
    pan = _pan_sintetico()
    cassete = CasseteHTTP()

    with pytest.raises(ValueError, match="cassete contém PAN em campo estruturado") as erro:
        cassete.registrar(
            contexto="teste-publico",
            metodo="POST",
            url="https://example.test/v1/messages",
            corpo_requisicao={"from": pan},
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )

    assert pan not in str(erro.value)
    assert cassete._respostas == []


def test_jsons_sequenciais_apos_prefixo_sao_todos_sanitizados() -> None:
    primeiro = "segredo-primeiro-ficticio"
    segundo = "segredo-segundo-ficticio"
    texto = (
        'Resposta: {"access_token":"' + primeiro + '"}; '
        '{"client_secret":"' + segundo + '"}; fim.'
    )

    resultado = sanitizar(texto)

    assert primeiro not in resultado
    assert segundo not in resultado
    assert resultado.endswith("; fim.")


@pytest.mark.parametrize(
    "codigo",
    [
        "from connectors._testing.cassette import sanitizar; sanitizar('a.' * 99999 + 'x')",
        "from connectors._testing.cassette import sanitizar; sanitizar('Bearer ' * 28571 + 'xx')",
        "from connectors._testing.cassette import sanitizar; sanitizar('xapp-' + 'a' * 199994)",
        "from connectors._testing.cassette import sanitizar; sanitizar('/a' * 99999 + 'x')",
        "from connectors._testing.cassette import sanitizar; sanitizar('+1 ' * 66666 + 'x')",
        "from connectors._testing.cassette import sanitizar; "
        "sanitizar(''.join(('+1 (', '415) 555-', '0144', '1' * 199980)))",
    ],
    ids=["email", "portador", "token", "url", "telefone", "telefone-com-sufixo-longo"],
)
def test_familias_de_regex_terminam_abaixo_do_limite_de_texto(codigo: str) -> None:
    _assert_subprocess_termina(codigo)


def test_registrar_recusa_payload_cuja_redacao_inflaria_acima_do_limite() -> None:
    cassete = CasseteHTTP()
    # O bruto fica abaixo de 1 MB; as substituições repetidas o levariam acima do limite.
    corpo = {"eventos": [{"authorization": "x"} for _ in range(40_000)]}

    with pytest.raises(ValueError, match="cassete excede o tamanho permitido"):
        cassete.registrar(
            contexto="teste-publico",
            metodo="POST",
            url="https://example.test/v1/events",
            corpo_requisicao=None,
            status=200,
            cabecalhos={},
            corpo_resposta=corpo,
        )

    assert cassete._respostas == []


def test_url_aninhada_acima_do_limite_falha_fechado_sem_ecoar_segredo() -> None:
    segredo = "segredo-profundo-ficticio"
    url = "https://example.test/v1/items?token=" + segredo
    for _ in range(12):
        url = "https://example.test/v1/redirect?next=" + quote(url, safe="")

    resultado = sanitizar(url)

    assert segredo not in resultado


@pytest.mark.parametrize("chave", ["passcode", "pass_code"])
def test_passcode_e_pass_code_redigem_objeto_e_atribuicao(chave: str) -> None:
    segredo = "credencial-curta-ficticia"

    assert sanitizar({chave: segredo}) == {chave: "<redigido>"}
    assert segredo not in sanitizar(f"{chave}={segredo}")


def _texto_pan_sobreposto_com_invisiveis(invisivel: str) -> tuple[str, str]:
    pan = _pan_sintetico()
    sobreposicao = 5
    digitos_telefone = "12125550141"[:-sobreposicao] + pan[:sobreposicao]
    telefone = (
        f"+{digitos_telefone[0]} {digitos_telefone[1:4]}{invisivel} "
        f"{digitos_telefone[4:7]}-{digitos_telefone[7:]}"
    )
    return telefone + pan[sobreposicao:], pan


@pytest.mark.parametrize(
    "invisivel",
    ["\u2060", "\u200d", "\ufeff", "\u034f", "\u20dd"],
    ids=[
        "word-joiner-cf",
        "zero-width-joiner-cf",
        "bom-cf",
        "grapheme-joiner-mn",
        "enclosing-circle-me",
    ],
)
def test_pan_sobreposto_a_telefone_redige_cf_mn_me_e_mapeia_offsets(
    invisivel: str,
) -> None:
    texto, pan = _texto_pan_sobreposto_com_invisiveis(invisivel * 12)

    resultado = sanitizar(texto)

    assert resultado == "<redigido>"
    assert pan not in resultado


@pytest.mark.parametrize(
    "invisivel", ["\u2060", "\u034f", "\u20dd"], ids=["cf", "mn", "me"]
)
def test_telefone_com_cf_mn_me_sem_pan_redige_telefone_e_preserva_vizinho(
    invisivel: str,
) -> None:
    telefone = f"+1 415{invisivel * 12} 555-0144"
    texto = telefone + "/tag"

    assert not contem_cartao(texto)
    assert sanitizar(texto) == "<redigido>/tag"


def test_cassete_salva_abre_e_reproduz_pan_sobreposto_com_invisiveis(
    tmp_path: Path,
) -> None:
    texto, pan = _texto_pan_sobreposto_com_invisiveis("\u2060" * 12)
    contexto = "teste-vetor-invisivel"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto=contexto,
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={"text": texto},
    )
    caminho = tmp_path / "pan-invisivel.json"

    cassete.salvar(caminho)
    gravacao = caminho.read_text(encoding="utf-8")

    assert pan not in gravacao
    assert '"<redigido>"' in gravacao

    aberto = CasseteHTTP.abrir(caminho)
    resposta = aberto.reproduzir(
        contexto=contexto,
        metodo="POST",
        url="https://example.test/v1/messages",
        corpo_requisicao={"text": texto},
    )
    aberto.verificar_consumidas()

    assert resposta.corpo_requisicao == {"text": "<redigido>"}
    assert resposta.corpo_resposta == {"text": "<redigido>"}


def test_pan_sobreposto_com_invisiveis_preserva_unicode_e_e_idempotente() -> None:
    texto, pan = _texto_pan_sobreposto_com_invisiveis("\u2060" * 12)
    entrada = "ação 👩‍🍳: " + texto + " — café!"
    esperado = "ação 👩‍🍳: <redigido> — café!"

    resultado = sanitizar(entrada)

    assert resultado == esperado
    assert sanitizar(resultado) == resultado
    assert pan not in resultado


@pytest.mark.parametrize(
    "invisivel", ["\u2060", "\u034f", "\u20dd"], ids=["cf", "mn", "me"]
)
def test_telefone_com_cf_mn_me_antes_de_tag_redige_e_preserva_sufixo(
    invisivel: str,
) -> None:
    telefone = f"+1 415{invisivel * 12} 555-0144{invisivel}tag"

    assert sanitizar(telefone) == "<redigido>" + invisivel + "tag"


@pytest.mark.parametrize(
    "invisivel", ["\u2060", "\u034f", "\u20dd"], ids=["cf", "mn", "me"]
)
def test_telefone_com_cf_mn_me_apos_mais_redige(invisivel: str) -> None:
    telefone = f"+{invisivel * 12}1 415 555-0144"

    assert sanitizar(telefone) == "<redigido>"
