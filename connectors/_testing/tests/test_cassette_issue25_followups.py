"""Regressões complementares da quinta revisão de segurança da issue #25."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from connectors._testing import CasseteHTTP, sanitizar, sanitizar_url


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


def _pan_sintetico() -> str:
    prefixo = "4" + "0" * 14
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
    [("pessoa" + "@example.test", "+1 (415) 555-2671", _pan_sintetico())],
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
    texto = "+1 (415) 555-2671 1234"

    resultado = sanitizar(texto)

    assert resultado == "<redigido> 1234"


def test_telefone_com_parenteses_desbalanceados_nao_e_redigido_como_internacional() -> None:
    texto = "+1 (415)) 555-2671"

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
    ],
    ids=["email", "portador", "token", "url", "telefone"],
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
