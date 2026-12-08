"""Documentação viva: os docs precisam acompanhar o estado do código (ver docs/MAPA.md)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import check_docs  # noqa: E402


def test_mapa_bate_com_o_codigo() -> None:
    assert check_docs.verificar_mapa() == []


def test_pastas_com_regras_tem_agents_md() -> None:
    assert check_docs.verificar_agents() == []


def test_adrs_citadas_existem_e_sao_sequenciais() -> None:
    assert check_docs.verificar_adrs() == []


def test_links_relativos_existem() -> None:
    assert check_docs.verificar_links() == []


@pytest.mark.parametrize(
    ("arquivos", "excecao", "falha"),
    [
        (["core/kernel.py"], False, True),
        (["core/kernel.py", "docs/MAPA.md"], False, False),
        (["connectors/mercadopago/client.py", "connectors/mercadopago/README.md"], False, False),
        (["core/kernel.py"], True, False),
        (["tests/test_x.py"], False, False),
        (["docs/plano.md"], False, False),
        (["contracts/payment.py", "docs/MAPA.md"], False, True),
        (["contracts/payment.py", "contracts/CHANGELOG.md"], False, False),
    ],
)
def test_regra_de_pr(
    arquivos: list[str], excecao: bool, falha: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCS_EXCEPTION", "1" if excecao else "0")
    assert bool(check_docs.verificar_pr(arquivos)) is falha
