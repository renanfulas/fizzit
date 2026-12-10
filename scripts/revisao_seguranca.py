"""Aprovação do revisor de segurança presa ao commit (rótulo `seguranca`).

O revisor registra no PR um comentário no formato exato (uma linha):

    revisao-seguranca: aprovado @ <sha>

O check reprova se, depois desse sha, entrou commit do PR que muda arquivo de `core/`,
`contracts/`, `controle/` ou `migrations/`. Merge de main e commit só de docs não contam.
Só comentário de OWNER, MEMBER ou COLLABORATOR vale; vale o último.

Uso (o workflow `.github/workflows/revisao-seguranca.yml` chama; não precisa de segredo):
    python scripts/revisao_seguranca.py --base origin/main --head <sha> \\
        --rotulos '["seguranca"]' --comentarios comentarios.jsonl

Limite conhecido: commit de merge é ignorado, então uma resolução de conflito feita dentro do
merge não é vista. O check protege contra esquecimento, não contra autor malicioso (um PR pode
alterar este próprio script); a revisão humana do diff de `scripts/` e `.github/` cobre isso.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass

ROTULO = "seguranca"
PREFIXOS_SENSIVEIS = ("core/", "contracts/", "controle/", "migrations/")
ASSOCIACOES_VALIDAS = {"OWNER", "MEMBER", "COLLABORATOR"}
_APROVACAO = re.compile(r"^revisao-seguranca: aprovado @ ([0-9a-f]{7,40})[ \t]*$", re.M)


@dataclass(frozen=True)
class Resultado:
    ok: bool
    motivo: str


def ultimo_aprovado(comentarios: list[dict[str, str]]) -> str | None:
    """Sha do último comentário válido de aprovação, ou None."""
    sha: str | None = None
    for c in comentarios:
        if c.get("author_association") not in ASSOCIACOES_VALIDAS:
            continue
        for m in _APROVACAO.finditer(c.get("body", "")):
            sha = m.group(1)
    return sha


def arquivos_sensiveis(arquivos: list[str]) -> list[str]:
    normalizados = [a.replace("\\", "/") for a in arquivos]
    return sorted({a for a in normalizados if a.startswith(PREFIXOS_SENSIVEIS)})


def mesmo_commit(a: str, b: str) -> bool:
    return a.startswith(b) or b.startswith(a)


def avaliar(
    rotulos: list[str],
    head: str,
    comentarios: list[dict[str, str]],
    aprovado_e_ancestral: bool,
    arquivos_posteriores: list[str],
) -> Resultado:
    """Lógica pura. `arquivos_posteriores`: arquivos mudados por commits do PR depois do aprovado
    (sem merges e sem commits que já estão na base)."""
    if ROTULO not in rotulos:
        return Resultado(True, "PR sem o rótulo seguranca: nada a conferir")
    aprovado = ultimo_aprovado(comentarios)
    if aprovado is None:
        return Resultado(
            False,
            "sem aprovação registrada: o revisor-seguranca comenta "
            "`revisao-seguranca: aprovado @ <sha>` no PR",
        )
    if mesmo_commit(aprovado, head):
        return Resultado(True, f"head igual ao commit aprovado ({aprovado[:7]})")
    if not aprovado_e_ancestral:
        return Resultado(
            False,
            f"o commit aprovado ({aprovado[:7]}) não está no histórico do PR "
            "(histórico reescrito): peça nova revisão e novo comentário",
        )
    sensiveis = arquivos_sensiveis(arquivos_posteriores)
    if sensiveis:
        return Resultado(
            False,
            f"há mudança em área sensível depois da aprovação ({aprovado[:7]}): "
            + ", ".join(sensiveis)
            + ". Peça nova revisão e comente `revisao-seguranca: aprovado @ <novo sha>`",
        )
    return Resultado(True, f"depois de {aprovado[:7]} só mudou o que não é área sensível")


# ---------- git (fino) ----------


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def eh_ancestral(aprovado: str, head: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", aprovado, head], capture_output=True
        ).returncode
        == 0
    )


def arquivos_depois(aprovado: str, head: str, base: str) -> list[str]:
    """Arquivos de commits sem merge em aprovado..head que ainda não estão na base."""
    commits = _git("rev-list", "--no-merges", f"{aprovado}..{head}", f"^{base}").split()
    arquivos: list[str] = []
    for sha in commits:
        arquivos += _git("diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines()
    return arquivos


def carregar_comentarios(texto: str) -> list[dict[str, str]]:
    """Aceita um array JSON ou um objeto por linha (saída de `gh api --paginate --jq`)."""
    try:
        dados = json.loads(texto)
    except json.JSONDecodeError:
        dados = [json.loads(linha) for linha in texto.splitlines() if linha.strip()]
    return [dados] if isinstance(dados, dict) else list(dados)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", required=True)
    parser.add_argument("--rotulos", required=True, help="lista JSON de rótulos do PR")
    parser.add_argument("--comentarios", required=True, help="arquivo JSON de comentários do PR")
    args = parser.parse_args(argv)

    rotulos: list[str] = json.loads(args.rotulos)
    with open(args.comentarios, encoding="utf-8") as f:
        comentarios = carregar_comentarios(f.read())
    aprovado = ultimo_aprovado(comentarios)
    ancestral = False
    posteriores: list[str] = []
    if ROTULO in rotulos and aprovado and not mesmo_commit(aprovado, args.head):
        ancestral = eh_ancestral(aprovado, args.head)
        if ancestral:
            posteriores = arquivos_depois(aprovado, args.head, args.base)
    r = avaliar(rotulos, args.head, comentarios, ancestral, posteriores)
    print(("ok: " if r.ok else "ERRO: ") + r.motivo)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
