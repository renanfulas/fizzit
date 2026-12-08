"""Pacotes de contexto e cartões de tarefa (scripts/contexto.py).

O pacote é tudo o que um agente lê antes de trabalhar. Estes testes garantem que ele traz a parte
fixa primeiro, só decisões vigentes, as ampliações em uma linha, só as regras da pasta ligadas à
tarefa, e que cartão quebrado é recusado antes de chegar ao agente.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import contexto  # noqa: E402


def test_todos_os_cartoes_sao_validos_e_cabem_no_orcamento() -> None:
    assert contexto.verificar() == []


def test_parte_fixa_vem_antes_da_tarefa() -> None:
    pacote = contexto.montar(contexto.cartoes()["C0.4a"])
    fixa = pacote.index("## Parte fixa")
    assert fixa < pacote.index("## Cartão da tarefa") < pacote.index("## Decisões da tarefa")


def test_parte_fixa_e_identica_entre_tarefas() -> None:
    todos = contexto.cartoes()
    # O prefixo idêntico precisa começar no primeiro caractere para o cache de prompt funcionar.
    fixas = {contexto.montar(c).split("## Cartão da tarefa")[0] for c in todos.values()}
    assert len(fixas) == 1, "a parte fixa muda entre tarefas e perde o cache de prompt"


@pytest.mark.parametrize(("antiga", "vigente"), [("ADR-46", "ADR-54"), ("ADR-40", "ADR-52")])
def test_adr_substituida_vira_a_vigente(antiga: str, vigente: str) -> None:
    assert contexto.vigente(antiga, contexto.decisoes()) == vigente


def test_ampliacoes_entram_em_uma_linha() -> None:
    pacote = contexto.montar(contexto.cartoes()["C0.4a"])
    assert "- ADR-80:" in pacote
    assert "### ADR-80" not in pacote


def test_regras_da_pasta_so_as_ligadas_a_tarefa() -> None:
    pacote = contexto.montar(contexto.cartoes()["C0.4a"])
    assert "Transação (ADR-82)" in pacote
    assert "Tools do agente (ADR-86)" not in pacote


def test_spike_traz_as_perguntas_e_a_regra_de_decisao() -> None:
    pacote = contexto.montar(contexto.cartoes()["X0.1"])
    assert "Perguntas do spike X0.1" in pacote
    assert "Regra de decisão da ADR-01" in pacote


def cartao_minimo(**mudancas: Any) -> dict[str, Any]:
    dados: dict[str, Any] = {
        "id": "T0.1", "titulo": "teste", "onda": 1, "equipe": "claude", "agente": "dev-core",
        "modelo": "padrao", "risco": "normal", "depende_de": [], "guia": [],
        "prompt": "`dev-core` · C0.4a (primeiro schema com RLS)",
        "pode_editar": ["core/organizacao/"], "adrs": ["ADR-78"], "aceite": ["um teste"],
        "comandos": ["pytest"], "pare_se": ["algo"],
    }
    dados.update(mudancas)
    return dados


@pytest.mark.parametrize(
    ("mudancas", "trecho_do_erro"),
    [
        ({}, None),
        ({"adrs": ["ADR-999"]}, "ADR-999"),
        ({"pode_editar": ["connectors/whatsapp/"]}, "não pertence"),
        ({"modelo": "gigante"}, "modelo"),
        ({"risco": "alto", "aceite": []}, "risco alto"),
        ({"prompt": "prompt que não existe"}, "não é título"),
        ({"guia": ["Linha inexistente"]}, "linha do guia"),
        ({"depende_de": ["Z9.9"]}, "Z9.9"),
    ],
)
def test_cartao_quebrado_e_recusado(
    tmp_path: Path, mudancas: dict[str, Any], trecho_do_erro: str | None
) -> None:
    cartao = contexto.Cartao(cartao_minimo(**mudancas), tmp_path / "T0.1.yaml")
    erros = contexto.validar(cartao, contexto.cartoes(), contexto.decisoes())
    if trecho_do_erro is None:
        assert erros == []
    else:
        assert any(trecho_do_erro in erro for erro in erros), erros
