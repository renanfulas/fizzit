"""Escolha de botão ou lista no envelope (contrato de interpretação v1, C2.7).

O id da opção vem só do campo de seleção do evento autenticado, fica cifrado com a chave da conta e
nunca se confunde com texto digitado. Dados fictícios.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from contracts.fakes.interpretacao import InterpretadorFalso as InterpretadorDoContrato
from contracts.fakes.interpretacao import corpo_ficticio
from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    A,
    linhas,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)

pytestmark = pytest.mark.banco

OPCAO = "escolha-ficticia-" + "0001"


def _ingress(chaves: dict[str, Any]) -> Any:
    ingress = montar(chaves)
    ingress.envelopes = api.Envelopes(
        chaves=ChavesSobDemanda(chaves), interpretador=InterpretadorDoContrato()
    )
    ingress.entrada._entregar = ingress.envelopes.entregar
    return ingress


def _entregar(engine: Engine, ingress: Any, evento: str, conteudo: bytes) -> None:
    resultado = receber(engine, ingress, requisicao(evento, conteudo)).resultado
    assert isinstance(resultado, api.Admitida)


def test_escolha_volta_no_envelope_e_nao_fica_em_claro_no_banco(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    conteudo = corpo_ficticio(
        id_mensagem=wamid_sintetico("escolha-0001"), texto=None, opcao_id=OPCAO
    )
    _entregar(banco_ingress, _ingress(chaves), "evento-escolha-1", conteudo)

    [envelope] = pendentes(banco_ingress, chaves, A)
    assert (envelope.opcao_id, envelope.texto, envelope.midias) == (OPCAO, None, ())
    gravado = "\n".join(linhas(engine_admin, "entrada_"))
    assert OPCAO not in gravado and OPCAO.encode().hex() not in gravado
    assert OPCAO not in repr(envelope)


def test_texto_igual_ao_id_da_opcao_continua_texto(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    conteudo = corpo_ficticio(id_mensagem=wamid_sintetico("escolha-0002"), texto=OPCAO)
    _entregar(banco_ingress, _ingress(chaves), "evento-escolha-2", conteudo)

    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == OPCAO
    assert envelope.opcao_id is None


def test_banco_recusa_escolha_junto_de_texto(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    conteudo = corpo_ficticio(id_mensagem=wamid_sintetico("escolha-0003"), texto="Cliente Teste")
    _entregar(banco_ingress, _ingress(chaves), "evento-escolha-3", conteudo)

    regra = "entrada_envelope_opcao_sozinha_ck"
    with pytest.raises(IntegrityError, match=regra), engine_admin.begin() as con:
        con.execute(text("UPDATE core.entrada_envelope SET opcao_id_cifrado = '\\x01'"))
