"""`Authorization: Digest` leva uma lista de parâmetros, não um token só (follow-up do PR #154).

Antes, só o primeiro item da lista (`username=`) saía, e `nonce`, `uri`, `opaque` e `response`
sobreviviam. Dado sintético montado em partes (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import ast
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


FORMAS_DA_REVISAO = {
    "nome_com_asterisco": f"Authorization: Digest username*=UTF-8''{USUARIO}, nonce=\"{NONCE}\", "
    f'response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}"',
    "cabecalho_dobrado": f'Authorization: Digest username="{USUARIO}",\n nonce="{NONCE}",\n '
    f'uri="{CAMINHO}",\n response="{RESPOSTA}",\n opaque="{OPACO}"',
    "cabecalho_dobrado_crlf": f'Authorization: Digest username="{USUARIO}",\r\n\tnonce="{NONCE}",'
    f'\r\n\turi="{CAMINHO}",\r\n\tresponse="{RESPOSTA}",\r\n\topaque="{OPACO}"',
    "muitos_espacos_depois_da_virgula": f'Authorization: Digest username="{USUARIO}",     '
    f'nonce="{NONCE}",      uri="{CAMINHO}",  response="{RESPOSTA}",    opaque="{OPACO}"',
    "espacos_em_volta_do_igual": f'Authorization: Digest username    =   "{USUARIO}" , '
    f'nonce  = "{NONCE}", uri="{CAMINHO}", response\t=\t"{RESPOSTA}", opaque="{OPACO}"',
    "elemento_vazio_na_lista": f'Authorization: Digest username="{USUARIO}",, nonce="{NONCE}", '
    f'uri="{CAMINHO}", response="{RESPOSTA}", opaque="{OPACO}"',
    "virgula_inicial": f'Authorization: Digest , username="{USUARIO}", nonce="{NONCE}", '
    f'uri="{CAMINHO}", response="{RESPOSTA}", opaque="{OPACO}"',
    "valor_vazio_sem_aspas": f'Authorization: Digest realm=, username="{USUARIO}", '
    f'nonce="{NONCE}", uri="{CAMINHO}", response="{RESPOSTA}", opaque="{OPACO}"',
    "nome_com_digito_ponto_e_nome_longo": f'Authorization: Digest 1x=a, x.y="b", {"n" * 40}=c, '
    f'username="{USUARIO}", nonce="{NONCE}", uri="{CAMINHO}", response="{RESPOSTA}", '
    f'opaque="{OPACO}"',
    "valor_sem_aspas_com_menor_e_barra": f"Authorization: Digest uri=/a<b, x=\\y, "
    f'username="{USUARIO}", nonce="{NONCE}", response="{RESPOSTA}", opaque="{OPACO}", '
    f'z="{CAMINHO}"',
    "extendido_comeca_por_sublinhado": f"Authorization: Digest username*=UTF-8''_svc, "
    f'nonce="{NONCE}", response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", u2="{USUARIO}"',
    "extendido_com_hifen_til_exclamacao": f"Authorization: Digest username*=UTF-8''-a~b!c, "
    f'nonce="{NONCE}", response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", u2="{USUARIO}"',
    "extendido_vazio": f"Authorization: Digest username*=UTF-8'', nonce=\"{NONCE}\", "
    f'response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", u2="{USUARIO}"',
    "extendido_com_idioma_e_acento": f"Authorization: Digest username*=UTF-8'pt-br'ñandú, "
    f'nonce="{NONCE}", response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", u2="{USUARIO}"',
    "aspa_simples_no_fim_do_valor": f"Authorization: Digest nonce={NONCE}', "
    f'response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", username="{USUARIO}"',
    "aspa_simples_no_meio_do_valor": f"Authorization: Digest nonce=a'.{NONCE}, "
    f'response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", username="{USUARIO}"',
    "dobra_antes_da_virgula": f'Authorization: Digest username="{USUARIO}"\r\n\t, '
    f'nonce="{NONCE}"\n, uri="{CAMINHO}"\r\n , response="{RESPOSTA}", opaque="{OPACO}"',
    "aspa_simples_e_elemento_vazio": f"Authorization: Digest nonce={NONCE}',,response={RESPOSTA}, "
    f'opaque="{OPACO}", uri="{CAMINHO}", username="{USUARIO}"',
    "extendido_vazio_e_elemento_vazio": f"Authorization: Digest username*=UTF-8'',,"
    f'nonce="{NONCE}", response="{RESPOSTA}", opaque="{OPACO}", uri="{CAMINHO}", u2="{USUARIO}"',
    "aspa_simples_virgula_espaco_virgula": f"Authorization: Digest nonce={NONCE}', ,response="
    f'{RESPOSTA}, opaque="{OPACO}", uri="{CAMINHO}", username="{USUARIO}"',
    "aspa_simples_dobra_e_elementos_vazios": f"Authorization: Digest nonce={NONCE}',\r\n ,\r\n "
    f'response={RESPOSTA}, opaque="{OPACO}", uri="{CAMINHO}", username="{USUARIO}"',
}


@pytest.mark.parametrize("texto", list(FORMAS_DA_REVISAO.values()), ids=list(FORMAS_DA_REVISAO))
def test_digest_formas_da_revisao_de_seguranca(texto: str) -> None:
    saneado = sanear_texto(texto)

    _nada_sobrevive(saneado.texto)
    assert saneado.texto.startswith("Authorization: Digest")
    assert saneado.texto.count(SEGREDO) == 1
    assert sanear_texto(saneado.texto).texto == saneado.texto


def test_digest_com_quebra_logo_depois_do_esquema() -> None:
    saneado = sanear_texto(f'Authorization: Digest\n username="{USUARIO}", response="{RESPOSTA}"')

    _nada_sobrevive(saneado.texto)
    assert sanear_texto(saneado.texto).texto == saneado.texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        # A aspa de fora (repr de Python, JSON) não é parte do valor sem aspas.
        (
            f"{{'h': 'Authorization: Digest username={USUARIO}'}}",
            f"{{'h': 'Authorization: Digest {SEGREDO}'}}",
        ),
        (f"('Authorization: Digest response={RESPOSTA}')", f"('Authorization: Digest {SEGREDO}')"),
        # A aspa de fora também fica quando o valor sem aspas termina antes de `,`, `;`, `>` ou `"`.
        (
            "['Authorization: Digest nc=00000001', 'Host: localhost']",
            f"['Authorization: Digest {SEGREDO}', 'Host: localhost']",
        ),
        (
            "{'h': 'Authorization: Digest qop=auth', 'pedido': 9}",
            f"{{'h': 'Authorization: Digest {SEGREDO}', 'pedido': 9}}",
        ),
        (
            f"('Authorization: Digest response={RESPOSTA}',)",
            f"('Authorization: Digest {SEGREDO}',)",
        ),
        (
            "curl -H 'Authorization: Digest nc=1'; echo ok",
            f"curl -H 'Authorization: Digest {SEGREDO}'; echo ok",
        ),
        (
            "curl -H 'Authorization: Digest nc=1'>saida",
            f"curl -H 'Authorization: Digest {SEGREDO}'>saida",
        ),
        (
            "curl -H 'Authorization: Digest nc=1' \"x\"",
            f"curl -H 'Authorization: Digest {SEGREDO}' \"x\"",
        ),
        # Texto que não é parâmetro encerra a lista.
        (
            f"Authorization: Digest response={RESPOSTA}\nHost: localhost",
            f"Authorization: Digest {SEGREDO}\nHost: localhost",
        ),
        (
            f"Authorization: Digest response={RESPOSTA},\nHost: localhost",
            f"Authorization: Digest {SEGREDO},\nHost: localhost",
        ),
    ],
)
def test_digest_nao_leva_o_que_nao_e_parametro(texto: str, esperado: str) -> None:
    assert sanear_texto(texto).texto == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "['Authorization: Digest nc=00000001', 'Host: localhost']",
        "{'h': 'Authorization: Digest qop=auth', 'pedido': 9}",
        f"('Authorization: Digest response={RESPOSTA}',)",
    ],
)
def test_digest_em_repr_de_python_continua_sendo_python_valido(texto: str) -> None:
    saneado = sanear_texto(texto).texto

    assert SEGREDO in saneado
    ast.literal_eval(saneado)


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
        "authorization: digest a=1,\n ",
        "authorization: digest " + ",  " * 3,
        "authorization: digest a*=b'',",
        "authorization: digest a=\\",
    ],
)
def test_digest_sem_retrocesso_em_200_mil_caracteres(prefixo: str) -> None:
    texto = prefixo * (200_000 // len(prefixo))

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
