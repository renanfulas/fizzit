"""Testes offline do gravador e replay de fixtures."""

from __future__ import annotations

import ast
import json
import secrets
import time
from dataclasses import asdict
from pathlib import Path

import pytest

import connectors._testing.cassette as cassette_module
from connectors._testing import CasseteHTTP, RespostaGravada, sanitizar, sanitizar_url


def _pan_sintetico(comprimento: int) -> str:
    """Monta um PAN de teste válido sem manter um número canônico no fonte."""
    prefixo = "4" + "1" * (comprimento - 2)
    for digito in "0123456789":
        candidato = prefixo + digito
        soma = 0
        paridade = len(candidato) % 2
        for indice, caractere in enumerate(candidato):
            valor = int(caractere)
            if indice % 2 == paridade:
                valor *= 2
                if valor > 9:
                    valor -= 9
            soma += valor
        if soma % 10 == 0:
            return candidato
    raise AssertionError("não foi possível montar PAN sintético")


def test_gravacao_redige_credenciais_e_preserva_telefone_estruturado(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    telefone_sintetico = "".join(("+5", "5 (1", "1) 9", "9999-0000"))
    cassete.registrar(
        contexto="chatwoot-publico",
        metodo="get",
        url=(
            "https://"
            + "usuario"
            + ":"
            + "senha-url"
            + "@"
            + "sandbox.example.com/messages?access_token=segredo&api_key=chave&limit=10"
        ),
        corpo_requisicao={"customer_id": "id-pessoal", "limit": 10},
        status=200,
        cabecalhos={
            "Authorization": "Bearer segredo",
            "X-API-Key": "chave",
            "Content-Type": "application/json",
        },
        corpo_resposta={"id": "msg-1", "phone": telefone_sintetico, "text": "retorno"},
    )
    caminho = tmp_path / "fixtures" / "resposta.json"
    cassete.salvar(caminho)

    texto = caminho.read_text(encoding="utf-8")
    assert "segredo" not in texto
    assert "senha-url" not in texto
    assert "chave" not in texto
    assert "usuario" not in texto
    assert telefone_sintetico not in texto
    assert '"phone": "<redigido>"' in texto
    assert "id-pessoal" in texto
    assert "<redigido>" in texto


def test_replay_e_offline_e_consumido_uma_vez(tmp_path: Path) -> None:
    gravador = CasseteHTTP()
    gravador.registrar(
        contexto="chatwoot-publico",
        metodo="POST",
        url="https://sandbox.example.com/events?limit=2",
        corpo_requisicao={"event": "message.created"},
        status=202,
        cabecalhos={"Content-Type": "application/json"},
        corpo_resposta={"accepted": True},
    )
    caminho = tmp_path / "fixture.json"
    gravador.salvar(caminho)
    replay = CasseteHTTP.abrir(caminho)

    resposta = replay.reproduzir(
        contexto="chatwoot-publico",
        metodo="post",
        url="https://sandbox.example.com/events?limit=2",
        corpo_requisicao={"event": "message.created"},
    )
    assert resposta.status == 202
    assert resposta.corpo_resposta == {"accepted": True}
    replay.verificar_consumidas()
    with pytest.raises(LookupError, match="nenhuma resposta gravada"):
        replay.reproduzir(
            contexto="chatwoot-publico",
            metodo="post",
            url="https://sandbox.example.com/events?limit=2",
            corpo_requisicao={"event": "message.created"},
        )


def test_replay_nao_mascara_corpo_de_requisicao_diferente(tmp_path: Path) -> None:
    gravador = CasseteHTTP()
    gravador.registrar(
        contexto="chatwoot-publico",
        metodo="POST",
        url="https://sandbox.example.com/events",
        corpo_requisicao={"event": "message.created"},
        status=202,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "fixture.json"
    gravador.salvar(caminho)
    replay = CasseteHTTP.abrir(caminho)

    with pytest.raises(LookupError):
        replay.reproduzir(
            contexto="chatwoot-publico",
            metodo="POST",
            url="https://sandbox.example.com/events",
            corpo_requisicao={"event": "message.deleted"},
        )


def test_fixture_tem_schema_versionado(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    caminho = tmp_path / "fixture.json"
    cassete.salvar(caminho)
    assert json.loads(caminho.read_text(encoding="utf-8"))["versao"] == CasseteHTTP.VERSAO


def test_sanitiza_pii_e_segredo_em_segmentos_de_caminho(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    email = "cliente.teste@example.com"
    telefone = "+5511999990000"
    segredo = "credencial-super-secreta"
    inbox_identifier = "inbox-identifier-secret-0123456789"
    uuid = "123e4567-e89b-12d3-a456-426614174000"
    cassete.registrar(
        contexto="api-publica",
        metodo="GET",
        url=(
            "https://sandbox.example.com/v1/contacts/"
            + email
            + "/users/"
            + telefone
            + "/access_token/"
            + segredo
            + "/inboxes/"
            + inbox_identifier
            + "/messages/"
            + uuid
            + "?limit=3"
        ),
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"ok": True},
    )
    caminho = tmp_path / "path.json"
    cassete.salvar(caminho)

    texto = caminho.read_text(encoding="utf-8")
    assert email not in texto
    assert telefone not in texto
    assert segredo not in texto
    assert inbox_identifier not in texto
    assert uuid not in texto
    assert "%3Credigido%3E" in texto
    assert "limit=3" in texto


def test_sanitiza_urls_embutidas_em_texto_headers_e_json(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    segredo = "token-embutido-na-url"
    cassete.registrar(
        contexto="api-publica",
        metodo="GET",
        url=(
            "https://sandbox.example.com/v1/items?redirect="
            "https%3A%2F%2Fsandbox.example.com%2Fhook%3Faccess_token%3D" + segredo
        ),
        corpo_requisicao={"callback": f"https://sandbox.example.com/hook?access_token={segredo}"},
        status=302,
        cabecalhos={
            "Location": f"https://sandbox.example.com/contacts/cliente@example.com?token={segredo}"
        },
        corpo_resposta={"description": f"Veja https://sandbox.example.com/path?api_key={segredo}."},
    )
    caminho = tmp_path / "embedded.json"
    cassete.salvar(caminho)

    texto = caminho.read_text(encoding="utf-8")
    assert segredo not in texto
    assert "cliente@example.com" not in texto
    assert "access_token" in texto
    assert "%3Credigido%3E" in texto
    assert texto.count("%3Credigido%3E") >= 3


def test_sanitiza_urls_relativas_sem_remover_texto_adjacente(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    token_login = "segredo-login-relativo"
    token_location = "segredo-location-relativo"
    email = "pessoa.teste@example.com"
    cassete.registrar(
        contexto="api-publica",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
        corpo_requisicao=None,
        status=302,
        cabecalhos={"Location": f"/path?access_token={token_location}"},
        corpo_resposta={
            "message": (
                f"Acesse /login?token={token_login} agora; "
                f"depois consulte ../contacts/{email} por favor."
            )
        },
    )
    caminho = tmp_path / "relative.json"
    cassete.salvar(caminho)

    documento = json.loads(caminho.read_text(encoding="utf-8"))
    texto = caminho.read_text(encoding="utf-8")
    assert token_login not in texto
    assert token_location not in texto
    assert email not in texto
    assert "/login?token=%3Credigido%3E" in texto
    assert "/path?access_token=%3Credigido%3E" in texto
    assert "../contacts/%3Credigido%3E" in texto
    mensagem = documento["respostas"][0]["corpo_resposta"]["message"]
    assert mensagem.startswith("Acesse ")
    assert mensagem.endswith(" por favor.")
    assert " agora; depois consulte " in mensagem


def test_sanitiza_tokens_conhecidos_em_texto_livre_antes_de_salvar(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    bearer_valor = "token-bearer-comprido-123456789"
    stripe_valor = "".join(("sk_", "live_", "abcdefghijklmnopqrstuvwxyz123456"))
    github_valor = "".join(("ghp", "_", "abcdefghijklmnopqrstuvwxyz1234567890"))
    webhook_valor = "".join(("whsec_", "abcdefghijklmnopqrstuvwxyz123456"))
    texto_com_segredos = (
        "Authorization: Bearer "
        + bearer_valor
        + "\r\npagamento: "
        + stripe_valor
        + "; repositório: "
        + github_valor
        + "; webhook: "
        + webhook_valor
    )
    cassete.registrar(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/v1/events",
        corpo_requisicao={"message": texto_com_segredos},
        status=200,
        cabecalhos={"X-Debug-Reply": texto_com_segredos},
        corpo_resposta={"message": texto_com_segredos},
    )
    caminho = tmp_path / "known-tokens.json"
    cassete.salvar(caminho)

    texto_salvo = caminho.read_text(encoding="utf-8")
    for segredo in (bearer_valor, stripe_valor, github_valor, webhook_valor):
        assert segredo not in texto_salvo
    assert "Authorization: Bearer <redigido>" in texto_salvo
    assert texto_salvo.count("<redigido>") >= 8


def test_lista_authorization_digest_e_redigida_no_texto_do_cassete(tmp_path: Path) -> None:
    valores = (
        "usuario-digest-ficticio",
        "nonce-digest-ficticio",
        "uri-digest-ficticio",
        "resposta-digest-ficticia",
        "opaco-digest-ficticio",
    )
    username, nonce, uri, response, opaque = valores
    texto = (
        'antes Authorization: Digest '
        + f'username="{username}", nonce="{nonce}", uri="{uri}", '
        + f'response="{response}", opaque="{opaque}"\n'
        + "depois-limpo\n"
        + 'WWW-Authenticate: Digest realm="desafio", nonce="publico"'
    )
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "authorization-digest.json"
    cassete.salvar(caminho)
    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    texto_salvo = serializado["respostas"][0]["corpo_requisicao"]["text"]
    assert isinstance(texto_salvo, str)

    for valor in valores:
        assert valor not in texto_salvo
    assert "Authorization: <redigido>\ndepois-limpo\n" in texto_salvo
    assert 'WWW-Authenticate: Digest realm="desafio", nonce="publico"' in texto_salvo


@pytest.mark.parametrize("nome_parametro", ["x+y", "x" * 65, "x?y"])
def test_digest_com_parametro_fora_da_gramatica_nao_deixa_resposta_em_claro(
    nome_parametro: str, tmp_path: Path
) -> None:
    resposta = "resposta-digest-ficticia-nao-vazar"
    texto = (
        "Authorization: Digest nonce=abc, "
        + f"{nome_parametro}=1, response={resposta}\n"
        + "texto-publico-seguinte"
    )

    resultado = sanitizar(texto)

    assert resposta not in resultado
    assert "response=" not in resultado
    assert resultado.endswith("\ntexto-publico-seguinte")

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "digest-parametro-desconhecido.json"
    cassete.salvar(caminho)
    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    texto_salvo = serializado["respostas"][0]["corpo_requisicao"]["text"]
    assert resposta not in texto_salvo
    assert "response=" not in texto_salvo


@pytest.mark.parametrize("nonce", ['"abc"', "abc"])
def test_digest_com_ponto_e_virgula_falha_fechado_ate_o_fim_do_cabecalho(
    nonce: str, tmp_path: Path
) -> None:
    resposta = "resposta-digest-ficticia-apos-ponto-e-virgula"
    texto = (
        'Authorization: Digest nonce=' + nonce + "; response=" + resposta + "\n"
        "texto-publico-seguinte"
    )

    resultado = sanitizar(texto)

    assert resposta not in resultado
    assert "response=" not in resultado
    assert resultado.endswith("\ntexto-publico-seguinte")

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "digest-separador-malformado.json"
    cassete.salvar(caminho)
    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    texto_salvo = serializado["respostas"][0]["corpo_requisicao"]["text"]
    assert resposta not in texto_salvo
    assert "response=" not in texto_salvo


@pytest.mark.parametrize(
    "cauda",
    [
        "nonce=abc, segredo-solto-ficticio",
        'nonce="abc", @realm',
        "nonce=abc, lixo, response=segredo-ficticio",
        'nonce="abc"junk, response=segredo-ficticio',
        'nonce="abc" junk=segredo-ficticio',
        'nonce="abc"\r\n response=segredo-ficticio',
        'nonce="abc"\rsegredo-solto-ficticio',
        "nonce=abc,\r\n segredo-solto-ficticio",
    ],
)
def test_digest_com_cauda_nao_consumida_redige_ate_o_fim_do_cabecalho(
    cauda: str, tmp_path: Path
) -> None:
    texto = "Authorization: Digest " + cauda + "\r\nX-Next: contexto-publico"

    resultado = sanitizar(texto)

    assert resultado == "Authorization: <redigido>\r\nX-Next: contexto-publico"

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "digest-cauda-nao-consumida.json"
    cassete.salvar(caminho)
    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    texto_salvo = serializado["respostas"][0]["corpo_requisicao"]["text"]
    assert texto_salvo == resultado


def test_digest_lista_valida_em_continuacao_dobrada_preserva_proximo_cabecalho() -> None:
    texto = (
        "Authorization: Digest nonce=abc,\r\n response=segredo-ficticio"
        "\r\nX-Next: contexto-publico"
    )

    resultado = sanitizar(texto)

    assert resultado == "Authorization: <redigido>\r\nX-Next: contexto-publico"


def test_sanitiza_credenciais_em_atribuicoes_json_e_tokens_adicionais() -> None:
    jwt = (
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    valores_secretos = [
        "token=abc123secret",
        '{"password": "senha-ficticia", "event": "message.created"}',
        "AKIA" + "IOSFODNN7EXAMPLE",
        "github" + "_pat_" + "abcdefghijklmnopqrstuvwxyz1234567890",
        jwt,
        "sk" + "-" + "abcdefghijklmnopqrstuvwxyz123456",
    ]
    texto = sanitizar(" | ".join(valores_secretos))

    for segredo in valores_secretos:
        assert segredo not in texto
    assert '"password": "<redigido>"' in texto
    assert '"event": "message.created"' in texto


def test_sanitiza_sig_code_e_segredo_curto_no_caminho(tmp_path: Path) -> None:
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="api-publica",
        metodo="GET",
        url=(
            "https://sandbox.example.com/v1/sk_live_ab12/items?sig=assinatura&code=autorizacao"
            "&error_code=400&product_code=sku-ficticio&design=publico&limit=2"
        ),
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "short-secret.json"
    cassete.salvar(caminho)
    texto = caminho.read_text(encoding="utf-8")

    for segredo in ("sk_live_ab12", "assinatura", "autorizacao"):
        assert segredo not in texto
    assert "sig=%3Credigido%3E" in texto
    assert "code=%3Credigido%3E" in texto
    assert "error_code=400" in texto
    assert "product_code=sku-ficticio" in texto
    assert "design=publico" in texto
    assert "limit=2" in texto


def test_sanitiza_chaves_oauth_camel_case_sem_redigir_error_code() -> None:
    segredo_verificacao = "codigo-verificacao-ficticio"
    segredo_oauth = "codigo-oauth-ficticio"
    dados = sanitizar(
        {
            "verificationCode": segredo_verificacao,
            "oauthCode": segredo_oauth,
            "errorCode": 400,
            "error_code": "invalid_grant",
        }
    )
    url = sanitizar_url(
        "https://sandbox.example.com/callback"
        f"?verificationCode={segredo_verificacao}&oauthCode={segredo_oauth}&errorCode=400"
    )

    assert dados == {
        "verificationCode": "<redigido>",
        "oauthCode": "<redigido>",
        "errorCode": 400,
        "error_code": "invalid_grant",
    }
    assert segredo_verificacao not in url
    assert segredo_oauth not in url
    assert "verificationCode=%3Credigido%3E" in url
    assert "oauthCode=%3Credigido%3E" in url
    assert "errorCode=400" in url


def test_sig_e_codigo_errorCode_sao_classificados_no_contexto_correto() -> None:
    resultado = sanitizar(
        {"sig": "assinatura", "code": "codigo-secreto", "error_code": 400, "product_code": "sku"}
    )

    assert resultado == {
        "sig": "<redigido>",
        "code": "codigo-secreto",
        "error_code": 400,
        "product_code": "sku",
    }


def test_sig_em_url_direta_texto_e_cabecalho_de_redirecionamento(tmp_path: Path) -> None:
    assinatura = "assinatura-sintetica-para-url"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="redirecionamento-sandbox",
        metodo="GET",
        url=f"https://sandbox.example.com/direct?sig={assinatura}",
        corpo_requisicao=None,
        status=302,
        cabecalhos={"Location": f"https://sandbox.example.com/redirect?sig={assinatura}"},
        corpo_resposta={
            "message": f"URL do teste https://sandbox.example.com/text?sig={assinatura}"
        },
    )
    caminho = tmp_path / "signed-urls.json"
    cassete.salvar(caminho)
    texto = caminho.read_text(encoding="utf-8")

    assert assinatura not in texto
    assert texto.count("sig=%3Credigido%3E") == 3


@pytest.mark.parametrize("comprimento", [13, 16, 19])
def test_redige_pan_valido_contiguo_e_com_separadores(comprimento: int) -> None:
    pan = _pan_sintetico(comprimento)
    grupos = [pan[indice : indice + 4] for indice in range(0, len(pan), 4)]

    assert sanitizar(pan) == "<redigido>"
    assert sanitizar(f"PAN{pan}") == "PAN<redigido>"
    assert sanitizar(int(pan)) == "<redigido>"
    for separador in (" ", "  ", "\u00a0", "\t", "\n", "-", "."):
        formatado = separador.join(grupos)
        assert sanitizar(f"PAN: {formatado}") == "PAN: <redigido>"


def test_pan_sobreposto_a_prefixo_numerico_nao_deixa_digitos_visiveis() -> None:
    pan = _pan_sintetico(16)
    formatado = "  ".join(pan[indice : indice + 4] for indice in range(0, len(pan), 4))
    resultado = sanitizar(f"20000 {formatado}")

    digitos_restantes = "".join(caractere for caractere in resultado if caractere.isdigit())
    assert digitos_restantes in {"", "20000"}
    assert "<redigido>" in resultado


def test_pan_em_texto_livre_e_chave_de_cartao_nao_fica_em_cassete(tmp_path: Path) -> None:
    pan = _pan_sintetico(16)
    formatado = "-".join(pan[indice : indice + 4] for indice in range(0, len(pan), 4))
    assinatura = "assinatura-sintetica-do-ciclo"
    url = f"https://sandbox.example.com/payments?sig={assinatura}"
    requisicao = {
        "dados": {
            "notas": [f"PAN {pan}", {"texto": formatado}],
            "payment": {"card_number": int(pan)},
        }
    }
    resposta = {"mensagem": f"pagamento PAN:{pan}", "detalhes": [{"texto": formatado}]}
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="pagamento-sandbox",
        metodo="POST",
        url=url,
        corpo_requisicao=requisicao,
        status=200,
        cabecalhos={
            "Content-Type": "application/json",
            "Location": f"https://sandbox.example.com/receipts?sig={assinatura}",
        },
        corpo_resposta=resposta,
    )

    objetos_armazenados = json.dumps(
        [asdict(item) for item in cassete._respostas], ensure_ascii=False
    )
    assert pan not in objetos_armazenados
    assert formatado not in objetos_armazenados
    assert assinatura not in objetos_armazenados
    caminho = tmp_path / "payment.json"
    cassete.salvar(caminho)
    json_salvo = caminho.read_text(encoding="utf-8")
    assert pan not in json_salvo
    assert formatado not in json_salvo
    assert assinatura not in json_salvo

    replay = CasseteHTTP.abrir(caminho)
    gravada = replay.reproduzir(
        contexto="pagamento-sandbox",
        metodo="POST",
        url=url,
        corpo_requisicao=requisicao,
    )
    json_reproduzido = json.dumps(asdict(gravada), ensure_ascii=False)
    assert pan not in json_reproduzido
    assert formatado not in json_reproduzido
    assert assinatura not in json_reproduzido
    assert "<redigido>" in json.dumps(gravada.corpo_requisicao, ensure_ascii=False)
    assert "<redigido>" in json.dumps(gravada.corpo_resposta, ensure_ascii=False)


def test_preserva_numero_longo_sem_checksum_de_pan() -> None:
    numero = "7" * 13

    assert sanitizar(numero) == numero
    assert sanitizar(int(numero)) == int(numero)
    assert sanitizar("pedido 1234-5678") == "pedido 1234-5678"


def test_sanitiza_construtor_publico_antes_de_salvar(tmp_path: Path) -> None:
    segredo = "Bearer token-construtor-secreto"
    cassete = CasseteHTTP(
        [
            RespostaGravada(
                metodo="GET",
                url="https://sandbox.example.com/v1/items?access_token=secreto-query",
                corpo_requisicao={"token": "secreto-request"},
                status=200,
                cabecalhos={"X-Debug": segredo, "Authorization": segredo},
                corpo_resposta={"message": segredo},
                contexto="api-publica",
            )
        ]
    )
    caminho = tmp_path / "constructor.json"
    cassete.salvar(caminho)
    texto = caminho.read_text(encoding="utf-8")

    for valor in (segredo, "secreto-query", "secreto-request"):
        assert valor not in texto
    assert "<redigido>" in texto


def test_nao_redige_prosa_numeros_soltos_ou_uuid_parcialmente() -> None:
    prosa = "Basic information about the order; a bearer bond was mentioned."
    timestamp = "1733659876"
    coordenadas = "37.7749, -122.4194"
    uuid = "123e4567-e89b-12d3-a456-426614174000"

    resultado = sanitizar(f"{prosa} timestamp={timestamp} coordenadas={coordenadas} id={uuid}")

    assert prosa in resultado
    assert timestamp in resultado
    assert coordenadas in resultado
    assert uuid in resultado


def test_redige_bearer_curto_apenas_com_contexto_explicito_de_autorizacao() -> None:
    com_contexto = sanitizar("Authorization failed: Bearer abcdef")
    prosa = sanitizar("Basic information about the order; a bearer bond was mentioned.")

    assert com_contexto == "Authorization failed: Bearer <redigido>"
    assert prosa == "Basic information about the order; a bearer bond was mentioned."
    assert sanitizar("A bearer bond was mentioned.") == "A bearer bond was mentioned."


def test_sentinelas_preservam_literais_e_nao_colidem_entre_alvos() -> None:
    texto = (
        "ZZJSONSANITIZADO0ZZ {} | ZZJSONSANITIZADO0ZZ [1, 2] | "
        "ZZAUTORIZACAO0ZZ Authorization: Bearer token-ficticio\nZZAUTORIZACAO1ZZ "
        "Proxy-Authorization: Bearer outro-token-ficticio"
    )
    esperado = (
        "ZZJSONSANITIZADO0ZZ {} | ZZJSONSANITIZADO0ZZ [1, 2] | "
        "ZZAUTORIZACAO0ZZ Authorization: Bearer <redigido>\nZZAUTORIZACAO1ZZ "
        "Proxy-Authorization: Bearer <redigido>"
    )

    resultado = sanitizar(texto)

    assert resultado == esperado
    assert sanitizar(resultado) == resultado


def test_alocador_tenta_namespace_ate_ser_distinto_do_texto_e_dos_mapas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefixo = "ZZAUTORIZACAO"
    namespace_no_texto = "b" * 32
    namespace_em_chave = "c" * 32
    namespace_em_valor = "d" * 32
    valores = iter(("0" * 32, "1" * 32, "2" * 32, "3" * 32))
    chamadas = 0

    def token_hex(tamanho: int) -> str:
        nonlocal chamadas
        assert tamanho == 16
        chamadas += 1
        return next(valores)

    monkeypatch.setattr(secrets, "token_hex", token_hex)
    texto = f"texto público {namespace_no_texto}"
    alocador = cassette_module._AlocadorSentinelas(
        texto,
        {f"marcador-{namespace_em_chave}": "valor existente"},
        {"marcador": f"valor contém {namespace_em_valor}"},
    )
    marcador_autorizacao = alocador.novo(prefixo)
    marcador_json = alocador.novo("ZZJSONSANITIZADO")

    assert marcador_autorizacao == f"{prefixo}{'f' * 32}bZZ"
    assert marcador_json == f"ZZJSONSANITIZADO{'f' * 32}cZZ"
    assert marcador_autorizacao not in texto
    assert marcador_json not in texto
    assert marcador_autorizacao != marcador_json
    assert chamadas == 4


def test_sentinelas_ipv6_preservam_literal_e_mais_de_26_enderecos() -> None:
    enderecos = [f"2001:db8::{indice:x}" for indice in range(1, 28)]
    representacoes = [
        f"[{endereco}]" if indice % 2 else endereco
        for indice, endereco in enumerate(enderecos, start=1)
    ]
    texto = "ZZIPVSEGUROAZZ " + " | ".join(representacoes)
    esperado = "ZZIPVSEGUROAZZ " + " | ".join(
        "[<redigido>]" if indice % 2 else "<redigido>"
        for indice in range(1, 28)
    )

    resultado = sanitizar(texto)

    assert resultado == esperado
    assert all(endereco not in resultado for endereco in enderecos)
    assert sanitizar(resultado) == resultado


def test_ipv6_em_json_e_21_mil_enderecos_nao_excedem_o_passe_json() -> None:
    resultado_json = json.loads(sanitizar('{"mensagem":"IPv6 ::1"}'))
    texto = " ".join(["::1"] * 21_000)

    resultado = sanitizar(texto)

    assert resultado_json == {"mensagem": "IPv6 <redigido>"}
    assert len(texto) == 83_999
    assert resultado.count("<redigido>") == 21_000
    assert "::1" not in resultado


def test_cassete_salva_abre_e_reproduz_texto_com_literais_de_sentinela(
    tmp_path: Path,
) -> None:
    texto = (
        "ZZJSONSANITIZADO0ZZ {} | ZZAUTORIZACAO0ZZ "
        "Authorization: Bearer token-ficticio"
    )
    esperado = (
        "ZZJSONSANITIZADO0ZZ {} | ZZAUTORIZACAO0ZZ "
        "Authorization: Bearer <redigido>"
    )
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="sentinelas",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={"message": texto},
    )
    caminho = tmp_path / "sentinelas.json"
    cassete.salvar(caminho)

    texto_salvo = caminho.read_text(encoding="utf-8")
    assert "token-ficticio" not in texto_salvo
    assert esperado in texto_salvo

    replay = CasseteHTTP.abrir(caminho)
    resposta = replay.reproduzir(
        contexto="sentinelas",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
    )
    assert resposta.corpo_requisicao == {"text": esperado}
    assert resposta.corpo_resposta == {"message": esperado}
    replay.verificar_consumidas()


def test_preserva_codigo_de_oito_digitos_e_redige_telefones_com_ddd() -> None:
    codigo_ambiguo = "1234-5678"
    telefone_com_ddd = "(11) 3456-7890"
    celular_compacto = "".join(("11", "99999", "0000"))

    resultado = sanitizar(
        f"pedido={codigo_ambiguo}; telefone={telefone_com_ddd}; celular={celular_compacto}"
    )

    assert f"pedido={codigo_ambiguo}" in resultado
    assert "telefone=<redigido>" in resultado
    assert "celular=<redigido>" in resultado


def test_redige_numero_em_formato_de_telefone_sem_redigir_epoch() -> None:
    epoch = "1733659876"
    telefone = "+5511999990000"
    telefone_br_compacto = "".join(("11", "99999", "0000"))

    resultado = sanitizar(f"epoch={epoch} telefone={telefone} celular={telefone_br_compacto}")

    assert epoch in resultado
    assert telefone not in resultado
    assert telefone_br_compacto not in resultado
    assert "telefone=<redigido>" in resultado
    assert "celular=<redigido>" in resultado


def test_contexto_isola_respostas_de_escopos_diferentes() -> None:
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="conta-teste-a",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"scope": "a"},
    )
    cassete.registrar(
        contexto="conta-teste-b",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"scope": "b"},
    )

    resposta = cassete.reproduzir(
        contexto="conta-teste-b",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
    )
    assert resposta.corpo_resposta == {"scope": "b"}
    resposta = cassete.reproduzir(
        contexto="conta-teste-a",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
    )
    assert resposta.corpo_resposta == {"scope": "a"}


def test_contexto_nao_aceita_termo_de_credencial_ou_pii() -> None:
    cassete = CasseteHTTP()
    with pytest.raises(ValueError, match="contexto"):
        cassete.registrar(
            contexto="access-token-secreto",
            metodo="GET",
            url="https://sandbox.example.com/v1/items",
            corpo_requisicao=None,
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )
    with pytest.raises(ValueError, match="contexto"):
        cassete.registrar(
            contexto="123e4567-e89b-12d3-a456-426614174000",
            metodo="GET",
            url="https://sandbox.example.com/v1/items",
            corpo_requisicao=None,
            status=200,
            cabecalhos={},
            corpo_resposta={},
        )


def test_abre_cassete_v1_sem_contexto_com_contexto_default(tmp_path: Path) -> None:
    caminho = tmp_path / "v1.json"
    caminho.write_text(
        json.dumps(
            {
                "versao": 1,
                "respostas": [
                    {
                        "metodo": "GET",
                        "url": "https://sandbox.example.com/v1/items",
                        "corpo_requisicao": None,
                        "status": 200,
                        "cabecalhos": {},
                        "corpo_resposta": {"ok": True},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="default",
        metodo="GET",
        url="https://sandbox.example.com/v1/items",
    )
    assert resposta.corpo_resposta == {"ok": True}


@pytest.mark.parametrize(
    ("entrada", "esperado", "segredos"),
    [
        (
            repr(
                (
                    "Authorization",
                    "Digest username=usuario-ficticio, nonce=nonce-ficticio, "
                    "response=resposta-ficticia",
                )
            ),
            ("Authorization", "<redigido>"),
            ("usuario-ficticio", "nonce-ficticio", "resposta-ficticia"),
        ),
        (
            repr(
                [
                    (
                        "Proxy-Authorization",
                        "Digest username=usuario-proxy-ficticio, "
                        "nonce=nonce-proxy-ficticio, response=resposta-proxy-ficticia",
                    )
                ]
            ),
            [("Proxy-Authorization", "<redigido>")],
            (
                "usuario-proxy-ficticio",
                "nonce-proxy-ficticio",
                "resposta-proxy-ficticia",
            ),
        ),
        (
            repr(
                [
                    (
                        b"Authorization",
                        b"Digest username=usuario-bytes-ficticio, "
                        b"nonce=nonce-bytes-ficticio, response=resposta-bytes-ficticia",
                    )
                ]
            ),
            [(b"Authorization", b"<redigido>")],
            (
                "usuario-bytes-ficticio",
                "nonce-bytes-ficticio",
                "resposta-bytes-ficticia",
            ),
        ),
        (
            repr(
                {
                    (
                        "Proxy-Authorization",
                        "Digest username=usuario-set-ficticio, "
                        "nonce=nonce-set-ficticio, response=resposta-set-ficticia",
                    )
                }
            ),
            {
                (
                    "Proxy-Authorization",
                    "<redigido>",
                )
            },
            ("usuario-set-ficticio", "nonce-set-ficticio", "resposta-set-ficticia"),
        ),
        (
            repr(
                [
                    (
                        "Authorization",
                        "Digest username=usuario-numero-ficticio, "
                        "nonce=nonce-numero-ficticio, response=resposta-numero-ficticia",
                    ),
                    ("Authorization", 123456),
                ]
            ),
            [
                ("Authorization", "<redigido>"),
                ("Authorization", 0),
            ],
            ("usuario-numero-ficticio", "nonce-numero-ficticio", "resposta-numero-ficticia"),
        ),
        (
            "('Authorization', 'Digest username=O\\'Reilly, "
            "nonce=nonce-escapado, response=resposta-escapada')",
            ("Authorization", "<redigido>"),
            ("O'Reilly", "nonce-escapado", "resposta-escapada"),
        ),
    ],
    ids=[
        "tupla-digest",
        "lista-proxy-digest",
        "lista-bytes",
        "set-digest",
        "valor-numero",
        "aspas-simples-escapadas",
    ],
)
def test_repr_de_cabecalho_digest_redige_valores_e_preserva_estrutura(
    entrada: str, esperado: object, segredos: tuple[str, ...]
) -> None:
    resultado = sanitizar(entrada)

    assert ast.literal_eval(resultado) == esperado
    assert sanitizar(resultado) == resultado
    for segredo in segredos:
        assert segredo not in resultado


def test_repr_seguro_nao_cobre_repr_malformado_adjacente() -> None:
    texto = (
        "('Authorization', '<redigido>')"
        "x('Authorization', 'Digest username=usuario-colado-ficticio, "
        "nonce=nonce-colado-ficticio, response=resposta-colada-ficticia')"
    )

    resultado = sanitizar(texto)

    assert resultado == "<redigido>"
    assert "usuario-colado-ficticio" not in resultado
    assert "nonce-colado-ficticio" not in resultado
    assert "resposta-colada-ficticia" not in resultado

    entrada_escape_colada = (
        "('Authorization', '<redigido>')x"
        + r"('\x41uthorization, 'Digest username=usuario-escape-colado-ficticio, "
        + "nonce=nonce-escape-colado-ficticio, response=resposta-escape-colada-ficticia"
    )
    resultado_escape_colada = sanitizar(entrada_escape_colada)
    assert resultado_escape_colada == "<redigido>"
    assert "usuario-escape-colado-ficticio" not in resultado_escape_colada
    assert "nonce-escape-colado-ficticio" not in resultado_escape_colada


@pytest.mark.parametrize(
    "entrada,segredo",
    [
        (
            r"('\x41uthorization', 'Digest username=usuario-escape-x-ficticio, "
            r"nonce=nonce-escape-x-ficticio, response=resposta-escape-x-ficticia')",
            "usuario-escape-x-ficticio",
        ),
        (
            r"('\u0041uthorization', 'Digest username=usuario-escape-u-ficticio, "
            r"nonce=nonce-escape-u-ficticio, response=resposta-escape-u-ficticia')",
            "usuario-escape-u-ficticio",
        ),
    ],
    ids=["chave-escape-hex", "chave-escape-unicode"],
)
def test_repr_digest_redige_chave_authorization_escapada(
    entrada: str, segredo: str
) -> None:
    resultado = sanitizar(entrada)

    assert ast.literal_eval(resultado) == ("Authorization", "<redigido>")
    assert sanitizar(resultado) == resultado
    assert segredo not in resultado


@pytest.mark.parametrize(
    "entrada",
    [
        (
            r"('\x50roxy-Authorization', 'Digest username=usuario-proxy-x-ficticio, "
            r"nonce=nonce-proxy-x-ficticio, response=resposta-proxy-x-ficticia')"
        ),
        (
            r"('Proxy-\x41uthorization', 'Digest username=usuario-proxy-a-ficticio, "
            r"nonce=nonce-proxy-a-ficticio, response=resposta-proxy-a-ficticia')"
        ),
    ],
    ids=["proxy-escape-inicial", "proxy-escape-interno"],
)
def test_repr_proxy_authorization_escapado_redige_valores(entrada: str) -> None:
    resultado = sanitizar(entrada)

    assert ast.literal_eval(resultado) == ("Proxy-Authorization", "<redigido>")
    assert sanitizar(resultado) == resultado
    assert "usuario-proxy-" not in resultado
    assert "nonce-proxy-" not in resultado


@pytest.mark.parametrize(
    "entrada",
    [
        (
            r"('\x50roxy-Authorization', 'Digest username=usuario-proxy-malformado-ficticio, "
            r"nonce=nonce-proxy-malformado-ficticio, response=resposta-proxy-malformada-ficticia'"
        ),
        (
            r"('Proxy-\x41uthorization', 'Digest "
            r"username=usuario-proxy-interior-malformado-ficticio, "
            r"nonce=nonce-proxy-interior-malformado-ficticio'"
        ),
    ],
    ids=["proxy-escape-inicial-truncado", "proxy-escape-interno-truncado"],
)
def test_repr_proxy_authorization_escapado_malformado_falha_fechado(
    entrada: str,
) -> None:
    resultado = sanitizar(entrada)

    assert resultado == "<redigido>"
    assert "usuario-proxy-" not in resultado
    assert "nonce-proxy-" not in resultado


def test_prosa_com_mencao_de_authorization_sem_repr_fica_intacta() -> None:
    texto = "The authorization was approved."

    assert sanitizar(texto) == texto


def test_repr_digest_numero_e_valor_aninhado_nao_sobrevivem() -> None:
    entrada_numero = repr(("Authorization", 123456))
    entrada_container = repr(
        ("Authorization", ("Digest username=u, nonce=n, response=r",))
    )
    entrada_malformada = "x('Authorization', 'Token segredo-ficticio"
    entrada_chave_sem_aspa = (
        "('Authorization, 'Digest username=usuario-chave-truncada-ficticio, "
        "nonce=nonce-chave-truncada-ficticio, response=resposta-chave-truncada-ficticia"
    )

    assert ast.literal_eval(sanitizar(entrada_numero)) == ("Authorization", 0)
    assert sanitizar(entrada_container) == "<redigido>"
    assert sanitizar(entrada_malformada) == "<redigido>"
    assert sanitizar(entrada_chave_sem_aspa) == "<redigido>"
    assert "segredo-ficticio" not in sanitizar(entrada_malformada)
    assert "usuario-chave-truncada-ficticio" not in sanitizar(entrada_chave_sem_aspa)
    assert "nonce-chave-truncada-ficticio" not in sanitizar(entrada_chave_sem_aspa)


def _reprs_com_escape_truncado_em_toda_posicao() -> list[str]:
    entradas: list[str] = []
    for nome in ("Authorization", "Proxy-Authorization"):
        for indice, caractere in enumerate(nome):
            for tipo_escape, largura in (("x", 1), ("u", 2)):
                quantidade_hex = 2 if tipo_escape == "x" else 4
                codigo = f"{ord(caractere):0{quantidade_hex}x}"[:largura]
                chave = (
                    nome[:indice]
                    + f"\\{tipo_escape}{codigo}"
                    + nome[indice + 1 :]
                )
                entradas.append(
                    "('"
                    + chave
                    + ", Digest username=fixture-user-secret, "
                    "nonce=fixture-nonce-secret, response=fixture-response-secret"
                )
    return entradas


def _reprs_com_padding_e_chave_escapada() -> list[str]:
    entradas: list[str] = []
    segredo = (
        "Digest username=fixture-user-secret, nonce=fixture-nonce-secret, "
        "response=fixture-response-secret"
    )
    for nome in ("Authorization", "Proxy-Authorization"):
        for padding in (240, 255, 256, 257, 300, 400):
            prefixo = "('" + "x" * padding
            for indice, caractere in enumerate(nome):
                for tipo_escape in ("x", "u"):
                    largura = 2 if tipo_escape == "x" else 4
                    chave = (
                        nome[:indice]
                        + f"\\{tipo_escape}{ord(caractere):0{largura}x}"
                        + nome[indice + 1 :]
                    )
                    entradas.append(prefixo + chave + ", " + segredo)
            for indice in range(1, len(nome)):
                for quebra in ("\n", "\r\n", "\r"):
                    chave = nome[:indice] + "\\" + quebra + nome[indice:]
                    entradas.append(prefixo + chave + ", " + segredo)
    return entradas


def test_repr_escape_hex_unicode_truncado_em_toda_posicao_da_chave_falha_fechado() -> None:
    for entrada in _reprs_com_escape_truncado_em_toda_posicao():
        assert sanitizar(entrada) == "<redigido>", entrada


def test_repr_aberto_combina_padding_com_escapes_e_continuacoes() -> None:
    for entrada in _reprs_com_padding_e_chave_escapada():
        resultado = sanitizar(entrada)
        assert resultado == "<redigido>", entrada
        assert "fixture-user-secret" not in resultado
        assert "fixture-nonce-secret" not in resultado
        assert "fixture-response-secret" not in resultado


@pytest.mark.parametrize(
    "entrada",
    [
        (
            r"('\x41uthorization, Digest username=fixture-user-secret, "
            r"nonce=fixture-nonce-secret, response=fixture-response-secret"
        ),
        (
            r"('\x41uthorization, 'Digest username=usuario-hex-truncado-ficticio, "
            r"nonce=nonce-hex-truncado-ficticio, response=resposta-hex-truncada-ficticia"
        ),
        (
            r"('\u0041uthorization, 'Digest username=usuario-unicode-truncado-ficticio, "
            r"nonce=nonce-unicode-truncado-ficticio, response=resposta-unicode-truncada-ficticia"
        ),
        (
            "('Autho" + chr(92) + "\nrization, Digest username=fixture-user-secret, "
            "nonce=fixture-nonce-secret, response=fixture-response-secret"
        ),
        (
            "('Proxy-Autho" + chr(92) + "\r\nrization, Digest username=fixture-user-secret, "
            "nonce=fixture-nonce-secret, response=fixture-response-secret"
        ),
        (
            "('" + chr(92) + "x4uthorization, Digest username=fixture-user-secret, "
            "nonce=fixture-nonce-secret, response=fixture-response-secret"
        ),
        (
            "('" + chr(92) + "u00uthorization, Digest username=fixture-user-secret, "
            "nonce=fixture-nonce-secret, response=fixture-response-secret"
        ),
        (
            "('" + chr(92) + "x4uthorization', 'Digest username=fixture-user-secret, "
            "nonce=fixture-nonce-secret, response=fixture-response-secret')"
        ),
        (
            "('Autho" + (chr(92) + "\\n") * 122 + "rization, Digest "
            "username=fixture-user-secret, nonce=fixture-nonce-secret, "
            "response=fixture-response-secret"
        ),
    ],
    ids=[
        "authorization-sem-aspa-final",
        "authorization-hex-truncado",
        "authorization-unicode-truncado",
        "authorization-continuacao-de-linha-truncada",
        "proxy-authorization-continuacao-crlf-truncada",
        "authorization-hex-escape-incompleto",
        "authorization-unicode-escape-incompleto",
        "authorization-hex-escape-incompleto-fechado",
        "authorization-continuacoes-ate-limite-da-janela",
    ],
)
def test_repr_authorization_escapado_truncado_falha_fechado(entrada: str) -> None:
    resultado = sanitizar(entrada)

    assert resultado == "<redigido>"
    assert "usuario-" not in resultado
    assert "nonce-" not in resultado
    assert "fixture-user-secret" not in resultado
    assert "fixture-nonce-secret" not in resultado
    assert "fixture-response-secret" not in resultado


def test_repr_digest_truncado_e_prosa_citada_no_ciclo_do_cassete(tmp_path: Path) -> None:
    truncado = (
        r"('\x41uthorization, Digest username=fixture-user-secret, "
        r"nonce=fixture-nonce-secret, response=fixture-response-secret"
    )
    continuado = (
        "('Autho" + chr(92) + "\nrization, Digest username=fixture-user-secret, "
        "nonce=fixture-nonce-secret, response=fixture-response-secret"
    )
    proxy_continuado = (
        "('Proxy-Autho" + chr(92) + "\r\nrization, Digest username=fixture-user-secret, "
        "nonce=fixture-nonce-secret, response=fixture-response-secret"
    )
    continuacao_longa = (
        "('Autho" + (chr(92) + "\\n") * 122 + "rization, Digest "
        "username=fixture-user-secret, nonce=fixture-nonce-secret, "
        "response=fixture-response-secret"
    )
    prosa = "The field 'Authorization' is documented here."
    prosa_longa = (
        "Erro: 'The field "
        + "x" * 220
        + " Authorization is documented by the API; there is no header pair here'"
    )
    prosa_digest = "'Authorization: Digest is described in the documentation.'"
    prosa_proxy_digest = "'Proxy-Authorization: Digest is described in the documentation.'"
    padding_escapada = (
        "('"
        + "x" * 400
        + "Autho"
        + chr(92)
        + "x72ization, Digest username=fixture-user-secret, "
        "nonce=fixture-nonce-secret, response=fixture-response-secret"
    )
    padding_continuada = (
        "('"
        + "x" * 300
        + "Autho"
        + chr(92)
        + "\nrization, Digest username=fixture-user-secret, "
        "nonce=fixture-nonce-secret, response=fixture-response-secret"
    )
    escapadas = _reprs_com_escape_truncado_em_toda_posicao()
    assert sanitizar(truncado) == "<redigido>"
    assert sanitizar(continuado) == "<redigido>"
    assert sanitizar(proxy_continuado) == "<redigido>"
    assert sanitizar(continuacao_longa) == "<redigido>"
    assert all(sanitizar(entrada) == "<redigido>" for entrada in escapadas)
    assert sanitizar(prosa) == prosa
    assert sanitizar(prosa_longa) == prosa_longa
    assert sanitizar(prosa_digest) == prosa_digest
    assert sanitizar(prosa_proxy_digest) == prosa_proxy_digest
    assert sanitizar(padding_escapada) == "<redigido>"
    assert sanitizar(padding_continuada) == "<redigido>"

    corpo_resposta = {
        "diagnostico": truncado,
        "linha_continuada": continuado,
        "proxy_linha_continuada": proxy_continuado,
        "linha_continuada_longa": continuacao_longa,
        "documentacao": prosa,
        "documentacao_longa": prosa_longa,
        "documentacao_digest": prosa_digest,
        "documentacao_proxy_digest": prosa_proxy_digest,
        "padding_escapada": padding_escapada,
        "padding_continuada": padding_continuada,
        **{
            f"chave_escapada_{indice}": entrada
            for indice, entrada in enumerate(escapadas)
        },
    }
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="repr-truncado-e-prosa-ficticios",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
        status=200,
        cabecalhos={},
        corpo_resposta=corpo_resposta,
    )
    caminho = tmp_path / "digest-truncado-e-prosa.json"
    cassete.salvar(caminho)

    texto_salvo = caminho.read_text(encoding="utf-8")
    for segredo in (
        "fixture-user-secret",
        "fixture-nonce-secret",
        "fixture-response-secret",
    ):
        assert segredo not in texto_salvo
    documento = json.loads(texto_salvo)
    assert documento["respostas"][0]["corpo_resposta"]["diagnostico"] == "<redigido>"
    assert documento["respostas"][0]["corpo_resposta"]["linha_continuada"] == "<redigido>"
    assert documento["respostas"][0]["corpo_resposta"]["proxy_linha_continuada"] == "<redigido>"
    assert documento["respostas"][0]["corpo_resposta"]["linha_continuada_longa"] == "<redigido>"
    assert documento["respostas"][0]["corpo_resposta"]["documentacao"] == prosa
    assert documento["respostas"][0]["corpo_resposta"]["documentacao_longa"] == prosa_longa
    assert documento["respostas"][0]["corpo_resposta"]["documentacao_digest"] == prosa_digest
    assert (
        documento["respostas"][0]["corpo_resposta"]["documentacao_proxy_digest"]
        == prosa_proxy_digest
    )
    assert documento["respostas"][0]["corpo_resposta"]["padding_escapada"] == "<redigido>"
    assert documento["respostas"][0]["corpo_resposta"]["padding_continuada"] == "<redigido>"
    for indice in range(len(escapadas)):
        assert (
            documento["respostas"][0]["corpo_resposta"][f"chave_escapada_{indice}"]
            == "<redigido>"
        )

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="repr-truncado-e-prosa-ficticios",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
    )
    assert resposta.corpo_resposta["diagnostico"] == "<redigido>"
    assert resposta.corpo_resposta["linha_continuada_longa"] == "<redigido>"
    assert resposta.corpo_resposta["documentacao"] == prosa
    assert resposta.corpo_resposta["documentacao_longa"] == prosa_longa
    for indice in range(len(escapadas)):
        assert resposta.corpo_resposta[f"chave_escapada_{indice}"] == "<redigido>"


def test_repr_digest_em_bytes_invalidos_falha_fechado_e_replay_preserva_tipo(
    tmp_path: Path,
) -> None:
    repr_bytes = repr(
        {
            "log": (
                b"('Authorization', 'Digest username=usuario-bytes-ficticio, "
                b"nonce=nonce-bytes-ficticio, response=resposta-bytes-ficticia')\xff"
            )
        }
    )
    corpo = {"diagnostico": repr_bytes}
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-bytes-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao=corpo,
        status=200,
        cabecalhos={},
        corpo_resposta=corpo,
    )
    caminho = tmp_path / "digest-bytes-invalidos.json"
    cassete.salvar(caminho)

    texto_salvo = caminho.read_text(encoding="utf-8")
    for segredo in (
        "usuario-bytes-ficticio",
        "nonce-bytes-ficticio",
        "resposta-bytes-ficticia",
    ):
        assert segredo not in texto_salvo
    documento = json.loads(texto_salvo)
    redigido = ast.literal_eval(documento["respostas"][0]["corpo_resposta"]["diagnostico"])
    assert redigido == {"log": b"<redigido>"}

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-bytes-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao=corpo,
    )
    assert ast.literal_eval(resposta.corpo_resposta["diagnostico"]) == {"log": b"<redigido>"}


def test_repr_bytes_invalidos_e_redigido_sem_perder_literal() -> None:
    entrada = repr(
        {
            "log": (
                b"('Authorization', 'Digest username=usuario-bytes-invalido-ficticio, "
                b"nonce=nonce-bytes-invalido-ficticio, "
                b"response=resposta-bytes-invalida-ficticia')\xff"
            )
        }
    )

    resultado = sanitizar(entrada)

    assert ast.literal_eval(resultado) == {"log": b"<redigido>"}
    assert "usuario-bytes-invalido-ficticio" not in resultado
    assert "nonce-bytes-invalido-ficticio" not in resultado
    assert "resposta-bytes-invalida-ficticia" not in resultado


def test_repr_set_com_dois_digest_preserva_cardinalidade_e_literal() -> None:
    entrada = repr(
        {
            (
                "Authorization",
                "Digest username=usuario-set-a-ficticio, nonce=nonce-set-a-ficticio",
            ),
            (
                "Authorization",
                "Digest username=usuario-set-b-ficticio, nonce=nonce-set-b-ficticio",
            ),
        }
    )

    resultado = sanitizar(entrada)

    interpretado = ast.literal_eval(resultado)
    assert isinstance(interpretado, set)
    assert len(interpretado) == 2
    assert sanitizar(resultado) == resultado
    assert all(chave == "Authorization" for chave, _ in interpretado)
    assert all(valor.startswith("<redigido-") for _, valor in interpretado)
    for segredo in (
        "usuario-set-a-ficticio",
        "nonce-set-a-ficticio",
        "usuario-set-b-ficticio",
        "nonce-set-b-ficticio",
    ):
        assert segredo not in resultado


def test_repr_digest_embutido_em_string_de_container_preserva_estrutura() -> None:
    entrada_aninhada = repr(
        (
            "Authorization",
            "Digest username=usuario-aninhado-ficticio, "
            "nonce=nonce-aninhado-ficticio, response=resposta-aninhada-ficticia",
        )
    )
    entrada = repr({"erro": entrada_aninhada})

    resultado = sanitizar(entrada)

    interpretado = ast.literal_eval(resultado)
    assert set(interpretado) == {"erro"}
    assert ast.literal_eval(interpretado["erro"]) == ("Authorization", "<redigido>")
    assert sanitizar(resultado) == resultado
    assert "usuario-aninhado-ficticio" not in resultado
    assert "nonce-aninhado-ficticio" not in resultado
    assert "resposta-aninhada-ficticia" not in resultado


def test_repr_digest_cercado_por_aspas_em_texto_livre_redige_valores() -> None:
    entrada = repr(
        (
            "Authorization",
            "Digest username=usuario-entre-aspas-ficticio, "
            "nonce=nonce-entre-aspas-ficticio, response=resposta-entre-aspas-ficticia",
        )
    )
    texto = f'falha "{entrada}"'

    resultado = sanitizar(texto)

    assert resultado.startswith('falha "')
    assert resultado.endswith('"')
    assert "usuario-entre-aspas-ficticio" not in resultado
    assert "nonce-entre-aspas-ficticio" not in resultado
    assert "resposta-entre-aspas-ficticia" not in resultado


def test_repr_digest_nao_literal_com_frozenset_falha_fechado() -> None:
    entrada = (
        "frozenset({('Authorization', 'Digest username=usuario-ficticio, "
        "nonce=nonce-ficticio, response=resposta-ficticia')})"
    )

    resultado = sanitizar(entrada)

    assert resultado == "<redigido>"
    assert "usuario-ficticio" not in resultado
    assert "nonce-ficticio" not in resultado
    assert "resposta-ficticia" not in resultado


def test_repr_de_cabecalho_digest_em_texto_livre_redige_sem_apagar_contexto() -> None:
    entrada = repr(
        (
            "Authorization",
            "Digest username=usuario-texto-ficticio, nonce=nonce-texto-ficticio, "
            "response=resposta-texto-ficticia",
        )
    )
    texto = f"falha ao enviar cabeçalho: {entrada}; tentativa encerrada"

    resultado = sanitizar(texto)

    assert resultado.startswith("falha ao enviar cabeçalho: ")
    assert resultado.endswith("; tentativa encerrada")
    assert "usuario-texto-ficticio" not in resultado
    assert "nonce-texto-ficticio" not in resultado
    assert "resposta-texto-ficticia" not in resultado


def test_repr_de_cabecalho_digest_nao_persiste_no_cassete_e_reproduz_sanitizado(
    tmp_path: Path,
) -> None:
    entrada = repr(
        [
            (
                "Proxy-Authorization",
                "Digest username=usuario-cassete-ficticio, "
                "nonce=nonce-cassete-ficticio, response=resposta-cassete-ficticia",
            )
        ]
    )
    corpo = {"diagnostico": entrada}
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-repr-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao=corpo,
        status=200,
        cabecalhos={},
        corpo_resposta=corpo,
    )
    caminho = tmp_path / "digest-repr-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    for segredo in (
        "usuario-cassete-ficticio",
        "nonce-cassete-ficticio",
        "resposta-cassete-ficticia",
    ):
        assert segredo not in serializado

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-repr-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao=corpo,
    )
    assert ast.literal_eval(resposta.corpo_resposta["diagnostico"]) == [
        ("Proxy-Authorization", "<redigido>")
    ]


