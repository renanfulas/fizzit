"""SQL de `conversas`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Tabelas em `migrations/core/202612101210_claude_conversas_turno.sql` (`tentativas` em
`202612101420_claude_conversas_tentativas.sql`; `refeitas` em
`202612221310_claude_conversas_refeitas.sql`; o grupo em
`202612252350_claude_conversas_grupo.sql`). Nenhum parâmetro leva dado do cliente: só ids,
geração, tentativas e prazos.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, RowMapping, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID

_IDS = bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))


def garantir_conversa(
    tx: Connection, conta: str, ident: uuid.UUID, canal_id: str, conversa: str
) -> None:
    """Cria a conversa do core para `(canal_id, conversa)` se ainda não existe."""
    tx.execute(
        text(
            "INSERT INTO core.conversas_conversa (tenant_id, id, canal_id, conversa) "
            "VALUES (:t, :i, :c, :v) ON CONFLICT (tenant_id, canal_id, conversa) DO NOTHING"
        ),
        {"t": conta, "i": ident, "c": canal_id, "v": conversa},
    )


def id_da_conversa(tx: Connection, conta: str, canal_id: str, conversa: str) -> uuid.UUID | None:
    valor = tx.execute(
        text(
            "SELECT id FROM core.conversas_conversa "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v"
        ),
        {"t": conta, "c": canal_id, "v": conversa},
    ).scalar_one_or_none()
    return None if valor is None else uuid.UUID(str(valor))


def ref_da_conversa(tx: Connection, conta: str, conversa_id: uuid.UUID) -> RowMapping | None:
    """`canal_id` e `conversa` da conversa do core, sem trava."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM core.conversas_conversa "
                "WHERE tenant_id = :t AND id = :i"
            ),
            {"t": conta, "i": conversa_id},
        )
        .mappings()
        .first()
    )


def ocupadas(
    tx: Connection, conta: str, agora: datetime, em_aberto: Sequence[uuid.UUID], limite: int
) -> Sequence[RowMapping]:
    """`canal_id` e `conversa` das conversas com reivindicação ou recuo em vigor, e das que esperam
    a resposta anterior terminar (`em_aberto`)."""
    return (
        tx.execute(
            text(
                "SELECT canal_id, conversa FROM core.conversas_conversa "
                "WHERE tenant_id = :t AND (reivindicada_ate > :agora OR id = ANY(:ids)) "
                "ORDER BY reivindicada_ate, id LIMIT :l"
            ).bindparams(_IDS),
            {"t": conta, "agora": agora, "ids": list(em_aberto), "l": limite},
        )
        .mappings()
        .all()
    )


def travar_livre(
    tx: Connection, conta: str, canal_id: str, conversa: str, agora: datetime
) -> tuple[uuid.UUID, int] | None:
    """Trava a conversa se ela está livre (sem reivindicação em vigor) e ninguém a segura agora;
    devolve o id e as tentativas seguidas sem conclusão.

    `SKIP LOCKED`: conversa travada por outra transação é pulada sem esperar.
    """
    linha = tx.execute(
        text(
            "SELECT id, tentativas FROM core.conversas_conversa "
            "WHERE tenant_id = :t AND canal_id = :c AND conversa = :v "
            "AND (reivindicada_ate IS NULL OR reivindicada_ate <= :agora) "
            "FOR UPDATE SKIP LOCKED"
        ),
        {"t": conta, "c": canal_id, "v": conversa, "agora": agora},
    ).first()
    return None if linha is None else (uuid.UUID(str(linha.id)), int(linha.tentativas))


def reivindicar(
    tx: Connection, conta: str, ident: uuid.UUID, ate: datetime, *, tentativa: bool = False
) -> int:
    """Sobe a geração e grava o prazo da conversa já travada; devolve a geração nova.

    `tentativa=True` conta mais uma reivindicação sem conclusão (zerada por `liberar`).
    """
    return int(
        tx.execute(
            text(
                "UPDATE core.conversas_conversa SET geracao = geracao + 1, "
                "reivindicada_ate = :ate, tentativas = tentativas + CAST(:n AS integer) "
                "WHERE tenant_id = :t AND id = :i RETURNING geracao"
            ),
            {"t": conta, "i": ident, "ate": ate, "n": 1 if tentativa else 0},
        ).scalar_one()
    )


