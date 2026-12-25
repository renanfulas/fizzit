"""Pseudo-conta reservada da quarentena de cada célula (ADR-57). Regra pura.

A quarentena mora no schema `core` sob uma conta reservada, `quarentena-<celula>`, para seguir a
RLS por conta sem exceção. Nenhuma rota leva a ela: o diretório recusa vincular conta com o
prefixo `quarentena-`, e o banco recusa esse prefixo nas tabelas de conta da entrada.
"""

from __future__ import annotations

import re

PREFIXO_DA_QUARENTENA = "quarentena-"

# Célula que cabe na conta reservada: os 64 caracteres do id de conta menos o prefixo (ADR-105).
_FORMATO_CELULA = re.compile(r"[a-z0-9-]{1,53}")


def conta_da_quarentena(celula: str) -> str:
    """Conta reservada da quarentena da célula; `ValueError` se a célula não cabe no formato."""
    if not isinstance(celula, str) or not _FORMATO_CELULA.fullmatch(celula):
        raise ValueError("célula fora do formato: minúsculas, dígitos e hífen, até 53")
    return PREFIXO_DA_QUARENTENA + celula


def conta_reservada(conta: str) -> bool:
    """A conta tem o prefixo reservado da quarentena."""
    return conta.startswith(PREFIXO_DA_QUARENTENA)
