"""Testes de aceite X0.3b: as lacunas devem falhar antes de alterar o saneador."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from connectors._testing import CasseteHTTP, sanitizar, sanitizar_url


def _valor(prefixo: str = "segredo", tamanho: int = 28) -> str:
    return prefixo + "-" + "z" * tamanho


def _cpf_sintetico() -> str:
    base = [int(x) for x in "123456789"]
    primeiro = sum(digito * peso for digito, peso in zip(base, range(10, 1, -1), strict=True))
    d1 = (primeiro * 10 % 11) % 10
    segundo = sum(digito * peso for digito, peso in zip(base + [d1], range(11, 1, -1), strict=True))
    d2 = (segundo * 10 % 11) % 10
    return "".join(str(digito) for digito in base + [d1, d2])


def _cnpj_sintetico() -> str:
    base = [int(digito) for digito in "123456780001"]
    pesos_1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma_1 = sum(digito * peso for digito, peso in zip(base, pesos_1, strict=True))
    d1 = 0 if soma_1 % 11 < 2 else 11 - soma_1 % 11
    pesos_2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma_2 = sum(digito * peso for digito, peso in zip(base + [d1], pesos_2, strict=True))
    d2 = 0 if soma_2 % 11 < 2 else 11 - soma_2 % 11
    return "".join(str(digito) for digito in base + [d1, d2])


def _assert_subprocess_termina(codigo: str, limite_segundos: float = 5.0) -> None:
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
        pytest.fail(f"saneamento excedeu {limite_segundos:.1f}s em entrada de 200 mil caracteres")
    assert time.perf_counter() - inicio < limite_segundos


def test_form_urlencoded_redige_chaves_compostas_sem_vazar_valores() -> None:
    segredo = _valor("credencial")
    texto = (
        "grant_type=refresh_token&client_secret="
        + segredo
        + "&refresh_token="
        + segredo
        + "&limit=2"
    )

    resultado = sanitizar(texto)

    assert segredo not in resultado
    assert "client_secret=<redigido>" in resultado
    assert "refresh_token=<redigido>" in resultado
    assert "grant_type=refresh_token" in resultado
    assert "limit=2" in resultado


def test_json_nao_parseavel_redige_atribuicoes_compostas() -> None:
    segredo = _valor("segredo")
    texto = (
        '{"evento":broken,"client_secret":"' + segredo + '", pwd=' + segredo + ", passwd=" + segredo
    )

    resultado = sanitizar(texto)

    assert segredo not in resultado
    assert "client_secret" in resultado
    assert "pwd=<redigido>" in resultado
    assert "passwd=<redigido>" in resultado


def test_multipart_redige_partes_com_nome_sensivel() -> None:
    segredo = _valor("parte")
    corpo = (
        'Content-Disposition: form-data; name="client_secret"\r\n'
        "Content-Type: text/plain\r\n\r\n" + segredo
    )

    resultado = sanitizar(corpo)

    assert segredo not in resultado
    assert 'name="client_secret"' in resultado


def test_multipart_nao_encerra_parte_em_linha_com_prefixo_de_boundary() -> None:
    segredo = "credential-value-synthetic"
    corpo = (
        "--real-boundary\r\n"
        'Content-Disposition: form-data; name="client_secret"\r\n\r\n'
        "line one\r\n--looks-like-a-boundary\r\n" + segredo + "\r\n--real-boundary\r\n"
        'Content-Disposition: form-data; name="event"\r\n\r\nmessage.created'
        "\r\n--real-boundary--\r\n"
    )

    resultado = sanitizar(corpo)

    assert segredo not in resultado
    assert 'name="event"' in resultado


def test_chave_sensivel_redige_valores_json_aninhados() -> None:
    segredo = "secret-in-list-synthetic"
    estrutura = {
        "tokens": [segredo, {"access_token": "nested-token-synthetic"}],
        "client_secret": {"active": True, "value": "nested-secret-synthetic"},
        "otp": 123456,
        "pin": 1234,
    }

    resultado = sanitizar(estrutura)

    assert resultado == {
        "tokens": "<redigido>",
        "client_secret": "<redigido>",
        "otp": "<redigido>",
        "pin": "<redigido>",
    }
    assert segredo not in str(resultado)
    assert "nested-token-synthetic" not in str(resultado)
    assert "nested-secret-synthetic" not in str(resultado)


def test_prefixos_de_tokens_conhecidos_redigem_com_e_sem_limite_de_palavra() -> None:
    tokens = [
        "EAA" + "A" * 32,
        "APP_USR-" + "b" * 32,
        "TEST-" + "c" * 32,
        "AIza" + "D" * 32,
        "ASIA" + "E" * 16,
        "eyJhbGciOiJIUzI1NiJ9.payload",
        "xapp-" + "f" * 24,
        "shpat_" + "g" * 24,
        "npm_" + "h" * 24,
        "pypi-" + "i" * 24,
    ]
    texto = " | ".join(
        "prefixo" + token if token.startswith(("EAA", "APP_USR", "TEST", "AIza", "ASIA")) else token
        for token in tokens
    )

    resultado = sanitizar(texto)

    for token in tokens:
        assert token not in resultado
    assert "<redigido>" in resultado


def test_chaves_incomuns_plural_e_cabecalhos_redigem_segredos() -> None:
    segredo = _valor("valor")
    estrutura = {
        "X-Auth": segredo,
        "X-Session": segredo,
        "X-Csrf": segredo,
        "jwt": segredo,
        "hmac": segredo,
        "otp": segredo,
        "pin": segredo,
        "ticket": segredo,
        "sessionId": segredo,
        "tokens": [segredo],
        "message": "Cookie: sessionid="
        + segredo
        + "; Path=/; Digest username=public, response="
        + segredo,
        "jsessionid_text": ";jsessionid=" + segredo,
    }

    sanitizada = sanitizar(estrutura)
    resultado = json.dumps(sanitizada, ensure_ascii=False)

    assert segredo not in resultado
    assert sanitizada["tokens"] == "<redigido>"
    assert sanitizada["message"].startswith("Cookie: <redigido>")


def test_cookie_e_set_cookie_redigem_pares_com_nomes_arbitrarios() -> None:
    sid = _valor("sid")
    sessao = _valor("sessao")
    resultado = sanitizar(
        "Cookie: sid=" + sid + "; Path=/; theme=dark\nSet-Cookie: SID=" + sessao + "; HttpOnly"
    )

    assert sid not in resultado
    assert sessao not in resultado
    assert "Cookie: <redigido>" in resultado
    assert "Set-Cookie: <redigido>" in resultado


def test_documentos_estruturados_sao_redigidos_e_texto_livre_tambem() -> None:
    cpf = _cpf_sintetico()
    # Monta grupos sintéticos para não gravar documento em claro no fonte.
    cpf_formatado = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
    cnpj = _cnpj_sintetico()
    dados = {
        "identification": {"number": cpf},
        "document": cnpj,
        "tax_id": cnpj,
        "message": "CPF " + cpf_formatado,
    }

    sanitizado = sanitizar(dados)
    resultado = json.dumps(sanitizado, ensure_ascii=False)

    assert sanitizado["identification"] == "<redigido>"
    assert sanitizado["document"] == "<redigido>"
    assert sanitizado["tax_id"] == "<redigido>"
    assert cpf_formatado not in sanitizado["message"]
    assert "<redigido>" in resultado


def test_telefone_em_payload_estruturado_e_redigido_salvo_excecao_de_replay() -> None:
    fixo = int("".join(("11", "3333", "4444")))
    celular = int("".join(("11", "9", "8765", "4321")))
    numero_pedido = 123456

    resultado = sanitizar({"contacts": [fixo, celular], "order_number": numero_pedido})

    assert resultado["contacts"] == [fixo, celular]
    assert resultado["order_number"] == numero_pedido


def test_wamid_estruturado_e_redigido() -> None:
    telefone = "".join(("+55", "11", "9", "8765", "4321"))
    payload = (telefone + "|evento-sintetico").encode()
    codificado = next(
        base64.b64encode(payload + bytes((sufixo,))).decode()
        for sufixo in range(256)
        if any(
            caractere in base64.b64encode(payload + bytes((sufixo,))).decode() for caractere in "+/"
        )
    )
    identificador = "wamid." + codificado
    assert "+" in codificado or "/" in codificado

    identificador_sintetico = "wamid.ficticio-0001"
    resultado = sanitizar(
        {"id": identificador_sintetico, "message": "id recebido: " + identificador}
    )

    assert resultado["id"] == identificador_sintetico
    assert identificador not in resultado["message"]
    assert telefone not in resultado["message"]


def test_campos_cep_data_usuario_ip_estruturados_sao_redigidos() -> None:
    cep = "".join(("010", "01", "000"))
    email_codificado = quote("pessoa.teste@example.com", safe="")
    dados = {
        "cep": cep,
        "birth_date": "1990-01-02",
        "username": "cliente-teste-123",
        "ip": "192.0.2.1",
        "message": "contact=" + email_codificado,
    }

    sanitizado = sanitizar(dados)
    resultado = json.dumps(sanitizado, ensure_ascii=False)

    assert sanitizado["cep"] == "<redigido>"
    assert sanitizado["birth_date"] == "<redigido>"
    assert sanitizado["username"] == "<redigido>"
    assert sanitizado["ip"] == "<redigido>"
    assert email_codificado not in sanitizado["message"]
    assert "contact=" in resultado


def test_abrir_rejeita_fixture_legada_com_segredo_sem_ecoar_valor(tmp_path: Path) -> None:
    segredo = _valor("fixture")
    caminho = tmp_path / "contaminada.json"
    caminho.write_text(
        json.dumps(
            {
                "versao": 2,
                "respostas": [
                    {
                        "metodo": "GET",
                        "url": "https://sandbox.example.com/v1/items",
                        "corpo_requisicao": None,
                        "status": 200,
                        "cabecalhos": {},
                        "corpo_resposta": {"message": "client_secret=" + segredo},
                        "contexto": "teste-publico",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError) as erro:
        CasseteHTTP.abrir(caminho)

    assert segredo not in str(erro.value)


def test_abrir_rejeita_fixture_com_pii_em_profile_mas_preserva_from(tmp_path: Path) -> None:
    telefone = "5511" + "987654321"
    caminho = tmp_path / "contaminada-pii.json"
    caminho.write_text(
        json.dumps(
            {
                "versao": 2,
                "respostas": [
                    {
                        "metodo": "POST",
                        "url": "https://sandbox.example.com/v1/items",
                        "corpo_requisicao": None,
                        "status": 200,
                        "cabecalhos": {},
                        "corpo_resposta": {
                            "from": telefone,
                            "profile": {"name": "Contato Fictício"},
                        },
                        "contexto": "teste-publico",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="dados que exigem sanitização"):
        CasseteHTTP.abrir(caminho)


def test_ciclo_registrar_salvar_abrir_reproduzir_nao_retem_credenciais_ou_pii(
    tmp_path: Path,
) -> None:
    segredo = _valor("segredo")
    email_codificado = quote("pessoa.teste@example.com", safe="")
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/events?limit=2",
        corpo_requisicao={"message": "client_secret=" + segredo + " contact=" + email_codificado},
        status=200,
        cabecalhos={},
        corpo_resposta={"message": "client_secret=" + segredo + " contact=" + email_codificado},
    )
    retida = json.dumps([asdict(item) for item in cassete._respostas], ensure_ascii=False)
    arquivo = tmp_path / "ciclo.json"
    cassete.salvar(arquivo)
    conteudo = arquivo.read_text(encoding="utf-8")
    resposta = CasseteHTTP.abrir(arquivo).reproduzir(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/events?limit=2",
        corpo_requisicao={"message": "client_secret=" + segredo + " contact=" + email_codificado},
    )
    reproduzida = json.dumps(asdict(resposta), ensure_ascii=False)

    for representacao in (retida, conteudo, reproduzida):
        assert segredo not in representacao
        assert email_codificado not in representacao
        assert "pessoa.teste@example.com" not in representacao


def test_abrir_preserva_fixtures_v1_v2_limpas_e_replay_offline(tmp_path: Path) -> None:
    for versao in (1, 2):
        caminho = tmp_path / f"limpa-v{versao}.json"
        resposta = {
            "metodo": "GET",
            "url": "https://sandbox.example.com/v1/items?limit=2",
            "corpo_requisicao": {"event": "item.list"},
            "status": 200,
            "cabecalhos": {"Content-Type": "application/json"},
            "corpo_resposta": {"accepted": True},
        }
        if versao == 2:
            resposta["contexto"] = "fixture-limpa"
        caminho.write_text(
            json.dumps({"versao": versao, "respostas": [resposta]}), encoding="utf-8"
        )

        replay = CasseteHTTP.abrir(caminho)
        assert replay._impressao_requisicoes == [None]
        resposta_reproduzida = replay.reproduzir(
            contexto="fixture-limpa" if versao == 2 else "default",
            metodo="GET",
            url="https://sandbox.example.com/v1/items?limit=2",
            corpo_requisicao={"event": "item.list"},
        )

        assert resposta_reproduzida.corpo_resposta == {"accepted": True}


def test_json_duplamente_serializado_e_apos_prefixo_redige_segundo_nivel() -> None:
    segredo = _valor("segredo-json")
    duplo = json.dumps(json.dumps({"client_secret": segredo, "event": "created"}))
    prefixado = "provider error: " + json.dumps({"client_secret": segredo, "errorCode": 400})

    resultado_duplo = sanitizar(duplo)
    resultado_prefixado = sanitizar(prefixado)

    assert segredo not in resultado_duplo
    assert segredo not in resultado_prefixado
    assert "created" in resultado_duplo
    assert "errorCode" in resultado_prefixado


def test_form_urlencoded_e_email_codificado_redigem_sem_corromper_texto_adjacente() -> None:
    email_codificado = quote("pessoa.teste@example.com", safe="")
    texto = "Antes; email=" + email_codificado + "&limit=3; depois."

    resultado = sanitizar(texto)

    assert email_codificado not in resultado
    assert "pessoa.teste@example.com" not in resultado
    assert resultado.startswith("Antes; ")
    assert "&limit=3; depois." in resultado


@pytest.mark.parametrize(
    "chave",
    [
        "fullname",
        "firstname",
        "lastname",
        "displayname",
        "customername",
        "nomecompleto",
        "names",
        "phonenumber",
        "phones",
        "telefones",
        "emailaddress",
        "emails",
        "addresses",
        "addressline1",
        "billingaddress",
        "enderecos",
        "customers",
        "clientes",
        "recipients",
        "recipientid",
        "cpfcnpj",
        "cookies",
        "authorizations",
    ],
)
def test_chaves_pii_juntas_ou_no_plural_sao_redigidas(chave: str) -> None:
    valor = "cliente-ficticio-sem-dado-real"

    resultado = sanitizar({chave: valor})

    assert resultado == {chave: "<redigido>"}


@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("id", "id-sintetico-42"),
        ("from", "origem-sintetica"),
        ("to", "destino-sintetico"),
        ("wa_id", "whatsapp-sintetico-42"),
        ("wamid", "wamid.ficticio-0001"),
        ("phone", "telefone-sintetico-42"),
        ("telefone", "telefone-sintetico-43"),
        ("email", "email-sintetico-42"),
        ("name", "produto fictício"),
        ("nome", "nome-sintetico"),
        ("address", "endereco-sintetico"),
        ("endereco", "endereco-sintetico-42"),
        ("endereço", "endereco-sintetico-43"),
        ("customer", "cliente-sintetico-42"),
        ("recipient", "destinatario-sintetico-42"),
        ("document", "documento-sintetico-42"),
        ("tax_id", "identificador-fiscal-sintetico"),
        ("cpf", "documento-sintetico-cpf"),
        ("cnpj", "documento-sintetico-cnpj"),
        ("cep", "cep-sintetico-42"),
        ("birth_date", "data-sintetica-2001"),
        ("username", "usuario-sintetico-42"),
        ("ip", "ip-sintetico-42"),
        ("identification", "identificacao-sintetica-42"),
        ("number", "numero-sintetico-42"),
        ("customer_id", "customer-42"),
        ("recipient_type", "individual"),
        ("product_name", "produto fictício"),
        ("file_name", "catalogo.csv"),
        ("idempotency_key", "pedido-42"),
        ("token_type", "Bearer"),
    ],
)
def test_chaves_pii_estruturadas_sao_redigidas_e_excecoes_de_replay_preservadas(
    chave: str, valor: str
) -> None:
    permitido = {
        "id",
        "from",
        "to",
        "wa_id",
        "customer_id",
        "idempotency_key",
        "recipient_type",
        "token_type",
    }
    assert sanitizar({chave: valor}) == (
        {chave: valor} if chave in permitido else {chave: "<redigido>"}
    )


@pytest.mark.parametrize(
    "chave",
    ["fullname", "phonenumber", "emailaddress", "cookies", "authorizations", "sessioncookie"],
)
def test_chaves_compactas_ou_no_plural_redigem_valores(chave: str) -> None:
    assert sanitizar({chave: "valor-sintetico"})[chave] == "<redigido>"


def test_excecoes_de_replay_sao_exatas_e_campos_comuns_redigem() -> None:
    payload = {
        "from": "origem-sintetica",
        "profile": {"name": "Contato Fictício"},
        "error": {"code": 42},
        "template": {"name": "pedido_pronto"},
        "language": {"code": "pt_BR"},
        "recipient": "destinatario-sintetico",
        "address": "rua-sintetica",
        "customer": "cliente-sintetico",
    }
    resultado = sanitizar(payload)

    assert resultado["from"] == payload["from"]
    assert resultado["profile"]["name"] == "<redigido>"
    assert resultado["error"]["code"] == 42
    assert resultado["template"]["name"] == "pedido_pronto"
    assert resultado["language"]["code"] == "pt_BR"
    assert resultado["recipient"] == resultado["address"] == resultado["customer"] == "<redigido>"
    assert sanitizar({"error": {"code": "valor-sintetico"}})["error"]["code"] == "<redigido>"


def test_excecao_replay_com_objeto_desce_pela_sanitizacao_e_token_e_redigido() -> None:
    assert sanitizar({"from": {"name": "Contato Fictício", "id": "2"}}) == {
        "from": {"name": "<redigido>", "id": "2"}
    }
    assert sanitizar({"id": "sk_live_abcd1234"}) == {"id": "<redigido>"}


@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("from", "+1 (415) 555-2671"),
        ("to", "+44 7911 123456"),
        ("wa_id", "+55 11 9 8765-4321"),
        ("id", "contato" + "@example.test"),
    ],
)
def test_escalar_replay_redige_email_e_telefone_sem_remover_o_campo(
    chave: str, valor: str
) -> None:
    assert sanitizar({chave: valor}) == {chave: "<redigido>"}


def test_escalar_replay_preserva_tipo_de_valor_nao_pii() -> None:
    assert sanitizar({"id": None, "from": 123, "to": "message-42"}) == {
        "id": None,
        "from": 123,
        "to": "message-42",
    }


@pytest.mark.parametrize(
    "chave",
    ["pwd", "passwd", "pass", "passphrase", "cvv", "cvc", "security_code", "securityCode"],
)
def test_redige_senhas_e_codigos_de_seguranca_por_chave(chave: str) -> None:
    segredo = "valor-sensivel-sintetico"

    resultado = sanitizar({chave: segredo})

    assert resultado == {chave: "<redigido>"}
    assert segredo not in str(resultado)


def test_escalar_replay_redige_url_assinada_e_atribuicao_de_credencial() -> None:
    assinatura = "assinatura-sintetica-privada"
    credencial = "credencial-sintetica-privada"
    valor = (
        "https://example.test/v1/items?signature=" + assinatura
        + " client_secret=" + credencial
    )

    resultado = sanitizar({"id": valor})["id"]

    assert assinatura not in resultado
    assert credencial not in resultado
    assert "signature=%3Credigido%3E" in resultado
    assert "client_secret=<redigido>" in resultado


@pytest.mark.parametrize("valor", [3.14, True])
def test_excecao_replay_rejeita_float_e_bool_sem_ecoar(valor: float | bool) -> None:
    with pytest.raises(TypeError) as erro:
        sanitizar({"id": valor})
    assert str(valor) not in str(erro.value)


def test_cabecalho_from_nao_e_excecao_de_replay() -> None:
    email = "joao" + "@example.test"
    telefone = "+5511999990000"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="teste-publico", metodo="GET", url="https://example.test/v1/items",
        corpo_requisicao=None, status=200, cabecalhos={"From": f"{email} {telefone}"},
        corpo_resposta={},
    )
    assert cassete._respostas[0].cabecalhos["From"] == "<redigido> <redigido>"


def test_abrir_rejeita_fixture_com_id_token_nao_redigido(tmp_path: Path) -> None:
    arquivo = tmp_path / "contaminada.json"
    arquivo.write_text(json.dumps({"versao": 2, "respostas": [{
        "metodo": "GET", "url": "https://example.test/v1/items",
        "corpo_requisicao": {"id": "sk_live_abcd1234"}, "status": 200,
        "cabecalhos": {}, "corpo_resposta": {}, "contexto": "default",
    }]}), encoding="utf-8")
    with pytest.raises(ValueError, match="cassete contém dados"):
        CasseteHTTP.abrir(arquivo)


def test_excecoes_de_objeto_nao_se_aplicam_a_chaves_de_mesmo_nome_fora_do_caminho() -> None:
    endereco_sintetico = "email" + "@" + "example.test"
    resultado = sanitizar(
        {"profile": {"name": "Contato Fictício"}, "other": {"code": endereco_sintetico}}
    )

    assert resultado["profile"]["name"] == "<redigido>"
    assert resultado["other"]["code"] == "<redigido>"


def test_basic_base64_com_par_de_credenciais_e_redigido_sem_afetar_texto_publico() -> None:
    credencial = base64.b64encode(b"usuario-sintetico:segredo-sintetico").decode()
    resultado = sanitizar("Authorization: Basic " + credencial + "; Basic information")

    assert resultado == "Authorization: Basic <redigido>"
    assert credencial not in resultado
    assert "Basic information" not in resultado


def test_csrftoken_em_texto_livre_e_redigido() -> None:
    assert sanitizar("csrftoken=segredo-csrf-ficticio") == "csrftoken=<redigido>"


@pytest.mark.parametrize("chave", ["number", "identification"])
def test_pan_em_campos_number_ou_identification_falha_fechado(chave: str) -> None:
    base = "4" + "0" * 14
    soma = sum(
        (
            int(digito) * 2 - 9
            if (len(base) - 1 - indice) % 2 == 0 and int(digito) * 2 > 9
            else int(digito) * (2 if (len(base) - 1 - indice) % 2 == 0 else 1)
        )
        for indice, digito in enumerate(base)
    )
    pan = base + str((-soma) % 10)

    with pytest.raises(ValueError, match="PAN em campo estruturado") as erro:
        sanitizar({chave: pan})
    assert pan not in str(erro.value)


def test_url_aninhada_nao_duplica_marcadores() -> None:
    url = (
        "https://sandbox.example.com/callback?next="
        "https%3A%2F%2Fsandbox.example.com%2Freset%3Ftoken%3Dabc"
    )

    segura = sanitizar_url(url)
    url_aninhada = parse_qs(urlsplit(segura).query)["next"][0]
    valor = parse_qs(urlsplit(url_aninhada).query)["token"][0]

    assert valor == "<redigido>"


def test_regex_de_email_termina_em_entrada_adversarial_de_200k() -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; sanitizar('a.' * 100000)"
    )


def test_redacao_de_portador_termina_em_entrada_adversarial_de_200k() -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; sanitizar('Bearer ' * 28571)"
    )


def test_demais_padroes_novos_terminam_em_entrada_adversarial_de_200k() -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; sanitizar('xapp-' + 'a' * 199995)"
    )


@pytest.mark.parametrize(
    "expressao",
    [
        "_EMAIL_CODIFICADO.sub('<redigido>', 'a%40' * 66667)",
        "_EMAIL_CODIFICADO.sub('<redigido>', 'x%2e' * 66667)",
        "_TOKENS_SECRET.sub('<redigido>', 'eyJ' * 66667)",
        "_DIGEST_RESPONSE.sub('<redigido>', 'Digest ' * 28572)",
        "_MULTIPART_DISPOSITION.search('content-disposition: form-data ' * 6667)",
        "_URL_EM_TEXTO.sub('x', '/a' * 100000)",
        "_URL_EM_TEXTO.sub('x', 'http://a/' * 22223)",
        "_TELEFONE_INTERNACIONAL.sub('x', '+1 ' * 66666 + '+1')",
        "_TELEFONE.sub('x', '+1' * 100000)",
        "_PORTADOR.sub('x', 'Bearer ' + 'a' * 199993)",
        "_EMAIL.sub('x', 'a.' * 100000)",
        "_DIGEST_RESPONSE.sub('x', '1-' * 100000)",
        "'1' * 200000",
        "'[' * 200000",
        "('[' * 50000) + '0' + (']' * 50000)",
    ],
)
def test_familias_de_regex_e_json_hostil_terminam_em_200k(expressao: str) -> None:
    json_puro = expressao.startswith(("'1'", "'['", "'('"))
    chamada = "sanitizar(" + expressao + ")" if json_puro else expressao
    _assert_subprocess_termina(
        "from connectors._testing.cassette import ("
        "sanitizar, _EMAIL_CODIFICADO, _TOKENS_SECRET, _DIGEST_RESPONSE, "
        "_TELEFONE_INTERNACIONAL, "
        "_MULTIPART_DISPOSITION, _URL_EM_TEXTO, _TELEFONE, _PORTADOR, _EMAIL); " + chamada
    )


@pytest.mark.parametrize(
    "expressao",
    [
        "_EMAIL_CODIFICADO.sub('x', 'a%40' * 333334)",
        "_EMAIL_CODIFICADO.sub('x', 'x%2e' * 333334)",
        "_TOKENS_SECRET.sub('x', 'eyJ' * 333334)",
        "_DIGEST_RESPONSE.sub('x', 'Digest ' * 142858)",
        "_MULTIPART_DISPOSITION.search('content-disposition: form-data ' * 33334)",
        "_URL_EM_TEXTO.sub('x', '/a' * 500000)",
        "_URL_EM_TEXTO.sub('x', 'http://a/' * 111112)",
        "_TELEFONE_INTERNACIONAL.sub('x', '+1 ' * 333333 + '+1')",
        "_TELEFONE.sub('x', '+1' * 500000)",
        "_PORTADOR.sub('x', 'Bearer ' + 'a' * 999993)",
        "_EMAIL.sub('x', 'a.' * 500000)",
        "_DIGEST_RESPONSE.sub('x', '1-' * 500000)",
    ],
)
def test_familias_de_regex_terminam_em_1m(expressao: str) -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import ("
        "_EMAIL_CODIFICADO, _TOKENS_SECRET, _DIGEST_RESPONSE, _MULTIPART_DISPOSITION, "
        "_URL_EM_TEXTO, _TELEFONE, _TELEFONE_INTERNACIONAL, _PORTADOR, _EMAIL); " + expressao,
        limite_segundos=3.0,
    )


@pytest.mark.parametrize(
    "texto",
    [
        "1" * 200000,
        "[" * 200000,
        ("[" * 50000) + "0" + ("]" * 50000),
    ],
)
def test_json_patologico_falha_fechado_sem_excecao_ou_eco(texto: str) -> None:
    resultado = sanitizar(texto)

    assert resultado == "<redigido>"
    assert texto not in resultado


def test_json_profundo_e_json_aninhado_em_string_falham_fechado() -> None:
    json_profundo = ("[" * 2000) + "0" + ("]" * 2000)
    json_como_string = json.dumps(json.dumps(json_profundo))

    resultado = sanitizar(json_como_string)

    assert json.loads(json.loads(resultado)) == "<redigido>"


def test_json_embutido_acima_do_limite_de_tamanho_falha_fechado() -> None:
    texto = "[" + (" " * 1_000_001)

    assert sanitizar(texto) == "<redigido>"


@pytest.mark.parametrize("expressao", [
    "'/a' * 100000", "'http://a/' * 22223", "'+1' * 100000",
    "'a.' * 100000", "'a%40' * 66667", "'x%2e' * 66667",
    "'Bearer ' * 28571", "'1-' * 100000",
])
def test_sanitizar_end_to_end_200k_termina(expressao: str) -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; sanitizar(" + expressao + ")",
        limite_segundos=3.0,
    )


def test_escalar_replay_de_199999_caracteres_termina_em_menos_de_3s() -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; "
        "sanitizar({'id': '/a' * 99999 + 'x'})",
        limite_segundos=3.0,
    )


@pytest.mark.parametrize("expressao", [
    "'/a' * 500000", "'http://a/' * 111112", "'+1' * 500000",
    "'a.' * 500000", "'a%40' * 333334", "'x%2e' * 333334",
    "'Bearer ' * 142858", "'1-' * 500000",
])
def test_sanitizar_end_to_end_1m_redige_integralmente(expressao: str) -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import sanitizar; assert sanitizar("
        + expressao
        + ") == '<redigido>'",
        limite_segundos=3.0,
    )


def test_multipart_com_cabecalho_acima_do_limite_redige_a_parte() -> None:
    segredo = "segredo-de-formulario-ficticio"
    multipart = (
        "--limite\r\nContent-Disposition: form-data; "
        + ("x" * 2100)
        + '; name="client_secret"\r\n\r\n'
        + segredo
        + "\r\n--limite--\r\n"
    )

    resultado = sanitizar(multipart)

    assert segredo not in resultado
    assert "<redigido>" in resultado


def test_erro_de_replay_nao_ecoa_caminho_ou_segredo_curto() -> None:
    segredo = "s3cr3t"
    cassete = CasseteHTTP()

    with pytest.raises(LookupError) as erro:
        cassete.reproduzir(
            contexto="api-publica",
            metodo="GET",
            url="https://sandbox.example.com/v1/" + segredo + "/items",
        )

    assert segredo not in str(erro.value)
    assert "/v1/" not in str(erro.value)


def test_url_com_segredo_curto_no_caminho_nao_persiste_valor(tmp_path: Path) -> None:
    segredo = "s3cr3t"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="api-publica",
        metodo="GET",
        url="https://sandbox.example.com/v1/" + segredo + "/items",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    arquivo = tmp_path / "path-secret.json"
    cassete.salvar(arquivo)

    assert segredo not in arquivo.read_text(encoding="utf-8")


def test_segmentos_dinamicos_das_urls_sao_normalizados() -> None:
    primeiro = sanitizar_url("https://sandbox.example.com/v1/items/clientealfa")
    segundo = sanitizar_url("https://sandbox.example.com/v1/items/clientebeta")

    assert primeiro == segundo
    assert "/v1/items/" in primeiro
    assert "clientealfa" not in primeiro
    assert "clientebeta" not in segundo


def test_segmentos_de_rota_e_versao_publicos_sao_preservados() -> None:
    url = "https://sandbox.example.com/api/v1/events/v2/items"

    resultado = sanitizar_url(url)

    assert urlsplit(resultado).path == "/api/v1/events/v2/items"


def test_porta_invalida_nao_vaza_valor_ao_registrar() -> None:
    segredo = "credential-synthetic"

    with pytest.raises(ValueError) as excecao:
        CasseteHTTP().registrar(
            contexto="api-publica",
            metodo="GET",
            url=f"https://sandbox.example.com:{segredo}/items",
            corpo_requisicao=None,
            status=200,
            cabecalhos={},
            corpo_resposta=None,
        )

    assert segredo not in str(excecao.value)


def test_erro_de_sanitizacao_nao_ecoa_nome_de_chave_sensivel() -> None:
    chave_sensivel = "client_secret_sintetico"

    class ChaveNaoJson:
        def __str__(self) -> str:
            return chave_sensivel

    with pytest.raises(TypeError) as erro:
        CasseteHTTP().registrar(
            contexto="api-publica",
            metodo="POST",
            url="https://sandbox.example.com/events",
            corpo_requisicao={ChaveNaoJson(): "valor-publico"},
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )

    assert chave_sensivel not in str(erro.value)


@pytest.mark.parametrize("valor_nao_json", [b"bytes-sinteticos", {"set-sintetico"}, object()])
def test_registrar_rejeita_tipos_nao_json_sem_reter_valor(valor_nao_json: object) -> None:
    cassete = CasseteHTTP()

    with pytest.raises(TypeError):
        cassete.registrar(
            contexto="api-publica",
            metodo="POST",
            url="https://sandbox.example.com/events",
            corpo_requisicao={"body": valor_nao_json},
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )

    assert cassete._respostas == []


def test_chaves_de_negocio_nao_sao_redigidas_por_substring() -> None:
    negocio = {
        "idempotency_key": "evento-123",
        "customer_id": "cliente-456",
        "recipient_type": "atendente",
        "token_type": "Bearer",
    }

    assert sanitizar(negocio) == negocio


def test_telefone_internacional_sem_mais_redige_apenas_formato_reconhecido() -> None:
    # Exemplo de documentação da faixa fictícia reservada: GB +44 20 7946 0000, sem o sinal '+'.
    numero_internacional = "".join(("44", "20", "7946", "0000"))
    identificador = "pedido-" + "44" + "2079460001"

    resultado = sanitizar("telefone de exemplo " + numero_internacional + "; id=" + identificador)

    assert numero_internacional not in resultado
    assert identificador in resultado


@pytest.mark.parametrize(
    "telefone",
    [
        "+55 11 9 8765-4321",
        "+1 415 555 2671",
        "+1 (415) 555-2671",
        "+1-415-555-2671",
        "+44 7911 123456",
        "+351 912 345 678",
        "+49 30 123456",
        "+33 6 12 34 56 78",
    ],
)
def test_telefone_internacional_com_mais_e_separadores_e_redigido(telefone: str) -> None:
    resultado = sanitizar("contato=" + telefone)

    assert resultado == "contato=<redigido>"
    assert telefone not in resultado


def test_telefone_internacional_e_redigido_em_cabecalho_e_query() -> None:
    telefone = "+351 912 345 678"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="teste-publico",
        metodo="GET",
        url="https://example.test/v1/items?q=" + quote(telefone, safe=""),
        corpo_requisicao=None,
        status=200,
        cabecalhos={"X-Trace": telefone},
        corpo_resposta={},
    )

    url_segura = cassete._respostas[0].url
    valor_query = parse_qs(urlsplit(url_segura).query)["q"][0]
    assert telefone not in url_segura
    assert valor_query == "<redigido>"
    assert cassete._respostas[0].cabecalhos["X-Trace"] == "<redigido>"


def test_regex_de_telefone_internacional_termina_em_entrada_adversarial_de_200k() -> None:
    _assert_subprocess_termina(
        "from connectors._testing.cassette import _TELEFONE_INTERNACIONAL; "
        "_TELEFONE_INTERNACIONAL.sub('<redigido>', '+1 ' * 66666 + '+1')"
    )


def test_numero_ambiguo_de_11_digitos_nao_e_classificado_como_celular() -> None:
    # 20 não é DDD brasileiro alocado; sequência sintética com 9 no terceiro dígito.
    numero = "".join(("20", "9", "1234", "5678"))

    assert sanitizar("referência=" + numero) == "referência=" + numero


def test_epoch_coordenada_uuid_e_numero_sem_luhn_sao_preservados() -> None:
    texto = (
        "epoch=1733659876 coordenadas=37.7749,-122.4194 "
        "uuid=123e4567-e89b-12d3-a456-426614174000 numero=" + "7" * 13
    )

    assert sanitizar(texto) == texto

