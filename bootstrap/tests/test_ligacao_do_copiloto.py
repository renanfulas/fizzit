"""O `copiloto` do arquivo de contas (C1.9): o que liga, o que recusa e o que não mostra."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from bootstrap.atendimento import configuracao
from bootstrap.atendimento.configuracao import (
    ContaNoAtendimento,
    CopilotoDoCanal,
    SegredoAusente,
    ligar_copiloto,
)
from bootstrap.atendimento.notas import NotasParadasEmArquivo
from bootstrap.atendimento.servir import _pasta_das_notas_paradas
from bootstrap.tests.apoio import CONTA_A, Instalacao
from connectors.anthropic import MedidaDaChamada
from core.conversas.api import ProvedorLigado
from packs.restaurante import PackRestaurante

CHAVE = "chave-ficticia-do-modelo"
CAMPOS: dict[str, Any] = {
    "marca": str(uuid.UUID(int=1)),
    "loja": str(uuid.UUID(int=2)),
    "bot": str(uuid.UUID(int=3)),
    "pack": "restaurante",
    "provedor": "anthropic",
    "regiao": "global",
    "retencao_em_dias": 30,
    "chave_ref": "env:MODELO",
    "esforco": "low",
    "fracao_sem_sugestao": 0,
}


def test_conta_sem_o_bloco_segue_sem_copiloto() -> None:
    assert Instalacao(CONTA_A, "aaaa", 3000).configuracao().copiloto is None


def test_a_ligacao_leva_o_escopo_da_conta_e_o_destino_contratado() -> None:
    dados = Instalacao(CONTA_A, "aaaa", 3000).configuracao().model_dump(mode="json")
    conta = ContaNoAtendimento.model_validate({**dados, "copiloto": CAMPOS})
    assert conta.copiloto is not None
    ligacao = ligar_copiloto(conta.conta, conta.copiloto, {"MODELO": CHAVE})
    escopo = ligacao.escopo
    assert (escopo.tenant_id, escopo.marca.id, escopo.loja.id) == (
        CONTA_A,
        CAMPOS["marca"],
        CAMPOS["loja"],
    )
    assert ligacao.bot_id == uuid.UUID(int=3) and isinstance(ligacao.pack, PackRestaurante)
    assert ligacao.destino == ProvedorLigado("anthropic", "global", 30)
    assert CHAVE not in repr(ligacao) and CHAVE not in repr(ligacao.provedor)


def test_cada_chamada_ao_modelo_vai_ao_log_com_a_conta(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    opcoes: dict[str, Any] = {}
    monkeypatch.setattr(configuracao, "build_anthropic", lambda *_, **resto: opcoes.update(resto))
    ligar_copiloto(CONTA_A, CopilotoDoCanal.model_validate(CAMPOS), {"MODELO": CHAVE})
    with caplog.at_level(logging.INFO, "fizzit.atendimento"):
        opcoes["medir"](MedidaDaChamada("claude-sonnet-5-6", None, 0.5))
    assert f"chamada ao modelo: conta={CONTA_A} modelo=claude-sonnet-5-6" in caplog.text


def test_sem_a_chave_do_modelo_o_processo_nao_monta() -> None:
    with pytest.raises(SegredoAusente):
        ligar_copiloto(CONTA_A, CopilotoDoCanal.model_validate(CAMPOS), {})


@pytest.mark.parametrize(
    "mudanca",
    [
        {"pack": "outro"},
        {"provedor": "outro"},
        {"chave_ref": CHAVE},
        {"fracao_sem_sugestao": 1.5},
        {"fracao_sem_sugestao": True},  # viraria 1.0: ninguém receberia sugestão
        {"fracao_sem_sugestao": "0.5"},
        {"loja": "loja-0001"},
        {"modelo": "claude-sonnet-5-6"},  # modelo só vale publicado (ADR-64)
    ],
)
def test_configuracao_errada_e_recusada_sem_mostrar_o_valor(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        CopilotoDoCanal.model_validate({**CAMPOS, **mudanca})
    assert CHAVE not in str(erro.value)


def test_nenhum_campo_tem_valor_padrao() -> None:
    assert all(campo.is_required() for campo in CopilotoDoCanal.model_fields.values())


def test_pasta_das_notas_paradas_fica_ao_lado_do_cofre_e_precisa_existir(tmp_path: Path) -> None:
    pasta = _pasta_das_notas_paradas({"FIZZIT_COFRE_DEV": str(tmp_path / "cofre.json")})
    assert pasta == tmp_path / "cofre.json.notas-paradas"
    with pytest.raises(ValueError):
        NotasParadasEmArquivo(pasta)
