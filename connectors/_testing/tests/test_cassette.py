"""Testes offline do gravador e replay de fixtures."""

from __future__ import annotations

import json
import secrets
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
    assert "Authorization: Digest <redigido>\ndepois-limpo\n" in texto_salvo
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

    assert resultado == "Authorization: Digest <redigido>\r\nX-Next: contexto-publico"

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

    assert resultado == "Authorization: Digest <redigido>\r\nX-Next: contexto-publico"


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


