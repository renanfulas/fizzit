"""Exemplos do contrato de conta v1: contexto e referências, com casos de borda.

Contas fictícias ``conta-aaaaaaaaaaaaaaaag`` e ``conta-bbbbbbbbbbbbbbbbr``; ids opacos fictícios.
"""

from __future__ import annotations

from typing import Any

# Caminho feliz: contexto da conta e uma loja dela.
CONTEXTO: dict[str, Any] = {
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "fuso_horario": "America/Sao_Paulo",
}
LOJA: dict[str, Any] = {"tipo": "loja", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-0001"}
REFERENCIAS: list[dict[str, Any]] = [
    {"tipo": "empresa", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "empresa-0001"},
    {"tipo": "marca", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "marca-0001"},
    LOJA,
    {"tipo": "local_estoque", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "estoque-0001"},
]

# Borda: mesmo id em outra conta. É outra referência, e o contexto da conta-aaaaaaaaaaaaaaaag a
# recusa com ContaDivergente.
LOJA_DE_OUTRA_CONTA: dict[str, Any] = {
    "tipo": "loja",
    "tenant_id": "conta-bbbbbbbbbbbbbbbbr",
    "id": "loja-0001",
}

# Borda: limites aceitos. O id de conta mais longo é o da quarentena, com 64 caracteres (ADR-105);
# o id opaco aceita ASCII imprimível sem espaço (letras, dígitos, ".", "_", ":", "-"), até 128.
CONTA_NO_LIMITE: str = "quarentena-" + "a" * 53
IDS_VALIDOS: list[str] = ["loja-0001", "Loja_01", "sku:0001.v2", "x" * 128]

# Borda: payloads recusados com ValidationError.
CONTEXTOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "sem conta": {"fuso_horario": "America/Sao_Paulo"},
    "conta vazia": {"tenant_id": "", "fuso_horario": "America/Sao_Paulo"},
    "conta no formato anterior": {
        "tenant_id": "empresa-xxxx",
        "fuso_horario": "America/Sao_Paulo",
    },
    "conta com verificador errado": {
        "tenant_id": "conta-aaaaaaaaaaaaaaaa0",
        "fuso_horario": "America/Sao_Paulo",
    },
    "conta com espaço": {"tenant_id": "empresa aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com maiúscula": {"tenant_id": "Empresa-AAAA", "fuso_horario": "America/Sao_Paulo"},
    "conta com sublinhado": {"tenant_id": "empresa_aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com 65 caracteres": {"tenant_id": "a" * 65, "fuso_horario": "America/Sao_Paulo"},
    "conta com NUL": {
        "tenant_id": "conta-aaaaaaaaaaaaaaaag\x00",
        "fuso_horario": "America/Sao_Paulo",
    },
    "conta com U+200B": {"tenant_id": "empresa​-aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com quebra de linha no fim": {
        "tenant_id": "conta-aaaaaaaaaaaaaaaag\n",
        "fuso_horario": "America/Sao_Paulo",
    },
    "fuso como deslocamento": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "fuso_horario": "-03:00"},
    "campo extra": {
        "tenant_id": "conta-aaaaaaaaaaaaaaaag",
        "fuso_horario": "America/Sao_Paulo",
        "agencia": "agencia-0001",
    },
}
REFERENCIAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "tipo desconhecido": {"tipo": "filial", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "x-1"},
    "sem conta": {"tipo": "loja", "id": "loja-0001"},
    "id vazio": {"tipo": "marca", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": ""},
    "id com espaço": {"tipo": "loja", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja 0001"},
    "id com NUL": {"tipo": "loja", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-0001\x00"},
    "id com U+200B": {"tipo": "loja", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja​-0001"},
    "id com acento": {"tipo": "loja", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-praça"},
    "id com 129 caracteres": {
        "tipo": "loja",
        "tenant_id": "conta-aaaaaaaaaaaaaaaag",
        "id": "x" * 129,
    },
    "id com quebra de linha no fim": {
        "tipo": "loja",
        "tenant_id": "conta-aaaaaaaaaaaaaaaag",
        "id": "loja-0001\n",
    },
    "conta com maiúscula": {"tipo": "loja", "tenant_id": "EMPRESA-AAAA", "id": "loja-0001"},
    "conta com 65 caracteres": {"tipo": "loja", "tenant_id": "a" * 65, "id": "loja-0001"},
}
