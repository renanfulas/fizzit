"""Código de produção não importa de ``evals`` (ADR-135: o ensaio com telas é descartável).

Vale para os pacotes de produção e para ``scripts/``; pastas ``tests`` ficam de fora. A análise é
estática: pega ``import``, ``from ... import`` e chamadas a ``importlib.import_module`` ou
``__import__`` com o nome escrito no código. Nome calculado em tempo de execução, a função de
importação guardada com outro nome e caminho de arquivo (``runpy``, ``subprocess``) não são vistos.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
INDEPENDENTES = (
    "bootstrap",
    "cli",
    "connectors",
    "contracts",
    "controle",
    "core",
    "learning",
    "packs",
    "scripts",
)
FUNCOES_DE_IMPORTACAO = ("import_module", "__import__")


def _nomes_importados(no: ast.AST) -> list[str]:
    if isinstance(no, ast.Import):
        return [a.name for a in no.names]
    if isinstance(no, ast.ImportFrom):
        return [no.module or ""] if no.level == 0 else []
    if not isinstance(no, ast.Call):
        return []
    funcao = no.func
    chamada = funcao.id if isinstance(funcao, ast.Name) else getattr(funcao, "attr", None)
    if chamada not in FUNCOES_DE_IMPORTACAO:
        return []
    argumentos = no.args[:1] + [k.value for k in no.keywords if k.arg == "name"]
    return [a.value for a in argumentos if isinstance(a, ast.Constant) and isinstance(a.value, str)]


def importa_evals(fonte: str) -> bool:
    return any(
        nome.split(".")[0] == "evals"
        for no in ast.walk(ast.parse(fonte))
        for nome in _nomes_importados(no)
    )


def arquivos_que_importam_evals(raiz: Path) -> list[str]:
    achados = []
    for pasta in INDEPENDENTES:
        for arquivo in sorted((raiz / pasta).rglob("*.py")):
            relativo = arquivo.relative_to(raiz)
            if "tests" not in relativo.parts and importa_evals(arquivo.read_text(encoding="utf-8")):
                achados.append(relativo.as_posix())
    return achados


def test_producao_e_scripts_nao_importam_evals() -> None:
    assert arquivos_que_importam_evals(RAIZ) == []


@pytest.mark.parametrize(
    "fonte",
    [
        "import evals.packs.gerente",
        "from evals.packs import vendas",
        "import importlib\nimportlib.import_module('evals.packs.gerente')",
        "from importlib import import_module\nimport_module(name='evals')",
        "__import__('evals.packs.vendas')",
    ],
)
def test_importacao_de_evals_e_detectada(fonte: str) -> None:
    assert importa_evals(fonte)


@pytest.mark.parametrize(
    "fonte",
    [
        "import evals_auxiliar",
        "texto = 'import evals.packs'",
        "from .evals import caso",
        "importlib.import_module('evals_auxiliar')",
        "importlib.import_module(nome_calculado)",
        "carregar('evals.packs')",
    ],
)
def test_o_que_nao_e_importacao_de_evals_passa(fonte: str) -> None:
    assert not importa_evals(fonte)


def test_varre_os_scripts_e_ignora_as_pastas_de_teste(tmp_path: Path) -> None:
    # O diretório chamado ``tests`` acima da raiz não pode esconder o repositório inteiro.
    raiz = tmp_path / "tests" / "repo"
    for relativo in ("scripts/ferramenta.py", "core/tests/test_x.py"):
        arquivo = raiz / relativo
        arquivo.parent.mkdir(parents=True)
        arquivo.write_text("from evals.packs import vendas\n", encoding="utf-8")

    assert arquivos_que_importam_evals(raiz) == ["scripts/ferramenta.py"]
