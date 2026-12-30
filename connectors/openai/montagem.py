"""Monta o transcritor de uma conta com a configuração e a chave dela (ADR-138)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.transcricao import (
    ArquivoDeAudio,
    CodigoDaFalhaDeTranscricao,
    FalhaDeTranscricao,
    FormatoDeAudio,
    Transcricao,
)

from .client import MAX_RESPOSTA_BYTES, Enviar, Pedido, Resposta, enviar_http

_TIPOS: dict[FormatoDeAudio, str] = {
    FormatoDeAudio.FLAC: "audio/flac",
    FormatoDeAudio.MP3: "audio/mpeg",
    FormatoDeAudio.MP4: "audio/mp4",
    FormatoDeAudio.M4A: "audio/mp4",
    FormatoDeAudio.OGG: "audio/ogg",
    FormatoDeAudio.WAV: "audio/wav",
    FormatoDeAudio.WEBM: "audio/webm",
}

# O provedor recusa o pedido inteiro se uma palavra tiver `<`, `>` ou quebra de linha.
_Palavra = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^<>\r\n]+$"),
]


# Causas de um 429 que esperar não resolve: conta sem crédito ou no teto de gasto.
_SEM_CREDITO = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    }
)

# `error.param` e `error.code` do áudio que o provedor não consegue ler. A documentação não os
# descreve; vêm de relatos no fórum do provedor (consulta em 2026-12-30), a confirmar no ensaio:
# https://community.openai.com/t/gpt-4o-transcribe-returns-audio-file-might-be-corrupted-or-unsupported/1148381
_ARQUIVO_RECUSADO = ("file", "invalid_value")


def _chave_valida(chave: SecretStr) -> SecretStr:
    valor = chave.get_secret_value()
    # Espaço ou quebra de linha não cabem no cabeçalho.
    if not valor or not all("!" <= c <= "~" for c in valor):
        raise ValueError("chave da API inválida")
    return chave


class ConfiguracaoDaOpenAI(BaseModel):
    """Configuração da conta, sem segredo.

    ``modelo`` e ``regiao`` não têm valor padrão: são escolha registrada de quem liga (ADR-138).
    Só há a região ``global``, porque o conector fala com um endereço só. ``palavras`` são
    nomes que o cliente costuma falar (itens do cardápio): ajudam o reconhecimento, não obrigam o
    texto.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    modelo: Literal["gpt-transcribe"]
    regiao: Literal["global"]
    idioma: Annotated[str, Field(pattern=r"^[a-z]{2}$")] = "pt"
    palavras: Annotated[tuple[_Palavra, ...], Field(max_length=100)] = ()


