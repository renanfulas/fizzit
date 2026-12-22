"""`Authorization: Digest` leva uma lista de parâmetros, não um token só (follow-up do PR #154).

Antes, só o primeiro item da lista (`username=`) saía, e `nonce`, `uri`, `opaque` e `response`
sobreviviam. Dado sintético montado em partes (tests/test_sem_dados_sensiveis.py).
"""

from __future__ import annotations

import ast
import random
import string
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
    "separador",
    [" \r\n ", " \r\n", "\t\r\n\t", " \n ", "  \t\r\n \t", "\t\n\t", " \r\n\t"],
)
def test_digest_com_espaco_antes_da_dobra_de_linha(separador: str) -> None:
    for cabecalho in ("Authorization", "authorization", "Proxy-Authorization"):
        saneado = sanear_texto(f"{cabecalho}: Digest{separador}{_lista()}")

        _nada_sobrevive(saneado.texto)
        assert saneado.texto.count(SEGREDO) == 1
        assert sanear_texto(saneado.texto).texto == saneado.texto


def test_digest_com_espaco_antes_da_dobra_preserva_o_que_vem_depois() -> None:
    saneado = sanear_texto(f"Authorization: Digest \r\n {_lista()}\r\nHost: localhost")

    _nada_sobrevive(saneado.texto)
    assert saneado.texto.endswith("\r\nHost: localhost")


@pytest.mark.parametrize("separador", [" \r\n ", "\t\r\n\t"])
def test_digest_com_espaco_antes_da_dobra_e_linear(separador: str) -> None:
    texto = f"Authorization: Digest{separador}a=1, " * 20_000

    inicio = time.perf_counter()
    sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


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


B = chr(92)
S1, S2 = "VALOR" + "-SECRETO", "OUTRO" + "-VALOR"
CABECALHOS = ["Authorization", "Proxy-Authorization"]

CAUDAS_MALFORMADAS = {
    "nome_com_simbolos_de_token": (f"nonce=abc, x+y={S1}, response={S2}", (S1, S2)),
    "nome_com_dolar_e_acento_circunflexo": (f"nonce=abc, a$b^c={S1}, response={S2}", (S1, S2)),
    "nome_com_65_caracteres": (f"{'a' * 65}=x, nonce={S1}, response={S2}", (S1, S2)),
    "nome_com_500_caracteres": (f"{'a' * 500}=x, nonce={S1}, response={S2}", (S1, S2)),
    "ponto_e_virgula_depois_de_valor_entre_aspas": (f'nonce="abc"; response={S1}', (S1,)),
    "nome_com_interrogacao": (f'nonce="abc", x?y={S1}', (S1,)),
    "nome_com_arroba": (f'nonce="{S1}", @realm="{S2}"', (S1, S2)),
    "letra_colada_ao_fecho": (f'nonce="abc"x, response={S1}', (S1,)),
    "aspa_simples_seguida_de_letra": (f"nonce='abc'x, response={S1}, opaque={S2}", (S1, S2)),
    "item_sem_igual_depois_da_virgula": (f"nonce=abc, solto, response={S1}", (S1,)),
    "valor_entre_aspas_sem_fecho": (f'nonce="{S1}, response={S2}', (S1, S2)),
    "quoted_pair_nao_fecha": (f'nonce="a{B}", response={S1}", opaque={S2}', (S1, S2)),
}


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize(
    ("cauda", "segredos"), list(CAUDAS_MALFORMADAS.values()), ids=list(CAUDAS_MALFORMADAS)
)
def test_digest_cauda_malformada_falha_fechada(
    cabecalho: str, cauda: str, segredos: tuple[str, ...]
) -> None:
    cru = f"{cabecalho}: Digest {cauda}"
    envolvidos = [cru, f"{cru}\nHost: localhost"]
    if "'" not in cauda:  # aspa simples dentro de repr com aspa simples é ambígua por natureza
        envolvidos += [f"{{'h': '{cru}', 'pedido': 9}}", f"curl -H '{cru}' http://localhost/x"]
    for texto in envolvidos:
        saneado = sanear_texto(texto).texto
        for segredo in segredos:
            assert segredo not in saneado, texto
        assert sanear_texto(saneado).texto == saneado


