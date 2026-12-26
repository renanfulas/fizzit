"""Reaproveita as fixtures de banco do core (o bootstrap pode importar tudo).

`andaime`, `chaves` e `novo_engine` vêm de `core/efeitos/tests/conftest.py`: o ensaio da
restauração usa o mesmo despachante e o mesmo estado de andaime dos testes da outbox.
`cenario` monta as duas contas dos aceites do atendimento (C0.9).
"""

import pytest
from sqlalchemy import Engine

from bootstrap.tests.apoio import Cenario, Fabrica
from core.conftest import engine_admin, engine_app, papel_app
from core.efeitos.tests.conftest import andaime, chaves, novo_engine
from core.entrada.tests.apoio_ingress import limpar_core

__all__ = [
    "andaime",
    "cenario",
    "chaves",
    "engine_admin",
    "engine_app",
    "novo_engine",
    "papel_app",
]


@pytest.fixture
def cenario(engine_app: Engine, engine_admin: Engine) -> Fabrica:
    # O `engine_app` tem pool de uma conexão: transação aninhada no atendimento trava o teste.
    def montar(*, marcador_verificado: bool = False) -> Cenario:
        limpar_core(engine_admin)
        return Cenario(engine_app, engine_admin, marcador_verificado=marcador_verificado)

    return montar
