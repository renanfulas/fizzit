"""O título do PR cita a tarefa (scripts/check_pr_titulo.py).

É esse ID que liga o PR à tarefa para `contexto.py --situacao --github`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import check_pr_titulo  # noqa: E402

CONHECIDOS = {"C0.4a", "C0.13", "C0.6", "C0.17", "R1", "X0.1", "X0.3b", "D3"}


@pytest.mark.parametrize(
    "titulo",
    [
        "Cria o schema com RLS (C0.4a)",
        "Define a camada de dados (C0.13)",
        "Integra a onda 1 (C0.13, C0.4a, R1)",
        "Conclui o spike (X0.1).",
        "Explicita gate de conclusão de X0.3b (X0.3b)",
        "Registra a conclusão de C0.6 e C0.17 (C0.6, C0.17)",
        "Fecha pendências da #88 (C0.6)",
        "Escreve os evals da fase (D3)",
    ],
)
def test_titulo_com_id_conhecido_passa(titulo: str) -> None:
    assert check_pr_titulo.verificar_titulo(titulo, set(), CONHECIDOS) is None


@pytest.mark.parametrize(
    ("titulo", "trecho"),
    [
        ("Fecha limites do saneamento", "precisa citar o ID"),
        ("Implementa a ADR-100 (#67, A1 do #69)", "precisa citar o ID"),
        ("Cria o schema (C0.4)", "não é tarefa conhecida"),  # C0.4 não casa com C0.4a
        ("Cria o schema (C0.4ab)", "não é tarefa conhecida"),
        ("Corrige a prioridade (P2)", "não é tarefa conhecida"),
        ("Corrige [C0.4a] fora de parênteses", "entre parênteses"),
        ("Fecha itens (sem-tarefa-x)", "precisa citar o ID"),  # isenção só como palavra inteira
        ("C0.13: define a camada de dados", "entre parênteses"),  # ID fora de parênteses
        ("Registra a conclusão de C0.6", "entre parênteses"),
        ("Saneamento sem-tarefa", "entre parênteses"),
    ],
)
def test_titulo_sem_id_conhecido_reprova(titulo: str, trecho: str) -> None:
    erro = check_pr_titulo.verificar_titulo(titulo, set(), CONHECIDOS)
    assert erro is not None
    assert trecho in erro


def test_rotulo_sem_tarefa_isenta() -> None:
    assert check_pr_titulo.verificar_titulo("Saneamento", {"sem-tarefa"}, CONHECIDOS) is None


@pytest.mark.parametrize(
    "titulo",
    ["Sincroniza gates da entrada (sem-tarefa)", "Registra a ADR-98 (M7, Sem-Tarefa)"],
)
def test_sem_tarefa_no_titulo_isenta(titulo: str) -> None:
    assert check_pr_titulo.verificar_titulo(titulo, set(), CONHECIDOS) is None


def test_ids_conhecidos_incluem_cartoes_registro_e_planos() -> None:
    conhecidos = check_pr_titulo.ids_conhecidos()
    # cartões, registro de estado e tabelas de plano (C1.1 só existe em plano-f1-corda.md)
    assert {"C0.4a", "X0.4", "C0.16", "P0.1", "R3", "C1.1", "X0.3b"} <= conhecidos