class SegredosDaOpenAI(SemEntradaNoErro, ModeloImutavel):
    """Chave da API, do cofre da conta (ADR-45). O erro de validação não traz o que foi recebido."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    chave_da_api: Annotated[SecretStr, AfterValidator(_chave_valida)]

    @model_validator(mode="before")
    @classmethod
    def _so_campos_conhecidos(cls, dados: object) -> object:
        # O erro de campo extra cita o nome dele, que pode ser o segredo no lugar errado.
        if isinstance(dados, Mapping) and not dados.keys() <= cls.model_fields.keys():
            raise ValueError("campo desconhecido na credencial")
        return dados


@dataclass(frozen=True, slots=True)
class MedidaDaTranscricao:
    """Tempo e tamanho de uma chamada à API. Sem conteúdo: pode ir a log.

    ``segundos_de_audio`` é o que o provedor cobrou, quando ele informa.
    """

    modelo: str
    falha: CodigoDaFalhaDeTranscricao | None
    segundos: float
    bytes_do_audio: int
    segundos_de_audio: float | None = None


Medir = Callable[[MedidaDaTranscricao], object]
"""Recebe a medida na thread da chamada, antes de ``transcrever`` devolver ou falhar."""


class TranscritorOpenAI:
    """``Transcritor`` v1 sobre a API de transcrição. Não guarda áudio nem texto."""

    def __init__(
        self,
        chave: SecretStr,
        configuracao: ConfiguracaoDaOpenAI,
        enviar: Enviar,
        medir: Medir | None,
    ) -> None:
        self._chave = chave
        self._configuracao = configuracao
        self._enviar = enviar
        self._medir = medir

    def __repr__(self) -> str:
        return "TranscritorOpenAI()"

    def transcrever(self, audio: ArquivoDeAudio, *, prazo_em_segundos: float) -> Transcricao:
        inicio = time.monotonic()
        resultado, cobrados = self._pedir(audio, prazo_em_segundos)
        if self._medir is not None:
            falha = resultado if isinstance(resultado, CodigoDaFalhaDeTranscricao) else None
            with suppress(Exception):  # defeito de quem mede não pode custar o texto
                self._medir(
                    MedidaDaTranscricao(
                        self._configuracao.modelo,
                        falha,
                        time.monotonic() - inicio,
                        len(audio.conteudo),
                        cobrados,
                    )
                )
        # Fora de ``except``: a falha não leva a exceção original, que pode guardar o áudio.
        if isinstance(resultado, CodigoDaFalhaDeTranscricao):
            raise FalhaDeTranscricao(resultado)
        return resultado

    def _pedir(
        self, audio: ArquivoDeAudio, prazo: float
    ) -> tuple[Transcricao | CodigoDaFalhaDeTranscricao, float | None]:
        codigo = CodigoDaFalhaDeTranscricao
        if not prazo > 0:  # no aiohttp, zero desliga o limite
            return codigo.PRAZO_ESGOTADO, None
        configuracao = self._configuracao
        pedido = Pedido(
            campos=(
                ("model", configuracao.modelo),
                ("response_format", "json"),
                ("languages[]", configuracao.idioma),
                *(("keywords[]", palavra) for palavra in configuracao.palavras),
            ),
            # O provedor reconhece o formato pela extensão. O nome não vem do cliente.
            nome_do_arquivo=f"audio.{audio.formato.value}",
            tipo_do_arquivo=_TIPOS[audio.formato],
            conteudo=audio.conteudo,
        )
        try:
            resposta = self._enviar(self._chave.get_secret_value(), pedido, prazo)
        except TimeoutError:
            return codigo.PRAZO_ESGOTADO, None
        except OSError:
            return codigo.INDISPONIVEL, None
        if resposta.status != 200:
            return _codigo_do_status(resposta), None
        return _ler(resposta.corpo)


def _ler(corpo: bytes) -> tuple[Transcricao | CodigoDaFalhaDeTranscricao, float | None]:
    ilegivel = CodigoDaFalhaDeTranscricao.RESPOSTA_ILEGIVEL
    dados = _json(corpo)
    if not isinstance(dados, dict):
        return ilegivel, None
    cobrados = None
    uso = dados.get("usage")
    if isinstance(uso, dict) and type(uso.get("seconds")) in (int, float):
        with suppress(OverflowError):  # inteiro que não cabe em `float` não vira exceção
            cobrados = float(uso["seconds"])
    texto = dados.get("text")
    if not isinstance(texto, str):
        return ilegivel, cobrados
    if not texto.strip():
        return CodigoDaFalhaDeTranscricao.SEM_FALA, cobrados
    with suppress(ValueError):  # o erro do Pydantic não sai daqui
        return Transcricao(texto=texto), cobrados
    return ilegivel, cobrados


def _json(corpo: bytes) -> object:
    if len(corpo) > MAX_RESPOSTA_BYTES:
        return None
    with suppress(ValueError, RecursionError):
        lido: object = json.loads(corpo)
        return lido
    return None


def _erro(resposta: Resposta) -> Mapping[object, object]:
    """O objeto `error` do corpo, ou vazio se não houver um que se entenda."""
    dados = _json(resposta.corpo)
    erro = dados.get("error") if isinstance(dados, dict) else None
    return erro if isinstance(erro, dict) else {}


def _codigo_do_status(resposta: Resposta) -> CodigoDaFalhaDeTranscricao:
    status, codigo = resposta.status, CodigoDaFalhaDeTranscricao
    if status in (401, 402, 403):
        return codigo.CREDENCIAL_RECUSADA
    if status == 429:
        erro = _erro(resposta)
        causas = (erro.get("type"), erro.get("code"))
        if any(isinstance(causa, str) and causa in _SEM_CREDITO for causa in causas):
            return codigo.CREDENCIAL_RECUSADA
        return codigo.INDISPONIVEL
    if 400 <= status < 500 and status not in (408, 409):
        # Só a causa nomeada no corpo culpa o arquivo; a recusa ambígua alerta o operador.
        erro = _erro(resposta)
        if status == 400 and (erro.get("param"), erro.get("code")) == _ARQUIVO_RECUSADO:
            return codigo.ARQUIVO_INVALIDO
        return codigo.PEDIDO_RECUSADO
    return codigo.INDISPONIVEL


def build_openai(
    configuracao: ConfiguracaoDaOpenAI,
    segredos: SegredosDaOpenAI,
    *,
    enviar: Enviar = enviar_http,
    medir: Medir | None = None,
) -> TranscritorOpenAI:
    """Um transcritor por canal, com a chave da conta. ``enviar`` troca o HTTP nos testes;
    ``medir`` recebe o tempo de cada chamada, inclusive a que falhou."""
    return TranscritorOpenAI(segredos.chave_da_api, configuracao, enviar, medir)
