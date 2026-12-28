"""O `copiloto` do arquivo de contas (C1.9): o que liga, o que recusa e o que não mostra."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from bootstrap.atendimento import configuracao, saida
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
from connectors.openai import MedidaDaTranscricao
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
    # A exceção é o bloco inteiro: sem ele, o áudio vai ao atendente (ADR-136).
    opcionais = {n for n, c in CopilotoDoCanal.model_fields.items() if not c.is_required()}
    assert opcionais == {"transcricao"}


def test_pasta_das_notas_paradas_fica_ao_lado_do_cofre_e_precisa_existir(tmp_path: Path) -> None:
    pasta = _pasta_das_notas_paradas({"FIZZIT_COFRE_DEV": str(tmp_path / "cofre.json")})
    assert pasta == tmp_path / "cofre.json.notas-paradas"
    with pytest.raises(ValueError):
        NotasParadasEmArquivo(pasta)


TRANSCRICAO: dict[str, Any] = {
    "provedor": "openai",
    "modelo": "gpt-transcribe",
    "regiao": "global",
    "retencao_em_dias": 0,
    "chave_ref": "env:VOZ",
}


def _conta_com_voz() -> ContaNoAtendimento:
    dados = Instalacao(CONTA_A, "aaaa", 3000).configuracao().model_dump(mode="json")
    copiloto = {**CAMPOS, "transcricao": TRANSCRICAO}
    return ContaNoAtendimento.model_validate({**dados, "copiloto": copiloto})


def test_sem_o_bloco_de_transcricao_o_audio_segue_para_o_atendente() -> None:
    ligacao = ligar_copiloto(CONTA_A, CopilotoDoCanal.model_validate(CAMPOS), {"MODELO": CHAVE})
    assert ligacao.transcricao is None


def test_a_transcricao_usa_o_baixador_do_canal_e_a_chave_dela(
    caplog: pytest.LogCaptureFixture,
) -> None:
    conta = _conta_com_voz()
    assert conta.copiloto is not None
    baixador = Instalacao(CONTA_A, "aaaa", 3000).ligar().chatwoot.baixador
    ambiente = {"MODELO": CHAVE, "VOZ": "chave-de-voz-ficticia"}
    ligacao = ligar_copiloto(conta.conta, conta.copiloto, ambiente, baixador=baixador)
    assert ligacao.transcricao is not None
    assert ligacao.transcricao.baixador is baixador
    assert "chave-de-voz" not in repr(ligacao)
    assert "chave-de-voz" not in repr(ligacao.transcricao.transcritor)

    with pytest.raises(SegredoAusente):
        ligar_copiloto(conta.conta, conta.copiloto, {"MODELO": CHAVE}, baixador=baixador)
    with pytest.raises(ValueError, match="baixador"):
        ligar_copiloto(conta.conta, conta.copiloto, ambiente)

    with caplog.at_level(logging.INFO, "fizzit.atendimento"):
        saida.chamada_de_transcricao(
            CONTA_A, MedidaDaTranscricao("gpt-transcribe", None, 0.5, 2048, 4.0)
        )
    assert f"transcrição: conta={CONTA_A} modelo=gpt-transcribe resultado=ok" in caplog.text


@pytest.mark.parametrize(
    "mudanca",
    [
        {"modelo": "whisper-1"},
        {"provedor": "outro"},
        {"chave_ref": CHAVE},
        {"idioma": "portugues"},
        {"palavras": ["<torta>"]},
        {"regiao": "eu"},  # a voz iria para o endereço global
    ],
)
def test_transcricao_errada_e_recusada_na_carga(mudanca: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        CopilotoDoCanal.model_validate({**CAMPOS, "transcricao": {**TRANSCRICAO, **mudanca}})
    assert CHAVE not in str(erro.value)


@pytest.mark.parametrize("campo", ["provedor", "modelo", "regiao", "retencao_em_dias", "chave_ref"])
def test_transcricao_nao_tem_valor_padrao(campo: str) -> None:
    incompleta = {nome: valor for nome, valor in TRANSCRICAO.items() if nome != campo}
    with pytest.raises(ValidationError):
        CopilotoDoCanal.model_validate({**CAMPOS, "transcricao": incompleta})