def test_repr_sem_cabecalho_com_aspas_escapadas_tem_custo_linear() -> None:
    entrada = "'" + (chr(92) + "'") * 50_000 + "'"
    inicio = time.perf_counter()

    resultado = sanitizar(entrada)

    assert resultado == entrada
    assert time.perf_counter() - inicio < 3


def test_repr_publico_com_rotulos_em_aspas_escapadas_tem_custo_linear_e_replay(
    tmp_path: Path,
) -> None:
    entrada = "'" + ((chr(92) + "'Authorization, Digest is public. ") * 5_000) + "'"
    assert 175_000 <= len(entrada) <= 200_000

    inicio = time.perf_counter()
    resultado = sanitizar(entrada)
    duracao_sanitizar = time.perf_counter() - inicio
    assert resultado == entrada
    assert duracao_sanitizar < 3

    inicio = time.perf_counter()
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-prosa-aspas-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    caminho = tmp_path / "digest-prosa-aspas-escapadas.json"
    cassete.salvar(caminho)
    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-prosa-aspas-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
    )
    duracao_roundtrip = time.perf_counter() - inicio

    assert resposta.corpo_resposta["diagnostico"] == entrada
    assert duracao_roundtrip < 3


@pytest.mark.parametrize("repeticoes", (250, 500, 1_000))
def test_mencoes_digest_publicas_repetidas_tem_custo_linear_e_replay(
    tmp_path: Path, repeticoes: int
) -> None:
    entrada = "Authorization: Digest is described in documentation. " * repeticoes

    inicio = time.perf_counter()
    resultado = sanitizar(entrada)
    duracao_sanitizar = time.perf_counter() - inicio
    assert resultado == entrada
    assert duracao_sanitizar < 3

    inicio = time.perf_counter()
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto=f"digest-prosa-repetida-{repeticoes}",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    caminho = tmp_path / f"digest-prosa-repetida-{repeticoes}.json"
    cassete.salvar(caminho)
    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto=f"digest-prosa-repetida-{repeticoes}",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
    )
    duracao_roundtrip = time.perf_counter() - inicio

    assert resposta.corpo_resposta["diagnostico"] == entrada
    assert duracao_roundtrip < 3


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize(
    "prosa",
    (
        "is a challenge response scheme.",
        "uses username and nonce fields.",
        "is described in the documentation.",
        "provides a way to authenticate requests.",
    ),
)
def test_cabecalho_digest_em_prosa_publica_nao_redige(cabecalho: str, prosa: str) -> None:
    texto = f"{cabecalho}: Digest {prosa}"

    assert sanitizar(texto) == texto


