"""Envelope da conta e resposta ao provedor (C0.6). Regra pura, sem banco.

ADR-02, ADR-55, ADR-71, ADR-95, ADR-97, ADR-98. A mensagem do cliente (`MensagemRecebida`), o
erro `MensagemInvalida` e a porta `InterpretadorDeEvento` são do contrato
`contracts.interpretacao` (v1); a `api` os reexporta. Nenhum `repr` daqui mostra remetente,
texto, id da mensagem (o WAMID embute o telefone) nem id de mídia: o objeto pode parar num log ou
num traceback.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from contracts.canal import CanalRef
from core.entrada.dominio.modelos import (
    Admitida,
    Duplicada,
    EmQuarentena,
    MotivoDeRecusa,
    Recusada,
    ResultadoDaEntrada,
)


@dataclass(frozen=True)
class RefConversa:
    """Conversa de um canal da conta: o canal e o id da conversa no provedor. `repr` sem o id."""

    canal: CanalRef
    conversa: str

    def __repr__(self) -> str:
        return f"RefConversa(canal={self.canal.id!r})"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class Envelope:
    """Entrada admitida na conta, pendente de turno. `texto` já sai redigido. `contato` é o id do
    contato no provedor, usado para responder; `None` se o conector não o informa.
    `opcao_id` vem exclusivamente do campo de seleção do evento autenticado.

    `repr` só com o id do envelope (ADR-98: o id do envelope é o que pode ir a log e trace).
    """

    id: uuid.UUID
    conversa: RefConversa
    remetente: str
    id_mensagem: str
    texto: str | None
    midias: tuple[str, ...]
    recebido_em: datetime
    atrasado: bool
    traceparent: str | None = None
    contato: str | None = None
    opcao_id: str | None = None

    def __repr__(self) -> str:
        return f"Envelope(id={self.id})"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class CapturaPendente:
    """Tarefa de captura de mídia gravada com o envelope, ainda sem download (ADR-55)."""

    envelope_id: uuid.UUID
    midia: str

    def __repr__(self) -> str:
        return f"CapturaPendente(envelope_id={self.envelope_id})"

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class LeituraDaFila:
    """Pendentes de uma conversa lidos envelope a envelope: os legíveis, na ordem de admissão, e
    os ids dos que não abriram (A2 do #69). `repr` só com as contagens."""

    envelopes: tuple[Envelope, ...]
    ilegiveis: tuple[uuid.UUID, ...]

    def __repr__(self) -> str:
        return f"LeituraDaFila(envelopes={len(self.envelopes)}, ilegiveis={len(self.ilegiveis)})"

    __str__ = __repr__


_CODIGOS_DE_RECUSA: dict[MotivoDeRecusa, int] = {
    "tamanho": 413,
    "invalida": 400,
    "nao_autenticada": 401,
    # O interpretador falhou no reprocesso de um item da quarentena (a cópia fica). Na borda, a
    # mensagem venenosa vira item na quarentena da conta e recebe 200 (ADR-100).
    "interpretacao": 422,
    # Excesso da origem: a origem tenta de novo mais tarde.
    "taxa_origem": 429,
    "backlog_origem": 429,
    # Excesso da célula: sobrecarga do serviço.
    "taxa_celula": 503,
    "backlog_celula": 503,
    # A cópia da mensagem venenosa não persistiu na quarentena da conta (ADR-100): nunca 200.
    "taxa_namespace": 429,
    "taxa_conta": 429,
    "backlog_namespace": 429,
    "backlog_conta": 503,
    "quarentena_indisponivel": 503,
}


def codigo_http(resultado: ResultadoDaEntrada) -> int:
    """Código HTTP da resposta ao provedor, depois do commit (ADR-71).

    `Admitida`, `Duplicada` e `EmQuarentena` dão 200; `Recusada` nunca dá 200. Qualquer outra
    coisa levanta `TypeError`: o ponto de entrada não inventa sucesso.
    """
    if type(resultado) in (Admitida, Duplicada, EmQuarentena):
        return 200
    if type(resultado) is Recusada:
        return _CODIGOS_DE_RECUSA[resultado.motivo]
    raise TypeError("resultado precisa ser ResultadoDaEntrada")
