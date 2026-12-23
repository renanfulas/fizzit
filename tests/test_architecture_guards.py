"""Exercita as configurações reais de coleta e importação com projetos temporários."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def projeto_temporario(tmp_path: Path) -> Path:
    shutil.copyfile(RAIZ / "pyproject.toml", tmp_path / "pyproject.toml")
    config = tomllib.loads((tmp_path / "pyproject.toml").read_text(encoding="utf-8"))
    for pacote in config["tool"]["importlinter"]["root_packages"]:
        escrever_modulo(tmp_path, f"{pacote}.__init__", "")
    escrever_modulo(tmp_path, "connectors._testing.__init__", "")
    escrever_modulo(tmp_path, "contracts.fakes.__init__", "")
    # O contrato de camadas da ADR-78 exige que todos os módulos declarados do core existam.
    for contrato in config["tool"]["importlinter"]["contracts"]:
        if contrato.get("type") == "layers":
            for camada in contrato["layers"]:
                for modulo in camada.replace(":", "|").split("|"):
                    escrever_modulo(tmp_path, f"core.{modulo.strip()}.api", "")
    (tmp_path / "tests").mkdir()
    return tmp_path


def escrever_modulo(raiz: Path, modulo: str, codigo: str) -> None:
    partes = modulo.split(".")
    pasta = raiz
    for parte in partes[:-1]:
        pasta /= parte
        pasta.mkdir(exist_ok=True)
        (pasta / "__init__.py").touch(exist_ok=True)
    (pasta / f"{partes[-1]}.py").write_text(codigo, encoding="utf-8")


def executar(raiz: Path, *argumentos: str) -> subprocess.CompletedProcess[str]:
    ambiente = os.environ.copy()
    ambiente["PYTHONPATH"] = str(raiz)
    ambiente["PYTHONUTF8"] = "1"
    ambiente["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    ambiente.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [sys.executable, *argumentos],
        cwd=raiz,
        env=ambiente,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
        check=False,
    )


def test_pytest_padrao_coleta_todas_as_areas_e_propaga_falha(projeto_temporario: Path) -> None:
    pastas = [
        "tests",
        "contracts/tests",
        "core/tests",
        "bootstrap/tests",
        "cli/tests",
        "connectors/primeiro/tests",
        "connectors/segundo/tests",
        "packs/segmento_a/tests",
        "packs/segmento_b/tests",
        "learning/tests",
    ]
    for pasta in pastas:
        destino = projeto_temporario / pasta / "test_descoberta.py"
        destino.parent.mkdir(parents=True, exist_ok=True)
        # Os arquivos têm o mesmo nome e não exigem __init__.py nas suítes.
        destino.write_text("def test_coletado():\n    assert True\n", encoding="utf-8")

    coleta = executar(projeto_temporario, "-m", "pytest", "--collect-only", "-q")
    assert coleta.returncode == 0, coleta.stdout + coleta.stderr
    for pasta in pastas:
        assert f"{pasta}/test_descoberta.py::test_coletado" in coleta.stdout.replace("\\", "/")

    sentinela = projeto_temporario / "connectors/segundo/tests/test_descoberta.py"
    sentinela.write_text(
        "def test_coletado():\n    assert False, 'falha_sentinela'\n", encoding="utf-8"
    )
    resultado = executar(projeto_temporario, "-m", "pytest", "-q")
    assert resultado.returncode == 1, resultado.stdout + resultado.stderr
    assert "falha_sentinela" in resultado.stdout
    assert "1 failed, 9 passed" in resultado.stdout


@pytest.mark.parametrize(
    ("origem", "destino", "permitido"),
    [
        ("connectors.primeiro.client", "connectors.segundo.client", False),
        ("connectors.segundo.client", "connectors.primeiro.client", False),
        ("packs.segmento_a.actions", "packs.segmento_b.policies", False),
        ("packs.segmento_b.policies", "packs.segmento_a.actions", False),
        ("connectors.primeiro.client", "contracts.model", True),
        ("packs.segmento_a.actions", "contracts.model", True),
        ("connectors.primeiro.tests.test_contract", "connectors._testing.replay", True),
        ("packs.segmento_a.tests.test_contract", "connectors._testing.replay", True),
        ("connectors.primeiro.client", "connectors._testing.replay", False),
        ("packs.segmento_a.actions", "connectors._testing.replay", False),
        ("bootstrap.wiring", "connectors._testing.replay", False),
        ("bootstrap.wiring", "contracts.fakes.canal", False),
        ("connectors.primeiro.client", "contracts.fakes.canal", False),
        ("connectors.primeiro.tests.test_contract", "contracts.fakes.canal", True),
        ("connectors.primeiro.client", "connectors.primeiro.tests.test_contract", False),
        ("connectors.primeiro.tests.test_contract", "connectors.segundo.client", False),
        ("packs.segmento_a.tests.test_contract", "packs.segmento_b.policies", False),
        ("packs.segmento_a.actions", "connectors.primeiro.client", False),
        ("core.turn", "connectors.primeiro.client", False),
        ("core.kernel.servicos", "core.recursos.api", True),
        ("core.base.api", "core.kernel.api", False),
        # `base` é a camada de baixo: as de cima importam e `base` não sobe (ADR-78).
        ("core.kernel.servicos", "core.base.api", True),
        ("core.efeitos.infra", "core.base.api", True),
        ("core.observabilidade.api", "core.base.api", True),
        ("core.conversas.servicos", "core.base.api", True),
        ("core.base.dominio", "core.observabilidade.api", False),
        ("core.base.dominio", "core.conversas.api", False),
        ("core.catalogo.servicos", "core.recursos.api", True),
        ("core.agente.servicos", "contracts.consultas", True),
        ("core.agente.servicos", "core.observabilidade.api", True),
        ("core.agente.servicos", "core.catalogo.api", False),
        ("core.agente.tools", "core.conhecimento.api", False),
        ("core.agente.tools", "core.recursos.api", False),
        ("core.agente.tools", "core.kernel.api", False),
        ("core.agente.servicos", "core.pagamentos.api", False),
        ("core.agente.tools", "core.efeitos.api", False),
        ("core.agente.tools", "core.envio.api", False),
        ("core.recursos.servicos", "core.catalogo.api", False),
        ("core.catalogo.servicos", "core.envio.api", False),
        ("core.entrada.servicos", "controle.rotas", False),
        ("controle.rotas", "core.entrada.api", False),
        ("controle.rotas", "contracts.rotas", True),
        ("core.efeitos.infra", "core.envio.api", False),
        ("connectors._testing.replay", "connectors.primeiro.client", False),
    ],
)
def test_lint_aplica_fronteiras_reais(
    projeto_temporario: Path, origem: str, destino: str, permitido: bool
) -> None:
    escrever_modulo(projeto_temporario, destino, "")
    escrever_modulo(projeto_temporario, origem, f"import {destino}\n")
    resultado = executar(
        projeto_temporario,
        "-c",
        "from importlinter.cli import lint_imports_command; lint_imports_command()",
        "--no-cache",
        "--no-logo",
    )
    assert resultado.returncode == (0 if permitido else 1), resultado.stdout + resultado.stderr
    assert ("0 broken" if permitido else "BROKEN") in resultado.stdout


def test_lint_recusa_acoplamento_indireto_entre_conectores(projeto_temporario: Path) -> None:
    escrever_modulo(projeto_temporario, "connectors.primeiro.client", "import contracts.ponte\n")
    escrever_modulo(projeto_temporario, "contracts.ponte", "import connectors.segundo.client\n")
    escrever_modulo(projeto_temporario, "connectors.segundo.client", "")
    resultado = executar(
        projeto_temporario,
        "-c",
        "from importlinter.cli import lint_imports_command; lint_imports_command()",
        "--no-cache",
        "--no-logo",
    )
    assert resultado.returncode == 1, resultado.stdout + resultado.stderr
    assert "conectores independentes entre si BROKEN" in resultado.stdout


def test_porta_de_consulta_separa_agente_da_fachada_com_comandos(
    projeto_temporario: Path,
) -> None:
    escrever_modulo(
        projeto_temporario,
        "contracts.consultas",
        "from typing import Protocol\n"
        "class ConsultaCatalogo(Protocol):\n"
        "    def listar_ids(self) -> list[str]: ...\n",
    )
    escrever_modulo(
        projeto_temporario,
        "core.agente.tools",
        "from contracts.consultas import ConsultaCatalogo\n",
    )
    escrever_modulo(projeto_temporario, "core.catalogo.api", "import core.recursos.api\n")
    escrever_modulo(projeto_temporario, "core.recursos.api", "import core.efeitos.api\n")
    escrever_modulo(
        projeto_temporario,
        "bootstrap.wiring",
        "import core.agente.tools\nimport core.catalogo.api\n",
    )
    argumentos = (
        "-c",
        "from importlinter.cli import lint_imports_command; lint_imports_command()",
        "--no-cache",
        "--no-logo",
    )
    isolado = executar(projeto_temporario, *argumentos)
    assert isolado.returncode == 0, isolado.stdout + isolado.stderr

    # Expor a fachada concreta à tool recria o caminho transitivo até a outbox.
    escrever_modulo(projeto_temporario, "core.agente.tools", "import core.catalogo.api\n")
    misturado = executar(projeto_temporario, *argumentos)
    assert misturado.returncode == 1, misturado.stdout + misturado.stderr
    assert "agente consulta por portas, sem fachadas de negócio (ADR-88) BROKEN" in misturado.stdout


def dependencias_proibidas_de_contracts(raiz: Path) -> list[str]:
    permitidas = sys.stdlib_module_names | {"contracts", "pydantic"}
    achados = []
    for arquivo in sorted((raiz / "contracts").rglob("*.py")):
        if "tests" in arquivo.relative_to(raiz / "contracts").parts:
            continue
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))
        for no in ast.walk(arvore):
            if isinstance(no, ast.Import):
                modulos = [alias.name for alias in no.names]
            elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
                modulos = [no.module]
            else:
                continue
            for modulo in modulos:
                if modulo.split(".", 1)[0] not in permitidas:
                    relativo = arquivo.relative_to(raiz).as_posix()
                    achados.append(f"{relativo}:{no.lineno}: {modulo}")
    return achados


def test_contracts_so_importa_biblioteca_padrao_e_pydantic() -> None:
    achados = dependencias_proibidas_de_contracts(RAIZ)
    assert not achados, "Dependências proibidas de contracts:\n" + "\n".join(achados)


@pytest.mark.parametrize(
    ("codigo", "proibidas"),
    [
        ("import pathlib\nfrom datetime import datetime\nfrom pydantic import BaseModel\n", []),
        ("from pydantic.fields import FieldInfo\n", []),
        ("from . import model\nfrom contracts.model import Modelo\n", []),
        ("import yaml\n", ["yaml"]),
        ("from dependencia_nova.client import Client\n", ["dependencia_nova.client"]),
        ("def executar():\n    import yaml as provider\n", ["yaml"]),
        ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import yaml\n", ["yaml"]),
    ],
)
def test_whitelist_de_contracts_nao_libera_dependencias_novas(
    projeto_temporario: Path, codigo: str, proibidas: list[str]
) -> None:
    escrever_modulo(projeto_temporario, "contracts.model", codigo)
    achados = dependencias_proibidas_de_contracts(projeto_temporario)
    assert [achado.rsplit(": ", 1)[1] for achado in achados] == proibidas


def test_whitelist_de_contracts_permite_dependencias_de_teste(projeto_temporario: Path) -> None:
    escrever_modulo(projeto_temporario, "contracts.tests.test_model", "import pytest\n")
    assert dependencias_proibidas_de_contracts(projeto_temporario) == []


def pacotes_invisiveis_ao_lint(raiz: Path) -> list[str]:
    config = tomllib.loads((raiz / "pyproject.toml").read_text(encoding="utf-8"))
    sem_init = set()
    for pacote in config["tool"]["importlinter"]["root_packages"]:
        for arquivo in (raiz / pacote).rglob("*.py"):
            for pasta in arquivo.parents:
                if pasta == raiz:
                    break
                if not (pasta / "__init__.py").is_file():
                    sem_init.add(pasta.relative_to(raiz).as_posix())
    return sorted(sem_init)


def test_subpacotes_python_sao_visiveis_ao_lint() -> None:
    achados = pacotes_invisiveis_ao_lint(RAIZ)
    assert not achados, "Subpacotes sem __init__.py, invisíveis ao lint:\n" + "\n".join(achados)


def test_pasta_sem_init_nao_passa_silenciosamente_pelas_fronteiras(
    projeto_temporario: Path,
) -> None:
    escrever_modulo(
        projeto_temporario, "connectors.primeiro.tests.test_contract", "import contracts\n"
    )
    assert pacotes_invisiveis_ao_lint(projeto_temporario) == []
    (projeto_temporario / "connectors/primeiro/tests/__init__.py").unlink()
    assert pacotes_invisiveis_ao_lint(projeto_temporario) == ["connectors/primeiro/tests"]
