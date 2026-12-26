"""Exemplos do contrato de catálogo v1: caminho feliz e casos de borda. Tudo fictício.

São os fatos de ``docs/spikes/catalogo-f1.md``: a carga nova da loja norte muda o preço da torta
pequena e a marca como esgotada.
"""

from __future__ import annotations

from typing import Any

ESCOPO: dict[str, Any] = {
    "marca": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "marca-0001"},
    "loja": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-norte"},
}

TORTA_PEQUENA: dict[str, Any] = {
    "id": "P",
    "nome": "Torta pequena",
    "preco": {"centavos": 1350, "moeda": "BRL"},
    "disponibilidade": "esgotado",
    "grupo": "Torta",
    "variacao": "Pequena",
    "categoria": "Doces",
}
TORTA_GRANDE: dict[str, Any] = {
    "id": "G",
    "nome": "Torta grande",
    "preco": {"centavos": 2450, "moeda": "BRL"},
    "disponibilidade": "disponivel",
    "grupo": "Torta",
    "variacao": "Grande",
    "categoria": "Doces",
}

# Caminho feliz: a carga inteira da loja.
CARGA: dict[str, Any] = {
    "escopo": ESCOPO,
    "moeda": "BRL",
    "itens": [TORTA_PEQUENA, TORTA_GRANDE],
}

# A mesma planilha com "a combinar" no preço da linha 3: nada dela é publicado, nem a linha 2.
RECUSA: dict[str, Any] = {
    "tipo": "carga_recusada",
    "escopo": ESCOPO,
    "erros": [{"linha": 3, "campo": "preco", "motivo": "invalido"}],
    "total_de_erros": 1,
}

# Publicação baseada na versão 1 quando a 2 já vale.
OBSOLETA: dict[str, Any] = {"tipo": "versao_obsoleta", "escopo": ESCOPO, "atual": 2}

# Itens recusados com ValidationError.
ITENS_INVALIDOS: dict[str, dict[str, Any]] = {
    "preço zero": {**TORTA_GRANDE, "preco": {"centavos": 0, "moeda": "BRL"}},
    "preço negativo": {**TORTA_GRANDE, "preco": {"centavos": -1, "moeda": "BRL"}},
    "preço em float": {**TORTA_GRANDE, "preco": {"centavos": 24.5, "moeda": "BRL"}},
    "variação sem grupo": {**TORTA_GRANDE, "grupo": None},
    "grupo sem variação": {**TORTA_GRANDE, "variacao": None},
    "espaço nas pontas": {**TORTA_GRANDE, "nome": " Torta grande"},
    "caractere invisível": {**TORTA_GRANDE, "nome": "Torta\u200bgrande"},
    "quebra de linha": {**TORTA_GRANDE, "descricao": "Serve dez\nfatias"},
    "id com espaço": {**TORTA_GRANDE, "id": "torta G"},
    "disponibilidade em texto livre": {**TORTA_GRANDE, "disponibilidade": "acabou"},
    "campo extra": {**TORTA_GRANDE, "estoque": 3},
}

# Cargas recusadas com ValidationError.
CARGAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "vazia": {**CARGA, "itens": []},
    "id repetido": {
        **CARGA,
        "itens": [TORTA_GRANDE, {**TORTA_GRANDE, "variacao": "Média"}],
    },
    "variação repetida, sem acento nem maiúscula": {
        **CARGA,
        "itens": [
            {**TORTA_GRANDE, "variacao": "Média"},
            {**TORTA_GRANDE, "id": "M", "grupo": "torta", "variacao": "media"},
        ],
    },
    "moeda fora do enum": {**CARGA, "moeda": "XXX"},
    "marca de outra conta": {
        **CARGA,
        "escopo": {**ESCOPO, "marca": {"tenant_id": "conta-bbbbbbbbbbbbbbbbr", "id": "marca-0001"}},
    },
}
