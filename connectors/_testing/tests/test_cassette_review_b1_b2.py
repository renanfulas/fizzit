from __future__ import annotations

import json
from pathlib import Path

import pytest

from connectors._testing.cassette import CasseteHTTP, sanitizar, sanitizar_url


def test_redige_chaves_compostas_sem_separadores() -> None:
    segredo = "valor-sintetico-nao-publico"

    resultado = sanitizar(
        {
            "accesstoken": segredo,
            "authtoken": segredo,
            "clientsecret": segredo,
            "SECRETKEY": segredo,
        }
    )

    assert resultado == {
        "accesstoken": "<redigido>",
        "authtoken": "<redigido>",
        "clientsecret": "<redigido>",
        "SECRETKEY": "<redigido>",
    }


def test_code_preserva_tipo_e_so_redige_contexto_oauth() -> None:
    documento = {
        "error": {"code": 131026, "active": True, "details": None},
        "authorization_code": "codigo-oauth-sintetico",
        "oauth_code_num": 123,
        "client_secret_num": 987,
        "otp": 123456,
        "pin": 1234,
        "message": "status code=404",
    }

    resultado = sanitizar(documento)
    texto_embutido = sanitizar(json.dumps({"error": {"code": 131047}}))
    url = sanitizar_url("https://sandbox.example.com/callback?code=codigo-oauth-sintetico")

    assert resultado["error"] == {"code": 131026, "active": True, "details": None}
    assert resultado["authorization_code"] == "<redigido>"
    assert resultado["oauth_code_num"] == 123
    assert resultado["client_secret_num"] == "<redigido>"
    assert resultado["otp"] == "<redigido>"
    assert resultado["pin"] == "<redigido>"
    assert resultado["message"] == "status code=404"
    assert '"code": 131047' in texto_embutido
    assert "codigo-oauth-sintetico" not in url
    assert "code=%3Credigido%3E" in url


def test_replay_hmac_da_sessao_nao_casa_requisicao_com_pii_diferente() -> None:
    numero_a = "+" + "55" + "11" + "99999" + "0000"
    numero_b = "+" + "55" + "11" + "98888" + "1111"
    requisicao_a = {
        "to": numero_a,
        "template": {"name": "pedido_confirmado"},
        "language": {"code": "pt_BR"},
        "recipient_type": "individual",
    }
    requisicao_b = {**requisicao_a, "to": numero_b}
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/v1/messages",
        corpo_requisicao=requisicao_a,
        status=200,
        cabecalhos={},
        corpo_resposta={"ok": True},
    )

    with pytest.raises(LookupError):
        cassete.reproduzir(
            contexto="api-publica",
            metodo="POST",
            url="https://sandbox.example.com/v1/messages",
            corpo_requisicao=requisicao_b,
        )

    resposta = cassete.reproduzir(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/v1/messages",
        corpo_requisicao=requisicao_a,
    )

    assert resposta.status == 200


def test_impressao_hmac_nao_e_persistida(tmp_path: Path) -> None:
    numero = "+" + "55" + "11" + "99999" + "0000"
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="api-publica",
        metodo="POST",
        url="https://sandbox.example.com/v1/messages",
        corpo_requisicao={"to": numero},
        status=200,
        cabecalhos={},
        corpo_resposta={"ok": True},
    )
    arquivo = tmp_path / "replay.json"
    impressao = cassete._impressao_requisicoes[0]
    chave_hmac = cassete._chave_hmac_sessao.hex()

    cassete.salvar(arquivo)

    conteudo = arquivo.read_text(encoding="utf-8")
    assert numero not in conteudo
    assert impressao is not None and impressao not in conteudo
    assert chave_hmac not in conteudo
    assert "impressao_requisicoes" not in conteudo
    assert "chave_hmac_sessao" not in conteudo
