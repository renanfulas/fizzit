"""O core não conhece segmento: nomes de pack não podem aparecer em core/."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
# Nomes de segmento já planejados; os packs que existirem em packs/ entram automaticamente.
SEGMENTOS_PLANEJADOS = {"restaurante", "clinica", "hotel"}


def normalizar(texto: str) -> str:
    sem_acentos = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(caractere)
    )
    # Identificadores em snake_case e CamelCase também expõem vocabulário de segmento.
    separado = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", sem_acentos)
    return separado.replace("_", " ").casefold()


def nomes_de_pack(raiz: Path = RAIZ) -> set[str]:
    existentes = {
        p.name
        for p in (raiz / "packs").iterdir()
        if p.is_dir() and not p.name.startswith(("_", "."))
    }
    return {normalizar(nome) for nome in SEGMENTOS_PLANEJADOS | existentes}


def ocorrencias_de_pack_no_core(raiz: Path = RAIZ) -> list[str]:
    nomes = "|".join(re.escape(nome) for nome in sorted(nomes_de_pack(raiz)))
    padrao = re.compile(r"\b(" + nomes + r")\w*\b")
    return [
        f"{arquivo.relative_to(raiz).as_posix()}:{numero}"
        for arquivo in (raiz / "core").rglob("*.py")
        for numero, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), start=1)
        if padrao.search(normalizar(linha))
    ]


def test_core_nao_cita_pack() -> None:
    ocorrencias = ocorrencias_de_pack_no_core()
    assert ocorrencias == [], "nome de pack no core: " + ", ".join(ocorrencias)


@pytest.mark.parametrize(
    "segmento",
    ["clinica", "clínica", "CLÍNICA", "cli\u0301nica", "cliente_clinica", "ClienteClinica"],
)
def test_segmento_com_acento_e_em_identificador_nao_escapa(
    tmp_path: Path, segmento: str
) -> None:
    (tmp_path / "packs").mkdir()
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "politica.py").write_text(
        f'POLITICA = "{segmento}"\n', encoding="utf-8"
    )
    assert ocorrencias_de_pack_no_core(tmp_path) == ["core/politica.py:1"]


def test_nome_de_pack_novo_tambem_e_normalizado(tmp_path: Path) -> None:
    (tmp_path / "packs" / "oficina_mecânica").mkdir(parents=True)
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "politica.py").write_text(
        'POLITICA = "AcaoOficinaMecanica"\n', encoding="utf-8"
    )
    assert ocorrencias_de_pack_no_core(tmp_path) == ["core/politica.py:1"]


def test_vocabulario_neutro_continua_permitido(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "politica.py").write_text(
        'POLITICA = "catalogo local_de_estoque contexto contato"\n', encoding="utf-8"
    )
    assert ocorrencias_de_pack_no_core(tmp_path) == []
