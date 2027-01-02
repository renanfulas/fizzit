"""Envelope da conta: o passo seguinte da admissão normal e a fila do turno (C0.6).

`Envelopes.entregar` é o `entregar` da `Entrada` (C0.4c): roda na transação da conta da rota,
depois da deduplicação durável, e grava o envelope pendente de turno e as tarefas de captura de
mídia, sem rede nem download (ADR-02, ADR-55, ADR-89). O texto livre passa por `redigir_cartoes`
antes de gravar; conversa, remetente, id da mensagem e mídias nunca passam (ADR-95). Remetente, id
da mensagem, id do evento e texto só entram cifrados com a chave da conta, com tabela, linha e
campo no dado associado (ADR-11, ADR-98); o id do evento também pelo índice cego (issue #54).

O interpretador é a porta `contracts.interpretacao.InterpretadorDeEvento` (v1). O core não confia
que o conector usou `blindar`: aplica `blindar` ao `interpretar` recebido. Qualquer exceção do
interpretador, e objeto fora do contrato, vira `MensagemInvalida` do contrato levantada **fora**
do `except`: nenhuma exceção da cadeia (`__cause__`, `__context__`) carrega o corpo ou o valor que
a provocou (um `ValidationError` do Pydantic traz `input_value`; achado A4 do #69). `MemoryError`
passa (um novo, sem argumentos nem cadeia). A `Entrada` transforma `MensagemInvalida` em
`Recusada("interpretacao")` com alerta (A1). A chamada é medida com `time.perf_counter` e
`entregar` devolve a duração; a medida vai também a `evento.medida`, num `finally`, para que a
interpretação que falha não perca a duração (issue #81). Acima de `TEMPO_LIMITE_DO_INTERPRETADOR`
a `Entrada` anota o alerta `interpretacao_lenta` (o core não interrompe a chamada).

As funções da fila (`conversas_pendentes`, `envelopes_pendentes`, `ler_pendentes`,
`registrar_leitura`, `devolver_a_fila`, `envelopes_ilegiveis`,
`conversas_sem_resposta`, `ler_envelope`, `marcar_consumidos`,
`capturas_pendentes`) recebem a transação da etapa e nunca a confirmam (ADR-82). Nada aqui loga.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from contracts.canal import CanalRef
from contracts.interpretacao import InterpretadorDeEvento, MensagemRecebida, blindar
from contracts.privacidade import redigir_cartoes
from contracts.rotas import OrigemAutenticada
from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    cifrar,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    novo_id,
    redigir_links,
)
from core.entrada.dominio.mensagem import (
    CapturaPendente,
    Envelope,
    LeituraDaFila,
    RefConversa,
)
from core.entrada.dominio.modelos import (
    ContaDaTransacaoDivergente,
    EventoAdmitido,
    VersoesDoIndice,
)
from core.entrada.infra import envelopes as repositorio
from core.entrada.infra.id_evento import cifrar_id, indices
from core.observabilidade.api import (
    contexto_atual,
    iniciar_span,
    traceparent_valido,
)

__all__ = [
    "LIMITE_DE_CAPTURAS",
    "Envelopes",
    "capturas_pendentes",
    "conversas_pendentes",
    "conversas_sem_resposta",
    "envelopes_pendentes",
    "ler_envelope",
    "ler_pendentes",
    "marcar_consumidos",
    "devolver_a_fila",
    "envelopes_ilegiveis",
    "gravar_envelope",
    "registrar_leitura",
]

LIMITE_DE_CAPTURAS = 1000
"""Máximo de tarefas de captura devolvidas por `capturas_pendentes` numa chamada."""

MAXIMO_EXCLUIDAS = 1000
"""Máximo de conversas que `conversas_pendentes` aceita excluir numa chamada."""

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
    conector (`contracts.interpretacao.InterpretadorDeEvento`, só CPU), chamada sempre por
    `blindar`. `versoes_do_indice` é a mesma da `Entrada` (o envelope grava o índice da versão de
    escrita). `cronometro` é relógio monotônico em segundos (padrão `time.perf_counter`), só para
    medir a interpretação.
    """

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        interpretador: InterpretadorDeEvento,
        versoes_do_indice: VersoesDoIndice | None = None,
        cronometro: Callable[[], float] = time.perf_counter,
    ) -> None:
        if not callable(getattr(interpretador, "interpretar", None)):
            raise TypeError("o interpretador precisa de interpretar")
        versoes = VersoesDoIndice() if versoes_do_indice is None else versoes_do_indice
        if type(versoes) is not VersoesDoIndice:
            raise TypeError("versoes_do_indice precisa ser VersoesDoIndice")
        self._chaves = chaves
        # Defesa em profundidade: o conector deveria ter aplicado `blindar`, mas o core não confia.
        self._interpretar: Callable[[OrigemAutenticada, bytes], MensagemRecebida | None] = blindar(
            interpretador.interpretar
        )
        self._cronometro = cronometro
        self._versoes = versoes

    def __repr__(self) -> str:
        return "Envelopes()"

    def entregar(self, tx: Connection, evento: EventoAdmitido) -> timedelta:
        """Grava o envelope do evento admitido na transação recebida (ver o docstring do módulo).

        Devolve a duração da chamada ao interpretador (só ela, sem o banco). Levanta
        `ContaDaTransacaoDivergente` se a transação não é da conta da rota e `ChaveDeOutraConta`
        se a chave não é dela, antes de tocar nas tabelas; `MensagemInvalida` (do contrato, sem
        cadeia) se o interpretador falhou ou devolveu objeto fora do contrato.
        """
        if type(evento) is not EventoAdmitido:
            raise TypeError("evento precisa ser EventoAdmitido")
        conta = conta_da_transacao(tx)
        rota = evento.rota
        if conta != rota.tenant_id or rota.canal.tenant_id != conta:
            raise ContaDaTransacaoDivergente("a transação não é da conta da rota")
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        inicio = self._cronometro()
        try:
            mensagem = self._interpretar(rota.origem, evento.corpo)
        finally:
            # Também na falha (issue #81): a duração vai à medida do evento, que a `Entrada` lê
            # depois de converter a `MensagemInvalida`. O `finally` não levanta nem troca a
            # exceção, que sai como o `blindar` a deixou (sem cadeia).
            duracao = timedelta(seconds=self._cronometro() - inicio)
            evento.medida.registrar(duracao)
        if mensagem is not None:
            namespace = rota.origem.namespace
            gravar_envelope(
                tx,
                chave,
                namespace=namespace,
                id_evento=evento.id_evento,
                indice=indices(chave, namespace, evento.id_evento, self._versoes).escrita,
                canal_id=rota.canal.id,
                mensagem=mensagem,
                recebido_em=evento.recebido_em,
                atrasado=evento.atrasado,
            )
        return duracao


