"""A suíte reutilizável roda os casos publicados de ChannelTransport sem dependência de rede."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from connectors._testing import verificar_contrato
from contracts.canal import Envio, Recibo
from contracts.fakes.canal import (
    INSTANTE_PADRAO,
    CasoDeContrato,
    TransporteFalso,
    casos_de_contrato,
)


def _casos_do_canal() -> list[CasoDeContrato]:
    return casos_de_contrato(relogio=lambda: INSTANTE_PADRAO)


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
