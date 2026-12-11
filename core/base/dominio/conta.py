"""Formato do identificador de conta (`tenant_id`), conferido antes de tocar no banco (ADR-18).

Regra pura: usada pela sessão (`infra/sessao.py`) e pela cifra por conta (`dominio/cifra.py`).
"""

from __future__ import annotations

import re

# Conta: minúsculas, dígitos e hífen ("empresa-xxxx"), até 64 caracteres.
FORMATO_CONTA = re.compile(r"[a-z0-9-]{1,64}")


class SemConta(Exception):
    """Sessão pedida sem conta válida: levantada antes de tocar no banco (ADR-18)."""


def validar_conta(conta: object) -> str:
    """Devolve a conta se estiver no formato `^[a-z0-9-]{1,64}$`; senão levanta `SemConta`."""
    if not isinstance(conta, str) or not conta.strip():
        raise SemConta("transação pedida sem conta (app.tenant_id)")
    if conta != conta.strip():
        raise SemConta("conta com espaço nas bordas")
    if not FORMATO_CONTA.fullmatch(conta):
        raise SemConta("conta fora do formato: minúsculas, dígitos e hífen, até 64 caracteres")
    return conta