def test_digest_cauda_malformada_preserva_o_que_vem_depois_do_cabecalho() -> None:
    cru = f"Authorization: Digest nonce=abc, x+y={S1}"

    assert sanear_texto(f"{cru}\nHost: localhost").texto == (
        f"Authorization: Digest {SEGREDO}\nHost: localhost"
    )
    assert sanear_texto(f"{{'h': '{cru}', 'pedido': 9}}").texto == (
        f"{{'h': 'Authorization: Digest {SEGREDO}', 'pedido': 9}}"
    )
    assert sanear_texto(f'{{"h": "{cru}", "pedido": 9}}').texto == (
        f'{{"h": "Authorization: Digest {SEGREDO}", "pedido": 9}}'
    )
    assert sanear_texto(f"curl -H '{cru}' http://localhost/x").texto == (
        f"curl -H 'Authorization: Digest {SEGREDO}' http://localhost/x"
    )


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_quoted_pair_duas_barras_fecham_o_valor(cabecalho: str) -> None:
    texto = (
        f'{cabecalho}: Digest username="user-FIC", nonce="nonce-FIC{B * 2}", '
        f'response="response-FIC", opaque="opaque-FIC" | trailing'
    )

    saneado = sanear_texto(texto).texto

    assert saneado == f"{cabecalho}: Digest {SEGREDO} | trailing"
    assert sanear_texto(saneado).texto == saneado


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_quoted_pair_barra_e_aspa_nao_fecham_o_valor(cabecalho: str) -> None:
    texto = f'{cabecalho}: Digest nonce="a{B}"b", response="{S1}", opaque="{S2}" | fim'

    saneado = sanear_texto(texto).texto

    assert S1 not in saneado
    assert S2 not in saneado
    assert saneado.endswith(" | fim")


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_quoted_pair_em_json_escapado(cabecalho: str) -> None:
    interno = f'username=\\"u\\", nonce=\\"n{B * 4}\\", response=\\"{S1}\\"'
    texto = f'{{"h": "{cabecalho}: Digest {interno}", "pedido": 9}}'

    saneado = sanear_texto(texto).texto

    assert S1 not in saneado
    assert saneado == f'{{"h": "{cabecalho}: Digest {SEGREDO}", "pedido": 9}}'


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_valor_sem_aspas_que_comeca_por_aspa_simples(cabecalho: str) -> None:
    texto = f"{cabecalho}: Digest nonce='abc'x, response={S1}, opaque={S2}"

    saneado = sanear_texto(texto).texto

    assert saneado == f"{cabecalho}: Digest {SEGREDO}"


def test_digest_malformado_nao_muda_outros_esquemas() -> None:
    assert sanear_texto('WWW-Authenticate: Digest realm="a", x?y=1').texto == (
        'WWW-Authenticate: Digest realm="a", x?y=1'
    )
    assert sanear_texto(f"Authorization: Basic {S1}").texto == f"Authorization: Basic {SEGREDO}"
    assert sanear_texto(f"Authorization: Bot {S1}").texto == f"Authorization: {SEGREDO}"


