"""Exemplos do contrato de pedido v1. Tudo fictício.

O catálogo é o de ``contracts.examples.catalogo``: P é a torta pequena e G, a grande.
"""

from __future__ import annotations

from typing import Any


def _brl(centavos: int) -> dict[str, Any]:
    return {"centavos": centavos, "moeda": "BRL"}


def _linha(item: str, nome: str, quantidade: int, centavos: int) -> dict[str, Any]:
    return {
        "item": item,
        "nome": nome,
        "quantidade": quantidade,
        "unitario": _brl(centavos),
        "origem": {"tipo": "catalogo", "id": item, "versao": "7"},
    }


LINHA_COM_VARIACAO = _linha("P", "Torta", 2, 1250) | {"variacao": "Pequena"}

# Duas tortas pequenas e uma grande, com cupom e entrega: 2500 + 2200 - 500 + 600.
PRECO: dict[str, Any] = {
    "linhas": [_linha("P", "Torta pequena", 2, 1250), _linha("G", "Torta grande", 1, 2200)],
    "ajustes": [
        {
            "nome": "Cupom de estreia",
            "valor": _brl(-500),
            "origem": {"tipo": "cupom", "id": "cupom-0001", "versao": "3"},
        }
    ],
    "taxas": [
        {
            "tipo": "entrega",
            "nome": "Entrega no bairro",
            "valor": _brl(600),
            "origem": {"tipo": "tabela_de_taxa", "id": "zona-1", "versao": "3"},
        }
    ],
    "total": _brl(4800),
}

PEDIDO: dict[str, Any] = {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "pedido-0001"}
LOJA: dict[str, Any] = {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "loja-norte"}
ESCOPO: dict[str, Any] = {
    "marca": {"tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "marca-0001"},
    "loja": LOJA,
}

REVISAO: dict[str, Any] = {
    "pedido": PEDIDO,
    "revisao": 2,
    "versao": 2,
    "escopo": ESCOPO,
    "cliente": "contato-0001",
    "modalidade": "entrega",
    "destino": "endereco-0001",
    "preco": PRECO,
    "versao_do_catalogo": 7,
    "versao_da_configuracao": "3",
    "criada_em": "2027-01-15T12:00:00Z",
    "valida_ate": "2027-01-15T12:30:00Z",
}

# A equipe toca "Iniciar preparo" no aviso de pagamento confirmado.
INICIAR_PREPARO: dict[str, Any] = {
    "acao": "iniciar_preparo",
    "chave": "toque-0001",
    "pedido": PEDIDO,
    "loja": LOJA,
    "revisao": 2,
    "versao_esperada": 5,
    "valida_ate": "2027-01-15T18:00:00Z",
    "ator": {"tipo": "equipe", "id": "pessoa-0001"},
}

# O cliente toca "Confirmar e pagar" na página do link. A chave nasce do pedido e da revisão.
CONFIRMAR_PELO_LINK: dict[str, Any] = {
    "acao": "confirmar",
    "chave": "confirma-pedido-0001-2",
    "pedido": PEDIDO,
    "loja": LOJA,
    "revisao": 2,
    "versao_esperada": 2,
    "valida_ate": "2027-01-15T12:30:00Z",
    "ator": {"tipo": "cliente", "id": "contato-0001"},
    "origem": "link",
    "pagador": {"email": "cliente@example.com"},
}
# Outra pessoa com o mesmo link digita outro e-mail: é repetição, e vale o primeiro.
CONFIRMAR_DE_NOVO: dict[str, Any] = {
    **CONFIRMAR_PELO_LINK,
    "pagador": {"email": "outro@example.com"},
}
# O provedor recusou o e-mail. A chave nasce da tentativa de cobrança recusada.
CORRIGIR_EMAIL: dict[str, Any] = {
    **CONFIRMAR_PELO_LINK,
    "acao": "corrigir_email",
    "chave": "corrige-pedido-0001-2-1",
    "versao_esperada": 4,
    "pagador": {"email": "certo@example.com"},
}

# O mesmo toque chega de novo depois de o pedido ser cancelado: o recibo é história e o estado
# atual diz para não preparar.
REPETICAO: dict[str, Any] = {
    "tipo": "aplicado",
    "recibo": {
        "chave": "toque-0001",
        "acao": "iniciar_preparo",
        "pedido": PEDIDO,
        "revisao": 2,
        "de": "pago",
        "para": "em_preparo",
        "versao": 6,
        "ator": {"tipo": "equipe", "id": "pessoa-0001"},
        "aplicado_em": "2027-01-15T12:20:00Z",
    },
    "atual": {
        "pedido": PEDIDO,
        "loja": LOJA,
        "revisao": 2,
        "estado": "cancelado",
        "versao": 7,
        "atualizado_em": "2027-01-15T12:25:00Z",
    },
    "repetido": True,
}

# Recusados com ValidationError.
PRECOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "total que não é a soma": {**PRECO, "total": _brl(4799)},
    "desconto maior que o pedido": {
        "linhas": [_linha("P", "Torta pequena", 1, 1250)],
        "ajustes": [{**PRECO["ajustes"][0], "valor": _brl(-1251)}],
        "total": _brl(-1),
    },
    "ajuste com origem no catálogo": {
        **PRECO,
        "ajustes": [
            {**PRECO["ajustes"][0], "origem": {"tipo": "catalogo", "id": "P", "versao": "7"}}
        ],
    },
    "linha com origem de outro item": {
        **PRECO,
        "linhas": [
            {**PRECO["linhas"][0], "origem": {"tipo": "catalogo", "id": "G", "versao": "7"}},
            PRECO["linhas"][1],
        ],
    },
    "linha sem origem": {
        **PRECO,
        "linhas": [
            {k: v for k, v in PRECO["linhas"][0].items() if k != "origem"},
            PRECO["linhas"][1],
        ],
    },
    "item repetido": {
        "linhas": [_linha("P", "Torta pequena", 1, 1250), _linha("P", "Torta pequena", 1, 1250)],
        "total": _brl(2500),
    },
    "valor em float": {**PRECO, "total": _brl(4800) | {"centavos": 4800.0}},
}

