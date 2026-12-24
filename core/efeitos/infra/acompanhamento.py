"""Releitura do status de entrega de um envio aceito (ADR-116, #204).

O provedor aceita a mensagem e pode recusá-la depois. O acompanhamento nasce na transação que
encerra a operação como `aceita` e segue o padrão do despacho: reserva curta, leitura sem transação
e conclusão curta (ADR-89). A primeira falha alerta e encerra; nada é reenviado. Vencido o prazo sem
confirmação, a última leitura decide: indeterminada também alerta, mesmo depois de `enviada`. Se
ela nem chega a ser concluída, a vigia encerra o acompanhamento e alerta.

Recebe a transação da etapa e nunca confirma, desfaz nem abre outra (ADR-82).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from contracts.canal import DeliveryStatus
from contracts.status_de_entrega import StatusLido
from core.base.api import ChaveDaConta, CifraIlegivel, decifrar
from core.efeitos.dominio.modelos import (
    ClasseDoEfeito,
    LeituraDeStatus,
    LimitesDoAcompanhamento,
    MotivoDoAlerta,
    id_externo_valido,
)
from core.efeitos.infra.repositorio import TABELA, associado_da_carga

_CONFIRMADOS = frozenset({DeliveryStatus.ENTREGUE, DeliveryStatus.LIDA})


def agendar(
    tx: Connection, operacao_id: UUID, *, agora: datetime, limites: LimitesDoAcompanhamento
) -> None:
    """Agenda a primeira leitura, se a operação é `aceita` e a ação dela é acompanhada."""
    tx.execute(
        text(
            f"UPDATE {TABELA} SET status_proxima_em = :p, status_vence_em = :v "
            "WHERE id = :i AND estado = 'aceita' AND acao = ANY(:acoes)"
        ),
        {
            "i": operacao_id,
            "p": agora + min(limites.intervalos[0], limites.prazo),
            "v": agora + limites.prazo,
            "acoes": sorted(limites.acoes),
        },
    )


def reservar(
    tx: Connection,
    conta: str,
    chave: ChaveDaConta,
    *,
    agora: datetime,
    reserva: timedelta,
    limite: int,
) -> list[LeituraDeStatus]:
    """Reserva até `limite` leituras devidas. Quem cai sem concluir as deixa voltar em `reserva`."""
    ate = agora + reserva
    linhas = tx.execute(
        text(
            "WITH devidas AS ("
            f"  SELECT id FROM {TABELA} WHERE status_proxima_em <= :agora "
            "   ORDER BY status_proxima_em, id LIMIT :lim FOR UPDATE SKIP LOCKED"
            f") UPDATE {TABELA} o SET status_proxima_em = :ate FROM devidas "
            "WHERE o.id = devidas.id RETURNING o.id, o.acao, o.classe, o.destinatario, "
            "o.chave_idempotencia, o.id_externo, o.carga_cifrada, o.status_vence_em, o.traceparent"
        ),
        {"agora": agora, "ate": ate, "lim": limite},
    ).all()
    leituras = []
    for linha in sorted(linhas, key=lambda linha: linha.id):
        try:
            carga = decifrar(
                chave, bytes(linha.carga_cifrada), associado=associado_da_carga(linha.id)
            )
        except CifraIlegivel:
            carga = b""  # sem a carga não há o que ler: fica indeterminada, e o prazo alerta
        leituras.append(
            LeituraDeStatus(
                conta=conta,
                operacao_id=linha.id,
                acao=linha.acao,
                classe=ClasseDoEfeito(linha.classe),
                destinatario=linha.destinatario,
                chave_idempotencia=linha.chave_idempotencia,
                id_externo=id_externo_valido(linha.id_externo),
                carga=carga,
                reservada_ate=ate,
                final=agora >= linha.status_vence_em,
                traceparent=linha.traceparent,
            )
        )
    return leituras


def concluir(
    tx: Connection,
    leitura: LeituraDeStatus,
    lido: StatusLido | None,
    *,
    agora: datetime,
    limites: LimitesDoAcompanhamento,
    espera: timedelta,
) -> MotivoDoAlerta | None:
    """Grava o que a leitura disse e devolve o alerta que nasce dela, na mesma transação.

    `lido` é `None` quando nada foi lido (pool sem vaga): a leitura volta depois de `espera`, e a
    do fim do prazo continua sendo a do fim.
    """
    parametros = {"i": leitura.operacao_id, "r": leitura.reservada_ate}
    if lido is None:
        tx.execute(
            text(
                f"UPDATE {TABELA} SET status_proxima_em = :p "
                "WHERE id = :i AND status_proxima_em = :r"
            ),
            {**parametros, "p": agora + espera},
        )
        return None
    if lido.status is DeliveryStatus.FALHOU:
        # Vale mesmo de uma reserva vencida, inclusive depois de outra leitura ter encerrado: o
        # provedor disse que falhou. Uma vez só.
        falhou = tx.execute(
            text(
                f"UPDATE {TABELA} SET status_proxima_em = NULL, status_de_entrega = 'falhou', "
                "codigo_da_falha = :c, atualizada_em = now() "
                "WHERE id = :i AND status_vence_em IS NOT NULL "
                "AND status_de_entrega IS DISTINCT FROM 'falhou'"
            ),
            {**parametros, "c": lido.codigo_erro},
        )
        return MotivoDoAlerta.FALHA_NA_ENTREGA if falhou.rowcount == 1 else None
    linha = tx.execute(
        text(
            f"SELECT status_leituras, status_vence_em FROM {TABELA} "
            "WHERE id = :i AND status_proxima_em = :r FOR UPDATE"
        ),
        parametros,
    ).first()
    if linha is None:
        return None  # outra leitura já concluiu ou reservou de novo
    leituras = int(linha.status_leituras) + 1
    proxima: datetime | None = None
    if lido.status not in _CONFIRMADOS and not leitura.final:
        intervalo = limites.intervalos[min(leituras, len(limites.intervalos) - 1)]
        proxima = min(agora + intervalo, linha.status_vence_em)
    tx.execute(
        text(
            f"UPDATE {TABELA} SET status_proxima_em = :p, status_leituras = :n, "
            "status_de_entrega = coalesce(:s, status_de_entrega), atualizada_em = now() "
            "WHERE id = :i AND status_proxima_em = :r"
        ),
        {
            **parametros,
            "p": proxima,
            "n": leituras,
            "s": None if lido.status is None else lido.status.value,
        },
    )
    if leitura.final and lido.status is None:
        return MotivoDoAlerta.ENTREGA_SEM_LEITURA
    return None


def vencidos(tx: Connection, *, agora: datetime) -> list[UUID]:
    """Os acompanhamentos em aberto com o prazo vencido."""
    linhas = tx.execute(
        text(
            f"SELECT id FROM {TABELA} "
            "WHERE status_proxima_em IS NOT NULL AND status_vence_em <= :agora"
        ),
        {"agora": agora},
    ).all()
    return [linha.id for linha in linhas]


def encerrar_parados(tx: Connection, operacoes: list[UUID]) -> list[Any]:
    """Encerra os acompanhamentos ainda em aberto entre `operacoes` e os devolve.

    Vale para qualquer causa: a etapa de leitura parada ou falhando, sem vaga no pool ou sem chave.
    """
    if not operacoes:
        return []
    return list(
        tx.execute(
            text(
                f"UPDATE {TABELA} SET status_proxima_em = NULL, atualizada_em = now() "
                "WHERE status_proxima_em IS NOT NULL AND id = ANY(:ids) "
                "RETURNING id, acao, classe"
            ),
            {"ids": operacoes},
        ).all()
    )
