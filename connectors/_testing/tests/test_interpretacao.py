"""Casos publicados do interpretador passam pelo executor compartilhado da equipe Codex.

O formato local é só um exemplo sintético de consumidor: não representa o Chatwoot nem libera
um conector. As mensagens esperadas são construídas sem chamar o parser usado no teste.
"""

from __future__ import annotations

import itertools
import json
import sys
from collections.abc import Callable
from typing import Any

import pytest

from connectors._testing import verificar_contrato
from contracts.fakes.interpretacao import (
    AmostrasDoProvedor,
    InterpretadorFalso,
    amostras_ficticias,
    casos_de_contrato,
)
from contracts.interpretacao import (
    TAMANHO_DE_REFERENCIA,
    MensagemInvalida,
    MensagemRecebida,
    blindar,
)
from contracts.rotas import OrigemAutenticada

MARCADOR = "MARCADOR-DO-EVENTO-TESTE"


class InterpretadorDoExemplo:
    """Parser de um envelope fictício diferente do formato do fake publicado."""

    @blindar
    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        del origem
        envelope = json.loads(corpo)
        if type(envelope) is not dict:
            raise MensagemInvalida("corpo")
        if envelope.get("categoria") == "aviso":
            return None
        if envelope.get("categoria") != "cliente":
            raise MensagemInvalida("corpo")
        registro = envelope["registro"]
        if type(registro) is not dict or type(registro["anexos"]) is not list:
            raise MensagemInvalida("corpo")
        return MensagemRecebida(
            conversa=registro["sala"],
            remetente=registro["contato"],
            id_mensagem=registro["codigo"],
            texto=registro["conteudo"],
            midias=tuple(registro["anexos"]),
        )


def _corpo(**alteracoes: Any) -> bytes:
    registro = {
        "sala": "conversa-teste-01",
        "contato": "contato-teste-01",
        "codigo": "wamid.ficticio-0101",
        "conteudo": "Cliente Teste: opção com ação",
        "anexos": ["anexo-teste-01"],
    }
    registro.update(alteracoes)
    return json.dumps({"categoria": "cliente", "registro": registro}).encode()


def _amostras_do_exemplo() -> AmostrasDoProvedor:
    return AmostrasDoProvedor(
        com_mensagem=[
            (
                _corpo(),
                MensagemRecebida(
                    conversa="conversa-teste-01",
                    remetente="contato-teste-01",
                    id_mensagem="wamid.ficticio-0101",
                    texto="Cliente Teste: opção com ação",
                    midias=("anexo-teste-01",),
                ),
            ),
            (
                _corpo(conteudo=None),
                MensagemRecebida(
                    conversa="conversa-teste-01",
                    remetente="contato-teste-01",
                    id_mensagem="wamid.ficticio-0101",
                    texto=None,
                    midias=("anexo-teste-01",),
                ),
            ),
        ],
        sem_mensagem=[b'{"categoria":"aviso"}'],
        invalidos=[
            MARCADOR.encode(),
            json.dumps({"categoria": "cliente", "marcador": MARCADOR}).encode(),
            _corpo(sala=None, conteudo=MARCADOR),
            _corpo(anexos=MARCADOR),
        ],
        grandes=[_corpo(conteudo="a" * (TAMANHO_DE_REFERENCIA - 512))],
        marcador=MARCADOR,
    )


@pytest.mark.parametrize(
    ("fabrica", "amostras"),
    [
        (InterpretadorFalso, amostras_ficticias()),
        (InterpretadorDoExemplo, _amostras_do_exemplo()),
    ],
    ids=["fake-publicado", "formato-proprio-sintetico"],
)
def test_executor_consumo_casos_publicados_sem_adaptar_tipos(
    fabrica: Callable[[], Any], amostras: AmostrasDoProvedor
) -> None:
    verificar_contrato(fabrica, casos_de_contrato(amostras))


class InterpretadorComCampoAlterado(InterpretadorDoExemplo):
    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        mensagem = super().interpretar(origem, corpo)
        return mensagem.model_copy(update={"texto": "conteudo alterado"}) if mensagem else None


def test_executor_reprova_parser_que_altera_campo_esperado() -> None:
    with pytest.raises(AssertionError, match="campo texto diferente do esperado"):
        verificar_contrato(InterpretadorComCampoAlterado, casos_de_contrato(_amostras_do_exemplo()))


class InterpretadorComErroEncadeado(InterpretadorDoExemplo):
    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        try:
            return super().interpretar(origem, corpo)
        except MensagemInvalida as erro:
            raise MensagemInvalida("corpo") from erro


def test_executor_reprova_parser_que_encadeia_erro() -> None:
    with pytest.raises(AssertionError, match="MensagemInvalida com __cause__"):
        verificar_contrato(InterpretadorComErroEncadeado, casos_de_contrato(_amostras_do_exemplo()))


class InterpretadorComEfeito(InterpretadorDoExemplo):
    def __init__(self, evento: str) -> None:
        self.evento = evento

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        # Simula a tentativa antes do efeito: nenhum arquivo, socket ou subprocesso é criado.
        sys.audit(self.evento)
        return super().interpretar(origem, corpo)


@pytest.mark.parametrize("evento", ["open", "socket.connect", "subprocess.Popen"])
def test_executor_preserva_reprovacao_de_efeito_do_monitor_publicado(evento: str) -> None:
    with pytest.raises(AssertionError, match="efeito proibido"):
        verificar_contrato(
            lambda: InterpretadorComEfeito(evento), casos_de_contrato(_amostras_do_exemplo())
        )


def test_executor_reprova_lentidao_persistente_com_relogio_deterministico(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instantes = itertools.count(step=0.25)
    # O relógio substituído pertence ao kit publicado; nenhuma espera real é feita.
    with monkeypatch.context() as contexto:
        contexto.setattr("contracts.fakes.interpretacao.time.perf_counter", lambda: next(instantes))
        with pytest.raises(AssertionError, match="interpretação dentro do tempo-limite"):
            verificar_contrato(InterpretadorDoExemplo, casos_de_contrato(_amostras_do_exemplo()))
