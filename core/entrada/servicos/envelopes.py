"""Envelope da conta: o passo seguinte da admissão normal e a fila do turno (C0.6).

`Envelopes.entregar` é o `entregar` da `Entrada` (C0.4c): roda na transação da conta da rota,
depois da deduplicação durável, e grava o envelope pendente de turno e as tarefas de captura de
mídia, sem rede nem download (ADR-02, ADR-55, ADR-89). O texto livre passa por `redigir_cartoes`
antes de gravar; conversa, remetente, id da mensagem e mídias nunca passam (ADR-95). Remetente, id
da mensagem e texto só entram cifrados com a chave da conta, com tabela, linha e campo no dado
associado (ADR-11, ADR-98).

As funções da fila (`conversas_pendentes`, `envelopes_pendentes`, `ler_envelope`,
`marcar_consumidos`, `capturas_pendentes`) recebem a transação da etapa e nunca a confirmam
(ADR-82). Nada aqui loga.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Connection

from contracts.canal import CanalRef
from contracts.privacidade import redigir_cartoes
from core.base.api import (
    ChaveDaConta,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
)
from core.entrada.dominio.mensagem import (
    CapturaPendente,
    Envelope,
    InterpretadorDeEvento,
    MensagemRecebida,
    RefConversa,
)
from core.entrada.dominio.modelos import ContaDaTransacaoDivergente, EventoAdmitido
from core.entrada.infra import envelopes as repositorio

__all__ = [
    "LIMITE_DE_CAPTURAS",
    "Envelopes",
    "capturas_pendentes",
    "conversas_pendentes",
    "envelopes_pendentes",
    "ler_envelope",
    "marcar_consumidos",
]

LIMITE_DE_CAPTURAS = 1000
"""Máximo de tarefas de captura devolvidas por `capturas_pendentes` numa chamada."""

_TABELA = b"core.entrada_envelope"
_SEPARADOR = b"\x1f"


def _associado(envelope_id: uuid.UUID, campo: str) -> bytes:
    return _SEPARADOR.join((_TABELA, envelope_id.bytes, campo.encode()))


def _limite(valor: object) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError("limite precisa ser inteiro positivo")
    return valor


class Envelopes:
    """Grava o envelope da conta. Não guarda conexão, engine nem trava entre chamadas.

    `chaves(conta)` devolve a chave da conta sem I/O (roda com a transação aberta): o `bootstrap/`
    resolve as chaves antes e entrega um dicionário em memória. `interpretador` é a porta do
    conector (só CPU; ver `InterpretadorDeEvento`).
    """

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        interpretador: InterpretadorDeEvento,
    ) -> None:
        if not callable(getattr(interpretador, "interpretar", None)):
            raise TypeError("o interpretador precisa de interpretar")
        self._chaves = chaves
        self._interpretador = interpretador

    def __repr__(self) -> str:
        return "Envelopes()"

    def entregar(self, tx: Connection, evento: EventoAdmitido) -> None:
        """Grava o envelope do evento admitido na transação recebida (ver o docstring do módulo).

        Levanta `ContaDaTransacaoDivergente` se a transação não é da conta da rota e
        `ChaveDeOutraConta` se a chave não é dela, antes de tocar nas tabelas.
        """
        if type(evento) is not EventoAdmitido:
            raise TypeError("evento precisa ser EventoAdmitido")
        conta = conta_da_transacao(tx)
        rota = evento.rota
        if conta != rota.tenant_id or rota.canal.tenant_id != conta:
            raise ContaDaTransacaoDivergente("a transação não é da conta da rota")
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        mensagem: object = self._interpretador.interpretar(rota.origem, evento.corpo)
        if mensagem is None:
            return
        if type(mensagem) is not MensagemRecebida:
            raise TypeError("o interpretador precisa devolver MensagemRecebida ou None")
        ident = novo_id()
        texto = None if mensagem.texto is None else redigir_cartoes(mensagem.texto)
        linha = repositorio.EnvelopeCifrado(
            ident=ident,
            namespace=rota.origem.namespace,
            id_evento=evento.id_evento,
            canal_id=rota.canal.id,
            conversa=mensagem.conversa,
            remetente=cifrar(
                chave, mensagem.remetente.encode(), associado=_associado(ident, "remetente")
            ),
            id_mensagem=cifrar(
                chave, mensagem.id_mensagem.encode(), associado=_associado(ident, "id_mensagem")
            ),
            texto=(
                None
                if texto is None
                else cifrar(chave, texto.encode(), associado=_associado(ident, "texto"))
            ),
            midias=mensagem.midias,
            recebido_em=evento.recebido_em,
            atrasado=evento.atrasado,
        )
        if not repositorio.inserir(tx, conta, linha):
            return  # o evento já tinha envelope: nada de novo, nem captura
        for posicao, midia in enumerate(mensagem.midias):
            repositorio.inserir_captura(tx, conta, novo_id(), ident, posicao, midia)


def _envelope(chave: ChaveDaConta, conta: str, linha: Any) -> Envelope:
    ident = uuid.UUID(str(linha["id"]))
    texto_cifrado = linha["texto_cifrado"]
    return Envelope(
        id=ident,
        conversa=RefConversa(
            canal=CanalRef(tenant_id=conta, id=str(linha["canal_id"])),
            conversa=str(linha["conversa"]),
        ),
        remetente=decifrar(
            chave, bytes(linha["remetente_cifrado"]), associado=_associado(ident, "remetente")
        ).decode(),
        id_mensagem=decifrar(
            chave, bytes(linha["id_mensagem_cifrado"]), associado=_associado(ident, "id_mensagem")
        ).decode(),
        texto=(
            None
            if texto_cifrado is None
            else decifrar(
                chave, bytes(texto_cifrado), associado=_associado(ident, "texto")
            ).decode()
        ),
        midias=tuple(str(m) for m in linha["midias"]),
        recebido_em=linha["recebido_em"],
        atrasado=bool(linha["atrasado"]),
    )


def conversas_pendentes(tx: Connection, *, limite: int) -> list[RefConversa]:
    """Conversas da conta da transação com envelope pendente, sem repetição, pela ordem do
    pendente mais antigo."""
    conta = conta_da_transacao(tx)
    return [
        RefConversa(
            canal=CanalRef(tenant_id=conta, id=str(linha["canal_id"])),
            conversa=str(linha["conversa"]),
        )
        for linha in repositorio.conversas_pendentes(tx, conta, _limite(limite))
    ]


def envelopes_pendentes(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, *, limite: int
) -> list[Envelope]:
    """Os pendentes da conversa, na ordem de admissão, decifrados. Conversa de outra conta: `[]`."""
    conta = exigir_chave_da_transacao(tx, chave)
    if type(conversa) is not RefConversa:
        raise TypeError("conversa precisa ser RefConversa")
    if conversa.canal.tenant_id != conta:
        return []
    linhas = repositorio.pendentes_da_conversa(
        tx, conta, conversa.canal.id, conversa.conversa, _limite(limite)
    )
    return [_envelope(chave, conta, linha) for linha in linhas]


def ler_envelope(tx: Connection, chave: ChaveDaConta, envelope_id: uuid.UUID) -> Envelope | None:
    """O envelope, consumido ou não; `None` se não é da conta da transação."""
    conta = exigir_chave_da_transacao(tx, chave)
    linha = repositorio.ler(tx, conta, envelope_id)
    return None if linha is None else _envelope(chave, conta, linha)


def marcar_consumidos(tx: Connection, envelope_ids: Sequence[uuid.UUID]) -> int:
    """Tira da fila os envelopes que um turno consumiu; idempotente; devolve quantos mudaram.

    Id de outra conta não muda nada (RLS e `tenant_id` da transação).
    """
    ids = list(envelope_ids)
    if not all(isinstance(i, uuid.UUID) for i in ids):
        raise TypeError("envelope_ids precisa ser sequência de UUID")
    if not ids:
        return 0
    return repositorio.marcar_consumidos(tx, conta_da_transacao(tx), ids)


def capturas_pendentes(
    tx: Connection, *, limite: int = LIMITE_DE_CAPTURAS
) -> list[CapturaPendente]:
    """Tarefas de captura ainda sem download da conta da transação, pela ordem de criação."""
    conta = conta_da_transacao(tx)
    return [
        CapturaPendente(envelope_id=uuid.UUID(str(linha["envelope_id"])), midia=str(linha["midia"]))
        for linha in repositorio.capturas_pendentes(tx, conta, _limite(limite))
    ]
