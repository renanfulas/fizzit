from __future__ import annotations

import json
from pathlib import Path

import pytest

from connectors._testing.cassette import CasseteHTTP, sanitizar
from contracts.privacidade import passa_luhn


def _wa_id_ficticio_com_forma_de_cartao() -> str:
    prefixo = "55" + "11" + "9" + "8765" + "432"
    return next(prefixo + digito for digito in "0123456789" if passa_luhn(prefixo + digito))


def test_payload_estruturado_preserva_chaves_allowlist_e_redige_pii(
    tmp_path: Path,
) -> None:
    wa_id = _wa_id_ficticio_com_forma_de_cartao()
    wamid = "wamid.ficticio-0001"
    pan = "4" + "1" * 15
    payload = {
        "from": wa_id,
        "contacts": [{"wa_id": wa_id}],
        "messages": [
            {
                "id": wamid,
                "from": wa_id,
                "text": f"telefone informado: {wa_id}; cartão: {pan}",
            }
        ],
    }

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="whatsapp-sandbox-publico",
        metodo="POST",
        url="https://sandbox.example.com/v1/messages",
        corpo_requisicao={"to": wa_id},
        status=200,
        cabecalhos={},
        corpo_resposta=payload,
    )
    caminho = tmp_path / "whatsapp.json"
    cassete.salvar(caminho)
    armazenado = json.loads(caminho.read_text(encoding="utf-8"))["respostas"][0][
        "corpo_resposta"
    ]
    replay = CasseteHTTP.abrir(caminho).reproduzir(
        contexto="whatsapp-sandbox-publico",
        metodo="POST",
        url="https://sandbox.example.com/v1/messages",
        corpo_requisicao={"to": wa_id},
    )
    resposta = replay.corpo_resposta

    assert armazenado["from"] == "<redigido>"
    assert armazenado["contacts"][0]["wa_id"] == "<redigido>"
    assert armazenado["messages"][0]["id"] == wamid
    assert resposta["from"] == "<redigido>"
    assert resposta["contacts"][0]["wa_id"] == "<redigido>"
    assert resposta["messages"][0]["id"] == wamid
    assert resposta["messages"][0]["from"] == "<redigido>"
    assert wa_id not in resposta["messages"][0]["text"]
    assert pan not in resposta["messages"][0]["text"]
    assert "<redigido>" in resposta["messages"][0]["text"]


def test_escalar_replay_preservado_rejeita_pan_adr95() -> None:
    prefixo = "4" + "1" * 14
    pan = next(prefixo + digito for digito in "0123456789" if passa_luhn(prefixo + digito))

    valor_limpo = {"id": "msg-sintetica-42"}
    assert sanitizar(valor_limpo) == valor_limpo

    with pytest.raises(ValueError, match="cassete contém PAN em campo estruturado") as erro:
        sanitizar({"id": pan})

    assert pan not in str(erro.value)


def test_campo_de_cartao_proibido_e_redigido_pela_chave() -> None:
    pan = "4" + "1" * 15

    assert sanitizar({"payment": {"card_number": pan}}) == {
        "payment": {"card_number": "<redigido>"}
    }


def test_pan_em_campo_estruturado_desconhecido_falha_sem_reter_ou_ecoa_lo() -> None:
    pan = "4" + "1" * 15
    cassete = CasseteHTTP()

    with pytest.raises(ValueError) as erro:
        cassete.registrar(
            contexto="api-sandbox-publica",
            metodo="POST",
            url="https://sandbox.example.com/v1/items",
            corpo_requisicao={},
            status=200,
            cabecalhos={},
            corpo_resposta={"external_reference": int(pan)},
        )

    assert pan not in str(erro.value)
    assert cassete._respostas == []
    assert cassete._impressao_requisicoes == []
