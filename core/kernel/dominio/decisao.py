"""Registro de decisão do copiloto: o que entrou no turno e o que saiu. Regra pura (ADR-34)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from contracts.catalogo import EscopoDoCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.modelo import ModeloImutavel
from contracts.pack import Encaminhamento, RespostaDoPack
from contracts.privacidade import redigir_cartoes
from contracts.proposta import Proposta
from contracts.provedor_de_modelo import (
    ChamadasDoModelo,
    CodigoDaFalhaDoModelo,
    Mensagem,
    UsoDeTokens,
)
from core.base.api import redigir_links


class DecisaoDoCopiloto(ModeloImutavel):
    """Conteúdo de um registro, cifrado inteiro. Pessoal: não vai a log.

    `mensagens` é o que o modelo recebeu, com as chamadas de tool. `proposta` e `falha` não vêm
    juntas; sem nenhuma, o turno parou antes de haver proposta. `modelo` é o que o provedor disse
    ter usado; o que foi pedido está na configuração publicada.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    esquema: Annotated[Literal[1], classe(ClasseDeDado.INTERNA)] = 1
    mensagens: Annotated[
        tuple[Mensagem, ...],
        Field(min_length=1, max_length=200, repr=False),
        classe(ClasseDeDado.PESSOAL),
    ]
    modelo: Annotated[
        str | None, Field(max_length=256, repr=False), classe(ClasseDeDado.INTERNA)
    ] = None
    uso: Annotated[UsoDeTokens | None, classe(ClasseDeDado.INTERNA)] = None
    proposta: Annotated[Proposta | None, Field(repr=False), classe(ClasseDeDado.INTERNA)] = None
    falha: Annotated[CodigoDaFalhaDoModelo | None, classe(ClasseDeDado.INTERNA)] = None
    resposta: Annotated[RespostaDoPack | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = (
        None
    )

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        if self.proposta is not None and self.falha is not None:
            raise ValueError("proposta e falha no mesmo turno")
        if self.resposta is not None and self.proposta is None:
            raise ValueError("resposta do pack sem proposta")
        return self


@dataclass(frozen=True, slots=True)
class DecisaoRegistrada:
    """Um registro aberto, com a versão publicada que valeu no turno."""

    turno: UUID
    conversa: UUID
    escopo: EscopoDoCatalogo
    configuracao_versao: int
    conteudo: DecisaoDoCopiloto = field(repr=False)
    registrada_em: datetime
    expira_em: datetime


class ConfiguracaoNaoPublicada(Exception):
    """A decisão cita versão de configuração que não foi publicada neste escopo."""


class DecisaoDivergente(Exception):
    """O turno já tem registro com outro conteúdo; o primeiro fica."""


def sem_cartao(decisao: DecisaoDoCopiloto) -> DecisaoDoCopiloto:
    """Tira número de cartão do que o modelo e o pack escreveram (ADR-95).

    As falas já chegam redigidas, pelo contrato. Resultado de tool é dado estruturado do servidor e
    não passa pela redação.
    """
    mensagens = tuple(
        m.model_copy(
            update={
                "chamadas": tuple(
                    c.model_copy(
                        update={"nome": _redigir(c.nome, 128), "argumentos": _redigir(c.argumentos)}
                    )
                    for c in m.chamadas
                )
            }
        )
        if isinstance(m, ChamadasDoModelo)
        else m
        for m in decisao.mensagens
    )
    resposta = decisao.resposta
    if resposta is not None and not isinstance(resposta, Encaminhamento):
        resposta = resposta.model_copy(update={"texto": _redigir(resposta.texto)})
    return decisao.model_copy(update={"mensagens": mensagens, "resposta": resposta})


def _redigir(texto: str, limite: int = 4000) -> str:
    # O marcador pode ser maior que o número: corta para caber no limite do contrato.
    return redigir_cartoes(redigir_links(texto))[:limite]
