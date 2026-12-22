"""A mensagem na carga da outbox (C0.21; ADR-108, ADR-110), sem banco."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from contracts.canal import CanalRef, ConversaNoCanal, IdentidadeNoCanal, Texto
from contracts.fakes.canal import capacidades_completas
from core.envio.api import (
    CargaInvalida,
    PedidoDeResposta,
    carga_do_envio,
    montar_envio,
    montar_resposta,
)
from core.envio.tests.apoio import INICIO, A

CANAL = CanalRef(tenant_id=A, id="canal-0001")
PARA = IdentidadeNoCanal(canal=CANAL, id_no_canal="contato-ficticio-0001")
CONVERSA = ConversaNoCanal(canal=CANAL, id="conversa-0001")


def _resposta(confere: bool | None, **ajuste: Any) -> PedidoDeResposta:
    campos: dict[str, Any] = {
        "conversa_id": uuid4(),
        "origem": "conversas:turno:0001",
        "destinatario": uuid4(),
        "versao_controle": 0,
        "capacidades": capacidades_completas().model_copy(
            update={"confere_antes_de_enviar": confere}
        ),
        "para": PARA,
        "conteudo": Texto(corpo="Cliente Teste: oi"),
        "ultima_entrada_em": INICIO,
        "conversa": CONVERSA,
        "ultima_vista": "mensagem-0001",
    }
    return montar_resposta(**{**campos, **ajuste})


def test_canal_que_confere_leva_a_ultima_vista() -> None:
    pedido = _resposta(True)
    envio = montar_envio(pedido.carga, "chave-0001")
    assert pedido.confere
    assert envio.ultima_vista == "mensagem-0001" and envio.conversa == CONVERSA
    assert envio.destinatario == PARA and envio.ultima_entrada_em == INICIO
    assert envio.chave_idempotencia == "chave-0001"
    assert montar_envio(pedido.carga, "chave-0001") == envio
    assert "MARCADOR" not in repr(_resposta(True, ultima_vista="MARCADOR-0001"))


@pytest.mark.parametrize("confere", [None, False])
def test_canal_que_nao_confere_nao_leva_a_ultima_vista(confere: bool | None) -> None:
    pedido = _resposta(confere)
    assert not pedido.confere
    assert montar_envio(pedido.carga, "chave-0001").ultima_vista is None


@pytest.mark.parametrize("falta", ["conversa", "ultima_vista"])
def test_canal_que_confere_exige_conversa_e_ultima_vista(falta: str) -> None:
    with pytest.raises(ValueError, match="exige"):
        _resposta(True, **{falta: None})


def test_carga_sem_conferencia_e_a_do_aviso_transacional() -> None:
    carga = carga_do_envio(para=PARA, conteudo=Texto(corpo="Pedido confirmado"), conversa=CONVERSA)
    assert "chave_idempotencia" not in json.loads(carga)
    assert montar_envio(carga, "chave-0001").ultima_vista is None


@pytest.mark.parametrize(
    "carga",
    [
        b"",
        b"\xff",
        b"[]",
        b'{"texto": "MARCADOR-0001"}',
        b'{"chave_idempotencia": "MARCADOR-0001"}',
    ],
)
def test_carga_que_nao_e_de_envio_nao_mostra_o_conteudo(carga: bytes) -> None:
    with pytest.raises(CargaInvalida) as erro:
        montar_envio(carga, "chave-0001")
    assert "MARCADOR" not in str(erro.value)
    assert erro.value.__cause__ is None and erro.value.__context__ is None


def test_confere_precisa_ser_bool() -> None:
    with pytest.raises(ValueError, match="confere"):
        PedidoDeResposta(
            conversa_id=uuid4(),
            origem="conversas:turno:0001",
            destinatario=uuid4(),
            versao_controle=0,
            carga=b"{}",
            confere="sim",  # type: ignore[arg-type]
        )
