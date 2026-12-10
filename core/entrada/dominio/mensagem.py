"""Mensagem do cliente, envelope durável e resposta ao provedor (C0.6). Regra pura, sem banco.

- `MensagemRecebida` e `InterpretadorDeEvento`: a porta pela qual o conector interpreta o corpo
  já autenticado. **Provisória aqui** até o `arquiteto-contratos` publicá-la em `contracts/` (o
  conector da equipe Codex não importa `core`).
- `RefConversa`, `Envelope` e `CapturaPendente`: o que a fila do turno devolve.
- `codigo_http`: o código da resposta ao provedor para cada resultado da entrada (ADR-71).

Nenhum `repr` mostra remetente, texto nem id da mensagem (o WAMID embute o telefone, ADR-98).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from contracts.canal import CanalRef
from contracts.rotas import OrigemAutenticada
from core.entrada.dominio.modelos import (
    Admitida,
    Duplicada,
    EmQuarentena,
    MotivoDeRecusa,
    Recusada,
    ResultadoDaEntrada,
)

MAXIMO_DE_MIDIAS = 32
"""Mídias por mensagem; acima disso a mensagem não é aceita (`MensagemInvalida`)."""

MAXIMO_DO_ID = 256
"""Caracteres de `conversa`, `remetente` e de cada id de mídia."""

MAXIMO_DO_ID_DA_MENSAGEM = 512

_ID_ESTRUTURADO = re.compile(r"[!-~]{1,256}")


class MensagemInvalida(ValueError):
    """A mensagem interpretada está fora do formato. A mensagem do erro não traz o valor."""


def _id_estruturado(nome: str, valor: object) -> None:
    if type(valor) is not str or not _ID_ESTRUTURADO.fullmatch(valor):
        raise MensagemInvalida(f"{nome} fora do formato")


@dataclass(frozen=True, repr=False)
class MensagemRecebida:
    """A mensagem do cliente que o conector leu do corpo autenticado.

    - `conversa`: id da conversa no transporte (a conversa do Chatwoot, ADR-96); id estruturado.
    - `remetente`: id do contato no canal (`wa_id`, telefone); dado pessoal.
    - `id_mensagem`: id da mensagem no canal de origem (o WAMID, que embute o telefone, ADR-98).
    - `texto`: texto livre do cliente, redigido por `redigir_cartoes` antes de gravar (ADR-95).
    - `midias`: ids de mídia a capturar (ADR-55).

    Campos estruturados nunca passam por `redigir_cartoes`. `repr` sem nenhum campo.
    """

    conversa: str
    remetente: str
    id_mensagem: str
    texto: str | None
    midias: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _id_estruturado("conversa", self.conversa)
        if (
            type(self.remetente) is not str
            or not self.remetente
            or len(self.remetente) > MAXIMO_DO_ID
        ):
            raise MensagemInvalida("remetente fora do formato")
        if (
            type(self.id_mensagem) is not str
            or not self.id_mensagem
            or len(self.id_mensagem) > MAXIMO_DO_ID_DA_MENSAGEM
        ):
            raise MensagemInvalida("id_mensagem fora do formato")
        if self.texto is not None and type(self.texto) is not str:
            raise MensagemInvalida("texto precisa ser str ou None")
        if type(self.midias) is not tuple or len(self.midias) > MAXIMO_DE_MIDIAS:
            raise MensagemInvalida("midias precisa ser tupla dentro do limite")
        for midia in self.midias:
            _id_estruturado("midia", midia)

    def __repr__(self) -> str:
        return "MensagemRecebida(<oculta>)"

    __str__ = __repr__


class InterpretadorDeEvento(Protocol):
    """Porta do conector: lê o corpo autenticado e devolve a mensagem do cliente.

    `None` é evento sem mensagem do cliente (status, por exemplo): a deduplicação do evento vale e
    nenhum envelope nasce. Roda dentro da transação curta da admissão, só depois da deduplicação
    (repetição não é interpretada de novo): precisa ser pura, sem rede, disco nem espera (ADR-89).
    Exceção desfaz a admissão inteira e o provedor não recebe 200.
    """

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None: ...


@dataclass(frozen=True)
class RefConversa:
    """Uma conversa do transporte dentro de um canal da conta. Comparável e com `hash` por valor."""

    canal: CanalRef
    conversa: str


@dataclass(frozen=True, repr=False)
class Envelope:
    """Mensagem admitida e decifrada. `texto` já redigido; `repr` só com o id do envelope."""

    id: uuid.UUID
    conversa: RefConversa
    remetente: str
    id_mensagem: str
    texto: str | None
    midias: tuple[str, ...]
    recebido_em: datetime
    atrasado: bool

    def __repr__(self) -> str:
        return f"Envelope(id={self.id})"

    __str__ = __repr__


@dataclass(frozen=True)
class CapturaPendente:
    """Tarefa de captura de uma mídia, criada junto com o envelope (ADR-55)."""

    envelope_id: uuid.UUID
    midia: str


_CODIGOS_DE_RECUSA: dict[MotivoDeRecusa, int] = {
    "tamanho": 413,
    "invalida": 400,
    "nao_autenticada": 401,
    "taxa_origem": 429,
    "backlog_origem": 429,
    "taxa_celula": 503,
    "backlog_celula": 503,
}


def codigo_http(resultado: ResultadoDaEntrada) -> int:
    """Código da resposta ao provedor (ADR-71): 200 só para entrada durável; recusa nunca é 200.

    Excesso da origem é 429 (a origem tenta de novo mais tarde); excesso da célula é 503
    (sobrecarga do serviço). O `bootstrap/` só devolve 200 depois do commit.
    """
    if type(resultado) in (Admitida, Duplicada, EmQuarentena):
        return 200
    if type(resultado) is Recusada:
        return _CODIGOS_DE_RECUSA[resultado.motivo]
    raise TypeError("resultado desconhecido")
