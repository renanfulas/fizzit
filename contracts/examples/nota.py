"""Exemplos da nota privada v1. Tudo fictício."""

from __future__ import annotations

from typing import Any

CONVERSA: dict[str, Any] = {
    "canal": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "canal-0001"},
    "id": "42",
}
PEDIDO: dict[str, Any] = {
    "chave": "nota-0001",
    "conversa": CONVERSA,
    "texto": "Sugestão: temos o item pedido. Confirme a quantidade com o cliente.",
}
PUBLICADA: dict[str, Any] = {"chave": "nota-0001", "conversa": CONVERSA, "id_externo": "1001"}

# Recusados com ValidationError.
PEDIDOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "escolhe a visibilidade": {**PEDIDO, "privada": False},
    "leva destinatário": {**PEDIDO, "destinatario": "5511999990000"},
    "telefone como conversa": {**PEDIDO, "conversa": {**CONVERSA, "id": "5511999990000"}},
    "sem conversa": {k: v for k, v in PEDIDO.items() if k != "conversa"},
    "sem chave": {k: v for k, v in PEDIDO.items() if k != "chave"},
    "texto vazio": {**PEDIDO, "texto": ""},
}
