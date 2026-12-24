"""Falha o CI quando um PR toca pasta de outra equipe.

Uso:
    python scripts/check_ownership.py --branch codex/f1-sheets [--base origin/main]
    python scripts/check_ownership.py --branch codex/f1-sheets --files a.py b.py

A equipe vem do prefixo da branch (equipes.yaml). O dono de cada arquivo é o caminho mais
específico que casa com ele; arquivo sem dono pertence à equipe claude (integradora).
Caminhos em "compartilhados" são liberados para as duas equipes.
Com OWNERSHIP_EXCEPTION=1 (rótulo "excecao-dono" no PR, autorizado por uma pessoa),
o script só avisa.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

EQUIPE_PADRAO = "claude"


@dataclass(frozen=True)
class Regra:
    caminho: str
    equipe: str


def carregar(config_path: Path) -> tuple[dict[str, str], list[Regra], list[str]]:
    dados = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    prefixos: dict[str, str] = {}
    regras: list[Regra] = []
    for nome, equipe in dados["equipes"].items():
        prefixos[equipe["prefixo_branch"]] = nome
        regras.extend(Regra(c, nome) for c in equipe["caminhos"])
    compartilhados = [c["caminho"] for c in dados.get("compartilhados", [])]
    return prefixos, regras, compartilhados


def casa(caminho_regra: str, arquivo: str) -> bool:
    if caminho_regra.endswith("/"):
        return arquivo.startswith(caminho_regra)
    return arquivo == caminho_regra


def dono(arquivo: str, regras: list[Regra]) -> str:
    candidatas = [r for r in regras if casa(r.caminho, arquivo)]
    if not candidatas:
        return EQUIPE_PADRAO
    return max(candidatas, key=lambda r: len(r.caminho)).equipe


def equipe_da_branch(branch: str, prefixos: dict[str, str]) -> str | None:
    for prefixo, nome in prefixos.items():
        if branch.startswith(prefixo):
            return nome
    return None


def arquivos_alterados(base: str) -> list[str]:
    saida = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [linha.strip() for linha in saida.splitlines() if linha.strip()]


def verificar(
    branch: str, arquivos: list[str], config_path: Path
) -> tuple[str | None, list[tuple[str, str]]]:
    prefixos, regras, compartilhados = carregar(config_path)
    equipe = equipe_da_branch(branch, prefixos)
    if equipe is None:
        return None, []
    violacoes = []
    for arquivo in arquivos:
        normalizado = arquivo.replace("\\", "/")
        if any(casa(c, normalizado) for c in compartilhados):
            continue
        dono_arquivo = dono(normalizado, regras)
        if dono_arquivo != equipe:
            violacoes.append((normalizado, dono_arquivo))
    return equipe, violacoes


ESTADO_TAREFAS = "docs/equipes/estado-tarefas.yaml"


def entradas_de_outra_equipe(equipe: str, antes: str, depois: str) -> list[str]:
    """Entradas do registro de estados criadas ou alteradas que não são da equipe do PR.

    Esse registro libera dependências entre equipes, então cada equipe só pode escrever e mudar
    as entradas que declaram a própria equipe (antes e depois da mudança).
    """

    def ler(texto: str) -> dict[str, dict[str, object]]:
        dados = yaml.safe_load(texto) if texto.strip() else {}
        tarefas = (dados or {}).get("tarefas", {})
        return {k: v for k, v in tarefas.items() if isinstance(v, dict)} if tarefas else {}

    anteriores, atuais = ler(antes), ler(depois)
    suspeitas = []
    for tarefa in sorted(set(anteriores) | set(atuais)):
        if anteriores.get(tarefa) == atuais.get(tarefa):
            continue
        donas = {e.get("equipe") for e in (anteriores.get(tarefa), atuais.get(tarefa)) if e}
        if donas != {equipe}:
            suspeitas.append(tarefa)
    return suspeitas


def estado_nas_duas_pontas(base: str) -> tuple[str, str]:
    antes = subprocess.run(
        ["git", "show", f"{base}:{ESTADO_TAREFAS}"],
        capture_output=True,
        text=True,
        encoding="utf-8",  # sem isso, no Windows toda entrada com acento parece alterada
        check=False,
    )
    depois = Path(ESTADO_TAREFAS).read_text(encoding="utf-8")
    return (antes.stdout if antes.returncode == 0 else ""), depois


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default=os.environ.get("GITHUB_HEAD_REF", ""))
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--config", type=Path, default=Path("equipes.yaml"))
    parser.add_argument("--files", nargs="*")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    arquivos = args.files if args.files is not None else arquivos_alterados(args.base)
    equipe, violacoes = verificar(args.branch, arquivos, args.config)

    if equipe is None:
        print(f"ERRO: a branch '{args.branch}' não tem prefixo de equipe (veja equipes.yaml).")
        return 1
    alheias: list[str] = []
    if args.files is None and ESTADO_TAREFAS in [a.replace("\\", "/") for a in arquivos]:
        antes, depois = estado_nas_duas_pontas(args.base)
        alheias = entradas_de_outra_equipe(equipe, antes, depois)
        for tarefa in alheias:
            print(f"{ESTADO_TAREFAS}: entrada {tarefa} não é da equipe {equipe}")
    if not violacoes and not alheias:
        print(f"ok: {len(arquivos)} arquivo(s), todos da equipe {equipe} ou compartilhados.")
        return 0

    for arquivo, dono_arquivo in violacoes:
        print(f"{arquivo}: pertence à equipe {dono_arquivo}, PR da equipe {equipe}")
    if os.environ.get("OWNERSHIP_EXCEPTION") == "1":
        print("AVISO: exceção autorizada (rótulo excecao-dono); a equipe dona revisa depois.")
        return 0
    print("ERRO: abra um issue para a equipe dona em vez de editar a pasta dela.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