@pytest.mark.parametrize(
    ("cabecalho", "esquema", "credencial", "segredos", "esperado"),
    [
        (
            "Authorization",
            "Negotiate",
            "material-ficticio",
            ("material-ficticio",),
            "Authorization Negotiate <redigido>",
        ),
        (
            "Authorization",
            "NTLM",
            "material-ntlm-ficticio",
            ("material-ntlm-ficticio",),
            "Authorization NTLM <redigido>",
        ),
        (
            "Authorization",
            "Hawk",
            'id="id-publico", mac="mac-secreto"',
            ("mac-secreto",),
            "Authorization Hawk <redigido>",
        ),
        (
            "Proxy-Authorization",
            "CustomScheme",
            "q9",
            ("CustomScheme", "q9"),
            "Proxy-Authorization <redigido>",
        ),
    ],
    ids=["negotiate", "ntlm", "hawk", "esquema-customizado-proxy"],
)
def test_esquemas_authorization_genericos_sem_dois_pontos_redigem(
    cabecalho: str,
    esquema: str,
    credencial: str,
    segredos: tuple[str, ...],
    esperado: str,
) -> None:
    texto = f"{cabecalho} {esquema} {credencial}\r\nX-Next: contexto-publico"

    resultado = sanitizar(texto)

    assert resultado == f"{esperado}\r\nX-Next: contexto-publico"
    for segredo in segredos:
        assert segredo not in resultado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Authorization token-ficticio", "Authorization <redigido>"),
        ("Authorization secret-ficticio", "Authorization <redigido>"),
        ("Proxy-Authorization secret-ficticio", "Proxy-Authorization <redigido>"),
    ],
    ids=["authorization-token-curto", "authorization-secret-curto", "proxy-secret-curto"],
)
def test_autorizacao_sem_esquema_ou_segundo_token_redige_valor(
    texto: str, esperado: str
) -> None:
    assert sanitizar(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("The authorization was approved.", "The authorization was approved."),
        ("Authorization is documented by the API.", "Authorization is documented by the API."),
        (
            "Authorization is described in the documentation.",
            "Authorization is described in the documentation.",
        ),
        ("Authorization is required for requests.", "Authorization is required for requests."),
        (
            "Authorization is available in the response.",
            "Authorization is available in the response.",
        ),
        ("Authorization uses the standard header.", "Authorization uses the standard header."),
        ("Authorization is token-ficticio", "Authorization <redigido>"),
        (
            "Authorization failed: Bearer abcdef",
            "Authorization failed: Bearer <redigido>",
        ),
    ],
    ids=[
        "prosa-passiva",
        "prosa-verbo",
        "is-described-publico",
        "is-required-publico",
        "is-available-publico",
        "uses-publico",
        "is-token-secreto",
        "prefixo-failed",
    ],
)
def test_esquemas_genericos_nao_capturam_failed_ou_prosa(
    texto: str, esperado: str
) -> None:
    assert sanitizar(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Authorization: Digest opaco-ficticio", "Authorization: <redigido>"),
        ("Authorization: Digest abc.def.ghi", "Authorization: <redigido>"),
        ("Proxy-Authorization: Digest token-ficticio", "Proxy-Authorization: <redigido>"),
        ("Authorization Digest opaco-ficticio", "Authorization <redigido>"),
    ],
    ids=["digest-opaco", "digest-forma-jwt", "digest-proxy-token", "digest-sem-dois-pontos"],
)
def test_digest_sem_frase_publica_conhecida_redige_valor_opaco(
    texto: str, esperado: str
) -> None:
    assert sanitizar(texto) == esperado


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize("atributo", ("username=", "response="))
def test_explicacao_publica_de_atributo_digest_nao_redige(
    cabecalho: str, atributo: str
) -> None:
    texto = f"{cabecalho}: Digest is described; {atributo} is the field name."

    assert sanitizar(texto) == texto


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize(
    ("continuacao", "atributo", "segredo"),
    [
        ("\r\n ", "username=", "usuario-dobrado-ficticio"),
        ("\n ", "response=", "resposta-dobrada-ficticia"),
        ("\r ", "nonce=", "nonce-dobrado-ficticio"),
    ],
    ids=["crlf-username", "lf-response", "cr-nonce"],
)
def test_atributo_digest_dobrado_entre_igual_e_valor_redige_bloco(
    cabecalho: str, continuacao: str, atributo: str, segredo: str
) -> None:
    texto = f"{cabecalho}: Digest {atributo}{continuacao}{segredo}\r\nX-Next: publico"

    assert sanitizar(texto) == f"{cabecalho}: <redigido>\r\nX-Next: publico"


