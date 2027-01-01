"""Exemplos do contrato de disponibilidade v1. Dados fictícios."""

from __future__ import annotations

from typing import Any

_ESCOPO: dict[str, Any] = {
    "marca": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "marca-0001"},
    "loja": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-norte"},
}
_APPS: list[dict[str, Any]] = [
    {"id": "app-um", "nome": "App Um"},
    {"id": "app-dois", "nome": "App Dois"},
]
_ITEM: dict[str, Any] = {"item": "M", "nome": "Milkshake de morango"}

PEDIDO: dict[str, Any] = {
    "chave": "mensagem-0001",
    "acao": "pausar",
    "escopo": _ESCOPO,
    "pessoa": "pessoa-0001",
    "itens": ["M"],
}

REVISAO: dict[str, Any] = {
    "escopo": _ESCOPO,
    "pessoa": "pessoa-0001",
    "revisao": 1,
    "acao": "pausar",
    "itens": [_ITEM],
    "apps": _APPS,
    "versao_esperada": 0,
    "criada_em": "2027-01-15T12:00:00Z",
    "valida_ate": "2027-01-15T12:10:00Z",
}

COMANDO: dict[str, Any] = {
    "acao": "pausar",
    "escopo": _ESCOPO,
    "pessoa": "pessoa-0001",
    "revisao": 1,
    "itens": ["M"],
    "versao_esperada": 0,
    "valida_ate": "2027-01-15T12:10:00Z",
    "via": "sim",
    "dita_em": "2027-01-15T12:01:00Z",
}

PAUSAS: dict[str, Any] = {
    "escopo": _ESCOPO,
    "versao": 1,
    "itens": [{**_ITEM, "pausado_por": "pessoa-0001", "pausado_em": "2027-01-15T12:01:00Z"}],
}

APLICADA: dict[str, Any] = {
    "recibo": {
        "escopo": _ESCOPO,
        "pessoa": "pessoa-0001",
        "revisao": 1,
        "acao": "pausar",
        "itens": ["M"],
        "via": "sim",
        "versao": 1,
        "aplicado_em": "2027-01-15T12:01:00Z",
    },
    "agora": [{**_ITEM, "situacao": "pausado"}],
    "ajustes_a_mao": [{"app": app, "itens": ["M"]} for app in _APPS],
    "repetido": False,
}
