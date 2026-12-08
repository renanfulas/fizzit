"""Constrói um wheel real sem rede e inspeciona conteúdo e metadados."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from email.parser import Parser
from pathlib import Path, PurePosixPath

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def copiar_fontes(raiz: Path, destino: Path) -> None:
    inventario = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=raiz,
        check=True,
        capture_output=True,
    )
    for item in set(inventario.stdout.split(b"\0")) - {b""}:
        relativo = Path(item.decode("utf-8"))
        origem = raiz / relativo
        if origem.is_file():
            alvo = destino / relativo
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origem, alvo)


def escrever(raiz: Path, relativo: str, texto: str = "") -> None:
    alvo = raiz / relativo
    alvo.parent.mkdir(parents=True, exist_ok=True)
    alvo.write_text(texto, encoding="utf-8")


@pytest.fixture(scope="module")
def wheel_inspecionado(tmp_path_factory: pytest.TempPathFactory) -> Path:
    projeto = tmp_path_factory.mktemp("distribuicao")
    copiar_fontes(RAIZ, projeto)

    # As provas vivem só na cópia temporária: nenhuma é um novo módulo do produto.
    for pacote in ("contracts", "core", "bootstrap", "cli", "connectors", "packs", "learning"):
        escrever(projeto, f"{pacote}/tests/__init__.py")
        escrever(projeto, f"{pacote}/tests/test_prova.py", "raise RuntimeError('nao distribuir')\n")
    for pacote in ("connectors/prova", "packs/prova"):
        escrever(projeto, f"{pacote}/__init__.py")
        escrever(projeto, f"{pacote}/runtime.py", "VALOR = 'recurso legitimo'\n")
        escrever(projeto, f"{pacote}/runtime.pyi", "VALOR: str\n")
        escrever(projeto, f"{pacote}/py.typed")
        escrever(projeto, f"{pacote}/tests/__init__.py")
        escrever(projeto, f"{pacote}/tests/test_prova.py", "raise RuntimeError('nao distribuir')\n")
        escrever(projeto, f"{pacote}/.env.production", "CHAVE=valor-ficticio\n")
        escrever(projeto, f"{pacote}/AGENTS.md", "Regras locais de desenvolvimento.\n")
        escrever(projeto, f"{pacote}/__pycache__/modulo.pyc", "cache ficticio\n")
    escrever(projeto, "connectors_backup/__init__.py")
    escrever(projeto, "connectors_backup/lixo.py")
    escrever(projeto, "contracts/fakes/prova.py", "VALOR = 'fake publico'\n")
    escrever(projeto, "contracts/examples/prova.py", "VALOR = 'exemplo publico'\n")
    escrever(projeto, "connectors/_testing/prova.py", "VALOR = 'kit publico'\n")

    ambiente = os.environ.copy()
    ambiente["PYTHONUTF8"] = "1"
    ambiente.pop("PYTHONPATH", None)
    resultado = subprocess.run(
        [
            sys.executable,
            "-c",
            "from setuptools.build_meta import build_wheel; build_wheel('artifacts')",
        ],
        cwd=projeto,
        env=ambiente,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    wheels = list((projeto / "artifacts").glob("*.whl"))
    assert len(wheels) == 1
    return wheels[0]


def test_wheel_nao_distribui_testes_cache_ou_arquivos_locais(wheel_inspecionado: Path) -> None:
    with zipfile.ZipFile(wheel_inspecionado) as wheel:
        nomes = wheel.namelist()
    proibidos = [
        nome
        for nome in nomes
        if "tests" in PurePosixPath(nome).parts
        or "__pycache__" in PurePosixPath(nome).parts
        or PurePosixPath(nome).name.startswith((".env", "test_"))
        or PurePosixPath(nome).name == "AGENTS.md"
        or nome.startswith("connectors_backup/")
    ]
    assert proibidos == [], "Material de desenvolvimento no wheel: " + ", ".join(proibidos)


def test_wheel_preserva_runtime_e_kit_de_contrato(wheel_inspecionado: Path) -> None:
    with zipfile.ZipFile(wheel_inspecionado) as wheel:
        nomes = set(wheel.namelist())
    esperados = {
        "cli/main.py",
        "connectors/prova/runtime.py",
        "packs/prova/runtime.py",
        "connectors/prova/runtime.pyi",
        "connectors/prova/py.typed",
        "packs/prova/runtime.pyi",
        "packs/prova/py.typed",
        "contracts/fakes/prova.py",
        "contracts/examples/prova.py",
        "connectors/_testing/prova.py",
    }
    assert esperados <= nomes


def test_wheel_tem_descricao_licenca_e_comando(wheel_inspecionado: Path) -> None:
    with zipfile.ZipFile(wheel_inspecionado) as wheel:
        nomes = wheel.namelist()
        nome_metadata = next(nome for nome in nomes if nome.endswith(".dist-info/METADATA"))
        texto = wheel.read(nome_metadata).decode("utf-8")
        metadata = Parser().parsestr(texto)
        assert metadata["Name"] == "fizzit"
        assert metadata["Requires-Python"] == ">=3.12"
        assert metadata["Description-Content-Type"] == "text/markdown"
        assert "# Fizzit" in texto
        assert "Development Status :: 2 - Pre-Alpha" in metadata.get_all("Classifier", [])
        assert any(
            nome.endswith((".dist-info/LICENSE", ".dist-info/licenses/LICENSE")) for nome in nomes
        )
        entry_point = next(nome for nome in nomes if nome.endswith(".dist-info/entry_points.txt"))
        assert "fizzit = cli.main:main" in wheel.read(entry_point).decode("utf-8")
