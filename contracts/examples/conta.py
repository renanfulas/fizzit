"""Exemplos do contrato de conta v1: contexto e referências, com casos de borda.

Contas fictícias ``empresa-aaaa`` e ``empresa-bbbb``; ids opacos fictícios.
"""

from __future__ import annotations

from typing import Any

# Caminho feliz: contexto da conta e uma loja dela.
CONTEXTO: dict[str, Any] = {"tenant_id": "empresa-aaaa", "fuso_horario": "America/Sao_Paulo"}
LOJA: dict[str, Any] = {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "loja-0001"}
REFERENCIAS: list[dict[str, Any]] = [
    {"tipo": "empresa", "tenant_id": "empresa-aaaa", "id": "empresa-0001"},
    {"tipo": "marca", "tenant_id": "empresa-aaaa", "id": "marca-0001"},
    LOJA,
    {"tipo": "local_estoque", "tenant_id": "empresa-aaaa", "id": "estoque-0001"},
]

# Borda: mesmo id em outra conta. É outra referência, e o contexto da empresa-aaaa a recusa com
# ContaDivergente.
LOJA_DE_OUTRA_CONTA: dict[str, Any] = {
    "tipo": "loja",
    "tenant_id": "empresa-bbbb",
    "id": "loja-0001",
}

# Borda: limites aceitos. A conta segue o formato do core (minúsculas, dígitos e hífen, até 64);
# o id opaco aceita ASCII imprimível sem espaço (letras, dígitos, ".", "_", ":", "-"), até 128.
CONTA_NO_LIMITE: str = "a" * 64
IDS_VALIDOS: list[str] = ["loja-0001", "Loja_01", "sku:0001.v2", "x" * 128]

# Borda: payloads recusados com ValidationError.
CONTEXTOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "sem conta": {"fuso_horario": "America/Sao_Paulo"},
    "conta vazia": {"tenant_id": "", "fuso_horario": "America/Sao_Paulo"},
    "conta com espaço": {"tenant_id": "empresa aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com maiúscula": {"tenant_id": "Empresa-AAAA", "fuso_horario": "America/Sao_Paulo"},
    "conta com sublinhado": {"tenant_id": "empresa_aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com 65 caracteres": {"tenant_id": "a" * 65, "fuso_horario": "America/Sao_Paulo"},
    "conta com NUL": {"tenant_id": "empresa-aaaa\x00", "fuso_horario": "America/Sao_Paulo"},
    "conta com U+200B": {"tenant_id": "empresa​-aaaa", "fuso_horario": "America/Sao_Paulo"},
    "conta com quebra de linha no fim": {
        "tenant_id": "empresa-aaaa\n",
        "fuso_horario": "America/Sao_Paulo",
    },
    "fuso como deslocamento": {"tenant_id": "empresa-aaaa", "fuso_horario": "-03:00"},
    "campo extra": {
        "tenant_id": "empresa-aaaa",
        "fuso_horario": "America/Sao_Paulo",
        "agencia": "agencia-0001",
    },
}
REFERENCIAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "tipo desconhecido": {"tipo": "filial", "tenant_id": "empresa-aaaa", "id": "x-1"},
    "sem conta": {"tipo": "loja", "id": "loja-0001"},
    "id vazio": {"tipo": "marca", "tenant_id": "empresa-aaaa", "id": ""},
    "id com espaço": {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "loja 0001"},
    "id com NUL": {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "loja-0001\x00"},
    "id com U+200B": {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "loja​-0001"},
    "id com acento": {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "loja-praça"},
    "id com 129 caracteres": {"tipo": "loja", "tenant_id": "empresa-aaaa", "id": "x" * 129},
    "id com quebra de linha no fim": {
        "tipo": "loja",
        "tenant_id": "empresa-aaaa",
        "id": "loja-0001\n",
    },
    "conta com maiúscula": {"tipo": "loja", "tenant_id": "EMPRESA-AAAA", "id": "loja-0001"},
    "conta com 65 caracteres": {"tipo": "loja", "tenant_id": "a" * 65, "id": "loja-0001"},
}