@pytest.mark.parametrize("continuacao", ("\r\n ", "\n ", "\r "))
def test_frase_publica_digest_dobrada_permanece_intacta(continuacao: str) -> None:
    texto = f"Authorization: Digest is described{continuacao}in the documentation."

    assert sanitizar(texto) == texto


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize("pontuacao", (";", "."))
@pytest.mark.parametrize(
    "atributo",
    (
        "username=segredo-sintetico",
        "username= segredo-sintetico",
        "response=segredo-sintetico",
        'response= "segredo-sintetico"',
    ),
)
def test_credencial_digest_real_apos_pontuacao_publica_redige(
    cabecalho: str, pontuacao: str, atributo: str
) -> None:
    texto = f"{cabecalho}: Digest is described{pontuacao} {atributo}"

    assert sanitizar(texto) == f"{cabecalho}: <redigido>"


def test_credenciais_digest_apos_padding_superior_a_512_sao_redigidas_no_ciclo(
    tmp_path: Path,
) -> None:
    casos = [
        f"{cabecalho}: Digest is described{pontuacao}"
        + "x" * 513
        + f"; {atributo}"
        for cabecalho in ("Authorization", "Proxy-Authorization")
        for pontuacao in (";", ".")
        for atributo in (
            "username=segredo-sintetico",
            "username= segredo-sintetico",
            "response=segredo-sintetico",
            'response= "segredo-sintetico"',
        )
    ]
    entrada = "\n".join(casos)
    resultado = sanitizar(entrada)
    assert "segredo-sintetico" not in resultado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-padding-longo-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    caminho = tmp_path / "digest-padding-longo.json"
    cassete.salvar(caminho)
    persistido = caminho.read_text(encoding="utf-8")
    assert "segredo-sintetico" not in persistido

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-padding-longo-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
    )
    assert resposta.corpo_resposta["diagnostico"] == resultado
    assert "segredo-sintetico" not in resposta.corpo_resposta["diagnostico"]


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize("continuacao", ("\n", "\r\n", "\r"))
@pytest.mark.parametrize("prefixo", ("", "Erro: "))
def test_digest_dobrado_redige_bloco_e_preserva_proximo_cabecalho_no_ciclo(
    tmp_path: Path, cabecalho: str, continuacao: str, prefixo: str
) -> None:
    entrada = (
        f"{prefixo}{cabecalho}: Digest username=segredo-usuario,nonce=segredo-nonce,"
        f"{continuacao} response=segredo-resposta{continuacao}"
        "X-Next-Header: preservado"
    )
    resultado = sanitizar(entrada)
    for segredo in ("segredo-usuario", "segredo-nonce", "segredo-resposta"):
        assert segredo not in resultado
    assert "X-Next-Header: preservado" in resultado
    assert resultado.startswith(f"{prefixo}{cabecalho}: <redigido>{continuacao}")

    prosa_publica = (
        f"{prefixo}{cabecalho}: Digest is described{continuacao}"
        f" username= is the field name{continuacao}"
        "X-Next-Header: preservado"
    )
    assert sanitizar(prosa_publica) == prosa_publica

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-dobrado-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    caminho = tmp_path / "digest-dobrado.json"
    cassete.salvar(caminho)
    persistido = caminho.read_text(encoding="utf-8")
    for segredo in ("segredo-usuario", "segredo-nonce", "segredo-resposta"):
        assert segredo not in persistido
    assert "X-Next-Header: preservado" in persistido

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-dobrado-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"evento": "teste"},
    )
    assert resposta.corpo_resposta["diagnostico"] == resultado
    assert "X-Next-Header: preservado" in resposta.corpo_resposta["diagnostico"]


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
def test_cabecalho_digest_com_atributos_redige_toda_a_credencial(cabecalho: str) -> None:
    for prefixo in ("Digest ", "Digest uses "):
        texto = (
            f"{cabecalho}: {prefixo}username=fixture-storm-user, "
            "nonce=fixture-storm-nonce, response=fixture-storm-response"
        )
        resultado = sanitizar(texto)

        assert resultado == f"{cabecalho}: <redigido>"
        for segredo in (
            "fixture-storm-user",
            "fixture-storm-nonce",
            "fixture-storm-response",
        ):
            assert segredo not in resultado


