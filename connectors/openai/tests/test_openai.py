"""Conector de transcrição com respostas sintéticas: sem rede e sem chave de verdade."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from connectors.openai import (
    ConfiguracaoDaOpenAI,
    MedidaDaTranscricao,
    SegredosDaOpenAI,
    TranscritorOpenAI,
    build_openai,
)
from connectors.openai.client import MAX_RESPOSTA_BYTES, Pedido, Resposta
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.transcricao import (
    AUDIO_FICTICIO,
    TRANSCRICAO_FICTICIA,
    CenarioDoTranscritor,
    casos_do_transcritor,
)
from contracts.transcricao import CodigoDaFalhaDeTranscricao as Codigo
from contracts.transcricao import FalhaDeTranscricao

CHAVE = "chave-ficticia-de-teste"


def _json(status: int, dados: object) -> Resposta:
    return Resposta(status, json.dumps(dados).encode())


class Provedor:
    """Responde sempre o mesmo e guarda o que recebeu."""

    def __init__(self, resposta: Resposta | Exception) -> None:
        self.resposta = resposta
        self.pedidos: list[tuple[str, Pedido, float]] = []

    def __call__(self, chave: str, pedido: Pedido, prazo: float) -> Resposta:
        self.pedidos.append((chave, pedido, prazo))
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


def _transcritor(
    resposta: Resposta | Exception, medidas: list[MedidaDaTranscricao] | None = None, **config: Any
) -> tuple[TranscritorOpenAI, Provedor]:
    provedor = Provedor(resposta)
    transcritor = build_openai(
        ConfiguracaoDaOpenAI(modelo="gpt-transcribe", regiao="global", **config),
        SegredosDaOpenAI(chave_da_api=SecretStr(CHAVE)),
        enviar=provedor,
        medir=None if medidas is None else medidas.append,
    )
    return transcritor, provedor


_SEM_CREDITO = Codigo.CREDENCIAL_RECUSADA
_SUCESSO = _json(200, {"text": TRANSCRICAO_FICTICIA.texto})
_FALHAS: dict[Codigo, Resposta | Exception] = {
    Codigo.INDISPONIVEL: OSError("sem rede"),
    Codigo.PRAZO_ESGOTADO: TimeoutError(),
    Codigo.CREDENCIAL_RECUSADA: Resposta(401, b""),
    Codigo.PEDIDO_RECUSADO: _json(404, {"error": {"code": "model_not_found"}}),
    Codigo.ARQUIVO_INVALIDO: _json(400, {"error": {"param": "file", "code": "invalid_value"}}),
    Codigo.RESPOSTA_ILEGIVEL: Resposta(200, b"<html>"),
    Codigo.SEM_FALA: _json(200, {"text": "  "}),
}
CENARIO = CenarioDoTranscritor(
    com_fala=_transcritor(_SUCESSO)[0],
    falhas={codigo: _transcritor(resposta)[0] for codigo, resposta in _FALHAS.items()},
    recusa_ambigua=_transcritor(Resposta(400, b""))[0],
)


@pytest.mark.parametrize("caso", casos_do_transcritor(), ids=lambda c: c.nome)
def test_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(CENARIO))


def test_manda_o_formulario_que_o_provedor_espera() -> None:
    transcritor, provedor = _transcritor(_SUCESSO, palavras=("torta de morango", "paçoca"))
    transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=7.0)
    ((chave, pedido, prazo),) = provedor.pedidos
    assert chave == CHAVE
    assert prazo == 7.0
    assert pedido.campos == (
        ("model", "gpt-transcribe"),
        ("response_format", "json"),
        ("languages[]", "pt"),
        ("keywords[]", "torta de morango"),
        ("keywords[]", "paçoca"),
    )
    assert pedido.nome_do_arquivo == "audio.ogg"
    assert pedido.tipo_do_arquivo == "audio/ogg"
    assert pedido.conteudo == AUDIO_FICTICIO.conteudo


@pytest.mark.parametrize(
    ("resposta", "codigo"),
    [
        (_json(429, {"error": {"code": "insufficient_quota"}}), Codigo.CREDENCIAL_RECUSADA),
        *(
            (_json(429, {"error": {"type": "insufficient_quota", "code": causa}}), _SEM_CREDITO)
            for causa in ("credit_balance_exhausted", "um_codigo_novo")
        ),
        *(
            (_json(429, {"error": {"code": causa}}), _SEM_CREDITO)
            for causa in (
                "organization_spend_limit_exceeded",
                "project_spend_limit_exceeded",
                "api_key_spend_limit_exceeded",
                "organization_usage_limit_exceeded",
            )
        ),
        (_json(429, {"error": {"code": "slow_down", "type": ["lista"]}}), Codigo.INDISPONIVEL),
        (_json(429, {"error": {"code": "rate_limit_exceeded"}}), Codigo.INDISPONIVEL),
        (Resposta(429, b"nada"), Codigo.INDISPONIVEL),
        (Resposta(403, b""), Codigo.CREDENCIAL_RECUSADA),
        (Resposta(404, b""), Codigo.PEDIDO_RECUSADO),
        *(
            (_json(status, {"error": erro}), Codigo.PEDIDO_RECUSADO)
            for status, erro in (
                (400, {"param": "file", "code": "unsupported_format"}),
                (400, {"param": "file"}),
                (400, {"param": "language", "code": "invalid_value"}),
                (400, "texto no lugar do objeto"),
                (415, {"param": "file", "code": "invalid_value"}),
            )
        ),
        (Resposta(408, b""), Codigo.INDISPONIVEL),
        (Resposta(500, b""), Codigo.INDISPONIVEL),
        (Resposta(302, b""), Codigo.INDISPONIVEL),
        (_json(200, {"texto": "campo errado"}), Codigo.RESPOSTA_ILEGIVEL),
        (_json(200, ["lista"]), Codigo.RESPOSTA_ILEGIVEL),
        (_json(200, {"usage": {"seconds": 10**400}}), Codigo.RESPOSTA_ILEGIVEL),
        (_json(200, {"text": "a" * 20_001}), Codigo.RESPOSTA_ILEGIVEL),
        (Resposta(200, b"[" * 100_000), Codigo.RESPOSTA_ILEGIVEL),
        (Resposta(200, b" " * (MAX_RESPOSTA_BYTES + 1)), Codigo.RESPOSTA_ILEGIVEL),
    ],
)
def test_traduz_a_resposta_em_codigo(resposta: Resposta, codigo: Codigo) -> None:
    transcritor, _ = _transcritor(resposta)
    with pytest.raises(FalhaDeTranscricao) as erro:
        transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=1.0)
    assert erro.value.codigo is codigo
    assert erro.value.__context__ is None


@pytest.mark.parametrize("prazo", [0.0, -1.0, float("nan")])
def test_sem_prazo_nao_chama_o_provedor(prazo: float) -> None:
    transcritor, provedor = _transcritor(_SUCESSO)
    with pytest.raises(FalhaDeTranscricao) as erro:
        transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=prazo)
    assert erro.value.codigo is Codigo.PRAZO_ESGOTADO
    assert provedor.pedidos == []


def test_mede_sem_conteudo_e_defeito_na_medida_nao_custa_o_texto() -> None:
    medidas: list[MedidaDaTranscricao] = []
    corpo = {"text": "quero uma torta", "usage": {"type": "duration", "seconds": 4}}
    transcritor, _ = _transcritor(_json(200, corpo), medidas)
    transcritor.transcrever(AUDIO_FICTICIO, prazo_em_segundos=1.0)
    (medida,) = medidas
    assert medida.falha is None
    assert medida.segundos_de_audio == 4.0
    assert medida.bytes_do_audio == len(AUDIO_FICTICIO.conteudo)
    assert "torta" not in repr(medida)

    def quebrar(_: MedidaDaTranscricao) -> None:
        raise RuntimeError("medidor com defeito")

    com_defeito = build_openai(
        ConfiguracaoDaOpenAI(modelo="gpt-transcribe", regiao="global"),
        SegredosDaOpenAI(chave_da_api=SecretStr(CHAVE)),
        enviar=Provedor(_SUCESSO),
        medir=quebrar,
    )
    assert com_defeito.transcrever(AUDIO_FICTICIO, prazo_em_segundos=1.0) == TRANSCRICAO_FICTICIA


def test_configuracao_e_segredo_recusam_sem_repetir_o_valor() -> None:
    with pytest.raises(ValidationError):
        ConfiguracaoDaOpenAI()  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ConfiguracaoDaOpenAI(modelo="gpt-transcribe", regiao="global", palavras=("<torta>",))
    with pytest.raises(ValidationError) as erro:
        SegredosDaOpenAI(chave_da_api=SecretStr("com espaco-secreto"))
    assert "secreto" not in str(erro.value)
    with pytest.raises(ValidationError) as extra:
        SegredosDaOpenAI.model_validate({"chave_da_api": CHAVE, "valor-secreto": 1})
    assert "valor-secreto" not in str(extra.value)