REVISOES_INVALIDAS: dict[str, dict[str, Any]] = {
    "entrega sem taxa declarada": {
        **REVISAO,
        "preco": {**PRECO, "taxas": [], "total": _brl(4200)},
    },
    "retirada com destino": {**REVISAO, "modalidade": "retirada"},
    "loja de outra conta": {
        **REVISAO,
        "pedido": {**PEDIDO, "tenant_id": "conta-bbbbbbbbbbbbbbbbr"},
    },
    "sem validade": {k: v for k, v in REVISAO.items() if k != "valida_ate"},
}

COMANDOS_INVALIDOS: dict[str, dict[str, Any]] = {
    **{
        f"sem {campo}": {k: v for k, v in INICIAR_PREPARO.items() if k != campo}
        for campo in ("chave", "pedido", "loja", "revisao", "versao_esperada", "valida_ate", "ator")
    },
    "cliente inicia preparo": {
        **INICIAR_PREPARO,
        "ator": {"tipo": "cliente", "id": "contato-0001"},
    },
    "aviso de pagamento inicia preparo": {
        **INICIAR_PREPARO,
        "ator": {"tipo": "rotina", "id": "rotina-pagamento"},
    },
    "pagamento sem valor conferido": {
        **INICIAR_PREPARO,
        "acao": "registrar_pagamento",
        "ator": {"tipo": "rotina", "id": "rotina-pagamento"},
    },
    "loja de outra conta": {
        **INICIAR_PREPARO,
        "loja": {**LOJA, "tenant_id": "conta-bbbbbbbbbbbbbbbbr"},
    },
    "pagador fora do link": {**CONFIRMAR_PELO_LINK, "origem": "conversa"},
    "pagador sem origem": {k: v for k, v in CONFIRMAR_PELO_LINK.items() if k != "origem"},
    "correção sem pagador": {k: v for k, v in CORRIGIR_EMAIL.items() if k != "pagador"},
    "equipe corrige o e-mail": {**CORRIGIR_EMAIL, "ator": {"tipo": "equipe", "id": "pessoa-0001"}},
    "origem em ação da equipe": {**INICIAR_PREPARO, "origem": "link"},
    "validade sem fuso": {**INICIAR_PREPARO, "valida_ate": "2027-01-15T18:00:00"},
    "ator com forma de telefone": {
        **INICIAR_PREPARO,
        "ator": {"tipo": "equipe", "id": "5511999990000"},
    },
}
