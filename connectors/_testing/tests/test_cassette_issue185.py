"""Regressions for Digest credentials split by an unmatched JSON quote."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from connectors._testing import CasseteHTTP, sanitizar

_USUARIO = "usuario-aspa-ficticio"
_NONCE = "nonce-aspa-ficticio"
_RESPOSTA = "resposta-aspa-ficticia"
_DIGEST = (
    f'Digest username="{_USUARIO}", nonce="{_NONCE}", '
    f'response="{_RESPOSTA}"'
)
_CREDENCIAIS = (_USUARIO, _NONCE, _RESPOSTA)


@pytest.mark.parametrize(
    "entrada",
    [
        f'"Authorization: {_DIGEST}',
        f'x" Authorization: {_DIGEST}',
        f'"Proxy-Authorization: {_DIGEST}',
        {"headers": f'" Proxy-Authorization: {_DIGEST}'},
        {"headers": f'x" Authorization: {_DIGEST}'},
    ],
    ids=[
        "authorization-aspa-inicial",
        "authorization-aspa-com-prefixo",
        "proxy-authorization-aspa-inicial",
        "proxy-authorization-em-dict",
        "authorization-em-dict-com-prefixo",
    ],
)
def test_redige_digest_depois_de_aspa_dupla_solitaria(entrada: object) -> None:
    resultado = sanitizar(entrada)
    texto_redigido = repr(resultado)

    for credencial in _CREDENCIAIS:
        assert credencial not in texto_redigido

    assert sanitizar(resultado) == resultado


@pytest.mark.parametrize(
    "texto",
    [
        "Authorization: Digest is described in the protocol documentation.",
        "Proxy-Authorization: Digest is described in the protocol documentation.",
        '"Authorization: Digest is described in the protocol documentation."',
        '"Proxy-Authorization: Digest is described in the protocol documentation."',
    ],
    ids=[
        "authorization-prosa",
        "proxy-authorization-prosa",
        "authorization-prosa-entre-aspas",
        "proxy-authorization-prosa-entre-aspas",
    ],
)
def test_preserva_prosa_publica_sobre_digest(texto: str) -> None:
    assert sanitizar(texto) == texto


def test_gravacao_arquivo_e_replay_redigem_digest_depois_de_aspa_solitaria(
    tmp_path: Path,
) -> None:
    gravador = CasseteHTTP()
    corpo_resposta = {"diagnostico": f'"Authorization: {_DIGEST}'}
    gravador.registrar(
        contexto="chatwoot-publico",
        metodo="POST",
        url="https://sandbox.example.com/events",
        corpo_requisicao={"event": "message.created"},
        status=200,
        cabecalhos={"Content-Type": "application/json"},
        corpo_resposta=corpo_resposta,
    )

    caminho = tmp_path / "digest-aspa-solitaria.json"
    gravador.salvar(caminho)
    json_salvo = caminho.read_text(encoding="utf-8")
    for credencial in _CREDENCIAIS:
        assert credencial not in json_salvo

    replay = CasseteHTTP.abrir(caminho)
    resposta = replay.reproduzir(
        contexto="chatwoot-publico",
        metodo="POST",
        url="https://sandbox.example.com/events",
        corpo_requisicao={"event": "message.created"},
    )
    replay.verificar_consumidas()

    json_reproduzido = json.dumps(asdict(resposta), ensure_ascii=False)
    for credencial in _CREDENCIAIS:
        assert credencial not in json_reproduzido
    assert "<redigido>" in json_reproduzido