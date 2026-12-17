"""Reaproveita as fixtures de banco do core (o bootstrap pode importar tudo).

`andaime`, `chaves` e `novo_engine` vêm de `core/efeitos/tests/conftest.py`: o ensaio da
restauração usa o mesmo despachante e o mesmo estado de andaime dos testes da outbox.
"""

from core.conftest import engine_admin, engine_app, papel_app
from core.efeitos.tests.conftest import andaime, chaves, novo_engine

__all__ = [
    "andaime",
    "chaves",
    "engine_admin",
    "engine_app",
    "novo_engine",
    "papel_app",
]
