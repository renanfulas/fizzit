"""Reprova artefatos locais no Git, mesmo quando adicionados com --force.

A política verifica caminhos e marcadores de merge. Não classifica imagens, planilhas, PDFs,
instruções dos agentes ou palavras como TODO como lixo por si só; conteúdo pessoal e credenciais
também passam pela suíte de dados sensíveis. Diagnósticos nunca imprimem o conteúdo de um arquivo.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PASTAS_GERADAS = {
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".import_linter_cache",
    ".grimp_cache",
    ".tox",
    ".nox",
    ".hypothesis",
    "node_modules",
    "htmlcov",
    "build",
    "dist",
}
ARQUIVOS_GERADOS = {
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
    ".coverage",
    "coverage.xml",
    "junit.xml",
    "pytest-report.xml",
}
SUFIXOS_GERADOS = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".log",
    ".tmp",
    ".temp",
    ".bak",
    ".orig",
    ".rej",
    ".swp",
    ".swo",
    # Saída de profiler (cProfile/pstats): binário com caminhos absolutos da máquina de quem rodou.
    ".out",
    ".prof",
    ".pstats",
}
SUFIXOS_PRIVADOS = {".pem", ".key", ".p12", ".pfx"}
SUFIXOS_BANCOS = {".sqlite", ".sqlite3", ".db", ".dump"}
EXTENSOES_TEXTO = {
    ".py",
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
    ".sql",
    ".cfg",
    ".ini",
    ".html",
    ".js",
    ".ts",
    ".sh",
    ".example",
}
MARCADOR_MERGE = re.compile(r"^(?:<{7} .+|\|{7} .+|={7}|>{7} .+)$")


def inventario_git(raiz: Path) -> list[str]:
    resultado = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--full-name", "-z"],
        cwd=raiz,
        capture_output=True,
        check=True,
    )
    return sorted({nome.decode("utf-8") for nome in resultado.stdout.split(b"\0") if nome})


def motivo_do_caminho(relativo: str) -> str | None:
    caminho = PurePosixPath(relativo)
    partes = tuple(parte.lower() for parte in caminho.parts)
    nome = partes[-1]
    if any(parte in PASTAS_GERADAS or parte.endswith(".egg-info") for parte in partes[:-1]):
        return "pasta gerada"
    if nome in ARQUIVOS_GERADOS or nome.startswith(".coverage."):
        return "arquivo gerado"
    if caminho.suffix.lower() in SUFIXOS_GERADOS or nome.endswith("~"):
        return "temporário, compilado ou sobra de edição"
    if caminho.suffix.lower() in SUFIXOS_BANCOS or nome.endswith(".sql.gz"):
        return "banco local ou cópia de dados"
    if (
        "secrets" in partes[:-1]
        or caminho.suffix.lower() in SUFIXOS_PRIVADOS
        or nome == ".termos-proibidos.local.txt"
        or nome.startswith(".env")
        and nome != ".env.example"
        or caminho.as_posix().lower() in {".claude/settings.local.json", ".codex/config.local.toml"}
    ):
        return "arquivo privado local"
    if any(par == ("fixtures", "raw") for par in zip(partes, partes[1:], strict=False)):
        return "fixture bruta"
    return None


def achados_de_higiene(raiz: Path) -> list[str]:
    achados = []
    for relativo in inventario_git(raiz):
        motivo = motivo_do_caminho(relativo)
        if motivo:
            achados.append(f"{relativo}: {motivo}")
            continue  # Nunca abre arquivo privado ou bruto para procurar conteúdo.
        arquivo = raiz / relativo
        if arquivo.is_symlink() or not arquivo.is_file():
            continue
        if arquivo.suffix.lower() not in EXTENSOES_TEXTO:
            continue
        texto = arquivo.read_text(encoding="utf-8", errors="replace")
        for numero, linha in enumerate(texto.splitlines(), start=1):
            if MARCADOR_MERGE.fullmatch(linha):
                achados.append(f"{relativo}:{numero}: marcador de merge não resolvido")
    return achados


def test_repositorio_sem_artefatos_locais_ou_merge_pendente() -> None:
    achados = achados_de_higiene(RAIZ)
    assert not achados, "Arquivos indevidos no repositório:\n" + "\n".join(achados)


@pytest.fixture
def repo_temporario(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], capture_output=True, check=True)
    (tmp_path / ".gitignore").write_text(
        (RAIZ / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8"
    )
    return tmp_path


CAMINHOS_INDEVIDOS = [
    "__pycache__/modulo.pyc",
    ".venv/pyvenv.cfg",
    "venv/pyvenv.cfg",
    ".mypy_cache/meta.json",
    ".ruff_cache/cache",
    ".pytest_cache/README.md",
    ".import_linter_cache/cache.json",
    ".grimp_cache/cache.json",
    ".tox/log.txt",
    ".nox/log.txt",
    ".hypothesis/examples/data",
    "node_modules/pacote/index.js",
    "htmlcov/index.html",
    "build/lib/core.py",
    "dist/pacote.whl",
    "fizzit.egg-info/PKG-INFO",
    ".coverage",
    ".coverage.process",
    "coverage.xml",
    "junit.xml",
    "pytest-report.xml",
    ".DS_Store",
    "Thumbs.db",
    "Desktop.ini",
    "debug.log",
    "pedido.tmp",
    "pedido.temp",
    "schema.py.bak",
    "schema.py.orig",
    "schema.py.rej",
    ".schema.py.swp",
    ".schema.py.swo",
    "schema.py~",
    ".env",
    "deploy/.env.production",
    ".termos-proibidos.local.txt",
    "secrets/config.json",
    "chave.key",
    "chave.pem",
    "chave.p12",
    "chave.pfx",
    ".claude/settings.local.json",
    ".codex/config.local.toml",
    "connectors/provedor/fixtures/raw/resposta.json",
    "local.sqlite",
    "local.sqlite3",
    "local.db",
    "backup.dump",
    "backup.sql.gz",
    "p.out",
    "perfil.prof",
    "perfil.pstats",
]


@pytest.mark.parametrize("relativo", CAMINHOS_INDEVIDOS)
def test_arquivo_indesejado_e_barrado_mesmo_forcado_no_git(
    repo_temporario: Path, relativo: str
) -> None:
    arquivo = repo_temporario / relativo
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text("dado-ficticio\n", encoding="utf-8")
    ignorado = subprocess.run(
        ["git", "check-ignore", "--no-index", "--quiet", "--", relativo],
        cwd=repo_temporario,
        check=False,
    )
    assert ignorado.returncode == 0, f".gitignore não protege {relativo}"
    subprocess.run(
        ["git", "add", "--force", "--", relativo],
        cwd=repo_temporario,
        check=True,
        capture_output=True,
    )
    achados = achados_de_higiene(repo_temporario)
    assert len(achados) == 1
    assert achados[0].startswith(f"{relativo}: ")
    assert "dado-ficticio" not in achados[0]


def test_arquivo_novo_nao_ignorado_tambem_e_barrado(repo_temporario: Path) -> None:
    (repo_temporario / ".gitignore").write_text("", encoding="utf-8")
    (repo_temporario / "debug.log").write_text("dado-ficticio\n", encoding="utf-8")
    assert achados_de_higiene(repo_temporario) == [
        "debug.log: temporário, compilado ou sobra de edição"
    ]


def test_artefato_ignorado_so_local_nao_bloqueia_repo(repo_temporario: Path) -> None:
    (repo_temporario / ".venv").mkdir()
    (repo_temporario / ".venv/pyvenv.cfg").write_text("local\n", encoding="utf-8")
    (repo_temporario / "debug.log").write_text("local\n", encoding="utf-8")
    assert achados_de_higiene(repo_temporario) == []


@pytest.mark.parametrize(
    "relativo",
    [
        "contracts/tests/.gitkeep",
        ".codex/agents/dev_packs.toml",
        ".claude/agents/dev-core.md",
        ".env.example",
        "packs/segmento/catalogo.xlsx",
        "assets/logo.png",
        "docs/manual.pdf",
        "packs/segmento/catalog_schema.yaml",
    ],
)
def test_arquivo_legitimo_continua_permitido(repo_temporario: Path, relativo: str) -> None:
    arquivo = repo_temporario / relativo
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_bytes(b"exemplo ficticio\n")
    inventario = inventario_git(repo_temporario)
    assert relativo in inventario
    assert achados_de_higiene(repo_temporario) == []


@pytest.mark.parametrize(
    "marcador", ["<" * 7 + " HEAD", "|" * 7 + " base", "=" * 7, ">" * 7 + " outro"]
)
def test_marcador_de_merge_e_barrado_sem_imprimir_conteudo(
    repo_temporario: Path, marcador: str
) -> None:
    (repo_temporario / "exemplo.py").write_text(marcador + "\n", encoding="utf-8")
    assert achados_de_higiene(repo_temporario) == ["exemplo.py:1: marcador de merge não resolvido"]
