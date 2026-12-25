"""`python -m bootstrap.atendimento novo-id` mostra um id de conta válido (ADR-105)."""

from __future__ import annotations

import pytest

from bootstrap.atendimento import __main__ as comando
from bootstrap.atendimento import saida
from contracts.conta import id_de_conta_valido


def test_novo_id_mostra_um_id_valido(monkeypatch: pytest.MonkeyPatch) -> None:
    mostrados: list[str] = []
    monkeypatch.setattr(saida, "instalar", lambda: None)
    monkeypatch.setattr(saida, "conta_nova", mostrados.append)

    comando.main(["novo-id"])

    assert len(mostrados) == 1 and id_de_conta_valido(mostrados[0])
