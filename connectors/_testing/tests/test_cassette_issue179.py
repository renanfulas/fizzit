from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from connectors._testing import CasseteHTTP, sanitizar


def _pares_sinteticos() -> list[tuple[str, str]]:
    return [
        (
            "Authorization",
            "Digest username=usuario-ficticio, nonce=nonce-ficticio, response=resposta-ficticia",
        ),
        (
            "Proxy-Authorization",
            "Digest username=operador-ficticio, nonce=nonce-proxy-ficticio, "
            "response=resposta-proxy-ficticia",
        ),
        ("X-Trace", "rastro-publico"),
    ]


def test_redige_repr_de_lista_de_cabecalhos_e_preserva_estrutura() -> None:
    pares = _pares_sinteticos()

    texto_sanitizado = sanitizar(repr(pares))

    assert ast.literal_eval(texto_sanitizado) == [
        ("Authorization", "<redigido>"),
        ("Proxy-Authorization", "<redigido>"),
        ("X-Trace", "rastro-publico"),
    ]
    for credencial in (
        "usuario-ficticio",
        "nonce-ficticio",
        "resposta-ficticia",
        "operador-ficticio",
        "nonce-proxy-ficticio",
        "resposta-proxy-ficticia",
    ):
        assert credencial not in texto_sanitizado


def test_json_com_lista_de_pares_de_cabecalho_preserva_json_e_redige() -> None:
    texto = json.dumps(
        [
            ["Authorization", "Digest username=usuario-ficticio, nonce=nonce-ficticio"],
            ["X-Trace", "rastro-publico"],
        ]
    )

    resultado = sanitizar(texto)

    assert json.loads(resultado) == [
        ["Authorization", "<redigido>"],
        ["X-Trace", "rastro-publico"],
    ]
    assert "usuario-ficticio" not in resultado
    assert "nonce-ficticio" not in resultado


def test_redige_repr_de_tupla_com_aspas_simples_escapadas() -> None:
    pares = (
        ("Proxy-Authorization", "Digest username='usuario-ficticio\\'x', nonce=nonce-ficticio"),
        ("X-Trace", "rastro-publico"),
    )

    texto_sanitizado = sanitizar("falha de transporte: " + repr(pares))

    prefixo, repr_sanitizado = texto_sanitizado.split(": ", maxsplit=1)
    assert prefixo == "falha de transporte"
    assert ast.literal_eval(repr_sanitizado) == (
        ("Proxy-Authorization", "<redigido>"),
        ("X-Trace", "rastro-publico"),
    )
    assert "usuario-ficticio" not in texto_sanitizado
    assert "nonce-ficticio" not in texto_sanitizado


def test_string_json_com_repr_embutido_continua_json_e_redige() -> None:
    texto = json.dumps("erro remoto: " + repr(_pares_sinteticos()))

    resultado = sanitizar(texto)

    interior = json.loads(resultado)
    estrutura = ast.literal_eval(interior.removeprefix("erro remoto: "))
    assert estrutura == [
        ("Authorization", "<redigido>"),
        ("Proxy-Authorization", "<redigido>"),
        ("X-Trace", "rastro-publico"),
    ]
    assert "usuario-ficticio" not in resultado
    assert "nonce-ficticio" not in resultado


def test_cassete_salva_e_reproduz_repr_sem_credenciais(tmp_path: Path) -> None:
    pares = _pares_sinteticos()
    corpo = "erro remoto com headers=" + repr(pares)
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="fixture-publica",
        metodo="GET",
        url="https://sandbox.example.com/recurso",
        corpo_requisicao=None,
        status=200,
        cabecalhos={"Content-Type": "text/plain"},
        corpo_resposta={"message": corpo},
    )
    caminho = tmp_path / "fixture.json"

    cassete.salvar(caminho)

    gravado = caminho.read_text(encoding="utf-8")
    assert "usuario-ficticio" not in gravado
    assert "nonce-ficticio" not in gravado
    assert "resposta-ficticia" not in gravado
    assert "operador-ficticio" not in gravado
    assert "nonce-proxy-ficticio" not in gravado
    assert "resposta-proxy-ficticia" not in gravado
    assert json.loads(gravado)["respostas"][0]["corpo_resposta"]["message"].startswith(
        "erro remoto com headers="
    )

    replay = CasseteHTTP.abrir(caminho)
    resposta = replay.reproduzir(
        contexto="fixture-publica",
        metodo="GET",
        url="https://sandbox.example.com/recurso",
        corpo_requisicao=None,
    )
    mensagem = resposta.corpo_resposta["message"]
    estrutura = ast.literal_eval(mensagem.removeprefix("erro remoto com headers="))
    assert estrutura == [
        ("Authorization", "<redigido>"),
        ("Proxy-Authorization", "<redigido>"),
        ("X-Trace", "rastro-publico"),
    ]
    replay.verificar_consumidas()


@pytest.mark.parametrize("tamanho", [200_000, 400_000])
def test_repr_grande_falha_fechado_no_limite_de_texto(tamanho: int) -> None:
    prefixo = "[(\"Authorization\", \""
    sufixo = "\")]"
    texto = prefixo + ("x" * (tamanho - len(prefixo) - len(sufixo))) + sufixo

    assert len(texto) == tamanho
    assert sanitizar(texto) == "<redigido>"
