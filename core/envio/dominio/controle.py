"""Tipos do controle bot/humano e da resposta do bot (C0.6; ADR-54, ADR-58, ADR-96). Regra pura.

O estado bot/humano é a versão de controle do core; o status da conversa no Chatwoot é só sinal
até o ensaio da pergunta 5 (ADR-96, condição 4) e não entra aqui. Nenhum `repr` mostra a carga.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

AGREGADO_CONVERSA = "conversa"
"""Tipo de agregado da operação conversacional na outbox de `core/efeitos`."""

ACAO_RESPOSTA = "enviar_mensagem"
"""Ação registrada na outbox para a resposta do bot."""

CONFERE_A_CONVERSA = "confere_a_conversa"
"""Precondição da resposta que só sai se a conversa não mudou (ADR-110)."""

MotivoDaRecusa = Literal["controle_mudou", "humano_no_controle"]


class Controle(StrEnum):
    BOT = "bot"
    HUMANO = "humano"


@dataclass(frozen=True)
class EstadoDoControle:
    conversa_id: uuid.UUID
    controle: Controle
    versao: int


@dataclass(frozen=True)
class PedidoDeResposta:
    """Resposta do bot montada pelo servidor (C0.9), registrada na etapa 3 do turno.

    `origem` é a chave da origem na outbox (`conversas:turno:<uuid>`): só ids opacos, nunca dado
    do cliente. `versao_controle` é a versão lida na etapa 1 do turno. `repr` sem `carga`.

    `confere`: a carga leva a última mensagem vista, e o canal recusa o envio se a conversa mudou
    depois dela (ADR-110). `montar_resposta` preenche os dois juntos.
    """

    conversa_id: uuid.UUID
    origem: str
    destinatario: uuid.UUID
    versao_controle: int
    carga: bytes = field(repr=False)
    confere: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.conversa_id, uuid.UUID):
            raise ValueError("conversa_id precisa ser UUID")
        if not isinstance(self.destinatario, uuid.UUID):
            raise ValueError("destinatario precisa ser UUID")
        versao = self.versao_controle
        if type(versao) is not int or versao < 0:
            raise ValueError("versao_controle precisa ser inteiro não negativo")
        if type(self.origem) is not str or type(self.carga) is not bytes:
            raise ValueError("origem precisa ser str e carga, bytes")
        if type(self.confere) is not bool:
            raise ValueError("confere precisa ser bool")


@dataclass(frozen=True)
class RespostaRegistrada:
    operacao_id: uuid.UUID


@dataclass(frozen=True)
class RespostaRecusada:
    """Nada foi para a outbox: a versão mudou ou o humano está no controle."""

    motivo: MotivoDaRecusa
