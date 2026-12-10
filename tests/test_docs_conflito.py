"""Conflito de merge nos blocos gerados dos docs se resolve com `check_docs.py --write`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import check_docs  # noqa: E402

MAPA_BASE = """# Mapa

Texto à mão.

<!-- gerado:inicio modulos -->
x
<!-- gerado:fim modulos -->
<!-- gerado:inicio plugins -->
x
<!-- gerado:fim plugins -->
<!-- gerado:inicio contratos -->
x
<!-- gerado:fim contratos -->
<!-- gerado:inicio migracoes -->
x
<!-- gerado:fim migracoes -->
<!-- gerado:inicio decisoes -->
x
<!-- gerado:fim decisoes -->
"""
ARQ_BASE = """# Guia

<!-- gerado:inicio camadas -->
x
<!-- gerado:fim camadas -->
<!-- gerado:inicio regras-de-importacao -->
x
<!-- gerado:fim regras-de-importacao -->
"""
DECISOES = "| ADR-01 | Teste | Aceita | x |\n"
PYPROJECT = "[tool.importlinter]\nroot_packages = []\n"
EQUIPES = "equipes:\n  claude:\n    caminhos:\n      - core/\n"


def _vcs(repo: Path, *args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
    r = subprocess.run(
        ["git", "-c", "user.name=Teste", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert not ok or r.returncode == 0, r.stdout + r.stderr
    return r


def _script(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/check_docs.py", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_merge_de_ramos_que_mudam_arquivos_diferentes_resolve_com_um_comando(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "docs" / "arquitetura").mkdir(parents=True)
    (repo / "migrations" / "core").mkdir(parents=True)
    shutil.copy(RAIZ / "scripts" / "check_docs.py", repo / "scripts" / "check_docs.py")
    (repo / "docs" / "MAPA.md").write_text(MAPA_BASE, encoding="utf-8")
    (repo / "docs" / "arquitetura" / "README.md").write_text(ARQ_BASE, encoding="utf-8")
    (repo / "docs" / "decisoes.md").write_text(DECISOES, encoding="utf-8")
    (repo / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (repo / "equipes.yaml").write_text(EQUIPES, encoding="utf-8")
    (repo / "migrations" / "core" / "0_base.sql").write_text("-- base\n", encoding="utf-8")
    _vcs(repo, "init", "-b", "main")
    assert _script(repo, "--write").returncode == 0
    _vcs(repo, "add", "-A")
    _vcs(repo, "commit", "-m", "base")

    for ramo, arquivo in (("a", "1_a.sql"), ("b", "1_b.sql")):
        _vcs(repo, "checkout", "-b", ramo, "main")
        (repo / "migrations" / "core" / arquivo).write_text("-- x\n", encoding="utf-8")
        assert _script(repo, "--write").returncode == 0
        _vcs(repo, "add", "-A")
        _vcs(repo, "commit", "-m", ramo)

    # Os dois ramos acrescentaram a última linha do mesmo bloco: conflito de merge.
    _vcs(repo, "checkout", "a")
    merge = _vcs(repo, "merge", "b", "--no-edit", ok=False)
    assert merge.returncode != 0
    assert "<<<<<<<" in (repo / "docs" / "MAPA.md").read_text(encoding="utf-8")

    r = _script(repo, "--write")  # o comando único documentado
    assert r.returncode == 0, r.stdout
    mapa = (repo / "docs" / "MAPA.md").read_text(encoding="utf-8")
    assert "<<<<<<<" not in mapa
    assert "migrations/core/1_a.sql" in mapa and "migrations/core/1_b.sql" in mapa
    check = _script(repo)
    assert check.returncode == 0, check.stdout
    _vcs(repo, "add", "-A")
    _vcs(repo, "commit", "--no-edit")


def test_conflito_em_texto_a_mao_nao_e_resolvido() -> None:
    texto = (
        "a\n<<<<<<< HEAD\nnosso\n=======\ndeles\n>>>>>>> b\n"
        "<!-- gerado:inicio x -->\nv\n<!-- gerado:fim x -->\n"
    )
    resolvido, restantes = check_docs.resolver_conflitos(texto)
    assert restantes == 1
    assert resolvido == texto


def test_conflito_dentro_do_bloco_fica_com_o_nosso_lado() -> None:
    texto = (
        "<!-- gerado:inicio x -->\n<<<<<<< HEAD\n- a\n=======\n- b\n>>>>>>> b\n"
        "<!-- gerado:fim x -->\ntexto\n"
    )
    resolvido, restantes = check_docs.resolver_conflitos(texto)
    assert restantes == 0
    assert resolvido == "<!-- gerado:inicio x -->\n- a\n<!-- gerado:fim x -->\ntexto\n"


def test_marcador_de_conflito_reprova_o_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mapa = tmp_path / "MAPA.md"
    mapa.write_text("<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> b\n", encoding="utf-8")
    monkeypatch.setattr(check_docs, "MAPA", mapa)
    assert "conflito" in check_docs.verificar_mapa()[0]
