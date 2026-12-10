"""Envelope durável e fila do turno (C0.6; ADR-02, ADR-55, ADR-82, ADR-89, ADR-95, ADR-98).

`Envelopes.entregar` é o passo seguinte da admissão normal (`Entrada(entregar=...)`): na
transação da conta da rota, depois da deduplicação do evento, interpreta o corpo pela porta do
conector e grava o envelope e as tarefas de captura, sem rede nem download. As funções de fila
(`conversas_pendentes`, `envelopes_pendentes`, `ler_envelope`, `marcar_consumidos`,
`capturas_pendentes`) servem ao worker do turno.

Cifra só pela `core.base.api`, com `associado` de tabela, linha e campo; nenhum valor pessoal vai
ao SQL em claro. O texto livre passa por `redigir_cartoes` antes de cifrar; `conversa`,
`remetente`, `id_mensagem` e `midias` nunca passam (ADR-95). Nada aqui loga nem instrumenta com
dado do cliente, e nada abre, confirma ou desfaz transação.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence

from sqlalchemy import Connection, RowMapping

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
from core.entrada.dominio.modelos import EventoAdmitido
from core.entrada.infra import envelopes as repositorio
from core.entrada.infra.envelopes import LinhaDoEnvelope
from core.entrada.servicos.quarentena import exigir_conta

LIMITE_MAXIMO = 1000
"""Teto de linhas por leitura da fila."""


def _contexto(envelope_id: uuid.UUID, campo: str) -> bytes:
    """Dado associado da cifra: cifrado copiado para outra linha ou campo não abre."""
    return f"entrada_envelope/{envelope_id}/{campo}".encode()


def _limite(limite: int) -> int:
    if isinstance(limite, bool) or not isinstance(limite, int) or not 1 <= limite <= LIMITE_MAXIMO:
        raise ValueError(f"limite precisa ser inteiro de 1 a {LIMITE_MAXIMO}")
    return limite


class Envelopes:
    """Grava o envelope da mensagem admitida. Não guarda conexão, engine nem trava."""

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
        """Grava envelope e capturas na transação recebida, que precisa ser da conta da rota."""
        if type(evento) is not EventoAdmitido:
            raise TypeError("evento precisa ser EventoAdmitido")
        rota = evento.rota
        conta = exigir_conta(tx, rota.tenant_id)
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        mensagem = self._interpretador.interpretar(rota.origem, evento.corpo)
        if mensagem is None:
            return
        if type(mensagem) is not MensagemRecebida:
            raise TypeError("o interpretador precisa devolver MensagemRecebida ou None")
        ident = novo_id()
        texto = None if mensagem.texto is None else redigir_cartoes(mensagem.texto)
        linha = LinhaDoEnvelope(
            namespace=rota.origem.namespace,
            id_evento=evento.id_evento,
            canal_id=rota.canal.id,
            conversa=mensagem.conversa,
            remetente_cifrado=cifrar(
                chave, mensagem.remetente.encode(), associado=_contexto(ident, "remetente")
            ),
            id_mensagem_cifrado=cifrar(
                chave, mensagem.id_mensagem.encode(), associado=_contexto(ident, "id_mensagem")
            ),
            texto_cifrado=(
                None
                if texto is None
                else cifrar(chave, texto.encode(), associado=_contexto(ident, "texto"))
            ),
            midias=mensagem.midias,
            recebido_em=evento.recebido_em,
            atrasado=evento.atrasado,
        )
        if repositorio.inserir_envelope(tx, conta, ident, linha):
            repositorio.inserir_capturas(tx, conta, ident, mensagem.midias)


def _envelope(chave: ChaveDaConta, conta: str, linha: RowMapping) -> Envelope:
    ident: uuid.UUID = linha["id"]
    cifrado_do_texto = linha["texto_cifrado"]
    return Envelope(
        id=ident,
        conversa=RefConversa(
            canal=CanalRef(tenant_id=conta, id=linha["canal_id"]), conversa=linha["conversa"]
        ),
        remetente=decifrar(
            chave, bytes(linha["remetente_cifrado"]), associado=_contexto(ident, "remetente")
        ).decode(),
        id_mensagem=decifrar(
            chave, bytes(linha["id_mensagem_cifrado"]), associado=_contexto(ident, "id_mensagem")
        ).decode(),
        texto=(
            None
            if cifrado_do_texto is None
            else decifrar(
                chave, bytes(cifrado_do_texto), associado=_contexto(ident, "texto")
            ).decode()
        ),
        midias=tuple(linha["midias"]),
        recebido_em=linha["recebido_em"],
        atrasado=bool(linha["atrasado"]),
    )


def conversas_pendentes(tx: Connection, *, limite: int) -> list[RefConversa]:
    """Conversas da conta da transação com envelope pendente, sem repetição, pela ordem do
    pendente mais antigo de cada uma."""
    conta = conta_da_transacao(tx)
    return [
        RefConversa(canal=CanalRef(tenant_id=conta, id=r["canal_id"]), conversa=r["conversa"])
        for r in repositorio.conversas_pendentes(tx, conta, _limite(limite))
    ]


def envelopes_pendentes(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, *, limite: int
) -> list[Envelope]:
    """Pendentes da conversa, na ordem de chegada, decifrados. Conversa de outra conta: `[]`."""
    conta = exigir_chave_da_transacao(tx, chave)
    if type(conversa) is not RefConversa:
        raise TypeError("conversa precisa ser RefConversa")
    if conversa.canal.tenant_id != conta:
        return []
    linhas = repositorio.envelopes_pendentes(
        tx, conta, conversa.canal.id, conversa.conversa, _limite(limite)
    )
    return [_envelope(chave, conta, linha) for linha in linhas]


def ler_envelope(tx: Connection, chave: ChaveDaConta, envelope_id: uuid.UUID) -> Envelope | None:
    """O envelope, pendente ou consumido; `None` se não é da conta da transação."""
    conta = exigir_chave_da_transacao(tx, chave)
    if not isinstance(envelope_id, uuid.UUID):
        raise TypeError("envelope_id precisa ser UUID")
    linha = repositorio.ler_envelope(tx, conta, envelope_id)
    return None if linha is None else _envelope(chave, conta, linha)


def marcar_consumidos(tx: Connection, envelope_ids: Sequence[uuid.UUID]) -> int:
    """Tira da fila do turno os envelopes consumidos; idempotente. Devolve quantos mudaram."""
    ids = list(envelope_ids)
    if not all(isinstance(i, uuid.UUID) for i in ids):
        raise TypeError("envelope_ids precisa ter só UUID")
    if not ids:
        return 0
    return repositorio.marcar_consumidos(tx, conta_da_transacao(tx), ids)


def capturas_pendentes(tx: Connection, *, limite: int = 100) -> list[CapturaPendente]:
    """Tarefas de captura pendentes da conta da transação (o download é etapa posterior)."""
    conta = conta_da_transacao(tx)
    return [
        CapturaPendente(envelope_id=r["envelope_id"], midia=r["midia"])
        for r in repositorio.capturas_pendentes(tx, conta, _limite(limite))
    ]
