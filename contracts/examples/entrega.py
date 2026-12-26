"""Exemplos do contrato de entrega v1. Tudo fictício; nenhum provedor foi escolhido."""

from __future__ import annotations

from typing import Any

LOJA: dict[str, Any] = {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-norte"}


def _brl(centavos: int) -> dict[str, Any]:
    return {"centavos": centavos, "moeda": "BRL"}


def _ponto(nome: str, numero: str) -> dict[str, Any]:
    return {
        "nome": nome,
        "telefone": "+5511999990000",
        "endereco": {
            "logradouro": "Rua Exemplo",
            "numero": numero,
            "bairro": "Bairro Exemplo",
            "cidade": "Cidade Exemplo",
            "uf": "SP",
            "cep": "00000000",
        },
    }


COTACAO: dict[str, Any] = {
    "id_externo": "cot-0001",
    "custo": _brl(900),
    "expira_em": "2027-01-15T12:35:00Z",
}

# O cliente pagou a taxa da revisão (R$ 6,00); a loja paga ao provedor o custo cotado (R$ 9,00).
DESPACHO: dict[str, Any] = {
    "chave": "despacho-0001",
    "loja": LOJA,
    "pedido": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "pedido-0001"},
    "revisao": 2,
    "ordem": 1,
    "cotacao": COTACAO,
    "coleta": _ponto("Loja Teste", "1"),
    "destino": _ponto("Cliente Teste", "100"),
    "itens": [{"nome": "Torta pequena", "quantidade": 2}],
    "valor_dos_itens": _brl(2500),
}

SOLICITADA: dict[str, Any] = {
    "chave": "despacho-0001",
    "loja": LOJA,
    "id_externo": "ent-0001",
    "estado": "solicitada",
    "custo": _brl(900),
    "lida_em": "2027-01-15T12:30:00Z",
}
COLETADA: dict[str, Any] = {
    **SOLICITADA,
    "estado": "coletada",
    "rastreio": "https://rastreio.example.com/ent-0001",
    "lida_em": "2027-01-15T12:45:00Z",
}
ENTREGUE: dict[str, Any] = {**SOLICITADA, "estado": "entregue", "lida_em": "2027-01-15T13:00:00Z"}

# O provedor não cancela depois da coleta: a entrega segue viva, e não se despacha outra.
CANCELAMENTO_NEGADO: dict[str, Any] = {"cancelada": False, "entrega": COLETADA}

# Recusados com ValidationError.
DESPACHOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "sem cotação": {k: v for k, v in DESPACHO.items() if k != "cotacao"},
    "sem ordem": {k: v for k, v in DESPACHO.items() if k != "ordem"},
    "cotação sem validade": {
        **DESPACHO,
        "cotacao": {k: v for k, v in COTACAO.items() if k != "expira_em"},
    },
    "custo negativo": {**DESPACHO, "cotacao": {**COTACAO, "custo": _brl(-1)}},
    "pedido de outra conta": {
        **DESPACHO,
        "pedido": {"tenant_id": "conta-bbbbbbbbbbbbbbbbr", "id": "pedido-0001"},
    },
    "campo de um provedor": {**DESPACHO, "manifest_reference": "x"},
}
ENTREGAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "estado do provedor sem tradução": {**SOLICITADA, "estado": "pickup_complete"},
    "rastreio sem https": {**SOLICITADA, "rastreio": "javascript:alert(1)"},
    "leitura sem fuso": {**SOLICITADA, "lida_em": "2027-01-15T12:30:00"},
}
CANCELAMENTOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "cancelada com a entrega viva": {**CANCELAMENTO_NEGADO, "cancelada": True},
}
