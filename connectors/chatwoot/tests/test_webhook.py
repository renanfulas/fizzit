"""Aviso do Chatwoot: só o assinado vale, e dele só sai a conversa a ler (ADR-110)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import traceback
from datetime import timedelta
from typing import Any

import pytest

from connectors.chatwoot.tests.simulado import CAIXA, INICIO, OUTRA_CAIXA, TELEFONE, em
from connectors.chatwoot.webhook import MAX_AVISO_BYTES, AvisoRecusado, AvisosDoChatwoot
from contracts.canal import CanalRef

CANAL = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")
SEGREDO = "segredo-ficticio-0001"

CORPO: dict[str, Any] = {
    "event": "message_created",
    "id": 501,
    "content": "Quero dois pães",
    "message_type": "incoming",
    "source_id": "wamid.ficticio-0001",
    "account": {"id": 1, "name": "Conta Teste"},
    "inbox": {"id": CAIXA, "name": "Caixa Teste"},
    "sender": {"id": 9001, "phone_number": TELEFONE},
    "conversation": {"id": 42, "inbox_id": CAIXA, "status": "open"},
}


def assinar(corpo: bytes, *, hora: int = INICIO, segredo: str = SEGREDO) -> dict[str, str]:
    assinado = f"{hora}.".encode() + corpo
    digest = hmac.new(segredo.encode(), assinado, hashlib.sha256).hexdigest()
    return {
        "X-Chatwoot-Delivery": "entrega-0001",
        "X-Chatwoot-Timestamp": str(hora),
        "X-Chatwoot-Signature": f"sha256={digest}",
    }


def avisos(*segredos: str) -> AvisosDoChatwoot:
    return AvisosDoChatwoot(
        CANAL,
        inbox_id=str(CAIXA),
        segredos=segredos or (SEGREDO,),
        relogio=lambda: em(INICIO),
    )


def corpo(**campos: Any) -> bytes:
    return json.dumps(CORPO | campos).encode()


def recusado(cabecalhos: dict[str, str], dados: bytes) -> str:
    with pytest.raises(AvisoRecusado) as erro:
        avisos().conversa_a_ler(cabecalhos, dados)
    assert erro.value.__cause__ is None
    assert erro.value.__context__ is None
    return erro.value.codigo


def test_aviso_assinado_diz_so_qual_conversa_ler() -> None:
    dados = corpo()
    conversa = avisos().conversa_a_ler(assinar(dados), dados)
    assert conversa is not None
    assert (conversa.canal, conversa.id) == (CANAL, "42")


def test_nome_do_cabecalho_vale_em_qualquer_caixa() -> None:
    dados = corpo()
    minusculos = {nome.lower(): valor for nome, valor in assinar(dados).items()}
    assert avisos().conversa_a_ler(minusculos, dados) is not None


def _sem(nome: str) -> dict[str, str]:
    return {n: v for n, v in assinar(corpo()).items() if n != nome}


@pytest.mark.parametrize(
    ("cabecalhos", "codigo"),
    [
        ({}, "sem-assinatura"),
        (_sem("X-Chatwoot-Signature"), "sem-assinatura"),
        (_sem("X-Chatwoot-Timestamp"), "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Signature": ""}, "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Signature": "sha256=é"}, "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Signature": "sha1=" + "0" * 64}, "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Timestamp": "ontem"}, "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Timestamp": "²"}, "sem-assinatura"),
        (assinar(corpo()) | {"X-Chatwoot-Timestamp": str(INICIO + 1)}, "assinatura-invalida"),
        (assinar(corpo()) | {"X-Chatwoot-Signature": "sha256=" + "0" * 64}, "assinatura-invalida"),
        (assinar(corpo(), segredo="outro-segredo-0001"), "assinatura-invalida"),
        (assinar(corpo(id=502)), "assinatura-invalida"),
        (assinar(corpo(), hora=INICIO - 301), "fora-do-prazo"),
        (assinar(corpo(), hora=INICIO + 301), "fora-do-prazo"),
    ],
)
def test_aviso_sem_assinatura_valida_e_recusado_sem_interpretar_o_corpo(
    monkeypatch: pytest.MonkeyPatch, cabecalhos: dict[str, str], codigo: str
) -> None:
    def nao_leia(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("interpretou o corpo antes de autenticar")

    dados = corpo()
    monkeypatch.setattr(json, "loads", nao_leia)
    assert recusado(cabecalhos, dados) == codigo


@pytest.mark.parametrize("atraso", [-300, 0, 300])
def test_aviso_dentro_da_tolerancia_vale(atraso: int) -> None:
    dados = corpo()
    assert avisos().conversa_a_ler(assinar(dados, hora=INICIO + atraso), dados) is not None


def test_corpo_acima_do_limite_e_recusado() -> None:
    dados = b" " * MAX_AVISO_BYTES + corpo()
    assert recusado(assinar(dados), dados) == "acima-do-limite"


@pytest.mark.parametrize(
    "dados",
    [
        b"",
        b"{",
        b"\xff",
        b"[]",
        b"[" * 200_000,
        corpo(conversation=None),
        corpo(conversation={}),
        corpo(conversation={"id": 42}),
        corpo(conversation={"inbox_id": CAIXA}),
        corpo(conversation={"id": True, "inbox_id": CAIXA}),
        corpo(conversation={"id": TELEFONE, "inbox_id": CAIXA}),
        corpo(conversation={"id": "..", "inbox_id": CAIXA}),
        corpo(conversation={"id": "0042", "inbox_id": CAIXA}),
        corpo(conversation={"id": -42, "inbox_id": CAIXA}),
        corpo(conversation={"id": 10**600, "inbox_id": CAIXA}),
        corpo(conversation={"id": 10**9, "inbox_id": CAIXA}),  # forma de telefone
    ],
)
def test_aviso_autentico_e_ilegivel_e_recusado(dados: bytes) -> None:
    assert recusado(assinar(dados), dados) == "corpo-ilegivel"


@pytest.mark.parametrize(
    "campos",
    [
        {"event": "message_updated"},
        {"event": "conversation_typing_on"},
        {"event": None},
        {"conversation": {"id": 42, "inbox_id": OUTRA_CAIXA}},
    ],
    ids=["mensagem-alterada", "digitando", "sem-evento", "outra-caixa"],
)
def test_aviso_que_nao_pede_leitura_desta_caixa_e_ignorado(campos: dict[str, Any]) -> None:
    dados = corpo(**campos)
    assert avisos().conversa_a_ler(assinar(dados), dados) is None


def test_durante_a_troca_valem_os_dois_segredos() -> None:
    dados, novo = corpo(), "segredo-ficticio-0002"
    porta = avisos(novo, SEGREDO)
    for segredo in (novo, SEGREDO):
        assert porta.conversa_a_ler(assinar(dados, segredo=segredo), dados) is not None


@pytest.mark.parametrize("segredos", [(), ("",), ("curto",), SEGREDO])
def test_segredo_ausente_ou_curto_e_recusado(segredos: Any) -> None:
    with pytest.raises(ValueError, match="segredo"):
        AvisosDoChatwoot(CANAL, inbox_id="7", segredos=segredos)


def test_tolerancia_invalida_e_recusada() -> None:
    with pytest.raises(ValueError, match="tolerância"):
        AvisosDoChatwoot(CANAL, inbox_id="7", segredos=(SEGREDO,), tolerancia=timedelta(0))


def test_nada_do_aviso_em_erro_repr_nem_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    porta = avisos()
    dados = corpo(conversation={"id": TELEFONE, "inbox_id": CAIXA})
    vistos = [repr(porta)]
    for cabecalhos in (assinar(dados), {}):
        with pytest.raises(AvisoRecusado) as erro:
            porta.conversa_a_ler(cabecalhos, dados)
        vistos += traceback.format_exception(erro.value)
    vistos += [registro.getMessage() for registro in caplog.records]
    for segredo in (TELEFONE, "wamid.", "pães", SEGREDO):
        assert not any(segredo in visto for visto in vistos), segredo
