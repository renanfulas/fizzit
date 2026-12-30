"""O cliente cola o link de pagamento de volta: ele não chega ao envelope (C2.10, ADR-136)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from contracts.fakes.interpretacao import InterpretadorFalso, corpo_ficticio
from core.base.api import MARCA_DO_LINK
from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    A,
    montar,
    pendentes,
    receber,
    requisicao,
    wamid_sintetico,
)

pytestmark = pytest.mark.banco

# Forma de link, com um número de teste de cartão dentro: a redação do cartão não pode partir o
# link antes de ele sair inteiro.
CORPO = "aB3_" + "4111111111111111" + "xY9-" * 19
LINK = MARCA_DO_LINK + CORPO


def test_link_colado_nao_chega_ao_turno(banco_ingress: Engine, chaves: dict[str, Any]) -> None:
    ingress = montar(chaves)
    ingress.envelopes = api.Envelopes(
        chaves=ChavesSobDemanda(chaves), interpretador=InterpretadorFalso()
    )
    ingress.entrada._entregar = ingress.envelopes.entregar
    texto = f"não abriu https://pagar.example.com/p/{LINK} me manda outro?"
    conteudo = corpo_ficticio(id_mensagem=wamid_sintetico("link-0001"), texto=texto)
    resultado = receber(banco_ingress, ingress, requisicao("evento-link-1", conteudo)).resultado
    assert isinstance(resultado, api.Admitida)
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == "não abriu [link de pagamento] me manda outro?"
