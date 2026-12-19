"""Escopo novo do saneador (ADR-106): segredo e token, URL sem query nem fragmento, IP e cartão.

Todo dado é sintético e montado em partes: o repositório não guarda token, telefone nem CPF nem
fictício em formato real (tests/test_sem_dados_sensiveis.py). Os casos de `contracts/examples/`
valem também para o saneador do cassete da equipe Codex.
"""

from __future__ import annotations

import time

import pytest

from contracts.examples import saneamento as casos
from core.base.api import TipoDado, sanear_texto

ORCAMENTO_SEGUNDOS = 1.0
# `redigir_cartoes` do contrato custa cerca de 9 microssegundos por grupo de dígitos; 100 mil grupos
# separados por preenchimento hangul (que as regras numéricas não unem) levam pouco mais de 1 s.
ORCAMENTO_DO_CARTAO_SEGUNDOS = 3.0

SEGREDO, IP, URL = "[segredo]", "[ip]", "[url]"

# O que entra no lugar de cada categoria; a URL só perde a credencial, a query e o fragmento.
SUBSTITUTO = {
    "email": "[email]",
    "telefone": "[telefone]",
    "cpf": "[cpf]",
    "cnpj": "[cnpj]",
    "segredo": SEGREDO,
    "ip": IP,
    "url": "",
}
# Cartão de teste agrupado já vira número longo pela regra de oito dígitos; com preenchimento
# hangul entre os grupos só `redigir_cartoes` o acha.
MARCAS_DE_CARTAO = ("[cartao]", "[numero]")


def _esperados(entrada: str, sensiveis: tuple[casos.Sensivel, ...]) -> set[str]:
    textos = {entrada}
    for sensivel in sensiveis:
        marcas = (
            MARCAS_DE_CARTAO
            if sensivel.categoria == "cartao"
            else (SUBSTITUTO[sensivel.categoria],)
        )
        textos = {t.replace(sensivel.valor, marca) for t in textos for marca in marcas}
    return textos


# --- Casos compartilhados com o saneador do cassete ----------------------------------------------


def test_casos_compartilhados_sao_coerentes() -> None:
    nomes = [c.nome for c in casos.CASOS]
    assert len(nomes) == len(set(nomes))
    assert {s.categoria for c in casos.CASOS for s in c.sensiveis} == set(casos.CATEGORIAS)
    for caso in casos.CASOS:
        assert caso.sensiveis, caso.nome
        for sensivel in caso.sensiveis:
            assert sensivel.categoria in casos.CATEGORIAS, caso.nome
            assert sensivel.valor in caso.entrada, caso.nome
        for preservado in caso.preservados:
            assert preservado in caso.entrada, caso.nome


@pytest.mark.parametrize("caso", casos.CASOS, ids=[c.nome for c in casos.CASOS])
def test_caso_compartilhado_nenhum_sensivel_sobrevive_e_o_contexto_fica(
    caso: casos.CasoDeSaneamento,
) -> None:
    saneado = sanear_texto(caso.entrada)

    for sensivel in caso.sensiveis:
        assert sensivel.valor not in saneado.texto, (caso.nome, sensivel.categoria)
    for preservado in caso.preservados:
        assert preservado in saneado.texto, (caso.nome, preservado)
    assert saneado.total >= 1


@pytest.mark.parametrize("caso", casos.CASOS, ids=[c.nome for c in casos.CASOS])
def test_caso_compartilhado_sai_com_a_marca_da_categoria(caso: casos.CasoDeSaneamento) -> None:
    saneado = sanear_texto(caso.entrada)

    assert saneado.texto in _esperados(caso.entrada, caso.sensiveis)


@pytest.mark.parametrize("caso", casos.CASOS, ids=[c.nome for c in casos.CASOS])
def test_caso_compartilhado_e_idempotente_e_sem_achado_na_segunda_passada(
    caso: casos.CasoDeSaneamento,
) -> None:
    uma_vez = sanear_texto(caso.entrada)
    duas_vezes = sanear_texto(uma_vez.texto)

    assert duas_vezes.texto == uma_vez.texto
    assert duas_vezes.total == 0, caso.nome