def gravar_envelope(
    tx: Connection,
    chave: ChaveDaConta,
    *,
    namespace: str,
    id_evento: str,
    indice: str,
    canal_id: str,
    mensagem: MensagemRecebida,
    recebido_em: datetime,
    atrasado: bool,
    dispensado: bool = False,
) -> None:
    """Grava o envelope de um evento já deduplicado, na transação recebida; o mesmo para o que veio
    por webhook e o que veio por leitura (ADR-110).

    `indice` é o índice cego do evento na versão de escrita. `dispensado`: um humano já respondeu;
    o envelope entra fora da fila, só como histórico, e a mídia dele não é capturada. Quem chama já
    conferiu a conta da transação e a chave."""
    conta = conta_da_transacao(tx)
    ident = novo_id()
    with iniciar_span(
        "entrada.envelope",
        {
            "fizzit.modulo": "entrada",
            "fizzit.etapa": "entrada",
            "fizzit.tenant": conta,
            "fizzit.envelope_id": str(ident),
        },
        raiz=True,
    ):
        # O link sai antes: achar um cartão dentro dele o partiria, e o resto passaria (ADR-136).
        texto = None if mensagem.texto is None else redigir_cartoes(redigir_links(mensagem.texto))
        linha = repositorio.EnvelopeCifrado(
            ident=ident,
            namespace=namespace,
            id_evento=cifrar_id(chave, id_evento, tabela=_TABELA, linha=ident),
            id_evento_indice=indice,
            canal_id=canal_id,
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
            recebido_em=recebido_em,
            atrasado=atrasado,
            # O contexto vem do span do próprio servidor, nunca de cabeçalho nem do corpo.
            traceparent=contexto_atual(),
            contato=(
                None
                if mensagem.contato is None
                else cifrar(
                    chave, mensagem.contato.encode(), associado=_associado(ident, "contato")
                )
            ),
            dispensado=dispensado,
            opcao_id=(
                None
                if mensagem.opcao_id is None
                else cifrar(
                    chave, mensagem.opcao_id.encode(), associado=_associado(ident, "opcao_id")
                )
            ),
        )
        if not repositorio.inserir(tx, conta, linha) or dispensado:
            return  # o evento já tinha envelope, ou não vai a turno: nenhuma captura
        for posicao, midia in enumerate(mensagem.midias):
            repositorio.inserir_captura(tx, conta, novo_id(), ident, posicao, midia)


