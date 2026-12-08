"""Exemplos do contrato ``Money`` v1: caminho feliz e casos de borda, como payloads JSON.

Valores fictícios. Cada payload inválido traz o motivo da recusa.
"""

from __future__ import annotations

from typing import Any

# Caminho feliz: R$ 42,90 e um desconto de R$ 5,00 (valor negativo é permitido).
PRECO: dict[str, Any] = {"centavos": 4290, "moeda": "BRL"}
DESCONTO: dict[str, Any] = {"centavos": -500, "moeda": "BRL"}
# PRECO somado a DESCONTO dá 3790 centavos em BRL.
TOTAL_ESPERADO: dict[str, Any] = {"centavos": 3790, "moeda": "BRL"}

# Casos de borda: todos recusados com ValidationError.
INVALIDOS: dict[str, dict[str, Any]] = {
    "float, mesmo inteiro": {"centavos": 42.0, "moeda": "BRL"},
    "reais com vírgula em texto": {"centavos": "42,90", "moeda": "BRL"},
    "booleano": {"centavos": True, "moeda": "BRL"},
    "sem moeda": {"centavos": 4290},
    "moeda fora do enum": {"centavos": 4290, "moeda": "XXX"},
    "campo extra": {"centavos": 4290, "moeda": "BRL", "reais": 42.9},
    "acima do bigint": {"centavos": 2**63, "moeda": "BRL"},
}
