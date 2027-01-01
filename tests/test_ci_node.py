"""O CI roda os testes de Node, que o pytest não alcança (ensaios com tela, ADR-135)."""

from __future__ import annotations

import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
COMANDO = 'node --test "**/*.test.{js,cjs,mjs}"'


def test_ci_roda_os_testes_de_node() -> None:
    workflow = (RAIZ / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f"run: {COMANDO}\n" in workflow


def test_arquivo_de_teste_de_node_segue_o_nome_que_o_ci_procura() -> None:
    fora = []
    saida = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=RAIZ,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    for nome in saida.split("\0"):
        if not nome.endswith((".js", ".cjs", ".mjs")):
            continue
        caminho = RAIZ / nome
        if not caminho.is_file() or "node:test" not in caminho.read_text(encoding="utf-8"):
            continue
        if not nome.endswith((".test.js", ".test.cjs", ".test.mjs")):
            fora.append(nome)
    assert fora == []