def _traceparent(valor: object) -> str | None:
    return valor if isinstance(valor, str) and traceparent_valido(valor) else None


def _envelope(chave: ChaveDaConta, conta: str, linha: Any) -> Envelope:
    ident = uuid.UUID(str(linha["id"]))
    texto_cifrado = linha["texto_cifrado"]
    contato_cifrado = linha["contato_cifrado"]
    opcao_id_cifrado = linha["opcao_id_cifrado"]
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
        traceparent=_traceparent(linha["traceparent"]),
        contato=(
            None
            if contato_cifrado is None
            else decifrar(
                chave, bytes(contato_cifrado), associado=_associado(ident, "contato")
            ).decode()
        ),
        opcao_id=(
            None
            if opcao_id_cifrado is None
            else decifrar(
                chave, bytes(opcao_id_cifrado), associado=_associado(ident, "opcao_id")
            ).decode()
        ),
    )


def _envelope_ou_none(chave: ChaveDaConta, conta: str, linha: Any) -> Envelope | None:
    """O envelope decifrado, ou `None` se algum campo não abre ou não é UTF-8 (sem cadeia)."""
    try:
        return _envelope(chave, conta, linha)
    except (CifraIlegivel, UnicodeDecodeError):
        return None


def _refs(conta: str, linhas: Sequence[Any]) -> list[RefConversa]:
    return [
        RefConversa(
            canal=CanalRef(tenant_id=conta, id=str(linha["canal_id"])),
            conversa=str(linha["conversa"]),
        )
        for linha in linhas
    ]


def conversas_pendentes(
    tx: Connection, *, limite: int, excluir: Sequence[RefConversa] = ()
) -> list[RefConversa]:
    """Conversas da conta da transação com envelope pendente, sem repetição, pela ordem do
    pendente mais antigo.

    `excluir` (até `MAXIMO_EXCLUIDAS`) tira conversas da seleção **antes** do limite: o worker
    passa as reivindicadas ou em recuo, para que elas não ocupem a janela e a fila da conta
    alcance as seguintes (A2 do #69). Conversa de outra conta em `excluir` é ignorada.
    """
    conta = conta_da_transacao(tx)
    refs = list(excluir)
    if not all(type(ref) is RefConversa for ref in refs):
        raise TypeError("excluir precisa ser sequência de RefConversa")
    if len(refs) > MAXIMO_EXCLUIDAS:
        raise ValueError(f"excluir aceita até {MAXIMO_EXCLUIDAS} conversas")
    da_conta = [ref for ref in refs if ref.canal.tenant_id == conta]
    linhas = repositorio.conversas_pendentes(
        tx,
        conta,
        _limite(limite),
        [ref.canal.id for ref in da_conta],
        [ref.conversa for ref in da_conta],
    )
    return _refs(conta, linhas)


def conversas_sem_resposta(
    tx: Connection, *, recebido_antes_de: datetime, limite: int
) -> list[RefConversa]:
    """Conversas da conta cujo envelope pendente mais antigo chegou antes de `recebido_antes_de`
    (UTC; `recebido_em` é o da primeira chegada): cliente sem resposta (critério 6)."""
    if not isinstance(recebido_antes_de, datetime) or recebido_antes_de.utcoffset() is None:
        raise ValueError("recebido_antes_de precisa ter fuso (UTC)")
    conta = conta_da_transacao(tx)
    return _refs(
        conta, repositorio.conversas_atrasadas(tx, conta, recebido_antes_de, _limite(limite))
    )


def _pendentes(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, limite: int
) -> tuple[str, Sequence[Any]]:
    conta = exigir_chave_da_transacao(tx, chave)
    if type(conversa) is not RefConversa:
        raise TypeError("conversa precisa ser RefConversa")
    if conversa.canal.tenant_id != conta:
        return conta, []
    return conta, repositorio.pendentes_da_conversa(
        tx, conta, conversa.canal.id, conversa.conversa, _limite(limite)
    )