def test_digest_apos_aspa_solte_redige_texto_dict_repr_e_cassete(
    tmp_path: Path,
) -> None:
    credencial = (
        'Digest username="usuario-aspas-ficticio", '
        'nonce="nonce-aspas-ficticio", response="resposta-aspas-ficticia"'
    )
    entradas = [
        '"Authorization: ' + credencial,
        'x" Authorization: ' + credencial,
        {"headers": '" Proxy-Authorization: ' + credencial},
        repr({"headers": '" Proxy-Authorization: ' + credencial}),
        '"Authorization: Digest username="usuario-linha-ficticio",\n'
        'nonce="nonce-linha-ficticio", response="resposta-linha-ficticia"',
        '"Proxy-Authorization: Digest username="usuario-linha-ficticio",\n'
        'nonce="nonce-linha-ficticio", response="resposta-linha-ficticia"',
    ]
    valores_sensiveis = (
        "usuario-aspas-ficticio",
        "nonce-aspas-ficticio",
        "resposta-aspas-ficticia",
        "usuario-linha-ficticio",
        "nonce-linha-ficticio",
        "resposta-linha-ficticia",
    )

    resultado = sanitizar(entradas)

    for valor in valores_sensiveis:
        assert valor not in repr(resultado)
    assert sanitizar(resultado) == resultado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="digest-aspas-soltas-ficticio",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entradas},
    )
    caminho = tmp_path / "digest-aspas-soltas.json"
    cassete.salvar(caminho)
    serializado = caminho.read_text(encoding="utf-8")
    for valor in valores_sensiveis:
        assert valor not in serializado

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="digest-aspas-soltas-ficticio",
        metodo="GET",
        url="https://example.com/events",
    )
    assert resposta.corpo_resposta["diagnostico"] == resultado