def travar_reivindicada(
    tx: Connection, conta: str, ident: uuid.UUID, geracao: int, agora: datetime
) -> bool:
    """Trava a conversa se a reivindicação `geracao` ainda vale (mesma geração e prazo em vigor).

    Espera a trava de outra transação; depois dela, relê a linha (READ COMMITTED) e só devolve
    `True` se a reivindicação seguir valendo.
    """
    valor = tx.execute(
        text(
            "SELECT id FROM core.conversas_conversa WHERE tenant_id = :t AND id = :i "
            "AND geracao = :g AND reivindicada_ate > :agora FOR UPDATE"
        ),
        {"t": conta, "i": ident, "g": geracao, "agora": agora},
    ).scalar_one_or_none()
    return valor is not None


def liberar(tx: Connection, conta: str, ident: uuid.UUID) -> bool:
    """Libera a conversa e zera as tentativas; `False` se a conversa não é da conta."""
    valor = tx.execute(
        text(
            "UPDATE core.conversas_conversa SET reivindicada_ate = NULL, tentativas = 0 "
            "WHERE tenant_id = :t AND id = :i RETURNING id"
        ),
        {"t": conta, "i": ident},
    ).scalar_one_or_none()
    return valor is not None


def soltar(tx: Connection, conta: str, ident: uuid.UUID, geracao: int) -> None:
    """Encerra a reivindicação `geracao` sem concluir: as tentativas continuam contadas."""
    tx.execute(
        text(
            "UPDATE core.conversas_conversa SET reivindicada_ate = NULL "
            "WHERE tenant_id = :t AND id = :i AND geracao = :g"
        ),
        {"t": conta, "i": ident, "g": geracao},
    )


def inserir_turno(
    tx: Connection, conta: str, ident: uuid.UUID, conversa_id: uuid.UUID, geracao: int
) -> bool:
    """Registra o turno; `False` se a geração da conversa já tinha turno."""
    valor = tx.execute(
        text(
            "INSERT INTO core.conversas_turno (tenant_id, id, conversa_id, geracao) "
            "VALUES (:t, :i, :c, :g) "
            "ON CONFLICT (tenant_id, conversa_id, geracao) DO NOTHING RETURNING id"
        ),
        {"t": conta, "i": ident, "c": conversa_id, "g": geracao},
    ).scalar_one_or_none()
    return valor is not None


def inserir_envelope_do_turno(
    tx: Connection, conta: str, turno_id: uuid.UUID, envelope_id: uuid.UUID, posicao: int
) -> None:
    tx.execute(
        text(
            "INSERT INTO core.conversas_turno_envelope (tenant_id, envelope_id, turno_id, posicao) "
            "VALUES (:t, :e, :u, :p)"
        ),
        {"t": conta, "e": envelope_id, "u": turno_id, "p": posicao},
    )


def ha_turno_posterior(tx: Connection, conta: str, turno_id: uuid.UUID) -> bool:
    """Se a conversa já tem, depois desse, outro turno que vale."""
    return bool(
        tx.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM core.conversas_turno u "
                "JOIN core.conversas_turno d ON d.tenant_id = u.tenant_id "
                "AND d.conversa_id = u.conversa_id AND d.geracao > u.geracao "
                "JOIN core.conversas_turno_envelope e ON e.tenant_id = d.tenant_id "
                "AND e.turno_id = d.id AND e.refeitas IS NULL "
                "WHERE u.tenant_id = :t AND u.id = :u)"
            ),
            {"t": conta, "u": turno_id},
        ).scalar_one()
    )


