"""A suíte reutilizável roda os casos publicados de ChannelTransport sem dependência de rede."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from connectors._testing import verificar_contrato
from contracts.canal import Envio, Recibo, RecusadoPeloProvedor, ResultadoDesconhecido
from contracts.fakes.canal import (
    CASO_DEPOIS_DA_RECUSA,
    INSTANTE_PADRAO,
    CasoDeContrato,
    TransporteFalso,
    casos_de_contrato,
)
from contracts.fakes.reconciliacao import (
    CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO,
    TransporteReconciliavelFalso,
)
from contracts.fakes.reconciliacao import (
    casos_de_contrato as casos_de_reconciliacao,
)


def _casos_do_canal() -> list[CasoDeContrato]:
    return casos_de_contrato(
        relogio=lambda: INSTANTE_PADRAO,
        provocar_recusa_transitoria=lambda impl: impl.programar_falha(
            RecusadoPeloProvedor("429", definitivo=False)
        ),
    )


def test_casos_de_contrato_exercitam_recusa_transitoria() -> None:
    assert any(caso.nome == CASO_DEPOIS_DA_RECUSA for caso in _casos_do_canal())


def test_casos_de_contrato_passam_no_transporte_falso() -> None:
    verificar_contrato(
        lambda: TransporteFalso(relogio=lambda: INSTANTE_PADRAO),
        _casos_do_canal(),
    )


@dataclass
class TransporteQueIgnoraJanela(TransporteFalso):
    """Implementação deliberadamente quebrada: trata entrada antiga como recente."""

    def enviar(self, envio: Envio) -> Recibo:
        adulterado = envio.model_copy(update={"ultima_entrada_em": self.relogio()})
        return super().enviar(adulterado)


def test_casos_de_contrato_reprovam_transporte_quebrado() -> None:
    with pytest.raises(AssertionError, match="texto fora da janela"):
        verificar_contrato(
            lambda: TransporteQueIgnoraJanela(relogio=lambda: INSTANTE_PADRAO),
            _casos_do_canal(),
        )


def _casos_de_reconciliacao() -> list[CasoDeContrato]:
    return casos_de_reconciliacao(
        relogio=lambda: INSTANTE_PADRAO,
        provocar_falha_de_leitura=lambda impl: impl.programar_falha_de_leitura(
            RuntimeError("falha sintética de leitura")
        ),
        provocar_tempo_esgotado=lambda impl: impl.programar_falha(
            ResultadoDesconhecido("timeout sintético antes do envio"), saiu_mesmo_assim=False
        ),
    )


def test_casos_de_reconciliacao_exercitam_falha_de_leitura() -> None:
    assert any(
        caso.nome == "falha de leitura vira indeterminado"
        for caso in _casos_de_reconciliacao()
    )


def test_casos_de_reconciliacao_exercitam_reenvio_seguro() -> None:
    assert any(
        caso.nome == CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO
        for caso in _casos_de_reconciliacao()
    )


def test_casos_de_reconciliacao_passam_no_transporte_falso() -> None:
    verificar_contrato(
        lambda: TransporteReconciliavelFalso(
            relogio=lambda: INSTANTE_PADRAO, leitura_confiavel=True
        ),
        _casos_de_reconciliacao(),
    )


@dataclass
class TransporteQueBloqueiaReenvio(TransporteReconciliavelFalso):
    """Implementação quebrada: não tenta de novo após leitura confiável negativa."""

    _tentativas_reenvio: int = 0

    def enviar(self, envio: Envio) -> Recibo:
        if envio.chave_idempotencia == "recon-reenvio":
            self._tentativas_reenvio += 1
        if self._tentativas_reenvio == 2:
            raise ResultadoDesconhecido("reenvio bloqueado")
        return super().enviar(envio)


def test_casos_de_reconciliacao_reprovam_transporte_que_bloqueia_reenvio() -> None:
    with pytest.raises(AssertionError, match="chave presa ao desconhecido"):
        verificar_contrato(
            lambda: TransporteQueBloqueiaReenvio(
                relogio=lambda: INSTANTE_PADRAO, leitura_confiavel=True
            ),
            _casos_de_reconciliacao(),
        )
