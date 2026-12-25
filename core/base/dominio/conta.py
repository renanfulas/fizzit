"""Formato do identificador de conta (`tenant_id`), conferido antes de tocar no banco (ADR-18).

Regra pura: usada pela sessão (`infra/sessao.py`) e pela cifra por conta (`dominio/cifra.py`). O
formato é o do contrato `TenantId` (ADR-105).
"""

from __future__ import annotations

from contracts.conta import id_de_conta_valido


class SemConta(Exception):
    """Sessão pedida sem conta válida: levantada antes de tocar no banco (ADR-18)."""


def validar_conta(conta: object) -> str:
    """Devolve a conta se for um id válido (`contracts.conta`); senão levanta `SemConta`."""
    if not isinstance(conta, str) or not conta.strip():
        raise SemConta("transação pedida sem conta (app.tenant_id)")
    if conta != conta.strip():
        raise SemConta("conta com espaço nas bordas")
    if not id_de_conta_valido(conta):
        raise SemConta("conta fora do formato: `conta-`, 16 caracteres e verificador (ADR-105)")
    return conta
