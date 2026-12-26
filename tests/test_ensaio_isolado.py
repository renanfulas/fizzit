"""Código de produção não importa de ``evals`` (ADR-135: o ensaio com telas é descartável)."""

from __future__ import annotations

import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PRODUCAO = ("bootstrap", "cli", "connectors", "contracts", "controle", "core", "learning", "packs")


def test_producao_nao_importa_evals() -> None:
    achados = []
    for pasta in PRODUCAO:
        for arquivo in (RAIZ / pasta).rglob("*.py"):
            if "tests" in arquivo.parts:
                continue
            for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
                if isinstance(no, ast.Import):
                    nomes = [a.name for a in no.names]
                elif isinstance(no, ast.ImportFrom) and no.level == 0:
                    nomes = [no.module or ""]
                else:
                    continue
                if any(n.split(".")[0] == "evals" for n in nomes):
                    achados.append(arquivo.relative_to(RAIZ).as_posix())
    assert achados == []
