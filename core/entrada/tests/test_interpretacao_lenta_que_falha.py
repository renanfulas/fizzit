"""Interpretação lenta que falha também alerta `interpretacao_lenta` (issue #81, A4 do #69).

A `MensagemInvalida` do contrato não leva a duração. As `Envelopes` medem a chamada num `finally`
e anotam a duração em `evento.medida`, que a `Entrada` lê depois de tratar o erro (na borda, a
mensagem vai para a quarentena da conta, ADR-100). Um corpo hostil que faz o conector gastar entre
`TEMPO_LIMITE_DO_INTERPRETADOR` (100 ms) e o teto da entrega (500 ms) e depois falhar gera os dois
alertas, sem corpo, sem `resumo_para_log` e sem id; a exceção segue exata, sem cadeia.

Dados fictícios: `conta-aaaaaaaaaaaaaaaag` e marcadores montados em tempo de execução.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import Engine

import contracts.interpretacao as contrato
from contracts.rotas import OrigemAutenticada
from core.entrada import api
from core.entrada.tests.apoio import ChavesSobDemanda
from core.entrada.tests.apoio_ingress import (
    INBOX_A,
    NS_A,
    A,
    contar,
    linhas,
    montar,
    receber,
    requisicao,
)

ORIGEM_A = OrigemAutenticada(namespace=NS_A, conexao=INBOX_A)
MARCADOR = "MARCADOR-" + "LENTA-0001"


class _Cronometro:
    """Relógio monotônico controlado; o interpretador do teste o avança."""

    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


class _LentoQueFalha:
    """Gasta `segundos` do cronômetro e falha com o corpo na exceção (conector sem `blindar`)."""

    def __init__(self, cronometro: _Cronometro, segundos: float) -> None:
        self.cronometro = cronometro
        self.segundos = segundos

    def interpretar(self, origem: OrigemAutenticada, conteudo: bytes) -> Any:
        self.cronometro.agora += self.segundos
        raise RuntimeError(conteudo.decode())


def _montar(chaves: dict[str, Any], segundos: float) -> Any:
    cronometro = _Cronometro()
    ingress = montar(chaves)  # teto da entrega no padrão (500 ms), medido pelo relógio real
    ingress.envelopes = api.Envelopes(
        chaves=ChavesSobDemanda(chaves),
        interpretador=_LentoQueFalha(cronometro, segundos),
        cronometro=cronometro,
    )
    ingress.entrada._entregar = ingress.envelopes.entregar
    return ingress


def _alertas(ingress: Any) -> dict[tuple[str, Any], int]:
    return {(a.motivo, a.origem): a.quantidade for a in ingress.entrada.drenar_alertas()}


@pytest.mark.banco
def test_lenta_e_falha_alerta_interpretacao_e_lentidao(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    lenta = contrato.TEMPO_LIMITE_DO_INTERPRETADOR.total_seconds() * 3  # 300 ms, abaixo do teto
    ingress = _montar(chaves, lenta)
    resposta = receber(banco_ingress, ingress, requisicao("evento-lenta-0001", MARCADOR.encode()))
    assert resposta.resultado == api.EmQuarentena(motivo="interpretacao")
    assert resposta.status == 200
    alertas = ingress.entrada.drenar_alertas()
    assert {(a.motivo, a.origem): a.quantidade for a in alertas} == {
        ("interpretacao", ORIGEM_A): 1,
        ("interpretacao_lenta", ORIGEM_A): 1,
    }
    texto = repr(alertas) + str([vars(a) for a in alertas])
    assert "LENTA" not in texto and "evento-lenta" not in texto and "MensagemInvalida" not in texto
    assert contar(engine_admin, "entrada_evento") == 0
    assert contar(engine_admin, "entrada_envelope") == 0
    assert all("LENTA-0001" not in linha for linha in linhas(engine_admin, "entrada_"))


@pytest.mark.banco
def test_rapida_e_falha_so_alerta_interpretacao(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    rapida = contrato.TEMPO_LIMITE_DO_INTERPRETADOR.total_seconds()  # no limite não é lenta
    ingress = _montar(chaves, rapida)
    resposta = receber(banco_ingress, ingress, requisicao("evento-rapida-0001", MARCADOR.encode()))
    assert resposta.resultado == api.EmQuarentena(motivo="interpretacao")
    assert _alertas(ingress) == {("interpretacao", ORIGEM_A): 1}


@pytest.mark.banco
def test_entregar_anota_a_duracao_da_falha_sem_mudar_a_excecao(
    banco_ingress: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    ingress = _montar(chaves, 0.3)
    evento = api.EventoAdmitido(
        rota=cast(Any, ingress.diretorio.resolver(ORIGEM_A)),
        id_evento="evento-lenta-0002",
        corpo=MARCADOR.encode(),
        recebido_em=ingress.relogio(),
        atrasado=False,
    )
    with pytest.raises(contrato.MensagemInvalida) as erro, transacao(banco_ingress, A) as tx:
        ingress.envelopes.entregar(tx, evento)
    assert type(erro.value) is contrato.MensagemInvalida
    assert erro.value.__cause__ is None and erro.value.__context__ is None
    assert evento.medida.duracao == timedelta(seconds=0.3)
    assert "LENTA" not in repr(evento.medida) and "LENTA" not in repr(evento)


def test_medida_ignora_valor_fora_de_duracao() -> None:
    medida = api.MedidaDaInterpretacao()
    for invalido in (None, 0.3, -timedelta(seconds=1), "300ms"):
        medida.registrar(invalido)
        assert medida.duracao is None
    medida.registrar(timedelta(milliseconds=150))
    assert medida.duracao == timedelta(milliseconds=150)
