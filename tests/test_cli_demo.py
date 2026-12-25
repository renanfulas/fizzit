"""A conta padrão de `fizzit demo` é um id que o core aceita (ADR-105)."""

from __future__ import annotations

import argparse

import pytest

from cli import main as cli
from contracts.conta import id_de_conta_valido


def test_demo_sem_conta_usa_um_id_valido(monkeypatch: pytest.MonkeyPatch) -> None:
    pedidas: list[str] = []

    def guardar(args: argparse.Namespace) -> int:
        pedidas.append(args.conta)
        return 0

    monkeypatch.setattr(cli, "_demo", guardar)

    assert cli.main(["demo"]) == 0
    assert len(pedidas) == 1 and id_de_conta_valido(pedidas[0])
