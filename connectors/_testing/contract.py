"""Adaptadores pequenos para executar as mesmas verificações contra fake e conector.

Cada contrato publicado fornece casos por um objeto com nome, operação e verificador. O kit aceita
esses objetos estruturalmente, sem ser importado por ``contracts/``, e os executa com qualquer
factory de implementação. Os casos rodam localmente em pytest, sem rede.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class VerificacaoContrato:
    """Uma operação e sua asserção, compartilhadas pelo fake e implementações reais."""

    nome: str
    executar: Callable[[Any], Any]
    verificar: Callable[[Any], None]


class CasoVerificavel(Protocol):
    """Forma estrutural comum aos casos publicados pelo contrato e pelo kit."""

    @property
    def nome(self) -> str: ...

    @property
    def executar(self) -> Callable[[Any], Any]: ...

    @property
    def verificar(self) -> Callable[[Any], None]: ...


def verificar_contrato(
    factory: Callable[[], Any], verificacoes: Iterable[CasoVerificavel]
) -> None:
    """Executa cada verificação em uma implementação recém-criada.

    Testes de conectores devem parametrizar a mesma lista de verificações por factory (fake e
    implementação), garantindo que uma implementação incompatível falhe no mesmo aceite.
    """
    for verificacao in verificacoes:
        resultado = verificacao.executar(factory())
        try:
            verificacao.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {verificacao.nome}: {erro}") from erro
