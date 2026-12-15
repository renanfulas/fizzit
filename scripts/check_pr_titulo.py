"""Exige que o título do PR cite o ID da tarefa que ele entrega.

O ID entre parênteses no título (ou na branch) é o que `contexto.py --situacao --github` usa para
achar os PRs de uma tarefa: "Cria o schema com RLS (C0.4a)". PR de integração lista todos os IDs que
traz, "(C0.6, C0.17)". PR sem tarefa (manutenção, saneamento, docs) escreve `(sem-tarefa)` no título
ou leva o rótulo `sem-tarefa`. ID ou marca fora de parênteses não contam.

Uso (no CI): PR_TITLE="..." PR_LABELS="a,b" python scripts/check_pr_titulo.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
EQUIPES = RAIZ / "docs" / "equipes"
ID = re.compile(r"(?<![A-Za-z0-9.])([CXRPDE]\d+(?:\.\d+[a-z]?)?)(?![A-Za-z0-9])")
ISENCAO = "sem-tarefa"
ISENCAO_NO_TITULO = re.compile(rf"(?<![A-Za-z0-9-]){ISENCAO}(?![A-Za-z0-9-])", re.IGNORECASE)
PARENTESES = re.compile(r"\(([^()]*)\)")


def ids_conhecidos() -> set[str]:
    """IDs de tarefa que existem: cartões, registro de estado e tabelas dos planos da fase."""
    conhecidos = {arquivo.stem for arquivo in (EQUIPES / "tarefas").glob("*.yaml")}
    estado = EQUIPES / "estado-tarefas.yaml"
    if estado.is_file():
        dados = yaml.safe_load(estado.read_text(encoding="utf-8")) or {}
        tarefas = dados.get("tarefas") if isinstance(dados, dict) else None
        if isinstance(tarefas, dict):
            conhecidos |= {str(chave) for chave in tarefas}
    for fonte in sorted(EQUIPES.glob("*.md")):
        for linha in fonte.read_text(encoding="utf-8").splitlines():
            if linha.startswith("|"):
                conhecidos |= set(ID.findall(linha.strip("|").split("|")[0]))
    return conhecidos


def verificar_titulo(titulo: str, rotulos: set[str], conhecidos: set[str]) -> str | None:
    """Devolve a mensagem de erro, ou None se o título está de acordo."""
    grupos = PARENTESES.findall(titulo)
    if ISENCAO in rotulos or any(ISENCAO_NO_TITULO.search(g) for g in grupos):
        return None
    citados = {i for g in grupos for i in ID.findall(g)}
    if citados & conhecidos:
        return None
    if citados:
        return (
            f"o título cita {', '.join(sorted(citados))}, que não é tarefa conhecida "
            "(cartão, estado-tarefas.yaml ou tabela de plano em docs/equipes/)"
        )
    soltos = set(ID.findall(titulo)) & conhecidos
    if soltos or ISENCAO_NO_TITULO.search(titulo):
        return (
            "o ID da tarefa (ou `sem-tarefa`) vai entre parênteses, por exemplo "
            f"'... ({', '.join(sorted(soltos)) or ISENCAO})'"
        )
    return (
        "o título do PR precisa citar o ID da tarefa, por exemplo "
        "'Cria o schema com RLS (C0.4a)'; PR sem tarefa escreve '(sem-tarefa)' no título "
        f"ou leva o rótulo `{ISENCAO}`"
    )


def main() -> int:
    titulo = os.environ.get("PR_TITLE", "")
    rotulos = {r.strip() for r in os.environ.get("PR_LABELS", "").split(",") if r.strip()}
    erro = verificar_titulo(titulo, rotulos, ids_conhecidos())
    if erro:
        print(f"ERRO: {erro}", file=sys.stderr)
        return 1
    print("ok: título do PR cita a tarefa ou declara sem-tarefa.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
