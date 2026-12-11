"""Mensagem do cliente, envelope da conta e resposta ao provedor (C0.6). Regra pura, sem banco.

ADR-02, ADR-55, ADR-71, ADR-95, ADR-97, ADR-98. Nenhum `repr` daqui mostra remetente, texto, id
da mensagem (o WAMID embute o telefone) nem id de mídia: o objeto pode parar num log ou num
traceback. Mensagens de exceção citam só o campo, nunca o valor.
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

MAXIMO_ID_DA_CONVERSA = 256
MAXIMO_REMETENTE = 256
MAXIMO_ID_DA_MENSAGEM = 512
MAXIMO_MIDIAS = 32
MAXIMO_ID_DA_MIDIA = 256

_ID_EXTERNO = re.compile(r"[!-~]+")
# Barreira barata: a conversa fica em claro e a mídia é id opaco do provedor (B4 da revisão).
_FORMA_DE_TELEFONE = re.compile(r"\+?[0-9]{10,15}")
_ESQUEMA_DE_URL = "://"


class MensagemInvalida(ValueError):
    """O interpretador devolveu mensagem fora do formato; nada é gravado. Sem eco do valor."""


def _codifica_em_utf8(valor: str) -> bool:
    """`False` se o texto não codifica em UTF-8 (surrogate isolado, por exemplo).

    A `UnicodeEncodeError` carrega o texto inteiro (`objeto.object`): é descartada aqui, e quem
    chama levanta `MensagemInvalida` fora do `except`, sem `__context__` com o valor.
    """
    try:
        valor.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _id_externo(nome: str, valor: object, maximo: int) -> None:
    if type(valor) is not str or not 1 <= len(valor) <= maximo or not _ID_EXTERNO.fullmatch(valor):
        raise MensagemInvalida(f"{nome} fora do formato")


@dataclass(frozen=True, repr=False)
class MensagemRecebida:
    """Mensagem do cliente lida do corpo autenticado pelo conector (porta provisória, ver
    `InterpretadorDeEvento`).

    - `conversa`: id da conversa no provedor (a conversa do Chatwoot, ADR-96). Fica em claro no
      banco para agrupar o turno: o conector garante que é id opaco do provedor, nunca telefone
      (o core recusa a forma `+?` e 10 a 15 dígitos).
    - `remetente`: id do contato no canal (`wa_id`, telefone): dado pessoal, só cifrado.
    - `id_mensagem`: id da mensagem no canal de origem (WAMID, ADR-98): dado pessoal, só cifrado.
    - `texto`: texto livre do cliente; o envelope o redige (`redigir_cartoes`) antes de gravar.
    - `midias`: ids opacos de mídia a capturar depois do commit (ADR-55), nunca URL (o core recusa
      `://`).

    Campos estruturados nunca passam pela redação (ADR-95). `repr` sem nenhum campo.
    """

    conversa: str
    remetente: str
    id_mensagem: str
    texto: str | None
    midias: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _id_externo("conversa", self.conversa, MAXIMO_ID_DA_CONVERSA)
        if _FORMA_DE_TELEFONE.fullmatch(self.conversa):
            raise MensagemInvalida("conversa com forma de telefone")
        if (
            type(self.remetente) is not str
            or not 1 <= len(self.remetente) <= MAXIMO_REMETENTE
            or not _codifica_em_utf8(self.remetente)
        ):
            raise MensagemInvalida("remetente fora do formato")
        _id_externo("id_mensagem", self.id_mensagem, MAXIMO_ID_DA_MENSAGEM)
        if self.texto is not None and (
            type(self.texto) is not str or not _codifica_em_utf8(self.texto)
        ):
            raise MensagemInvalida("texto precisa ser str em UTF-8 ou None")
        if type(self.midias) is not tuple or len(self.midias) > MAXIMO_MIDIAS:
            raise MensagemInvalida("midias precisa ser tupla dentro do limite")
        for midia in self.midias:
            _id_externo("midia", midia, MAXIMO_ID_DA_MIDIA)
            if _ESQUEMA_DE_URL in midia:
                raise MensagemInvalida("midia com forma de URL")

    def __repr__(self) -> str:
        return "MensagemRecebida(<oculta>)"

    __str__ = __repr__


class InterpretadorDeEvento(Protocol):
    """Lê a mensagem do cliente do corpo já autenticado e deduplicado (porta do conector).

    **Provisória:** mora em `core.entrada.api` até o `arquiteto-contratos` publicá-la em
    `contracts/` (o conector da equipe Codex não importa `core`). `None` é evento sem mensagem do
    cliente (status, por exemplo): a deduplicação vale e nenhum envelope nasce.

    Roda dentro da transação curta da conta (depois da deduplicação, para que a repetição não
    interprete de novo): **só CPU**, sem rede, disco, download nem espera. O corpo já passou do
    limite de tamanho. Qualquer exceção aqui (ou objeto fora do contrato) vira `MensagemInvalida`
    genérica, sem cadeia; a `Entrada` desfaz o registro do evento e o envelope, responde
    `Recusada("interpretacao")` (nunca 200) e anota o alerta agregado `interpretacao` (A1, A4).
    """

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None: ...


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
    """Entrada admitida na conta, pendente de turno. `texto` já sai redigido.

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
    # Mensagem venenosa: o interpretador do conector não leu o corpo autenticado (A1).
    "interpretacao": 422,
    # Excesso da origem: a origem tenta de novo mais tarde.
    "taxa_origem": 429,
    "backlog_origem": 429,
    # Excesso da célula: sobrecarga do serviço.
    "taxa_celula": 503,
    "backlog_celula": 503,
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
