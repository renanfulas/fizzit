"""Monta o provedor de modelo de uma conta com a configuração e a chave dela."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, SecretStr, model_validator

from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalaDaLoja,
    FalhaDoModelo,
    PedidoAoModelo,
    RespostaDoModelo,
)

from .client import MAX_RESPOSTA_BYTES, Enviar, Resposta, enviar_http
from .formato import corpo_do_pedido, ler_resposta


def _chave_valida(chave: SecretStr) -> SecretStr:
    valor = chave.get_secret_value()
    # Espaço ou quebra de linha não cabem no cabeçalho.
    if not valor or not all("!" <= c <= "~" for c in valor):
        raise ValueError("chave da API inválida")
    return chave


class ConfiguracaoDoAnthropic(BaseModel):
    """Configuração da conta, sem segredo. O modelo, o teto e o prazo vêm em cada pedido.

    ``esforco``: quanto o modelo pensa antes de responder; pensar conta no teto de tokens.
    ``None`` não envia o campo, para modelo que não o aceita.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    esforco: Literal["low", "medium", "high"] | None = "low"


class SegredosDoAnthropic(SemEntradaNoErro, ModeloImutavel):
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


class ProvedorAnthropic:
    """``ProvedorDeModelo`` v1 sobre a Messages API. Não guarda pedido nem resposta."""

    def __init__(self, chave: SecretStr, esforco: str | None, enviar: Enviar) -> None:
        self._chave = chave
        self._esforco = esforco
        self._enviar = enviar

    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        # A API não aceita terminar na fala da loja: não há o que o cliente espere de resposta.
        if isinstance(pedido.mensagens[-1], FalaDaLoja):
            raise FalhaDoModelo(CodigoDaFalhaDoModelo.PEDIDO_RECUSADO)
        resposta = self._pedir(corpo_do_pedido(pedido, self._esforco), pedido.prazo_em_segundos)
        # Fora de ``except``: a falha não leva a exceção original, que pode guardar o pedido.
        if isinstance(resposta, CodigoDaFalhaDoModelo):
            raise FalhaDoModelo(resposta)
        if resposta.status != 200:
            raise FalhaDoModelo(_codigo_do_status(resposta.status))
        if len(resposta.corpo) > MAX_RESPOSTA_BYTES:
            raise FalhaDoModelo(CodigoDaFalhaDoModelo.SAIDA_INVALIDA)
        return ler_resposta(resposta.corpo)

    def _pedir(self, corpo: bytes, prazo: float) -> Resposta | CodigoDaFalhaDoModelo:
        try:
            return self._enviar(self._chave.get_secret_value(), corpo, prazo)
        except TimeoutError:
            return CodigoDaFalhaDoModelo.TEMPO_ESGOTADO
        except OSError:
            return CodigoDaFalhaDoModelo.INDISPONIVEL


def _codigo_do_status(status: int) -> CodigoDaFalhaDoModelo:
    if status in (401, 402, 403):  # 402: cobrança recusada; também só o operador resolve
        return CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA
    if status == 429:
        return CodigoDaFalhaDoModelo.LIMITE_DE_USO
    if status == 504:
        return CodigoDaFalhaDoModelo.TEMPO_ESGOTADO
    if 400 <= status < 500 and status not in (408, 409):
        return CodigoDaFalhaDoModelo.PEDIDO_RECUSADO
    return CodigoDaFalhaDoModelo.INDISPONIVEL


def build_anthropic(
    configuracao: ConfiguracaoDoAnthropic,
    segredos: SegredosDoAnthropic,
    *,
    enviar: Enviar = enviar_http,
) -> ProvedorAnthropic:
    """Um provedor por conta, com a chave dela. ``enviar`` troca o HTTP nos testes."""
    return ProvedorAnthropic(segredos.chave_da_api, configuracao.esforco, enviar)
