"""O que uma configuração aceita e como ela identifica modelo, prompt, pack e política."""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import PackFalso
from contracts.ferramentas import FERRAMENTAS
from core.configuracao.api import ConfiguracaoDoCopiloto, fixar_ferramentas, fixar_pack
from core.configuracao.dominio import modelos
from core.configuracao.dominio.modelos import versoes_de
from core.configuracao.tests.apoio import configuracao_ficticia

CARTAO = "4111111111111111"  # número de teste publicado


@pytest.mark.parametrize(
    "modelo",
    [
        "modelo-ficticio-2026-01-01",
        "modelo-ficticio-20260101",
        "fornecedor.modelo-20260101-v1:0",
        "claude-haiku-4-5-20251001",
    ],
)
def test_versao_com_data_e_aceita(modelo: str) -> None:
    assert configuracao_ficticia(modelo=modelo).modelo == modelo


@pytest.mark.parametrize(
    "modelo", ["claude-opus-4-6", "claude-sonnet-5", "claude-sonnet-5-6", "claude-haiku-5-5"]
)
def test_claude_sem_data_so_vale_no_provedor_dela(modelo: str) -> None:
    """Da geração 4.6 em diante o id é a versão, mas só quem o emite garante isso (ADR-126)."""
    assert configuracao_ficticia(modelo=modelo, provedor="anthropic").modelo == modelo
    with pytest.raises(ValidationError, match="modelo sem data"):
        configuracao_ficticia(modelo=modelo, provedor="intermediario")


@pytest.mark.parametrize(
    "modelo",
    [
        "modelo-ficticio",
        "modelo-ficticio-latest",
        "modelo-ficticio-20260101-latest",
        "modelo-ficticio-latest-20260101",
        "modelo-ficticio-20260101:latest",
        "modelo-ficticio-20260101-LATEST",
        "claude-latest-5",
        "modelo-4-5",
        "modelo-5-6",  # o formato sem data só vale para a Claude
        "modelo-2026-13-01",
        "modelo-2026-0101",
        "modelo-202601011",
        # Apelidos das gerações anteriores à 4.6.
        "claude-haiku-4-5",
        "claude-sonnet-4-5",
        "claude-opus-4-1",
        "claude-sonnet-4-0",
        "claude-3-7-sonnet-latest",
        "claude-sonnet-5-6-latest",
        "claude-haiku",
    ],
)
def test_apelido_e_recusado(modelo: str) -> None:
    with pytest.raises(ValidationError, match="modelo sem versão fixa|day is out|month must"):
        configuracao_ficticia(modelo=modelo, provedor="anthropic")


def test_todo_comportamento_e_a_retencao_sao_obrigatorios() -> None:
    campos = configuracao_ficticia().model_dump()
    for nome in campos.keys() - {"esquema"}:
        with pytest.raises(ValidationError):
            ConfiguracaoDoCopiloto.model_validate({k: v for k, v in campos.items() if k != nome})


@pytest.mark.parametrize(
    "mudanca",
    [
        {"instrucoes": f"Use {CARTAO}"},
        {"informacoes": (HORARIO_FICTICIO.model_copy(update={"texto": f"Pix {CARTAO}"}),)},
        {"informacoes": (HORARIO_FICTICIO, HORARIO_FICTICIO)},
        {"retencao_da_decisao_em_dias": 0},
    ],
    ids=["cartao-no-prompt", "cartao-na-politica", "assunto-repetido", "sem-retencao"],
)
def test_conteudo_invalido_e_recusado_sem_repetir_o_valor(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        configuracao_ficticia(**mudanca)
    assert CARTAO not in str(erro.value)


def test_prompt_e_politica_tem_identificador_proprio() -> None:
    base = versoes_de(configuracao_ficticia())
    outro_prompt = versoes_de(configuracao_ficticia(instrucoes="Outra regra."))
    outra_politica = versoes_de(configuracao_ficticia(informacoes=()))
    assert base == versoes_de(configuracao_ficticia())
    assert outro_prompt.prompt != base.prompt and outro_prompt.politica == base.politica
    assert outra_politica.politica != base.politica and outra_politica.prompt == base.prompt


def test_identificadores_nunca_tem_forma_de_telefone() -> None:
    """Os fatos de medição (C1.4) recusam versão com dez dígitos seguidos."""
    for n in range(500):
        versoes = versoes_de(configuracao_ficticia(instrucoes=f"Regra {n}."))
        assert re.fullmatch(r"prompt-[a-p]{24}", versoes.prompt)
        assert re.fullmatch(r"politica-[a-p]{24}", versoes.politica)


def test_resumo_do_pack_acusa_manifesto_mudado_na_mesma_versao() -> None:
    manifesto = PackFalso().manifesto
    mudado = manifesto.model_copy(update={"instrucoes": "Atenda com frases longas."})
    assert fixar_pack(manifesto) == fixar_pack(PackFalso().manifesto)
    assert fixar_pack(mudado).versao == manifesto.versao
    assert fixar_pack(mudado) != fixar_pack(manifesto)


def test_mudar_uma_tool_ou_o_schema_da_proposta_muda_o_identificador(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifesto = PackFalso().manifesto
    antes, base = fixar_ferramentas(manifesto), versoes_de(configuracao_ficticia())
    menos = manifesto.model_copy(update={"intencoes": manifesto.intencoes[:1]})
    assert fixar_ferramentas(menos) != antes
    mudada = FERRAMENTAS[0].model_copy(update={"descricao": "Outra descrição."})
    monkeypatch.setattr(modelos, "FERRAMENTAS", (mudada, *FERRAMENTAS[1:]))
    assert fixar_ferramentas(manifesto) != antes
    assert versoes_de(configuracao_ficticia()).prompt != base.prompt