@pytest.mark.parametrize("texto", casos.INTACTOS)
def test_texto_sem_dado_pessoal_fica_intacto(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {}


# --- Segredo e token -----------------------------------------------------------------------------

TOKENS = {
    "repositorio": casos.TOKEN_DE_REPOSITORIO,
    "nuvem": casos.TOKEN_DE_NUVEM,
    "meta": casos.TOKEN_DA_META,
    "pagamento": casos.TOKEN_DE_PAGAMENTO,
    "api": casos.TOKEN_DE_API,
    "jwt": casos.TOKEN_JWT,
    "anthropic": "s" + "k-ant-" + "teste01234567",
    "slack": "xo" + "xb-" + "TESTE0123456789",
    "mercado-pago": "APP_" + "USR-" + "TESTE-0123456789",
    "google": "AI" + "za" + "TESTE" * 7,
    "pagamento-teste": "r" + "k_test_" + "TESTE0123456789",
}


@pytest.mark.parametrize("token", TOKENS.values(), ids=TOKENS.keys())
def test_token_de_fornecedor_vira_marca_no_meio_da_frase(token: str) -> None:
    saneado = sanear_texto(f"falhou com {token}, tentando de novo")

    assert saneado.texto == f"falhou com {SEGREDO}, tentando de novo"
    assert saneado.achados == {TipoDado.SEGREDO: 1}


def test_dois_tokens_na_mesma_linha_contam_dois() -> None:
    saneado = sanear_texto(f"{casos.TOKEN_DE_NUVEM} e {casos.TOKEN_DA_META}")

    assert saneado.texto == f"{SEGREDO} e {SEGREDO}"
    assert saneado.achados == {TipoDado.SEGREDO: 2}


@pytest.mark.parametrize(
    "texto",
    [
        "task-force-adaptation-lorem-ipsum-dolor-sit-amet",  # `sk-` no meio de palavra
        "sk-curto",
        "BEEAAxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",  # `EAA` no meio de palavra
        "bearer of bad news",
        "ghp_curto",
        "eyJ.curto.curto",
    ],
)
def test_palavra_comum_que_lembra_prefixo_de_token_passa(texto: str) -> None:
    assert sanear_texto(texto).texto == texto


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("senha=abc123 fim", f"senha={SEGREDO} fim"),
        ("password: hunter2", f"password: {SEGREDO}"),
        ("SENHA = abc", f"SENHA = {SEGREDO}"),
        ('{"senha": "abc def"}', f'{{"senha": "{SEGREDO}"}}'),
        ("{'token': 'abc'}", f"{{'token': '{SEGREDO}'}}"),
        ('{\\"senha\\": \\"abc\\"}', f'{{\\"senha\\": \\"{SEGREDO}\\"}}'),
        ("token=abc&x=1", f"token={SEGREDO}&x=1"),
        ("api_key=abc,outro=1", f"api_key={SEGREDO},outro=1"),
        ("X-Api-Key: abc123", f"X-Api-Key: {SEGREDO}"),
        ("client_secret=abc", f"client_secret={SEGREDO}"),
        ("access_token=abc", f"access_token={SEGREDO}"),
        ("token_type=bearer", f"token_type={SEGREDO}"),
        ("Authorization: Basic dXNlcjpwYXNz", f"Authorization: Basic {SEGREDO}"),
        ("authorization:bearer abc", f"authorization:bearer {SEGREDO}"),
        ("credencial: abc;", f"credencial: {SEGREDO};"),
        ("senha=12345678", f"senha={SEGREDO}"),
    ],
)
def test_chave_e_valor_de_segredo_mascara_so_o_valor(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert saneado.achados == {TipoDado.SEGREDO: 1}


@pytest.mark.parametrize(
    "texto",
    [
        "senha:",
        "senha= ",
        'senha=""',
        "senha, pode ajudar?",
        "esqueci a senha",
        "tokens: a, b",
        "tokenizer=xyz",
        "secretaria: sala 3",
        f"token={SEGREDO}",
        f'{{"senha": "{SEGREDO}"}}',
    ],
)
def test_chave_sem_valor_ou_fora_do_padrao_nao_vira_segredo(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {}


def test_senha_como_parte_local_de_email_e_so_email() -> None:
    saneado = sanear_texto("senha@" + "example.com")

    assert saneado.texto == "[email]"
    assert saneado.achados == {TipoDado.EMAIL: 1}


def test_portador_solto_vira_marca_e_a_palavra_fica() -> None:
    saneado = sanear_texto(f"o cabeçalho trouxe Bearer {casos.TOKEN_JWT} sem prefixo")

    assert saneado.texto == f"o cabeçalho trouxe Bearer {SEGREDO} sem prefixo"
    assert saneado.achados == {TipoDado.SEGREDO: 1}


CABECALHO = "-----BEGIN " + "PRIVATE KEY-----"
RODAPE = "-----END " + "PRIVATE KEY-----"
CORPO = "\n".join(["TESTETESTETESTETESTETESTETESTE", "TESTETESTETESTE"])


def test_chave_privada_inteira_vira_uma_marca() -> None:
    saneado = sanear_texto(f"a {CABECALHO}\n{CORPO}\n{RODAPE} b")

    assert saneado.texto == f"a {SEGREDO} b"
    assert saneado.achados == {TipoDado.SEGREDO: 1}


@pytest.mark.parametrize("tipo", ["RSA ", "EC ", "OPENSSH ", "ENCRYPTED ", "ENCRYPTED RSA "])
def test_chave_privada_de_qualquer_tipo_vira_marca(tipo: str) -> None:
    cabecalho = "-----BEGIN " + tipo + "PRIVATE KEY-----"
    rodape = "-----END " + tipo + "PRIVATE KEY-----"

    assert sanear_texto(f"{cabecalho}\n{CORPO}\n{rodape}").texto == SEGREDO


def test_chave_privada_sem_rodape_mascara_o_corpo_ate_a_pontuacao() -> None:
    saneado = sanear_texto(f"erro: {CABECALHO}\n{CORPO}. fim")

    assert saneado.texto == f"erro: {SEGREDO}. fim"
    assert "TESTE" not in saneado.texto


# --- URL sem credencial, query nem fragmento -----------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("veja https://example.com/a?x=1#y fim", "veja https://example.com/a fim"),
        ("(https://example.com/a?x=1)", "(https://example.com/a)"),
        ("https://example.com/a?x=1.", "https://example.com/a."),
        ("https://example.com/a?x=1).", "https://example.com/a)."),
        ("https://example.com/a#topo", "https://example.com/a"),
        ("https://example.com?x=1", "https://example.com"),
        ('"url": "https://example.com/a?token=x"', '"url": "https://example.com/a"'),
        (
            '{\\"url\\": \\"https://example.com/a?z=1\\"}',
            '{\\"url\\": \\"https://example.com/a\\"}',
        ),
        ("https://usuario:troque-aqui@example.com/p", "https://example.com/p"),
        ("ftp://usuario@example.com/f", "ftp://example.com/f"),
        (
            "postgresql://app:troque-aqui@localhost:5432/db?sslmode=x",
            "postgresql://localhost:5432/db",
        ),
        ("www.example.com/x?token=1 depois", "www.example.com/x depois"),
        ("WWW.EXAMPLE.COM/x?token=1", "WWW.EXAMPLE.COM/x"),
        (
            "duas http://example.com/a?x=1 e http://example.com/b#y",
            "duas http://example.com/a e http://example.com/b",
        ),
        ("http://192.0.2.1:8080/x?y=1", f"http://{IP}:8080/x"),
    ],
)
def test_url_perde_credencial_query_e_fragmento(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert saneado.achados.get(TipoDado.URL, 0) >= 1


def test_url_conta_uma_por_url_alterada() -> None:
    entrada = "a https://example.com/a?x=1 b https://example.com/b c https://example.com/c?"

    saneado = sanear_texto(entrada)

    assert (
        saneado.texto == "a https://example.com/a b https://example.com/b c https://example.com/c?"
    )
    assert saneado.achados == {TipoDado.URL: 1}


@pytest.mark.parametrize(
    "texto",
    [
        "https://example.com",
        "https://example.com/",
        "https://example.com/cardapio/pizzas.html",
        "https://example.com/a?",
        "https://example.com/@usuario/perfil",
        "acesse example.com/a?x=1 sem esquema",
        "https:// sem endereço",
        "a://",
        "veja https://example.com/a. Depois volte",
    ],
)
def test_url_que_nao_tem_o_que_tirar_fica_como_esta(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {}


def test_mailto_continua_pela_regra_de_email() -> None:
    saneado = sanear_texto("mailto:atendente@example.com?subject=oi")

    assert saneado.texto == "mailto:[email]?subject=oi"


def test_dado_no_caminho_da_url_ainda_passa_pelas_outras_regras() -> None:
    saneado = sanear_texto(f"https://example.com/p/{casos.TOKEN_DE_REPOSITORIO}/itens?x=1")

    assert saneado.texto == f"https://example.com/p/{SEGREDO}/itens"
    assert saneado.achados == {TipoDado.SEGREDO: 1, TipoDado.URL: 1}


# --- IP v4 e v6 ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("de 192.0.2.10 ok", f"de {IP} ok"),
        ("192.0.2.10:5432", f"{IP}:5432"),
        ("rede 192.0.2.0/24", f"rede {IP}/24"),
        ("ip 198.51.100.23.", f"ip {IP}."),
        ("(203.0.113.7)", f"({IP})"),
        ("a, 192.0.2.1, 192.0.2.2", f"a, {IP}, {IP}"),
        ("010.001.002.003", IP),
        ("255.255.255.255", IP),
        ("fim.192.0.2.1", f"fim.{IP}"),
        ("x-forwarded-for=192.0.2.9", f"x-forwarded-for={IP}"),
    ],
)
def test_ipv4_vira_marca(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert saneado.achados.get(TipoDado.IP, 0) >= 1


@pytest.mark.parametrize(
    "texto",
    [
        "256.1.1.1",
        "1.2.3",
        "1.2.3.4.5",
        "9.1.2.3.4",
        "v1.2.3.4",
        "1.2.3.4abc",
        "1.2.3.4_x",
        "10.5",
        "R$ 1.234,56",
        "1000.1.1.1",
    ],
)
def test_numero_pontuado_que_nao_e_ip_passa(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {}


def test_versao_de_software_com_quatro_numeros_vira_ip_e_e_falso_positivo_conhecido() -> None:
    assert sanear_texto("versão 1.2.3.4 publicada").texto == f"versão {IP} publicada"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("de 2001:db8::1 ok", f"de {IP} ok"),
        ("de 2001:DB8::ABCD ok", f"de {IP} ok"),
        ("2001:db8:0:0:0:0:0:1", IP),
        ("2001:db8::8a2e:370:7334", IP),
        ("[2001:db8::1]:8080", f"[{IP}]:8080"),
        ("::1", IP),
        ("fe80::", IP),
        ("::ffff:192.0.2.1", IP),
        ("ip: 2001:db8::1.", f"ip: {IP}."),
        ("ip:2001:db8::1", f"ip:{IP}"),
        ("(2001:db8::1)", f"({IP})"),
        ("fe80::1%eth0", f"{IP}%eth0"),
        ("2001:db8::1, 2001:db8::2", f"{IP}, {IP}"),
    ],
)
def test_ipv6_vira_marca(texto: str, esperado: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == esperado
    assert saneado.achados == {TipoDado.IP: esperado.count(IP)}


@pytest.mark.parametrize(
    "texto",
    [
        "std::fmt::Display",
        "reunião às 10:30:45",
        "00:1a:2b:3c:4d:5e",
        "a :: b",
        "::",
        "1:2:3:4:5:6:7:8:9",
        "razão 1:2 e 3:4:5",
        "2001:db8::1zzz",
        "ip2001:db8::1",
        "cafe:babe",
    ],
)
def test_texto_com_dois_pontos_que_nao_e_ipv6_passa(texto: str) -> None:
    saneado = sanear_texto(texto)

    assert saneado.texto == texto
    assert saneado.achados == {}


def test_ip_de_url_e_contado_junto() -> None:
    saneado = sanear_texto("http://192.0.2.1/x?y=1 e http://[2001:db8::1]:80/x#z")

    assert saneado.texto == f"http://{IP}/x e http://[{IP}]:80/x"
    assert saneado.achados == {TipoDado.IP: 2, TipoDado.URL: 2}


# --- Cartão pelo contrato de privacidade ----------------------------------------------------------


def test_cartao_com_preenchimento_hangul_vira_marca_de_cartao() -> None:
    saneado = sanear_texto(f"cartão {casos.CARTAO_COM_PREENCHIMENTO} vence")

    assert saneado.texto == "cartão [cartao] vence"
    assert saneado.achados == {TipoDado.CARTAO: 1}


def test_cartao_agrupado_comum_segue_como_numero_longo() -> None:
    saneado = sanear_texto(f"cartão {casos.CARTAO_AGRUPADO} vence")

    assert saneado.texto == "cartão [numero] vence"
    assert saneado.achados == {TipoDado.NUMERO_LONGO: 1}


def test_numero_de_dezesseis_digitos_sem_luhn_nao_e_cartao() -> None:
    saneado = sanear_texto("protocolo 4111\u3164" + "1111\u3164" + "1111\u3164" + "1112 ok")

    assert TipoDado.CARTAO not in saneado.achados


# --- A linha do cenário do issue -----------------------------------------------------------------


def test_linha_com_email_telefone_cpf_token_ip_e_url_com_token_sai_mascarada() -> None:
    linha = (
        f"cliente {casos.EMAIL} tel {casos.TELEFONE_BR_INTERNACIONAL} cpf {casos.CPF_FORMATADO} "
        f"token {casos.TOKEN_DE_REPOSITORIO} ip {casos.IPV4} "
        f"url https://api.example.com/v1/pedidos{casos.CONSULTA_COM_TOKEN} fim"
    )

    saneado = sanear_texto(linha)

    assert saneado.texto == (
        f"cliente [email] tel [telefone] cpf [cpf] token {SEGREDO} ip {IP} "
        "url https://api.example.com/v1/pedidos fim"
    )
    assert saneado.achados == {
        TipoDado.EMAIL: 1,
        TipoDado.TELEFONE: 1,
        TipoDado.CPF: 1,
        TipoDado.SEGREDO: 1,
        TipoDado.IP: 1,
        TipoDado.URL: 1,
    }
    assert saneado.total == 6


def test_contagem_nunca_traz_o_valor() -> None:
    saneado = sanear_texto(f"{casos.TOKEN_DE_API} {casos.IPV4} {casos.EMAIL}")

    for valor in (casos.TOKEN_DE_API, casos.IPV4, casos.EMAIL):
        assert valor not in repr(saneado)


# --- Custo linear em entrada de 200 mil caracteres -----------------------------------------------

_CABECALHO_PEM = "-----BEGIN " + "PRIVATE KEY-----"
_BASE64 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkrLz0="


def _repetir(unidade: str, tamanho: int = 200_000) -> str:
    return (unidade * (tamanho // len(unidade) + 1))[:tamanho]


@pytest.mark.parametrize(
    "texto",
    [
        _repetir("sk-"),
        _repetir("sk-a"),
        _repetir("ghp_"),
        _repetir("xoxb-"),
        _repetir("eyJ.eyJ."),
        _repetir("AKIA"),
        _repetir("EAA"),
        _repetir("token="),
        _repetir('token="'),
        _repetir("token='"),
        _repetir("token:"),
        _repetir("token = "),
        _repetir("senha_"),
        _repetir('password\\"'),
        _repetir("authorization: bearer "),
        _repetir("bearer "),
        _repetir("Bearer " + "a" * 15 + " "),
        _repetir(_CABECALHO_PEM),
        _repetir(_CABECALHO_PEM + "\n"),
        "-----BEGIN " + "A " * 100_000,
        _CABECALHO_PEM + _BASE64 * 4_000,
        "token=" + "a" * 200_000,
        'token="' + "a" * 200_000,
        "senha=" + "\\" * 200_000,
        "x" * 200_000 + "token=1",
    ],
)
def test_segredo_em_entrada_patologica_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


@pytest.mark.parametrize(
    "texto",
    [
        _repetir("https://"),
        _repetir("://"),
        _repetir("a://"),
        _repetir("https://a "),
        _repetir("https://a?"),
        _repetir("https://a#"),
        _repetir("http://@"),
        _repetir("http://a@"),
        _repetir("www."),
        _repetir("www.a "),
        "https://" + "a@" * 100_000,
        "https://" + "?" * 200_000,
        "https://a/" + "b" * 200_000 + "?" + "c" * 10,
        "a" * 200_000 + "://",
        "https://x/y?" + "z" * 200_000,
        "(" * 100_000 + "https://x?" + ")" * 100_000,
    ],
)
def test_url_em_entrada_patologica_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


@pytest.mark.parametrize(
    "texto",
    [
        _repetir("1.2.3.4."),
        _repetir("1.2.3.4 "),
        _repetir("255."),
        _repetir("1."),
        _repetir("0.0.0.0 "),
        _repetir("999.999.999.999 "),
        _repetir("1.2.3."),
        _repetir(":"),
        _repetir("::"),
        _repetir("a:"),
        _repetir("a::"),
        _repetir(":a"),
        _repetir("1:2:3:4:5:6:7:8 "),
        _repetir("1:2:3:4:5:6:7:8:9 "),
        _repetir("ffff:"),
        _repetir("::1 "),
        _repetir("::1."),
        "a" * 100_000 + ":" + "a" * 100_000,
        ":" + "a:" * 99_999,
        "1" * 200_000,
        "." * 200_000,
        "1." * 100_000,
    ],
)
def test_ip_em_entrada_patologica_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS


@pytest.mark.parametrize(
    "texto",
    [
        _repetir("4111 "),
        _repetir("4111\u3164"),
        _repetir("4111 1111 1111 1111 "),
        _repetir("4111\u31641111\u31641111\u31641111 "),
        _repetir("1 "),
        _repetir("12345678 "),
        _repetir("1\u3164", 200_000),
        _repetir("1:2:3:4:5:6:7:8:9 "),
        _repetir("1,"),
    ],
)
def test_cartao_em_entrada_patologica_termina_dentro_do_orcamento(texto: str) -> None:
    inicio = time.perf_counter()
    sanear_texto(texto)
    assert time.perf_counter() - inicio < ORCAMENTO_DO_CARTAO_SEGUNDOS


def test_texto_comum_de_200_mil_caracteres_termina_dentro_do_orcamento() -> None:
    texto = ("o pedido 1234 saiu às 19h30 com total R$ 45,90 e versão 2.4.1. " * 4_000)[:200_000]

    inicio = time.perf_counter()
    saneado = sanear_texto(texto)

    assert time.perf_counter() - inicio < ORCAMENTO_SEGUNDOS
    assert saneado.texto == texto
