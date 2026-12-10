"""SQL de `envio`. Recebe a transação de quem chama; nunca confirma nem desfaz (ADR-82).

Tabela em `migrations/core/202612101220_claude_envio_controle.sql`. Nenhum parâmetro leva dado do
cliente: só o id da conversa no core, o controle e a versão.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text


def ler(tx: Connection, conta: str, conversa_id: uuid.UUID) -> tuple[str, int] | None:
    """`(controle, versao)` sem trava; `None` se a conversa não tem linha (bot, versão 0)."""
    linha = tx.execute(
        text(
            "SELECT controle, versao FROM core.envio_controle "
            "WHERE tenant_id = :t AND conversa_id = :c"
        ),
        {"t": conta, "c": conversa_id},
    ).first()
    return None if linha is None else (str(linha[0]), int(linha[1]))


def travar(tx: Connection, conta: str, conversa_id: uuid.UUID) -> tuple[str, int]:
    """Cria a linha (bot, versão 0) se falta e a trava com `FOR UPDATE` até o fim da transação.

    É a serialização comum de tomada, devolução, registro de resposta e admissão de envio
    (ADR-54): quem chega depois espera e lê a versão confirmada.
    """
    tx.execute(
        text(
            "INSERT INTO core.envio_controle (tenant_id, conversa_id, controle, versao) "
            "VALUES (:t, :c, 'bot', 0) ON CONFLICT (tenant_id, conversa_id) DO NOTHING"
        ),
        {"t": conta, "c": conversa_id},
    )
    linha = tx.execute(
        text(
            "SELECT controle, versao FROM core.envio_controle "
            "WHERE tenant_id = :t AND conversa_id = :c FOR UPDATE"
        ),
        {"t": conta, "c": conversa_id},
    ).one()
    return str(linha[0]), int(linha[1])


def trocar(tx: Connection, conta: str, conversa_id: uuid.UUID, controle: str) -> int:
    """Troca o controle da linha já travada e sobe a versão; devolve a versão nova."""
    return int(
        tx.execute(
            text(
                "UPDATE core.envio_controle SET controle = :k, versao = versao + 1, "
                "atualizado_em = clock_timestamp() "
                "WHERE tenant_id = :t AND conversa_id = :c RETURNING versao"
            ),
            {"t": conta, "c": conversa_id, "k": controle},
        ).scalar_one()
    )