def test_digest_malformado_e_linear() -> None:
    for unidade in ('a="x"; ', "a?b=1, ", f"{'n' * 300}=v, ", f'a="{B}", '):
        texto = "Authorization: Digest nonce=abc, " + unidade * (400_000 // len(unidade))
        inicio = time.perf_counter()
        sanear_texto(texto)
        assert time.perf_counter() - inicio < 2 * ORCAMENTO_SEGUNDOS


@pytest.mark.parametrize(
    "unidade",
    [
        "'Authorization: Digest a=b' ",
        "'Proxy-Authorization: Digest a=b' ",
        "'Authorization\tDigest a=b' ",
        "'Authorization\\tDigest a=b' ",
        '"Authorization: Digest a="b" ',
        '"Authorization: Digest username=u" status=200 ',
        "Authorization: Digest a=b ",
    ],
)
def test_digest_repetido_na_mesma_linha_e_linear(unidade: str) -> None:
    """Cada cabeçalho repetido não pode reler a linha inteira (era quadrático no 6fb0924)."""
    texto = unidade * (400_000 // len(unidade))
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < 2 * ORCAMENTO_SEGUNDOS

    tempos = []
    for repeticoes in (1000, 4000):
        inicio = time.perf_counter()
        sanear_texto(unidade * repeticoes)
        tempos.append(max(time.perf_counter() - inicio, 0.001))
    assert tempos[1] / tempos[0] < 9


def test_digest_propriedade_nenhum_segredo_sobrevive_depois_do_primeiro_parametro() -> None:
    sorteio = random.Random(20261221)
    tchar = string.ascii_letters + string.digits + "!#$%&*+-.^_`|~"
    # Sem espaço, vírgula nem `=` no nome: eles dividem a lista de verdade.
    estranhos = tchar + "?@;:/<>()[]{}\\'\""
    for _ in range(1500):
        itens = []
        segredos = []
        solto = sorteio.choice(["", '"', "'", "]", 'x"', '" ', "[ '", "[", "x'"])
        # Aspa dentro de um nome, com aspa solta antes do cabeçalho, é ambígua com o delimitador de
        # verdade (limite documentado no README); os outros caracteres estranhos seguem.
        proibidos = "\"'" if any(c in solto for c in "\"'") else ""
        alfabeto = "".join(c for c in estranhos if c not in proibidos)
        separador = sorteio.choice([", ", ",", " , ", ",\n ", "; ", " "])
        if "," not in separador:  # sem vírgula, só `nome=` de token continua a lista
            alfabeto = tchar
        for numero in range(sorteio.randint(1, 6)):
            nome = "".join(sorteio.choices(alfabeto, k=sorteio.randint(1, 70))).strip()
            segredo = f"SEGREDOFIC{numero}X" + "".join(sorteio.choices(string.ascii_letters, k=6))
            segredos.append(segredo)
            forma = sorteio.choice(["{n}={s}", '{n}="{s}"', "{n}='{s}'", '{n}="{s}{b}{b}"'])
            itens.append(forma.format(n=nome, s=segredo, b=B))
        cabecalho = sorteio.choice(CABECALHOS)
        texto = f"{solto}{cabecalho}: Digest nonce=abc{separador}" + separador.join(itens)
        saneado = sanear_texto(texto).texto
        # Espaço sem vírgula entre `nome=valor` continua a lista; a falha leva o resto.
        for segredo in segredos:
            assert segredo not in saneado, texto


Q = chr(34)
S3 = "TERCEIRO" + "-VALOR"
LISTA_COM_ASPAS = f'username="{S1}", nonce="{S2}", response="{S3}"'
LISTA_COM_ASPA_SIMPLES = f"username='{S1}', nonce='{S2}', response='{S3}'"
PREFIXOS_SOLTOS = [
    Q, "'", f"x{Q}", f"{Q} ", "' ", "y'", f"[{Q}", "[", f"{B}{Q}", f"x{B}{Q}", f"{B}{Q} ",
]  # fmt: skip


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize("prefixo", PREFIXOS_SOLTOS)
@pytest.mark.parametrize("lista", [LISTA_COM_ASPAS, LISTA_COM_ASPA_SIMPLES])
def test_digest_com_aspa_solta_antes_do_cabecalho_falha_fechada(
    cabecalho: str, prefixo: str, lista: str
) -> None:
    cru = f"{prefixo}{cabecalho}: Digest {lista}"
    envolvidos = [cru, f"{cru}\nHost: localhost", f"{{'h': {Q}{cru}{Q}}}", f"{{{Q}m{Q}: {Q}{cru}"]
    for texto in envolvidos:
        saneado = sanear_texto(texto).texto
        for segredo in (S1, S2, S3):
            assert segredo not in saneado, texto
        assert sanear_texto(saneado).texto == saneado


def test_digest_o_caso_da_revisao_com_aspa_solta() -> None:
    texto = f'"Authorization: Digest {LISTA_COM_ASPAS}'

    assert sanear_texto(texto).texto == f'"Authorization: Digest {SEGREDO}'


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_aspa_solta_em_json_com_aspa_impar_escapada(cabecalho: str) -> None:
    interno = f"{B}{Q}{cabecalho}: Digest username={B}{Q}{S1}{B}{Q}, nonce={B}{Q}{S2}{B}{Q}"
    for texto in (f"{{{Q}m{Q}:{Q}{interno}", f"{{{Q}m{Q}:{Q}{interno}{Q}}}"):
        saneado = sanear_texto(texto).texto
        assert S1 not in saneado
        assert S2 not in saneado


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_delimitador_de_fora_valido_continua_preservado(cabecalho: str) -> None:
    lista = f"username={Q}{S1}{Q}, nonce={Q}{S2}{Q}"
    casos = {
        f"{{'h': '{cabecalho}: Digest {lista}', 'pedido': 9}}": (
            f"{{'h': '{cabecalho}: Digest {SEGREDO}', 'pedido': 9}}"
        ),
        f"curl -H '{cabecalho}: Digest {lista}' http://localhost/x": (
            f"curl -H '{cabecalho}: Digest {SEGREDO}' http://localhost/x"
        ),
        f"[{Q}{cabecalho}: Digest {lista}{Q}]": f"[{Q}{cabecalho}: Digest {SEGREDO}{Q}]",
        f"({Q}{cabecalho}: Digest {lista}{Q})": f"({Q}{cabecalho}: Digest {SEGREDO}{Q})",
        f"{Q}{cabecalho}: Digest {lista}{Q}": f"{Q}{cabecalho}: Digest {SEGREDO}{Q}",
    }
    for texto, esperado in casos.items():
        assert sanear_texto(texto).texto == esperado


def test_digest_aspa_solta_e_linear() -> None:
    for prefixo in (Q, f"x{Q}", "'"):
        texto = f"{prefixo}Authorization: Digest " + 'a="x", ' * 60_000
        inicio = time.perf_counter()
        sanear_texto(texto)
        assert time.perf_counter() - inicio < 2 * ORCAMENTO_SEGUNDOS


CASOS_P2 = [
    'realm=" a", nonce="{s}"',
    "realm=' a', nonce='{s}'",
    'username=" segredo", nonce="{s}"',
    'username=":", nonce="{s}"',
    'username="<x", nonce="{s}"',
    'realm="x"}}, nonce="{s}"',
    'username="u" nonce="{s}", response="{s}"',
    'username="u"\tnonce="{s}"',
    "username='u' nonce='{s}', response='{s}'",
]


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize("caso", CASOS_P2)
@pytest.mark.parametrize("prefixo", ["", Q, "'", f"x{Q}"])
def test_digest_aspa_de_abertura_e_parametros_so_com_espaco(
    cabecalho: str, caso: str, prefixo: str
) -> None:
    lista = caso.format(s=S1)
    cru = f"{prefixo}{cabecalho}: Digest {lista}"
    for texto in (cru, f"{cru}\nHost: localhost", f"{{'h': {Q}{cru}{Q}}}"):
        saneado = sanear_texto(texto).texto
        assert S1 not in saneado, texto
        assert sanear_texto(saneado).texto == saneado


def test_digest_p2_com_sementes_fixas() -> None:
    sorteio = random.Random(20261222)
    for _ in range(300):
        cabecalho = sorteio.choice(CABECALHOS)
        prefixo = sorteio.choice(["", Q, "'", f"x{Q}", "[ '"])
        aspa = sorteio.choice([Q, "'"])
        abre = sorteio.choice([" a", ":", "<x", " ", "\t", "}", "]", ")", ";", "|", "&", "x"])
        primeiro = f"realm={aspa}{abre}{aspa}"
        segredos = [
            f"SEGREDOFIC{i}" + "".join(sorteio.choices(string.ascii_letters, k=6)) for i in range(3)
        ]
        itens = [
            primeiro,
            f"nonce={aspa}{segredos[0]}{aspa}",
            f"response={aspa}{segredos[1]}{aspa}",
        ]
        separador = sorteio.choice([", ", " ", ",", "\t"])
        texto = f"{prefixo}{cabecalho}: Digest " + separador.join(itens)
        saneado = sanear_texto(texto).texto
        for segredo in segredos[:2]:
            assert segredo not in saneado, texto


# --- espaço serializado e dobras repetidas (re-revisão do PR #171) ------------------------------

_PARAMS = f'username="{USUARIO}", response="{RESPOSTA}", nonce="{NONCE}"'
_ESPACOS_REAIS = ["\t", "\n ", "\r\n ", " \r\n ", "\t\r\n\t"]


def _serializacoes(cru: str) -> list[str]:
    import json

    return [
        repr({"h": cru}),
        json.dumps({"h": cru}),
        json.dumps([cru]),
        json.dumps(json.dumps({"h": cru})),
        repr([cru]),
    ]


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize("espaco", _ESPACOS_REAIS)
def test_digest_serializado_com_espaco_de_controle_mascara_a_lista(
    cabecalho: str, espaco: str
) -> None:
    cru = f"{cabecalho}: Digest{espaco}{_PARAMS}"
    for texto in _serializacoes(cru):
        saneado = sanear_texto(texto).texto
        _nada_sobrevive(saneado)
        assert sanear_texto(saneado).texto == saneado


@pytest.mark.parametrize("cabecalho", CABECALHOS)
def test_digest_serializado_com_separador_de_controle_entre_parametros(cabecalho: str) -> None:
    lista = f'username="{USUARIO}",\tresponse="{RESPOSTA}",\r\n nonce="{NONCE}"'
    for texto in _serializacoes(f"{cabecalho}: Digest {lista}"):
        _nada_sobrevive(sanear_texto(texto).texto)


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize(
    "espaco",
    [" \r\n \r\n ", "\r\n \n\t", "\r ", "\r \r\t", " \r \r\n "],
)
def test_digest_com_dobras_seguidas_e_cr_solto(cabecalho: str, espaco: str) -> None:
    texto = f"{cabecalho}: Digest{espaco}{_PARAMS}"
    saneado = sanear_texto(texto).texto
    _nada_sobrevive(saneado)
    assert sanear_texto(saneado).texto == saneado


def test_digest_duas_quebras_sem_recuo_continuam_fora() -> None:
    texto = f"Authorization: Digest\n\n{_PARAMS}"
    assert USUARIO in sanear_texto(texto).texto


def test_digest_espaco_serializado_preserva_o_que_vem_depois() -> None:
    cru = f"Authorization: Digest\t{_PARAMS}"
    saneado = sanear_texto(repr({"h": cru, "ok": "preservado"})).texto
    _nada_sobrevive(saneado)
    assert "preservado" in saneado


def test_digest_espaco_serializado_e_linear() -> None:
    razoes = []
    for espaco in ("\\t", "\\r\\n ", " \r\n "):
        tempos = []
        for n in (2_000, 16_000):
            texto = "Authorization: Digest" + (espaco + "\\t" * 3) * n + "username=u"
            melhor = float("inf")
            for _ in range(3):
                inicio = time.perf_counter()
                sanear_texto(texto)
                melhor = min(melhor, time.perf_counter() - inicio)
            tempos.append(melhor)
        razoes.append(tempos[1] / max(tempos[0], 1e-6))
    assert max(razoes) < 20, razoes


# --- espaço entre o cabeçalho e o esquema; custo na mesma linha (2ª re-revisão do PR #171) ------

_ENTRE_NOME_E_ESQUEMA = [
    ":\t",
    ": \t",
    ":\t ",
    "\t:",
    ":\r\n ",
    ":\r\n\t",
    ": \r\n ",
    "=\t",
    ":\t\t\t\t ",
    "\t",
    " \t",
    "\r\n ",
]


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize("entre", _ENTRE_NOME_E_ESQUEMA)
def test_digest_com_espaco_de_controle_entre_o_nome_e_o_esquema(cabecalho: str, entre: str) -> None:
    import json

    cru = f"{cabecalho}{entre}Digest {_PARAMS}"
    for texto in [cru, repr(cru), repr(repr(cru)), json.dumps(cru), json.dumps(json.dumps(cru))]:
        saneado = sanear_texto(texto).texto
        _nada_sobrevive(saneado)
        assert sanear_texto(saneado).texto == saneado


@pytest.mark.parametrize("cabecalho", CABECALHOS)
@pytest.mark.parametrize(
    "espaco", ["\\u0009", "\\u000b", "\\u00a0", "\\u000A\\u0020", "\\x0b", "\\xa0", "\x0b", "\x0c"]
)
def test_digest_com_espaco_escrito_de_outra_forma_depois_do_esquema(
    cabecalho: str, espaco: str
) -> None:
    import json

    cru = f"{cabecalho}: Digest{espaco}{_PARAMS}"
    for texto in [cru, repr(cru), json.dumps({"h": cru}), json.dumps(json.dumps(cru))]:
        _nada_sobrevive(sanear_texto(texto).texto)
    escapado = json.dumps(f"{cabecalho}: Digest {_PARAMS}").replace("Digest ", f"Digest{espaco}")
    _nada_sobrevive(sanear_texto(escapado).texto)


def test_digest_depois_do_nome_so_com_espaco_comum_e_sem_dois_pontos_e_prosa() -> None:
    assert sanear_texto("Authorization Digest e o esquema do servidor").texto == (
        "Authorization Digest e o esquema do servidor"
    )


def test_digest_com_espaco_de_controle_preserva_o_que_vem_depois() -> None:
    cru = f"Authorization:\t Digest {_PARAMS}"
    saneado = sanear_texto(repr({"h": cru, "ok": "preservado"})).texto
    _nada_sobrevive(saneado)
    assert "preservado" in saneado


def test_digest_ja_mascarado_depois_de_espaco_de_controle_nao_se_refaz() -> None:
    for texto in ("Authorization\tDigest [segredo]", "Authorization:\\tDigest\\t[segredo]"):
        resultado = sanear_texto(texto)
        assert resultado.texto == texto
        assert resultado.total == 0


def test_digest_espaco_entre_o_nome_e_o_esquema_e_linear() -> None:
    razoes = []
    for entre in ("\\t", "\\r\\n ", ":\\t" * 3):
        tempos = []
        for n in (2_000, 16_000):
            texto = "Authorization" + entre * n + "Digest username=u"
            melhor = float("inf")
            for _ in range(3):
                inicio = time.perf_counter()
                sanear_texto(texto)
                melhor = min(melhor, time.perf_counter() - inicio)
            tempos.append(melhor)
        razoes.append(tempos[1] / max(tempos[0], 1e-6))
    assert max(razoes) < 20, razoes


@pytest.mark.parametrize(
    "unidade",
    [
        "'Authorization: Digest a=b' ",
        '"Authorization: Digest a=b" ',
        "'Authorization: Digest a=b', ",
        "x 'Proxy-Authorization:\tDigest a=b' ",
    ],
)
def test_digest_repetido_na_mesma_linha_cresce_na_proporcao_do_tamanho(unidade: str) -> None:
    """Dobrar o texto não pode quadruplicar o custo (era 4x por dobra no 630fd88)."""
    tempos = []
    for n in (1_000, 4_000):
        texto = unidade * n
        melhor = float("inf")
        for _ in range(3):
            inicio = time.perf_counter()
            sanear_texto(texto)
            melhor = min(melhor, time.perf_counter() - inicio)
        tempos.append(melhor)
    # Linear: razão perto de 4 (quatro vezes o texto); quadrático daria perto de 16.
    assert tempos[1] / max(tempos[0], 1e-6) < 9, tempos
    assert tempos[1] < 2 * ORCAMENTO_SEGUNDOS
