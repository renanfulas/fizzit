"""O kernel passa nos casos do contrato de pedido v1, contra Postgres real (ADR-83)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pedido import CenarioDePedido, casos_de_contrato, casos_do_link
from core.kernel.tests.apoio_pedido import KernelNoBanco

pytestmark = pytest.mark.banco

CASOS = [
    pytest.param(lista, caso.nome, id=caso.nome)
    for lista in (casos_de_contrato, casos_do_link)
    for caso in lista()
]


@pytest.mark.parametrize(("lista", "nome"), CASOS)
def test_caso_do_contrato(
    kernel: KernelNoBanco, lista: Callable[[CenarioDePedido], list[CasoDeContrato]], nome: str
) -> None:
    [caso] = [c for c in lista(kernel.cenario) if c.nome == nome]
    caso.verificar(caso.executar(kernel))
