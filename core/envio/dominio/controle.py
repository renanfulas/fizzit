"""Tipos do controle bot/humano e da resposta do bot (ADR-54, ADR-58, ADR-66). Regra pura."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

AGREGADO_CONVERSA = "conversa"
"""Tipo de agregado das respostas do bot na outbox; o conferente do controle cuida dele."""

ACAO_DE_RESPOSTA = "enviar_mensagem"

MAXIMO_DA_VERSAO = 2**63 - 1


class Controle(StrEnum):
    BOT = "bot"
    HUMANO = "humano"


@dataclass(frozen=True)
class EstadoDoControle:
    """Quem fala na conversa e a versão do controle; a versão sobe a cada troca."""

    conversa_id: uuid.UUID
    controle: Controle
    versao: int


MotivoDaRecusa = Literal["controle_mudou", "humano_no_controle"]


@dataclass(frozen=True)
class RespostaRecusada:
    """Nada foi para a outbox: o controle mudou desde a leitura ou está com um humano."""

    motivo: MotivoDaRecusa


@dataclass(frozen=True)
class RespostaRegistrada:
    """A resposta entrou na outbox como operação conversacional."""

    operacao_id: uuid.UUID


@dataclass(frozen=True, repr=False)
class PedidoDeResposta:
    """Resposta do bot montada pelo servidor (C0.9), registrada na etapa 3 do turno.

    `origem` é a chave da origem na outbox (`conversas:turno:<uuid>`, só ids opacos); o formato
    é conferido por `core.efeitos`. `versao_controle` é a versão lida na etapa 1 do turno.
    `carga` vai cifrada para a outbox e fica fora do `repr`.
    """

    conversa_id: uuid.UUID
    origem: str
    destinatario: uuid.UUID
    versao_controle: int
    carga: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.conversa_id, uuid.UUID):
            raise TypeError("conversa_id precisa ser UUID")
        if type(self.origem) is not str:
            raise TypeError("origem precisa ser str")
        if not isinstance(self.destinatario, uuid.UUID):
            raise TypeError("destinatario precisa ser UUID")
        if type(self.versao_controle) is not int or not (
            0 <= self.versao_controle <= MAXIMO_DA_VERSAO
        ):
            raise ValueError("versao_controle precisa ser inteiro não negativo")
        if type(self.carga) is not bytes:
            raise TypeError("carga precisa ser bytes")

    def __repr__(self) -> str:
        return (
            f"PedidoDeResposta(conversa_id={self.conversa_id}, "
            f"versao_controle={self.versao_controle})"
        )

    __str__ = __repr__
