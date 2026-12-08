"""O código de produção do core usa só a API do OpenTelemetry, nunca SDK nem exportador (ADR-85).

Fora de `core/observabilidade/`, o core não importa `opentelemetry` de forma nenhuma: instrumenta só
pela `api` do módulo, que aplica a lista de permissão de atributos.

O import-linter não aceita subpacote de pacote externo em contrato `forbidden` (e `opentelemetry` é
um pacote de namespace único para API, SDK e exportadores), por isso a regra vive aqui.
"""

from __future__ import annotations

import ast
from pathlib import Path

RAIZ_CORE = Path(__file__).resolve().parents[2]
PROIBIDOS = ("opentelemetry.sdk", "opentelemetry.exporter")
MODULO_DONO = Path("observabilidade")


def _arquivos_de_producao() -> list[Path]:
    return [
        arquivo
        for arquivo in sorted(RAIZ_CORE.rglob("*.py"))
        if "tests" not in arquivo.relative_to(RAIZ_CORE).parts
    ]


def _e_opentelemetry(modulo: str) -> bool:
    return modulo == "opentelemetry" or modulo.startswith("opentelemetry.")


def _modulos_importados(arquivo: Path) -> set[str]:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))
    nomes: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
            nomes.add(no.module)
            nomes.update(f"{no.module}.{alias.name}" for alias in no.names)
    return nomes


def test_core_de_producao_nao_importa_sdk_nem_exportador() -> None:
    violacoes = []
    for arquivo in _arquivos_de_producao():
        for modulo in _modulos_importados(arquivo):
            if modulo.startswith(PROIBIDOS):
                violacoes.append(f"{arquivo.relative_to(RAIZ_CORE)}: {modulo}")
    assert violacoes == []


def test_so_o_modulo_observabilidade_importa_opentelemetry() -> None:
    violacoes = []
    for arquivo in _arquivos_de_producao():
        relativo = arquivo.relative_to(RAIZ_CORE)
        if relativo.parts[0] == MODULO_DONO.name:
            continue
        for modulo in _modulos_importados(arquivo):
            if _e_opentelemetry(modulo):
                violacoes.append(f"{relativo}: {modulo}")
    assert violacoes == []


def test_o_detector_acha_import_proibido(tmp_path: Path) -> None:
    arquivo = tmp_path / "x.py"
    arquivo.write_text(
        "from opentelemetry.sdk.trace import TracerProvider\nimport opentelemetry.exporter\n",
        encoding="utf-8",
    )
    assert {"opentelemetry.sdk.trace", "opentelemetry.exporter"} <= _modulos_importados(arquivo)


def test_o_detector_acha_qualquer_import_de_opentelemetry(tmp_path: Path) -> None:
    arquivo = tmp_path / "x.py"
    arquivo.write_text(
        "import opentelemetry\nfrom opentelemetry import trace\nimport opentelemetry_extra\n",
        encoding="utf-8",
    )
    achados = {m for m in _modulos_importados(arquivo) if _e_opentelemetry(m)}
    assert achados == {"opentelemetry", "opentelemetry.trace"}
