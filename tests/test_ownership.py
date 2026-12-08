"""Garante que o script de donos de pasta aplica o equipes.yaml como o protocolo descreve."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

from check_ownership import verificar  # noqa: E402

CONFIG = RAIZ / "equipes.yaml"


@pytest.mark.parametrize(
    ("branch", "arquivos", "violacoes_esperadas"),
    [
        ("codex/f1-sheets", ["connectors/google_sheets/client.py", "evals/packs/a.yaml"], []),
        ("codex/f0-chatwoot", ["deploy/chatwoot/compose.yml"], []),
        ("codex/f1-sheets", ["core/kernel/rascunho.py"], ["core/kernel/rascunho.py"]),
        ("claude/f0-deploy", ["deploy/chatwoot/compose.yml"], ["deploy/chatwoot/compose.yml"]),
        ("claude/f0-deploy", ["deploy/backup.sh", "bootstrap/montagem.py"], []),
        ("codex/f2-mp", ["pyproject.toml", "docs/equipes/status.md"], []),
        ("codex/x", ["Makefile"], ["Makefile"]),
        ("codex/x", ["docs/decisoes.md"], ["docs/decisoes.md"]),
    ],
)
def test_donos_de_pasta(branch: str, arquivos: list[str], violacoes_esperadas: list[str]) -> None:
    equipe, violacoes = verificar(branch, arquivos, CONFIG)
    assert equipe is not None
    assert [arquivo for arquivo, _ in violacoes] == violacoes_esperadas


def test_branch_sem_prefixo_de_equipe() -> None:
    equipe, _ = verificar("feature/x", ["core/a.py"], CONFIG)
    assert equipe is None