def envelopes_pendentes(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, *, limite: int
) -> list[Envelope]:
    """Os pendentes da conversa, na ordem de admissão, decifrados. Conversa de outra conta: `[]`.

    Envelope que não abre levanta `CifraIlegivel`; o worker usa `ler_pendentes`, que o separa.
    """
    conta, linhas = _pendentes(tx, chave, conversa, limite)
    return [_envelope(chave, conta, linha) for linha in linhas]


def ler_pendentes(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, *, limite: int
) -> LeituraDaFila:
    """Como `envelopes_pendentes`, mas decifra envelope a envelope: o que não abre (rotação de
    chave, linha corrompida) vem só pelo id em `ilegiveis`, sem interromper os outros (A2)."""
    conta, linhas = _pendentes(tx, chave, conversa, limite)
    legiveis: list[Envelope] = []
    ilegiveis: list[uuid.UUID] = []
    for linha in linhas:
        envelope = _envelope_ou_none(chave, conta, linha)
        if envelope is None:
            ilegiveis.append(uuid.UUID(str(linha["id"])))
        else:
            legiveis.append(envelope)
    return LeituraDaFila(envelopes=tuple(legiveis), ilegiveis=tuple(ilegiveis))


FALHAS_DE_LEITURA_PADRAO = 3
"""Falhas seguidas de leitura antes de o envelope sair da fila como ilegível (M3)."""


def exigir_ids(envelope_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    ids = list(envelope_ids)
    if not all(isinstance(i, uuid.UUID) for i in ids):
        raise TypeError("envelope_ids precisa ser sequência de UUID")
    return ids


def registrar_leitura(
    tx: Connection, leitura: LeituraDaFila, *, falhas_de_leitura: int = FALHAS_DE_LEITURA_PADRAO
) -> int:
    """Registra o resultado de `ler_pendentes`: cada ilegível soma uma falha e sai da fila
    (`ilegivel_em`) só na `falhas_de_leitura`-ésima falha seguida; cada legível zera as suas.
    Devolve quantos saíram da fila. O envelope fica cifrado para investigação e o operador o
    devolve com `devolver_a_fila`; quem chama emite o alerta (critério 6)."""
    if type(leitura) is not LeituraDaFila:
        raise TypeError("leitura precisa sair de ler_pendentes")
    conta = conta_da_transacao(tx)
    if leitura.envelopes:
        repositorio.zerar_falhas(tx, conta, [e.id for e in leitura.envelopes])
    if not leitura.ilegiveis:
        return 0
    return repositorio.registrar_falhas(
        tx, conta, list(leitura.ilegiveis), _limite(falhas_de_leitura)
    )


def envelopes_ilegiveis(tx: Connection, *, limite: int = 1000) -> list[uuid.UUID]:
    """Ids dos envelopes da conta da transação marcados ilegíveis (para o operador)."""
    conta = conta_da_transacao(tx)
    return [uuid.UUID(str(r["id"])) for r in repositorio.ilegiveis(tx, conta, _limite(limite))]


def devolver_a_fila(tx: Connection, envelope_ids: Sequence[uuid.UUID]) -> int:
    """Ação do operador: devolve à fila os envelopes marcados ilegíveis (depois de corrigir a
    chave, por exemplo), com as falhas zeradas; devolve quantos voltaram. Id de outra conta, ou
    de envelope que não está ilegível, não muda nada (mesma checagem de conta do `rearmar`)."""
    ids = exigir_ids(envelope_ids)
    if not ids:
        return 0
    return repositorio.devolver_a_fila(tx, conta_da_transacao(tx), ids)


def ler_envelope(tx: Connection, chave: ChaveDaConta, envelope_id: uuid.UUID) -> Envelope | None:
    """O envelope, consumido ou não; `None` se não é da conta da transação."""
    conta = exigir_chave_da_transacao(tx, chave)
    linha = repositorio.ler(tx, conta, envelope_id)
    return None if linha is None else _envelope(chave, conta, linha)


def marcar_consumidos(tx: Connection, envelope_ids: Sequence[uuid.UUID]) -> int:
    """Tira da fila os envelopes que um turno consumiu; idempotente; devolve quantos mudaram.

    Id de outra conta não muda nada (RLS e `tenant_id` da transação).
    """
    ids = exigir_ids(envelope_ids)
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
