"""Os casos de contrato do catálogo v1 valem para o core, contra Postgres (C1.5)."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine

from contracts.catalogo import ConsultaDeCatalogo, PublicacaoDeCatalogo
from contracts.fakes.catalogo import casos_de_contrato
from core.catalogo.tests.apoio import CatalogoNoBanco, novos_escopos

pytestmark = pytest.mark.banco


@pytest.mark.parametrize("nome", [caso.nome for caso in casos_de_contrato()])
def test_caso_de_contrato(engine_app: Engine, nome: str) -> None:
    casos = {caso.nome: caso for caso in casos_de_contrato(novos_escopos(engine_app))}
    casos[nome].verificar(casos[nome].executar(CatalogoNoBanco(engine_app)))


def test_as_portas_sao_as_do_contrato(engine_app: Engine) -> None:
    impl = CatalogoNoBanco(engine_app)
    assert isinstance(impl.consulta, ConsultaDeCatalogo)
    assert isinstance(impl.publicacao, PublicacaoDeCatalogo)