def soltar_envelopes(tx: Connection, conta: str, turno_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """O turno deixa de valer para as mensagens dele; devolve quantas vezes cada uma já foi refeita,
    contando esta. Vazio se o turno não é da conta ou já tinha sido solto."""
    linhas = tx.execute(
        text(
            "UPDATE core.conversas_turno_envelope e SET refeitas = 1 + COALESCE(("
            "SELECT max(a.refeitas) FROM core.conversas_turno_envelope a "
            "WHERE a.tenant_id = e.tenant_id AND a.envelope_id = e.envelope_id), 0) "
            "WHERE e.tenant_id = :t AND e.turno_id = :u AND e.refeitas IS NULL "
            "RETURNING e.envelope_id, e.refeitas"
        ),
        {"t": conta, "u": turno_id},
    )
    return {uuid.UUID(str(linha.envelope_id)): int(linha.refeitas) for linha in linhas}


def refeitas(tx: Connection, conta: str, ids: Sequence[uuid.UUID]) -> int:
    """Quantas vezes a mais refeita das mensagens já foi refeita."""
    return int(
        tx.execute(
            text(
                "SELECT COALESCE(max(refeitas), 0) FROM core.conversas_turno_envelope "
                "WHERE tenant_id = :t AND envelope_id = ANY(:ids) AND refeitas IS NOT NULL"
            ).bindparams(_IDS),
            {"t": conta, "ids": list(ids)},
        ).scalar_one()
    )


def zerar_refeitas(tx: Connection, conta: str, conversa_id: uuid.UUID) -> None:
    tx.execute(
        text(
            "UPDATE core.conversas_turno_envelope e SET refeitas = 0 FROM core.conversas_turno u "
            "WHERE e.tenant_id = :t AND u.tenant_id = e.tenant_id AND u.id = e.turno_id "
            "AND u.conversa_id = :c AND e.refeitas > 0"
        ),
        {"t": conta, "c": conversa_id},
    )


def travar_do_turno(tx: Connection, conta: str, turno_id: uuid.UUID) -> RowMapping | None:
    """Trava a conversa do turno, mesmo reivindicada, e devolve `id`, `canal_id` e `conversa`."""
    return (
        tx.execute(
            text(
                "SELECT c.id, c.canal_id, c.conversa FROM core.conversas_conversa c "
                "JOIN core.conversas_turno u "
                "ON u.tenant_id = c.tenant_id AND u.conversa_id = c.id "
                "WHERE u.tenant_id = :t AND u.id = :u FOR UPDATE OF c"
            ),
            {"t": conta, "u": turno_id},
        )
        .mappings()
        .first()
    )


def grupo_da_conversa(
    tx: Connection, conta: str, conversa_id: uuid.UUID
) -> tuple[str, datetime] | None:
    """`(grupo, atribuida_em)`; `None` se a conversa ainda não foi sorteada."""
    linha = tx.execute(
        text(
            "SELECT grupo, atribuida_em FROM core.conversas_grupo "
            "WHERE tenant_id = :t AND conversa_id = :c"
        ),
        {"t": conta, "c": conversa_id},
    ).first()
    return None if linha is None else (str(linha.grupo), linha.atribuida_em)


def inserir_grupo(
    tx: Connection, conta: str, conversa_id: uuid.UUID, grupo: str, agora: datetime
) -> bool:
    """Grava o grupo sorteado; `False` se a conversa já tinha um, que continua valendo."""
    valor = tx.execute(
        text(
            "INSERT INTO core.conversas_grupo (tenant_id, conversa_id, grupo, atribuida_em) "
            "VALUES (:t, :c, :g, :a) "
            "ON CONFLICT (tenant_id, conversa_id) DO NOTHING RETURNING conversa_id"
        ),
        {"t": conta, "c": conversa_id, "g": grupo, "a": agora},
    ).scalar_one_or_none()
    return valor is not None


def turnos_da_conversa(tx: Connection, conta: str, conversa_id: uuid.UUID) -> Sequence[RowMapping]:
    """Turnos da conversa com os envelopes, na ordem do registro e da posição."""
    return (
        tx.execute(
            text(
                "SELECT t.id AS turno_id, e.envelope_id FROM core.conversas_turno t "
                "JOIN core.conversas_turno_envelope e "
                "ON e.tenant_id = t.tenant_id AND e.turno_id = t.id "
                "WHERE t.tenant_id = :t AND t.conversa_id = :c "
                "ORDER BY t.registrado_em, t.id, e.posicao"
            ),
            {"t": conta, "c": conversa_id},
        )
        .mappings()
        .all()
    )