@pytest.mark.parametrize(
    "delimitador",
    ['"', "[", "]", "\n", "\r", "\r\n"],
    ids=["aspa", "colchete-aberto", "colchete-fechado", "lf", "cr", "crlf"],
)
@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
def test_digest_apos_delimitador_solto_falha_fechado(
    delimitador: str, cabecalho: str
) -> None:
    credencial = (
        'Digest username="usuario-delimitador-ficticio", '
        'nonce="nonce-delimitador-ficticio", '
        'response="resposta-delimitador-ficticia"'
    )
    entrada = f"antes{delimitador}{cabecalho}: {credencial}"

    resultado = sanitizar(entrada)

    for valor in (
        "usuario-delimitador-ficticio",
        "nonce-delimitador-ficticio",
        "resposta-delimitador-ficticia",
    ):
        assert valor not in resultado


@pytest.mark.parametrize("cabecalho", ("Authorization", "Proxy-Authorization"))
def test_digest_com_linha_sem_dobra_no_meio_da_credencial_redige_tudo(
    cabecalho: str,
) -> None:
    entrada = (
        f'"{cabecalho}: Digest username="usuario-linha-ficticio",\n'
        'nonce="nonce-linha-ficticio", response="resposta-linha-ficticia"'
    )

    resultado = sanitizar(entrada)

    for valor in (
        "usuario-linha-ficticio",
        "nonce-linha-ficticio",
        "resposta-linha-ficticia",
    ):
        assert valor not in resultado


