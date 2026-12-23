"""Origem da resposta de um turno (C0.21): ida e volta, sem banco."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from core.conversas.api import LimitesDoTurno, Reivindicacao, origem_da_resposta
from core.conversas.dominio.turno import turno_da_origem
from core.conversas.tests.apoio import CANAL_A, A
from core.entrada.api import RefConversa


def test_origem_volta_ao_mesmo_turno() -> None:
    turno = uuid4()
    assert turno_da_origem(origem_da_resposta(turno)) == turno


@pytest.mark.parametrize(
    "origem", ["", "conversas:turno:", "conversas:turno:nao-e-uuid", f"kernel:turno:{UUID(int=1)}"]
)
def test_origem_de_outro_nao_e_turno(origem: str) -> None:
    assert turno_da_origem(origem) is None


@pytest.mark.parametrize("ajuste", [{"refeitas": 0}, {"pausa_ao_refazer": timedelta(0)}])
def test_limites_das_refeitas_invalidos(ajuste: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        LimitesDoTurno(reivindicacao=timedelta(seconds=60), lote=10, **ajuste)  # type: ignore[arg-type]


def test_repr_da_reivindicacao_nao_mostra_a_ultima_vista() -> None:
    reivindicacao = Reivindicacao(
        conta=A,
        conversa_id=uuid4(),
        conversa=RefConversa(canal=CANAL_A, conversa="conversa-0001"),
        geracao=1,
        envelopes=(),
        ultima_vista="MARCADOR-0001",
    )
    assert "MARCADOR-0001" not in repr(reivindicacao) + str(reivindicacao)
