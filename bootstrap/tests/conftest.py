"""Reaproveita as fixtures de banco do core (o bootstrap pode importar tudo).

`andaime`, `chaves` e `novo_engine` vêm de `core/efeitos/tests/conftest.py`: o ensaio da
restauração usa o mesmo despachante e o mesmo estado de andaime dos testes da outbox.
`cenario` monta as duas contas dos aceites do atendimento (C0.9). `engine_pagina` é o do papel
restrito da página pública (C2.11), preparado como na instalação.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text

from bootstrap.pagina.preparo import preparar_pagina
from bootstrap.tests.apoio import Cenario, Fabrica
from core.base.api import criar_engine
from core.conftest import DONO, engine_admin, engine_app, papel_app
from core.efeitos.tests.conftest import andaime, chaves, novo_engine
from core.entrada.tests.apoio_ingress import limpar_core
from core.kernel.tests.conftest import engine_paralelo

__all__ = [
    "andaime",
    "cenario",
    "chaves",
    "engine_admin",
    "engine_app",
    "engine_pagina",
    "engine_paralelo",
    "novo_engine",
    "papel_app",
]

PAPEL_DA_PAGINA = "fizzit_pagina"


@pytest.fixture
def cenario(engine_app: Engine, engine_admin: Engine) -> Fabrica:
    # O `engine_app` tem pool de uma conexão: transação aninhada no atendimento trava o teste.
    def montar(*, marcador_verificado: bool = False) -> Cenario:
        limpar_core(engine_admin)
        return Cenario(engine_app, engine_admin, marcador_verificado=marcador_verificado)

    return montar


@pytest.fixture(scope="session")
def engine_pagina(engine_app: Engine, engine_admin: Engine) -> Iterator[Engine]:
    """O papel é global no servidor: outra execução pode tê-lo criado antes, com a mesma senha."""
    senha = engine_app.url.password
    with engine_admin.connect() as con:
        con.execute(
            text(
                f"DO $$ BEGIN CREATE ROLE {PAPEL_DA_PAGINA} LOGIN PASSWORD '{senha}'; "
                "EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$"
            )
        )
        con.execute(text(f'SET ROLE "{DONO}"'))
        preparar_pagina(con, papel=PAPEL_DA_PAGINA)
        con.execute(text("RESET ROLE"))
    url = engine_app.url.set(username=PAPEL_DA_PAGINA)
    engine = criar_engine(url, pool_size=4)
    yield engine
    engine.dispose()
