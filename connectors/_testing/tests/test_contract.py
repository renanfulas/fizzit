"""A suíte compartilhada aplica o mesmo aceite a qualquer factory de implementação."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from connectors._testing import VerificacaoContrato, verificar_contrato


@dataclass(frozen=True)
class EcoFake:
    def enviar(self, mensagem: str) -> str:
        return mensagem


@dataclass(frozen=True)
class EcoQuebrado:
    def enviar(self, mensagem: str) -> str:
        del mensagem
        return ""


def _casos_de_teste() -> list[VerificacaoContrato]:
    """Exemplo mínimo do formato; os contratos publicados fornecem seus próprios casos."""
    return [
        VerificacaoContrato(
            nome="preserva mensagem de saída",
            executar=lambda implementacao: implementacao.enviar("mensagem fictícia"),
            verificar=lambda resultado: _exigir(resultado == "mensagem fictícia"),
        )
    ]


def _exigir(condicao: bool) -> None:
    if not condicao:
        raise AssertionError("resultado não respeita o contrato")


def test_suíte_compartilhada_aceita_fake_compatível() -> None:
    verificar_contrato(EcoFake, _casos_de_teste())


def test_suíte_compartilhada_reprova_implementacao_quebrada() -> None:
    with pytest.raises(AssertionError, match="preserva mensagem de saída"):
        verificar_contrato(EcoQuebrado, _casos_de_teste())
