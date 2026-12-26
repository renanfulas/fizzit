"""O que uma pessoa pode fazer com a operação escalada: devolvê-la à fila ou encerrá-la (ADR-131).

Quem pode decidir é conferido pelo módulo dono da ação, na mesma transação; aqui só muda a operação.
Recebe a transação da etapa e nunca confirma nem desfaz (ADR-82). Nada aqui loga.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, text

from core.efeitos.dominio.escaladas import (
    MOTIVO_DESCARTADA,
    MOTIVOS_SEM_SAIDA,
    EfeitosTravados,
    EscaladaMudou,
    OperacaoEscalada,
)
from core.efeitos.dominio.modelos import RefAgregado
from core.efeitos.infra.repositorio import TABELA, efeitos_travados, serializar_restauracao


def listar_escaladas(tx: Connection, *, acao: str) -> list[OperacaoEscalada]:
    """As operações de `acao` da conta que esperam decisão, da mais antiga."""
    linhas = tx.execute(
        text(
            f"SELECT id, agregado_tipo, agregado_id, motivo, atualizada_em, saida_incerta "
            f"FROM {TABELA} WHERE estado = 'escalada' AND acao = :a ORDER BY id"
        ),
        {"a": acao},
    ).all()
    return [
        OperacaoEscalada(
            operacao_id=linha.id,
            agregado=RefAgregado(tipo=linha.agregado_tipo, id=linha.agregado_id),
            motivo=linha.motivo,
            desde=linha.atualizada_em,
            saida_incerta=linha.saida_incerta,
        )
        for linha in linhas
    ]


def reenviar_escalada(tx: Connection, operacao_id: UUID, *, acao: str, desde: datetime) -> None:
    """Devolve a operação à fila, com a mesma chave e as contagens zeradas.

    Não dispensa conferência nenhuma: a admissão confere de novo as precondições, e o provedor, a
    conversa e a janela. Se ela pode ter saído antes, isso fica guardado para a próxima escalada.
    Levanta `EfeitosTravados` com a conta travada e `EscaladaMudou` se ela não está mais escalada
    desde `desde`.
    """
    # Sem a mesma trava, uma restauração iniciada no meio não veria a operação voltar à fila e a
    # deixaria sair na liberação, sem passar pela leitura no provedor.
    serializar_restauracao(tx)
    if efeitos_travados(tx):
        raise EfeitosTravados("a conta está com os envios travados")
    _mudar(
        tx,
        "estado = 'pendente', motivo = NULL, recusas = 0, primeira_recusa_em = NULL, "
        "sem_vaga_desde = NULL, carencia_ate = NULL, da_restauracao = false, "
        "saida_incerta = saida_incerta OR motivo IS NULL OR motivo <> ALL(:sem_saida)",
        {"i": operacao_id, "a": acao, "sem_saida": sorted(MOTIVOS_SEM_SAIDA)},
        desde,
    )


def descartar_escalada(tx: Connection, operacao_id: UUID, *, acao: str, desde: datetime) -> None:
    """Encerra a operação sem enviar; o prazo da carga dela passa a contar (ADR-130). Levanta
    `EscaladaMudou` como `reenviar_escalada`; vale também com a conta travada."""
    _mudar(
        tx,
        "estado = 'bloqueada', motivo = :m",
        {"i": operacao_id, "a": acao, "m": MOTIVO_DESCARTADA},
        desde,
    )


def _mudar(tx: Connection, mudanca: str, parametros: dict[str, object], desde: datetime) -> None:
    if not isinstance(desde, datetime) or desde.utcoffset() is None:
        raise ValueError("desde precisa ser data com fuso")
    mudou = tx.execute(
        text(
            f"UPDATE {TABELA} SET {mudanca}, proxima_em = NULL, prazo_de_reconciliacao = NULL, "
            "atualizada_em = now() "
            "WHERE id = :i AND acao = :a AND estado = 'escalada' AND atualizada_em = :d"
        ),
        parametros | {"d": desde},
    )
    if mudou.rowcount != 1:
        raise EscaladaMudou("a operação não está mais escalada como foi vista")
