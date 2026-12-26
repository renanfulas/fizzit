"""Ponto de entrada da decisão do gerente sobre o envio escalado (issue #137, ADR-131).

O sistema escala a mensagem quando desiste de tentar sozinho. O gerente vê o que espera, reenvia ou
descarta. `pessoa` é a identidade que quem chama **já autenticou** (ADR-91): ainda não há tela,
botão nem rota, e nada aqui confere quem está do outro lado.

    for envio in escalados.listar(engine, conta, pessoa=gerente):
        escalados.reenviar(engine, conta, envio, pessoa=gerente)   # ou descartar

Só este módulo abre e confirma transação aqui (ADR-82). Nada loga.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, Engine

from core.autorizacao.api import Decisao
from core.base.api import transacao
from core.conversas import api as conversas
from core.entrada.api import RefConversa
from core.envio import api as envio


@dataclass(frozen=True)
class EnvioEscalado:
    """O que o gerente precisa para decidir, sem dado do cliente. `conversa` diz onde olhar no
    Chatwoot; `pode_ter_saido` avisa que reenviar pode mandar a mesma mensagem duas vezes."""

    operacao_id: UUID
    conversa: RefConversa | None
    motivo: str | None
    desde: datetime
    pode_ter_saido: bool


def listar(engine: Engine, conta: str, *, pessoa: UUID) -> list[EnvioEscalado]:
    """Os envios da conta que esperam decisão, do mais antigo. `PermissionError` para quem não
    decide."""
    with transacao(engine, conta, somente_leitura=True) as tx:
        return [
            EnvioEscalado(
                operacao_id=escalada.operacao_id,
                conversa=conversas.ref_da_conversa(tx, escalada.agregado.id),
                motivo=escalada.motivo,
                desde=escalada.desde,
                pode_ter_saido=escalada.pode_ter_saido,
            )
            for escalada in envio.listar_escalados(tx, pessoa)
        ]


def reenviar(engine: Engine, conta: str, escalado: EnvioEscalado, *, pessoa: UUID) -> None:
    """Devolve à fila o envio que a pessoa viu; o worker o manda na próxima volta, se ele ainda
    couber na conversa. Levanta `PermissionError`, `EscaladaMudou` ou `EfeitosTravados`."""
    _decidir(
        engine,
        conta,
        lambda tx: envio.reenviar_escalado(tx, pessoa, escalado.operacao_id, desde=escalado.desde),
    )


def descartar(engine: Engine, conta: str, escalado: EnvioEscalado, *, pessoa: UUID) -> None:
    """Encerra sem enviar o envio que a pessoa viu. Levanta `PermissionError` ou `EscaladaMudou`."""
    _decidir(
        engine,
        conta,
        lambda tx: envio.descartar_escalado(tx, pessoa, escalado.operacao_id, desde=escalado.desde),
    )


def _decidir(engine: Engine, conta: str, decidir: Callable[[Connection], Decisao]) -> None:
    with transacao(engine, conta) as tx:
        decisao = decidir(tx)
    # Só depois do commit: levantar dentro da transação apagaria a auditoria da recusa.
    if not decisao.permitido:
        raise PermissionError("só o gerente decide sobre o envio escalado")
