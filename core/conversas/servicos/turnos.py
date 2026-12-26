"""Worker do turno: reivindicação por conversa, com prazo e geração (C0.6; ADR-02, ADR-82, ADR-89).

O `bootstrap/` faz o papel do worker e abre as transações; aqui só se recebe a transação da etapa:

1. `reivindicar(tx)`, na transação curta da conta: pega a conversa livre com o envelope pendente
   mais antigo (`core.entrada.api.conversas_pendentes`, já sem as conversas reivindicadas ou em
   recuo, para que elas não ocupem a janela), trava a linha da conversa com `FOR UPDATE SKIP
   LOCKED`, lê os pendentes dela envelope a envelope na ordem de admissão (até `lote`) e grava o
   prazo, uma geração nova e mais uma tentativa. Envelope que não decifra conta uma falha e a
   conversa recua por `espera`, com o alerta `envelope_ilegivel`; na `falhas_de_leitura`-ésima
   falha seguida ele sai da fila marcado ilegível e os outros seguem (A2 do #69, M3 da revisão);
   o operador o devolve com `core.entrada.api.devolver_a_fila`. Se a leitura inteira
   falha, ela é desfeita por ponto de salvamento (ADR-99) e a conversa recua por `espera`. Conversa
   que chegou ao teto de tentativas sem concluir recua com o alerta `tentativas_esgotadas`. A que
   tem resposta ainda na outbox, num canal que confere, espera ela terminar (ADR-110).
2. Modelo e rede ficam fora de qualquer transação (F1 e C0.9; nesta tarefa o turno só é
   registrado).
3. `concluir(tx, reivindicacao)`, na transação curta de escrita: revalida geração e prazo com a
   trava da conversa; se perdeu, devolve `None` sem mudar nada. Se vale, registra o turno, tira os
   envelopes da fila (`core.entrada.api.marcar_consumidos`), libera a conversa e zera as
   tentativas. Se um humano respondeu durante a etapa 2 e a leitura já tirou uma mensagem da fila,
   devolve `None` sem registrar o turno e libera a conversa: não há resposta a dar a ela.

`refazer(tx, origem)` é a porta `core.efeitos.api.RefazResposta`: a resposta caiu, sem envio, porque
a conversa mudou depois da última mensagem vista. Na transação que a encerra, as mensagens dela
voltam à fila e a conversa espera uma leitura nova; o turno seguinte considera tudo.

`vigiar(tx)` (tarefa agendada) alerta `sem_resposta` para cada conversa cujo pendente mais antigo
passou de `sem_resposta`; `rearmar(tx, conversa_id)` é a ação do operador que zera as tentativas
e as respostas refeitas.

Nada aqui loga.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection

from contracts.canal import CanalRef
from core.base.api import (
    ChaveDaConta,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
    ponto_de_salvamento,
)
from core.conversas.dominio.turno import (
    MODULO_DO_ALERTA,
    AlertaDoTurno,
    LimitesDoTurno,
    MotivoDoAlertaDoTurno,
    Reivindicacao,
    TurnoRegistrado,
    turno_da_origem,
)
from core.conversas.infra import repositorio
from core.efeitos.api import registrar_alerta
from core.entrada import api as entrada
from core.envio import api as envio
from core.observabilidade.api import contexto_atual, iniciar_span, retomar_contexto

__all__ = ["Turnos", "listar_turnos", "rearmar", "ref_da_conversa"]


class _ForaDaFila(Exception):
    """Uma mensagem da reivindicação já não está na fila."""


class Turnos:
    """Reivindica e conclui turnos. Não guarda conexão, engine nem trava entre chamadas: dois
    `Turnos` (dois processos do worker) disputam pelo banco.

    `chaves(conta)` devolve a chave da conta sem I/O (roda com a transação aberta). `alertar`
    recebe os `AlertaDoTurno` (o `bootstrap/` liga ao destino de alerta durável, issue #63);
    exceção dele não muda o turno e é contada em `alertas_nao_entregues`, como no despachante da
    C0.4d. Sem `alertar`, todo alerta conta como não entregue.
    """

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        relogio: Callable[[], datetime],
        limites: LimitesDoTurno,
        alertar: Callable[[AlertaDoTurno], None] | None = None,
    ) -> None:
        if type(limites) is not LimitesDoTurno:
            raise TypeError("limites precisa ser LimitesDoTurno")
        self._chaves = chaves
        self._relogio = relogio
        self._limites = limites
        self._alertar = alertar
        self.alertas_nao_entregues = 0

    def _emitir(self, motivo: MotivoDoAlertaDoTurno, conta: str, conversa_id: uuid.UUID) -> None:
        alerta = AlertaDoTurno(motivo=motivo, conta=conta, conversa_id=conversa_id)
        if self._alertar is None:
            self.alertas_nao_entregues += 1
            return
        try:
            self._alertar(alerta)
        except Exception:  # noqa: BLE001 - o coletor de alertas não decide o turno
            self.alertas_nao_entregues += 1

    @property
    def limites(self) -> LimitesDoTurno:
        return self._limites

    def __repr__(self) -> str:
        return "Turnos()"

    def _agora(self) -> datetime:
        agora = self._relogio()
        if not isinstance(agora, datetime) or agora.utcoffset() is None:
            raise ValueError("o relógio precisa devolver data com fuso (UTC)")
        return agora.astimezone(UTC)

    def _ocupadas(self, tx: Connection, conta: str, agora: datetime) -> list[entrada.RefConversa]:
        return [
            entrada.RefConversa(
                canal=CanalRef(tenant_id=conta, id=str(linha["canal_id"])),
                conversa=str(linha["conversa"]),
            )
            for linha in repositorio.ocupadas(
                tx,
                conta,
                agora,
                envio.conversas_com_resposta_em_aberto(tx, limite=entrada.MAXIMO_EXCLUIDAS),
                entrada.MAXIMO_EXCLUIDAS,
            )
        ]

    def reivindicar(self, tx: Connection) -> Reivindicacao | None:
        """Etapa 1 do turno; ver o docstring do módulo. `None` se não há conversa livre."""
        conta = conta_da_transacao(tx)
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        agora = self._agora()
        limites = self._limites
        candidatas = entrada.conversas_pendentes(
            tx, limite=limites.varredura, excluir=self._ocupadas(tx, conta, agora)
        )
        for ref in candidatas:
            repositorio.garantir_conversa(tx, conta, novo_id(), ref.canal.id, ref.conversa)
            travada = repositorio.travar_livre(tx, conta, ref.canal.id, ref.conversa, agora)
            if travada is None:
                continue
            conversa_id, tentativas = travada
            # De novo, agora com a conversa travada: a resposta anterior pode ter caído e devolvido
            # as mensagens depois da seleção.
            if envio.resposta_em_aberto(tx, conversa_id) or entrada.espera_releitura(tx, ref):
                continue
            if tentativas >= limites.tentativas:
                # Turno que nunca conclui: para, com alerta, até o operador rearmar. A geração
                # nova invalida uma conclusão atrasada durante o recuo.
                repositorio.reivindicar(tx, conta, conversa_id, agora + limites.espera)
                self._emitir(MotivoDoAlertaDoTurno.TENTATIVAS_ESGOTADAS, conta, conversa_id)
                continue
            try:
                with ponto_de_salvamento(tx):
                    # Antes da fila: a resposta de humano gravada entre as duas consultas não pode
                    # contar como vista.
                    vista = entrada.ultima_vista(tx, chave, ref)
                    leitura = entrada.ler_pendentes(tx, chave, ref, limite=limites.lote)
                    separados = entrada.registrar_leitura(
                        tx, leitura, falhas_de_leitura=limites.falhas_de_leitura
                    )
            except Exception:  # noqa: BLE001 - conversa ilegível recua; a fila da conta segue
                repositorio.reivindicar(tx, conta, conversa_id, agora + limites.espera)
                self._emitir(MotivoDoAlertaDoTurno.ENVELOPE_ILEGIVEL, conta, conversa_id)
                continue
            if leitura.ilegiveis:
                self._emitir(MotivoDoAlertaDoTurno.ENVELOPE_ILEGIVEL, conta, conversa_id)
                if separados < len(leitura.ilegiveis):
                    # Ilegível ainda abaixo do teto de falhas (erro talvez transitório, como uma
                    # chave errada do cofre): a conversa inteira recua, sem pular a ordem, e a
                    # próxima falha só conta depois de `espera`.
                    repositorio.reivindicar(tx, conta, conversa_id, agora + limites.espera)
                    continue
            if not leitura.envelopes:
                continue
            if (
                repositorio.refeitas(tx, conta, [e.id for e in leitura.envelopes])
                >= limites.refeitas
            ):
                # Parada até um humano responder ou o operador rearmar. O alerta de `refazer` sai
                # uma vez; este repete a cada recuo e cobre o limite que baixou no meio.
                repositorio.reivindicar(tx, conta, conversa_id, agora + limites.espera)
                self._emitir(MotivoDoAlertaDoTurno.REFEITAS_ESGOTADAS, conta, conversa_id)
                continue
            # A fila retoma o trace gravado no envelope mais antigo (o da entrada), não um novo.
            with (
                retomar_contexto(leitura.envelopes[0].traceparent),
                iniciar_span(
                    "conversas.fila",
                    {
                        "fizzit.modulo": "conversas",
                        "fizzit.etapa": "claim",
                        "fizzit.tenant": conta,
                        "fizzit.conversa_id": str(conversa_id),
                        "fizzit.itens": len(leitura.envelopes),
                    },
                ),
            ):
                geracao = repositorio.reivindicar(
                    tx, conta, conversa_id, agora + limites.reivindicacao, tentativa=True
                )
                if vista is not None:
                    entrada.fixar_vista(tx, chave, ref, vista)
                return Reivindicacao(
                    conta=conta,
                    conversa_id=conversa_id,
                    conversa=ref,
                    geracao=geracao,
                    envelopes=leitura.envelopes,
                    traceparent=contexto_atual(),
                    ultima_vista=vista,
                )
        return None

    def concluir(self, tx: Connection, reivindicacao: Reivindicacao) -> TurnoRegistrado | None:
        """Etapa 3 do turno; ver o docstring do módulo. `None` se a reivindicação não vale mais."""
        if type(reivindicacao) is not Reivindicacao:
            raise TypeError("reivindicacao precisa sair de reivindicar")
        conta = conta_da_transacao(tx)
        if conta != reivindicacao.conta:
            return None
        with (
            retomar_contexto(reivindicacao.traceparent),
            iniciar_span(
                "conversas.turno",
                {
                    "fizzit.modulo": "conversas",
                    "fizzit.etapa": "aplicacao",
                    "fizzit.tenant": conta,
                    "fizzit.conversa_id": str(reivindicacao.conversa_id),
                },
            ),
        ):
            return self._concluir(tx, conta, reivindicacao)

    def _concluir(
        self, tx: Connection, conta: str, reivindicacao: Reivindicacao
    ) -> TurnoRegistrado | None:
        agora = self._agora()
        conversa_id = reivindicacao.conversa_id
        if not repositorio.travar_reivindicada(
            tx, conta, conversa_id, reivindicacao.geracao, agora
        ):
            return None
        turno_id = novo_id()
        ids = tuple(envelope.id for envelope in reivindicacao.envelopes)
        try:
            with ponto_de_salvamento(tx):
                if not repositorio.inserir_turno(
                    tx, conta, turno_id, conversa_id, reivindicacao.geracao
                ):
                    return None
                if entrada.marcar_consumidos(tx, ids) != len(ids):
                    raise _ForaDaFila
                for posicao, envelope_id in enumerate(ids):
                    repositorio.inserir_envelope_do_turno(tx, conta, turno_id, envelope_id, posicao)
        except _ForaDaFila:
            # Um humano respondeu durante a etapa 2. O que sobrou na fila vai ao próximo turno.
            repositorio.liberar(tx, conta, conversa_id)
            return None
        repositorio.liberar(tx, conta, conversa_id)
        return TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=ids)

    def soltar(self, tx: Connection, reivindicacao: Reivindicacao) -> None:
        """Desiste do turno sem concluir. As mensagens seguem na fila, a conversa fica livre já e a
        tentativa conta: quem desiste sempre para no teto, com alerta."""
        conta = conta_da_transacao(tx)
        if conta == reivindicacao.conta:
            repositorio.soltar(tx, conta, reivindicacao.conversa_id, reivindicacao.geracao)

    def refazer(self, tx: Connection, origem: str) -> bool:
        """`core.efeitos.api.RefazResposta`; ver o docstring do módulo. `False` se `origem` não é de
        um turno da conta que ainda vale, ou se a conversa já teve outro turno depois dele."""
        conta = conta_da_transacao(tx)
        turno_id = turno_da_origem(origem)
        if turno_id is None:
            return False
        conversa = repositorio.travar_do_turno(tx, conta, turno_id)
        if conversa is None:
            return False
        # Só a resposta que uma pessoa reenviou cai com um turno depois dela: a conversa já andou, e
        # devolver as mensagens antigas geraria mais uma resposta (ADR-131).
        if repositorio.ha_turno_posterior(tx, conta, turno_id):
            return False
        soltos = repositorio.soltar_envelopes(tx, conta, turno_id)
        if not soltos:
            return False
        ref = entrada.RefConversa(
            canal=CanalRef(tenant_id=conta, id=str(conversa["canal_id"])),
            conversa=str(conversa["conversa"]),
        )
        if entrada.devolver_para_releitura(tx, ref, list(soltos)) != len(soltos):
            # Desfaz tudo: a resposta termina com o alerta `recusado`, e não com mensagem perdida.
            raise RuntimeError("nem toda mensagem do turno voltou à fila")
        conversa_id = uuid.UUID(str(conversa["id"]))
        vezes = max(soltos.values())
        # A geração nova também invalida uma reivindicação em curso, que não viu estas mensagens.
        repositorio.reivindicar(
            tx, conta, conversa_id, self._agora() + self._limites.pausa_ao_refazer * vezes
        )
        if vezes >= self._limites.refeitas:
            registrar_alerta(
                tx,
                modulo=MODULO_DO_ALERTA,
                motivo=MotivoDoAlertaDoTurno.REFEITAS_ESGOTADAS.value,
                referencia=conversa_id,
            )
        return True

    def vigiar(self, tx: Connection) -> int:
        """Alerta `sem_resposta` para cada conversa da conta (até `varredura`) cujo envelope
        pendente mais antigo chegou há mais de `sem_resposta`; devolve quantas (critério 6).

        Tarefa agendada do `bootstrap/`, numa transação curta da conta.
        """
        conta = conta_da_transacao(tx)
        limite = self._agora() - self._limites.sem_resposta
        atrasadas = entrada.conversas_sem_resposta(
            tx, recebido_antes_de=limite, limite=self._limites.varredura
        )
        for ref in atrasadas:
            repositorio.garantir_conversa(tx, conta, novo_id(), ref.canal.id, ref.conversa)
            conversa_id = repositorio.id_da_conversa(tx, conta, ref.canal.id, ref.conversa)
            if conversa_id is not None:
                self._emitir(MotivoDoAlertaDoTurno.SEM_RESPOSTA, conta, conversa_id)
        return len(atrasadas)


def rearmar(tx: Connection, conversa_id: uuid.UUID) -> bool:
    """Ação do operador: zera as tentativas e as respostas refeitas e libera a conversa parada por
    `tentativas_esgotadas` ou `refeitas_esgotadas`; `False` se a conversa não é da conta."""
    if not isinstance(conversa_id, uuid.UUID):
        raise TypeError("conversa_id precisa ser UUID")
    conta = conta_da_transacao(tx)
    if not repositorio.liberar(tx, conta, conversa_id):
        return False
    repositorio.zerar_refeitas(tx, conta, conversa_id)
    return True


def ref_da_conversa(tx: Connection, conversa_id: uuid.UUID) -> entrada.RefConversa | None:
    """O canal e o id no provedor da conversa do core; `None` se ela não é da conta."""
    conta = conta_da_transacao(tx)
    linha = repositorio.ref_da_conversa(tx, conta, conversa_id)
    if linha is None:
        return None
    return entrada.RefConversa(
        canal=CanalRef(tenant_id=conta, id=str(linha["canal_id"])), conversa=str(linha["conversa"])
    )


def listar_turnos(tx: Connection, conversa_id: uuid.UUID) -> list[TurnoRegistrado]:
    """Turnos da conversa, na ordem em que foram registrados."""
    conta = conta_da_transacao(tx)
    turnos: dict[uuid.UUID, list[uuid.UUID]] = {}
    for linha in repositorio.turnos_da_conversa(tx, conta, conversa_id):
        turno_id = uuid.UUID(str(linha["turno_id"]))
        turnos.setdefault(turno_id, []).append(uuid.UUID(str(linha["envelope_id"])))
    return [
        TurnoRegistrado(turno_id=turno_id, conversa_id=conversa_id, envelopes=tuple(envelopes))
        for turno_id, envelopes in turnos.items()
    ]