@pytest.mark.parametrize("cabecalho_digest", ("Authorization", "Proxy-Authorization"))
@pytest.mark.parametrize("quebra_atributos", ("\n", "\r\n"), ids=["lf", "crlf"])
def test_basic_seguido_de_digest_dobrado_redige_texto_e_replay(
    cabecalho_digest: str, quebra_atributos: str, tmp_path: Path
) -> None:
    valores_sensiveis = (
        "usuario-multicabecalho-ficticio",
        "nonce-multicabecalho-ficticio",
        "resposta-multicabecalho-ficticia",
    )
    digest = (
        f'Digest username="{valores_sensiveis[0]}",{quebra_atributos}'
        f'nonce="{valores_sensiveis[1]}", '
        f'response="{valores_sensiveis[2]}"'
    )
    entrada = (
        '"Authorization: Basic basic-credencial-ficticia\r\n'
        f"{cabecalho_digest}: {digest}"
    )

    resultado = sanitizar(entrada)
    for valor in valores_sensiveis:
        assert valor not in resultado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="cenario-http-185",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    sufixo_quebra = "crlf" if quebra_atributos == "\r\n" else "lf"
    caminho = tmp_path / f"basic-digest-{cabecalho_digest.casefold()}-{sufixo_quebra}.json"
    cassete.salvar(caminho)
    serializado = caminho.read_text(encoding="utf-8")
    for valor in valores_sensiveis:
        assert valor not in serializado

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="cenario-http-185",
        metodo="GET",
        url="https://example.com/events",
    )
    assert resposta.corpo_resposta["diagnostico"] == resultado
    for valor in valores_sensiveis:
        assert valor not in resposta.corpo_resposta["diagnostico"]


