"""Confere os vetores comuns de saneamento da ADR-106 no cassete HTTP."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from connectors._testing import CasseteHTTP, sanitizar
from contracts.examples.saneamento import CASOS, INTACTOS, CasoDeSaneamento


def _sanear_texto_no_cassete(texto: str) -> str:
    resultado = sanitizar({"text": texto})["text"]
    assert isinstance(resultado, str)
    return resultado


@pytest.mark.parametrize("caso", CASOS, ids=[caso.nome for caso in CASOS])
def test_casos_compartilhados_redigem_sensiveis_e_preservam_contexto(
    caso: CasoDeSaneamento,
) -> None:
    resultado = _sanear_texto_no_cassete(caso.entrada)

    for sensivel in caso.sensiveis:
        assert sensivel.valor not in resultado, (caso.nome, sensivel.categoria)
    for preservado in caso.preservados:
        assert preservado in resultado, (caso.nome, preservado)


@pytest.mark.parametrize("texto", INTACTOS)
def test_textos_intactos_compartilhados_nao_sao_alterados(texto: str) -> None:
    assert _sanear_texto_no_cassete(texto) == texto


@pytest.mark.parametrize("caso", CASOS, ids=[caso.nome for caso in CASOS])
def test_casos_compartilhados_nao_sobrevivem_ao_cassete_serializado(
    caso: CasoDeSaneamento, tmp_path: Path
) -> None:
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="saneamento-compartilhado",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": caso.entrada},
        status=200,
        cabecalhos={},
        corpo_resposta={"text": caso.entrada},
    )
    caminho = tmp_path / f"{caso.nome}.json"
    cassete.salvar(caminho)

    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    textos = " ".join(_textos(serializado))
    for sensivel in caso.sensiveis:
        assert sensivel.valor not in textos, (caso.nome, sensivel.categoria)
    for preservado in caso.preservados:
        assert preservado in textos, (caso.nome, preservado)


def _textos(valor: object) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, dict):
        return [texto for item in valor.values() for texto in _textos(item)]
    if isinstance(valor, list):
        return [texto for item in valor for texto in _textos(item)]
    return []


def test_erro_de_pan_estruturado_nao_eco_a_entrada_compartilhada() -> None:
    caso = next(c for c in CASOS if c.nome == "cartao-de-teste-agrupado")
    pan = next(s.valor for s in caso.sensiveis if s.categoria == "cartao")

    with pytest.raises(ValueError) as erro:
        sanitizar({"number": pan})

    assert pan not in str(erro.value)


@pytest.mark.parametrize(
    "tipo",
    ["PRIVATE KEY", "RSA PRIVATE KEY", "ENCRYPTED PRIVATE KEY"],
)
def test_bloco_pem_completo_redige_cabecalho_corpo_e_rodape(tipo: str) -> None:
    entrada = f"antes -----BEGIN {tipo}-----\nCORPOBASE64FICTICIO\n-----END {tipo}----- depois"

    resultado = _sanear_texto_no_cassete(entrada)

    assert resultado == "antes <redigido> depois"
    assert "CORPOBASE64FICTICIO" not in resultado


def test_bloco_pem_truncado_redige_tudo_apos_o_cabecalho() -> None:
    rotulo = ("PRIVATE", "KEY")
    tipo = " ".join(rotulo)
    entrada = f"antes -----BEGIN {tipo}-----\nCORPOFICTICIO e texto ambíguo"

    resultado = _sanear_texto_no_cassete(entrada)

    assert resultado == "antes <redigido>"
    assert "CORPOFICTICIO" not in resultado
