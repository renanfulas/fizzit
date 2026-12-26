"""Documentação viva: verifica se os docs acompanham o estado do código.

Uso:
    python scripts/check_docs.py                  # verifica (CI e pytest)
    python scripts/check_docs.py --write          # regenera os blocos gerados dos docs (e resolve
                                                  # conflito de merge que esteja só nos blocos)
    python scripts/check_docs.py --pr --base origin/main   # regra de PR: código mudou -> doc mudou

Verificações estáticas:
1. Os blocos gerados de docs/MAPA.md (pastas, conectores, packs, contratos, migrations e decisões)
   e de docs/arquitetura/README.md (camadas do core e regras de importação) batem com o código.
   Se não batem, rode com --write e faça commit. Conflito de merge que caia só dentro desses
   blocos também se resolve com --write (ver `resolver_conflitos`).
2. Toda pasta com regras de equipe tem AGENTS.md.
3. Toda ADR citada em qualquer .md existe em docs/decisoes.md, e as ADRs são sequenciais.
4. Todo link relativo em .md aponta para um arquivo que existe.
As verificações 3 e 4 não percorrem as worktrees locais de agentes (`.claude/worktrees/` e
`.codex/worktrees/`, a partir da raiz): são cópias de outras branches, ignoradas pelo Git.

Regra de PR (--pr):
5. Se o PR muda código, ele também muda pelo menos um doc. Exceção: rótulo
   "sem-impacto-em-docs" no PR (o workflow passa DOCS_EXCEPTION=1), com justificativa na descrição.
6. Se o PR muda contracts/, ele também muda contracts/CHANGELOG.md.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
MAPA = RAIZ / "docs" / "MAPA.md"
DECISOES = RAIZ / "docs" / "decisoes.md"
ARQUITETURA = RAIZ / "docs" / "arquitetura" / "README.md"

PASTAS_DE_CODIGO = [
    "contracts",
    "core",
    "controle",
    "bootstrap",
    "cli",
    "connectors",
    "packs",
    "learning",
]
PASTAS_COM_REGRAS = ["contracts", "core", "controle", "connectors", "packs", "learning"]
IGNORADAS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "build",
    "dist",
}
# Worktrees locais de agentes (cópias de outras branches). Não fazem parte da árvore que o CI
# verifica e podem citar ADR ou link que só existe na branch delas. A exclusão é pelo caminho
# desde a raiz, não pelo nome `worktrees`: `.claude/agents/` e `.codex/LIDER.md` seguem verificados.
WORKTREES_LOCAIS = ((".claude", "worktrees"), (".codex", "worktrees"))

# Caminhos que contam como código numa PR, e caminhos que contam como documentação.
CODIGO_PR = (
    "contracts/",
    "core/",
    "controle/",
    "bootstrap/",
    "cli/",
    "connectors/",
    "packs/",
    "learning/",
    "migrations/",
    "scripts/",
    "pyproject.toml",
    "equipes.yaml",
)
DOC_PR_PREFIXOS = ("docs/",)
DOC_PR_ARQUIVOS = {"README.md", "AGENTS.md", "CLAUDE.md", ".codex/LIDER.md"}
DOC_PR_NOMES = {"AGENTS.md", "README.md", "CHANGELOG.md"}

INICIO = "<!-- gerado:inicio {nome} -->"
FIM = "<!-- gerado:fim {nome} -->"


# ---------- geração dos blocos de docs/MAPA.md ----------


def _donos() -> dict[str, str]:
    dados = yaml.safe_load((RAIZ / "equipes.yaml").read_text(encoding="utf-8"))
    donos: dict[str, str] = {}
    for nome, equipe in dados["equipes"].items():
        for caminho in equipe["caminhos"]:
            if caminho.endswith("/") and caminho.count("/") == 1:
                donos[caminho.rstrip("/")] = nome
    return donos


def _arquivos_py(pasta: Path) -> int:
    return sum(
        1
        for p in pasta.rglob("*.py")
        if p.name != "__init__.py" and not (set(p.relative_to(RAIZ).parts) & IGNORADAS)
    )


def _subpastas(pasta: Path) -> list[str]:
    if not pasta.is_dir():
        return []
    return sorted(
        p.name
        for p in pasta.iterdir()
        if p.is_dir() and not p.name.startswith(("_", ".")) and p.name not in IGNORADAS
    )


def bloco_modulos() -> str:
    donos = _donos()
    linhas = [
        "| Pasta | Equipe dona | Arquivos Python | Regras da pasta |",
        "| --- | --- | --- | --- |",
    ]
    for nome in PASTAS_DE_CODIGO:
        pasta = RAIZ / nome
        regras = "`AGENTS.md`" if (pasta / "AGENTS.md").exists() else "—"
        linhas.append(
            f"| `{nome}/` | {donos.get(nome, 'claude')} | {_arquivos_py(pasta)} | {regras} |"
        )
    return "\n".join(linhas)


def bloco_plugins() -> str:
    conectores = _subpastas(RAIZ / "connectors")
    packs = _subpastas(RAIZ / "packs")

    def fmt(itens: list[str]) -> str:
        return ", ".join(f"`{i}`" for i in itens) if itens else "nenhum ainda"

    return f"- Conectores: {fmt(conectores)}\n- Packs: {fmt(packs)}"


def bloco_contratos() -> str:
    pasta = RAIZ / "contracts"
    modulos = (
        sorted(p.stem for p in pasta.glob("*.py") if p.name != "__init__.py")
        if pasta.is_dir()
        else []
    )
    if not modulos:
        return (
            "Nenhum contrato publicado ainda. O primeiro é o `ChannelTransport` v1 (tarefa C0.2)."
        )
    return "\n".join(f"- `contracts/{m}.py`" for m in modulos)


def bloco_migracoes() -> str:
    arquivos = (
        sorted(p.relative_to(RAIZ).as_posix() for p in (RAIZ / "migrations").rglob("*.sql"))
        if (RAIZ / "migrations").is_dir()
        else []
    )
    if not arquivos:
        return "Nenhuma migration ainda."
    return "\n".join(f"- `{a}`" for a in arquivos)


def _adrs() -> list[tuple[int, str]]:
    adrs = []
    for linha in DECISOES.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*ADR-(\d+)\s*\|[^|]*\|\s*([^|]+?)\s*\|", linha)
        if m:
            adrs.append((int(m.group(1)), m.group(2)))
    return adrs


def bloco_decisoes() -> str:
    adrs = _adrs()
    propostas = [f"ADR-{n:02d}" for n, status in adrs if status.startswith("Proposta")]
    ultima = f"ADR-{adrs[-1][0]:02d}" if adrs else "nenhuma"
    return (
        f"- Total: {len(adrs)} decisões em [`docs/decisoes.md`](decisoes.md); "
        f"a mais recente é a {ultima}.\n"
        f"- Ainda propostas: {', '.join(propostas) if propostas else 'nenhuma'}."
    )


BLOCOS: dict[str, Callable[[], str]] = {
    "modulos": bloco_modulos,
    "plugins": bloco_plugins,
    "contratos": bloco_contratos,
    "migracoes": bloco_migracoes,
    "decisoes": bloco_decisoes,
}


# ---------- geração dos blocos de docs/arquitetura/README.md ----------


def _importlinter() -> dict[str, object]:
    config = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    secao: dict[str, object] = config["tool"]["importlinter"]
    return secao


def _contratos_de_importacao() -> list[dict[str, object]]:
    contratos = _importlinter().get("contracts", [])
    return [c for c in contratos if isinstance(c, dict)] if isinstance(contratos, list) else []


def camadas_do_core() -> list[list[str]]:
    for contrato in _contratos_de_importacao():
        if contrato.get("type") == "layers" and contrato.get("containers") == ["core"]:
            camadas = contrato.get("layers", [])
            assert isinstance(camadas, list)
            return [[m.strip() for m in re.split(r"[|:]", str(c))] for c in camadas]
    return []


def _responsabilidade(modulo: str) -> str:
    """Texto do docstring de core/<modulo>/__init__.py, sem a primeira linha (o título)."""
    init = RAIZ / "core" / modulo / "__init__.py"
    if not init.is_file():
        return "(pasta ausente)"
    docstring = ast.get_docstring(ast.parse(init.read_text(encoding="utf-8"))) or ""
    partes = docstring.split("\n\n", 1)
    return " ".join(partes[1].split()) if len(partes) == 2 else "(sem descrição)"


def bloco_camadas() -> str:
    linhas = [
        "| Camada | Módulo | Responsabilidade (docstring do módulo) |",
        "| --- | --- | --- |",
    ]
    for numero, camada in enumerate(camadas_do_core(), start=1):
        for modulo in camada:
            linhas.append(f"| {numero} | `core/{modulo}/` | {_responsabilidade(modulo)} |")
    if len(linhas) == 2:
        return "Nenhum contrato de camadas do core no `pyproject.toml`."
    return "\n".join(linhas)


def bloco_regras_de_importacao() -> str:
    nomes = [str(c.get("name", "")) for c in _contratos_de_importacao()]
    return "\n".join(f"- {nome}" for nome in nomes) if nomes else "Nenhuma regra configurada."


BLOCOS_ARQUITETURA: dict[str, Callable[[], str]] = {
    "camadas": bloco_camadas,
    "regras-de-importacao": bloco_regras_de_importacao,
}


def _substituir(texto: str, nome: str, conteudo: str, doc: str = "docs/MAPA.md") -> str:
    inicio, fim = INICIO.format(nome=nome), FIM.format(nome=nome)
    padrao = re.compile(re.escape(inicio) + r".*?" + re.escape(fim), re.S)
    if not padrao.search(texto):
        raise ValueError(f"{doc} não tem o bloco gerado '{nome}'")
    return padrao.sub(lambda _: f"{inicio}\n{conteudo}\n{fim}", texto)


def mapa_esperado() -> str:
    texto = MAPA.read_text(encoding="utf-8")
    for nome, gerar in BLOCOS.items():
        texto = _substituir(texto, nome, gerar())
    return texto


def arquitetura_esperada() -> str:
    texto = ARQUITETURA.read_text(encoding="utf-8")
    for nome, gerar in BLOCOS_ARQUITETURA.items():
        texto = _substituir(texto, nome, gerar(), "docs/arquitetura/README.md")
    return texto


# ---------- conflito de merge nos blocos gerados ----------


def _marcador_gerado(linha: str) -> str | None:
    if linha.startswith("<!-- gerado:inicio "):
        return "inicio"
    if linha.startswith("<!-- gerado:fim "):
        return "fim"
    return None


def _lado_so_gerado(linhas: list[str], dentro: bool) -> tuple[bool, bool]:
    """Diz se um lado do conflito só tem texto de bloco gerado, e se termina dentro de bloco."""
    ok = True
    for linha in linhas:
        marcador = _marcador_gerado(linha)
        if marcador == "inicio":
            dentro = True
        elif marcador == "fim":
            dentro = False
        elif not dentro:
            ok = False
    return ok, dentro


def resolver_conflitos(texto: str) -> tuple[str, int]:
    """Resolve hunks de conflito que estão só dentro de blocos gerados.

    Esses blocos são regenerados em seguida, então qualquer lado serve (fica o nosso). Hunk que
    toca texto escrito à mão fica intacto e é contado: quem integra resolve à mão e roda de novo.
    Devolve (texto, hunks que sobraram).
    """
    saida: list[str] = []
    restantes = 0
    dentro = False
    linhas = texto.splitlines(keepends=True)
    i = 0
    while i < len(linhas):
        linha = linhas[i]
        if not linha.startswith("<<<<<<< "):
            marcador = _marcador_gerado(linha)
            dentro = True if marcador == "inicio" else False if marcador == "fim" else dentro
            saida.append(linha)
            i += 1
            continue
        fim = i + 1
        while fim < len(linhas) and not linhas[fim].startswith(">>>>>>> "):
            fim += 1
        if fim >= len(linhas):  # hunk truncado: não mexe
            restantes += 1
            saida.extend(linhas[i:])
            break
        hunk = linhas[i : fim + 1]
        nossas: list[str] = []
        deles: list[str] = []
        lado = nossas
        for item in hunk[1:-1]:
            if item.startswith("|||||||"):
                lado = []  # base do diff3: descartada
            elif item.rstrip("\r\n") == "=======":
                lado = deles
            else:
                lado.append(item)
        ok_n, fim_n = _lado_so_gerado(nossas, dentro)
        ok_d, fim_d = _lado_so_gerado(deles, dentro)
        if ok_n and ok_d and fim_n == fim_d:
            saida.extend(nossas)
            dentro = fim_n
        else:
            restantes += 1
            saida.extend(hunk)
            dentro = fim_n
        i = fim + 1
    return "".join(saida), restantes


def _tem_conflito(texto: str) -> bool:
    return any(linha.startswith(("<<<<<<< ", ">>>>>>> ")) for linha in texto.splitlines())


# ---------- verificações estáticas ----------


def _ignorado(partes: tuple[str, ...]) -> bool:
    """`partes` é o caminho relativo à raiz do repositório, quebrado em componentes."""
    return bool(set(partes) & IGNORADAS) or any(
        partes[: len(worktree)] == worktree for worktree in WORKTREES_LOCAIS
    )


def _arquivos_md() -> list[Path]:
    return [p for p in RAIZ.rglob("*.md") if not _ignorado(p.relative_to(RAIZ).parts)]


def verificar_mapa() -> list[str]:
    if not MAPA.exists():
        return ["docs/MAPA.md não existe"]
    if _tem_conflito(MAPA.read_text(encoding="utf-8")):
        return [
            "docs/MAPA.md tem marcador de conflito: rode `python scripts/check_docs.py --write`"
        ]
    if MAPA.read_text(encoding="utf-8") != mapa_esperado():
        return [
            "docs/MAPA.md está desatualizado: "
            "rode `python scripts/check_docs.py --write` e faça commit"
        ]
    return []


def verificar_arquitetura() -> list[str]:
    if not ARQUITETURA.exists():
        return ["docs/arquitetura/README.md não existe"]
    if _tem_conflito(ARQUITETURA.read_text(encoding="utf-8")):
        return [
            "docs/arquitetura/README.md tem marcador de conflito: "
            "rode `python scripts/check_docs.py --write`"
        ]
    if ARQUITETURA.read_text(encoding="utf-8") != arquitetura_esperada():
        return [
            "docs/arquitetura/README.md está desatualizado: "
            "rode `python scripts/check_docs.py --write` e faça commit"
        ]
    return []


def verificar_agents() -> list[str]:
    return [
        f"{nome}/ não tem AGENTS.md"
        for nome in PASTAS_COM_REGRAS
        if (RAIZ / nome).is_dir() and not (RAIZ / nome / "AGENTS.md").exists()
    ]


def verificar_adrs() -> list[str]:
    erros = []
    numeros = [n for n, _ in _adrs()]
    if numeros != list(range(1, len(numeros) + 1)):
        erros.append("docs/decisoes.md: as ADRs precisam ser sequenciais, a partir da ADR-01")
    existentes = set(numeros)
    for arquivo in _arquivos_md():
        texto = arquivo.read_text(encoding="utf-8")
        for m in re.finditer(r"ADR-(\d+)", texto):
            if int(m.group(1)) not in existentes:
                erros.append(
                    f"{arquivo.relative_to(RAIZ).as_posix()}: cita ADR-{m.group(1)}, que não existe"
                )
    return erros


_LINK = re.compile(r"\]\(([^)\s]+)\)")


def verificar_links() -> list[str]:
    erros = []
    for arquivo in _arquivos_md():
        for m in _LINK.finditer(arquivo.read_text(encoding="utf-8")):
            alvo = m.group(1).split("#", 1)[0]
            if not alvo or re.match(r"^[a-z][a-z0-9+.-]*:", alvo):
                continue  # âncora interna ou URL externa
            if not (arquivo.parent / alvo).resolve().exists():
                erros.append(f"{arquivo.relative_to(RAIZ).as_posix()}: link quebrado para {alvo}")
    return erros


def verificar_tudo() -> list[str]:
    return (
        verificar_mapa()
        + verificar_arquitetura()
        + verificar_agents()
        + verificar_adrs()
        + verificar_links()
    )


# ---------- regra de PR ----------


def _eh_doc(caminho: str) -> bool:
    return (
        caminho.startswith(DOC_PR_PREFIXOS)
        or caminho in DOC_PR_ARQUIVOS
        or Path(caminho).name in DOC_PR_NOMES
    )


def verificar_pr(arquivos: list[str]) -> list[str]:
    arquivos = [a.replace("\\", "/") for a in arquivos]
    erros = []
    mudou_codigo = [a for a in arquivos if a.startswith(CODIGO_PR) and not _eh_doc(a)]
    mudou_doc = [a for a in arquivos if _eh_doc(a)]
    if mudou_codigo and not mudou_doc and os.environ.get("DOCS_EXCEPTION") != "1":
        erros.append(
            "o PR muda código e nenhum doc. Atualize o doc afetado "
            "(docs/MAPA.md, AGENTS.md ou README da pasta, CHANGELOG, docs/decisoes.md) "
            "ou use o rótulo 'sem-impacto-em-docs' com justificativa."
        )
    contratos = [
        a
        for a in arquivos
        if a.startswith("contracts/") and not _eh_doc(a) and not a.startswith("contracts/tests/")
    ]
    if contratos and "contracts/CHANGELOG.md" not in arquivos:
        erros.append("o PR muda contracts/ e não atualiza contracts/CHANGELOG.md")
    return erros


def _alterados(base: str) -> list[str]:
    saida = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"], check=True, capture_output=True, text=True
    ).stdout
    return [linha.strip() for linha in saida.splitlines() if linha.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenera os blocos gerados dos docs")
    parser.add_argument("--pr", action="store_true", help="aplica a regra de PR (código -> doc)")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--files", nargs="*", help="arquivos alterados (em vez de git diff)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.write:
        pendentes = 0
        for doc in (MAPA, ARQUITETURA):
            if doc.exists():
                resolvido, restantes = resolver_conflitos(doc.read_text(encoding="utf-8"))
                pendentes += restantes
                if restantes == 0 and resolvido != doc.read_text(encoding="utf-8"):
                    doc.write_text(resolvido, encoding="utf-8")
                    print(f"{doc.relative_to(RAIZ).as_posix()}: conflito nos blocos resolvido.")
                elif restantes:
                    print(
                        f"ERRO: {doc.relative_to(RAIZ).as_posix()} tem conflito fora dos blocos "
                        "gerados; resolva esse trecho à mão e rode --write de novo."
                    )
        if pendentes:
            return 1
        MAPA.write_text(mapa_esperado(), encoding="utf-8")
        print("docs/MAPA.md regenerado.")
        if ARQUITETURA.exists():
            ARQUITETURA.write_text(arquitetura_esperada(), encoding="utf-8")
            print("docs/arquitetura/README.md regenerado.")

    erros = verificar_tudo()
    if args.pr:
        erros += verificar_pr(args.files if args.files is not None else _alterados(args.base))

    for erro in erros:
        print(f"ERRO: {erro}")
    if erros:
        return 1
    print("ok: docs acompanham o código.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