@pytest.mark.parametrize(
    "prefixo_cabecalho",
    (
        "Authorization: ",
        "Authorization=",
        "Authorization ",
        "Proxy-Authorization: ",
        "Proxy-Authorization=",
        "Proxy-Authorization ",
    ),
)
def test_digest_apos_aspa_fechada_e_atributos_em_multiplas_linhas_falha_fechado(
    prefixo_cabecalho: str, tmp_path: Path
) -> None:
    entrada = (
        '"prefixo sem credencial"\r\n'
        f"{prefixo_cabecalho}Digest\nusername\n=\n\"usuario-malformado-ficticio\", "
        'nonce = "nonce-malformado-ficticio", response= resposta-malformada-ficticia'
    )

    resultado = sanitizar(entrada)

    assert resultado == "<redigido>"
    for segredo in (
        "usuario-malformado-ficticio",
        "nonce-malformado-ficticio",
        "resposta-malformada-ficticia",
    ):
        assert segredo not in resultado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="http-caso-malformado-ficticio",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": entrada},
    )
    caminho = tmp_path / "digest-prefixo-malformado.json"
    cassete.salvar(caminho)
    assert all(segredo not in caminho.read_text(encoding="utf-8") for segredo in (
        "usuario-malformado-ficticio",
        "nonce-malformado-ficticio",
        "resposta-malformada-ficticia",
    ))

    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="http-caso-malformado-ficticio",
        metodo="GET",
        url="https://example.com/events",
    )
    assert resposta.corpo_resposta["diagnostico"] == "<redigido>"


def test_prosa_publica_de_digest_em_prefixo_malformado_permanece_intacta() -> None:
    entrada = '"Authorization: Digest is described; username= is the field name.'

    assert sanitizar(entrada) == entrada


def test_prefixo_digest_malformado_com_muitos_cabecalhos_tem_custo_linear() -> None:
    entrada = '"' + ("Authorization: Digest public. " * 5_000) + "username=segredo-ficticio"
    assert 150_000 <= len(entrada) <= 200_000

    inicio = time.perf_counter()
    resultado = sanitizar(entrada)

    assert resultado == "<redigido>"
    assert time.perf_counter() - inicio < 3


@pytest.mark.parametrize(
    "caractere,redige",
    [("(", False), ("[", True)],
    ids=["parenteses", "colchetes"],
)
def test_repr_sem_cabecalho_com_aberturas_desbalanceadas_tem_custo_linear(
    caractere: str, redige: bool
) -> None:
    entrada = caractere * 199_999
    inicio = time.perf_counter()

    resultado = sanitizar(entrada)

    assert resultado == ("<redigido>" if redige else entrada)
    assert time.perf_counter() - inicio < 3


@pytest.mark.parametrize("cabecalho", ["Authorization", "Proxy-Authorization"])
@pytest.mark.parametrize(
    "cauda",
    [" [", " (]", " ()" * 256],
    ids=["abertura", "fechamento-incompativel", "limite-de-literais"],
)
def test_cauda_incompleta_nao_restaura_credencial_ja_redigida(
    cabecalho: str, cauda: str, tmp_path: Path
) -> None:
    segredo = "opaco-ficticio-da-cauda"
    par = (cabecalho, f'Digest opaque="{segredo}"')
    texto = repr(par) + cauda
    assert sanitizar(texto) == "<redigido>"
    assert sanitizar("contexto publico" + cauda) == "contexto publico" + cauda

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="cauda-incompleta",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": texto},
    )
    caminho = tmp_path / "cauda.json"
    cassete.salvar(caminho)
    assert segredo not in caminho.read_text(encoding="utf-8")
    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="cauda-incompleta", metodo="GET", url="https://example.com/events"
    )
    assert resposta.corpo_resposta["diagnostico"] == "<redigido>"


@pytest.mark.parametrize("nome", ["Authorization", "Proxy-Authorization"])
@pytest.mark.parametrize("camadas", [1, 2, 3])
def test_par_em_json_serializado_preserva_camadas_sem_credencial(
    nome: str, camadas: int, tmp_path: Path
) -> None:
    segredo = "opaco-ficticio-em-json"
    texto = json.dumps([nome, f"Digest opaque={segredo}"])
    for _ in range(camadas - 1):
        texto = json.dumps(texto)

    seguro = sanitizar(texto)
    assert segredo not in seguro
    assert sanitizar(seguro) == seguro
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="par-serializado",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": texto},
    )
    caminho = tmp_path / "par-serializado.json"
    cassete.salvar(caminho)
    assert segredo not in caminho.read_text(encoding="utf-8")
    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="par-serializado", metodo="GET", url="https://example.com/events"
    )
    resultado = resposta.corpo_resposta["diagnostico"]
    assert resultado == seguro
    for _ in range(camadas):
        resultado = json.loads(resultado)
    assert resultado == [nome, "<redigido>"]


@pytest.mark.parametrize("cauda", ["", " ["], ids=["completo", "cauda-incompleta"])
@pytest.mark.parametrize(
    "cabecalho", ["Authorization", "Proxy-Authorization"]
)
def test_json_serializado_embutido_em_prosa_redige_antes_de_gravar(
    cabecalho: str, cauda: str, tmp_path: Path
) -> None:
    segredo = "opaco-ficticio-embutido"
    interior = json.dumps([cabecalho, f"Digest opaque={segredo}"])
    texto = "diagnostico: " + json.dumps(interior) + cauda
    publico = 'diagnostico: "texto publico"'

    seguro = sanitizar(texto)
    assert segredo not in seguro
    assert sanitizar(seguro) == seguro
    assert sanitizar(publico) == publico

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="json-embutido",
        metodo="GET",
        url="https://example.com/events",
        corpo_requisicao=None,
        status=200,
        cabecalhos={},
        corpo_resposta={"diagnostico": texto},
    )
    objetos_armazenados = json.dumps(
        [asdict(item) for item in cassete._respostas], ensure_ascii=False
    )
    assert segredo not in objetos_armazenados

    caminho = tmp_path / "json-embutido.json"
    cassete.salvar(caminho)
    assert segredo not in caminho.read_text(encoding="utf-8")
    resposta = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="json-embutido", metodo="GET", url="https://example.com/events"
    )
    replay = resposta.corpo_resposta["diagnostico"]
    assert replay == seguro
    serializado = replay.removeprefix("diagnostico: ").removesuffix(cauda)
    assert json.loads(json.loads(serializado)) == [cabecalho, "<redigido>"]


def test_json_serializado_embutido_acima_do_limite_falha_fechado() -> None:
    segredo = "opaco-ficticio-quarta-camada"
    texto = json.dumps(["Authorization", f"Digest opaque={segredo}"])
    for _ in range(4):
        texto = json.dumps(texto)

    seguro = sanitizar("diagnostico: " + texto)

    assert segredo not in seguro
    assert "<redigido>" in seguro
    assert sanitizar(seguro) == seguro


def test_json_embutido_com_strings_adjacentes_tem_custo_linear() -> None:
    segredo = "opaco-ficticio-apos-strings"
    interior = json.dumps(["Authorization", f"Digest opaque={segredo}"])
    texto = "diagnostico: " + " ".join(
        json.dumps(f"linha-publica-{indice}") for indice in range(200)
    ) + " " + json.dumps(interior)
    inicio = time.perf_counter()

    seguro = sanitizar(texto)

    assert segredo not in seguro
    assert "linha-publica-0" in seguro
    assert time.perf_counter() - inicio < 3


@pytest.mark.parametrize(
    "quantidade,redige",
    [(256, False), (257, True)],
    ids=["limite-permitido", "acima-do-limite"],
)
def test_json_embutido_publico_respeita_limite_de_candidatos(
    quantidade: int, redige: bool
) -> None:
    texto = "diagnostico: " + " ".join(
        json.dumps(f"linha-publica-{indice}") for indice in range(quantidade)
    )

    resultado = sanitizar(texto)

    assert resultado == ("<redigido>" if redige else texto)


def test_prosa_com_muitas_aspas_json_escapadas_tem_custo_linear() -> None:
    texto = 'diagnostico: ' + ((chr(92) + '"') * 60_000) + "fim"
    inicio = time.perf_counter()

    seguro = sanitizar(texto)

    assert seguro == texto
    assert time.perf_counter() - inicio < 3


def test_json_com_pares_respeita_limite_das_camadas_de_string() -> None:
    documento = {"ok": True, "pares": [["Authorization", "Digest opaque=opaco-ficticio"]]}
    texto = json.dumps(documento)
    for _ in range(3):
        texto = json.dumps(texto)
    seguro = sanitizar(texto)
    for _ in range(3):
        seguro = json.loads(seguro)
    assert json.loads(seguro) == {"ok": True, "pares": [["Authorization", "<redigido>"]]}

    excedente = sanitizar(json.dumps(texto))
    assert sanitizar(excedente) == excedente
    for _ in range(3):
        excedente = json.loads(excedente)
    assert excedente == "<redigido>"


@pytest.mark.parametrize("tamanho", [200_000, 400_000])
def test_repr_digest_acima_do_limite_falha_fechado_em_tempo_limitado(tamanho: int) -> None:
    prefixo = "('Authorization', 'Digest nonce="
    sufixo = "')"
    entrada = prefixo + "n" * (tamanho - len(prefixo) - len(sufixo)) + sufixo
    inicio = time.perf_counter()

    resultado = sanitizar(entrada)

    duracao = time.perf_counter() - inicio
    assert len(entrada) == tamanho
    assert resultado == "<redigido>"
    assert duracao < 3
