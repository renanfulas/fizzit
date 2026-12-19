"""`Authorization: Digest` leva uma lista de parâmetros, não um token só (follow-up do PR #154).

Antes, só o primeiro item da lista (`username=`) saía, e `nonce`, `uri`, `opaque` e `response`
sobreviviam. Dado sintético montado em partes (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import time

import pytest

from core.base.api import sanear_texto

SEGREDO = "[segredo]"
ORCAMENTO_SEGUNDOS = 1.0

NONCE = "nonce" + "TESTE" * 5 + "01"
RESPOSTA = "resp" + "TESTE" * 5 + "02"
OPACO = "opaco" + "TESTE" * 4 + "03"
USUARIO = "cliente-" + "teste"
CAMINHO = "/pedidos/" + "TESTE" + "-77"


def _lista(aspas: str = '"', separador: str = ", ") -> str:
    campos = {
        "username": USUARIO,
        "realm": "loja",
        "nonce": NONCE,
        "uri": CAMINHO,
        "response": RESPOSTA,
        "opaque": OPACO,
    }
    return separador.join(f"{chave}={aspas}{valor}{aspas}" for chave, valor in campos.items())


def _nada_sobrevive(texto: str) -> None:
    for valor in (USUARIO, NONCE, RESPOSTA, OPACO, CAMINHO):
        assert valor not in texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (f"Authorization: Digest {_lista()}", f"Authorization: Digest {SEGREDO}"),
        (f"Authorization: Digest {_lista(aspas='')}", f"Authorization: Digest {SEGREDO}"),
        (f"Authorization: Digest {_lista(aspas=chr(39))}", f"Authorization: Digest {SEGREDO}"),
        (f"authorization: digest {_lista()}", f"authorization: digest {SEGREDO}"),
        (f"Authorization: Digest {_lista(separador=',')}", f"Authorization: Digest {SEGREDO}"),
        (f"Authorization:Digest {_lista(separador=' , ')}", f"Authorization:Digest {SEGREDO}"),
        (f"authorization=Digest {_lista()}", f"authorization=Digest {SEGREDO}"),
        (f"Proxy-Authorization: Digest {_lista()}", f"Proxy-Authorization: Digest {SEGREDO}"),
        (
            f"Authorization: Digest {_lista()} recusado",
            f"Authorization: Digest {SEGREDO} recusado",
        ),
        (
            f"cabecalho Authorization: Digest {_lista()}\nHost: localhost",
            f"cabecalho Authorization: Digest {SEGREDO}\nHost: localhost",
        ),
        # Um só parâmetro e esquema sem `=`: continua saindo só a credencial.
        (f'Authorization: Digest response="{RESPOSTA}"', f"Authorization: Digest {SEGREDO}"),
        (f"Authorization: Digest {RESPOSTA}", f"Authorization: Digest {SEGREDO}"),
    ],
)
def test_digest_mascara_a_lista_inteira(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    _nada_sobrevive(saneado.texto)
    assert sanear_texto(saneado.texto).texto == saneado.texto


@pytest.mark.parametrize("barras", ["\\", "\\\\", "\\\\\\\\"])
def test_digest_dentro_de_json_escapado(barras: str) -> None:
    aspas = f'{barras}"'
    texto = f"Authorization: Digest {_lista(aspas=aspas)}"

    saneado = sanear_texto(texto)

    assert saneado.texto == f"Authorization: Digest {SEGREDO}"
    _nada_sobrevive(saneado.texto)
    assert sanear_texto(saneado.texto).texto == saneado.texto


def test_digest_em_campo_json_vai_inteiro_entre_aspas() -> None:
    texto = '{"authorization": "Digest ' + _lista(aspas='\\"') + '", "metodo": "GET"}'

    saneado = sanear_texto(texto)

    assert saneado.texto == f'{{"authorization": "{SEGREDO}", "metodo": "GET"}}'
    _nada_sobrevive(saneado.texto)


def test_parametro_fora_de_authorization_nao_muda() -> None:
    texto = f'WWW-Authenticate: Digest realm="loja", qop="auth", nonce="{NONCE}"'

    # O desafio do servidor não é credencial do cliente: esta regra só vale depois de Authorization.
    assert "realm=" in sanear_texto(texto).texto


@pytest.mark.parametrize(
    "prefixo",
    [
        "authorization: digest " + 'a="1", ',
        "authorization: digest a=",
        "authorization: digest " + 'a="',
        "Authorization: Digest " + "a=1 ",
    ],
)
def test_digest_sem_retrocesso_em_200_mil_caracteres(prefixo: str) -> None:
    texto = prefixo * (200_000 // len(prefixo))

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
