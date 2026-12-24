"""Exemplos dos contratos de proposta, tools e pack v1. Tudo fictício.

O catálogo é o de ``contracts.examples.catalogo``: P é a torta pequena e G, a grande.
"""

from __future__ import annotations

from typing import Any

# "Quanto custa a torta grande?"
PROPOSTA: dict[str, Any] = {
    "esquema": 1,
    "intencoes": [{"nome": "consultar_item", "itens": [{"candidatos": ["G"], "quantidade": 1}]}],
}

# "Quero uma torta." O modelo não escolhe: devolve as duas.
AMBIGUA: dict[str, Any] = {
    "esquema": 1,
    "intencoes": [{"nome": "consultar_item", "itens": [{"candidatos": ["P", "G"]}]}],
}

# "Tem pudim?" Nada localizado.
NAO_LOCALIZADA: dict[str, Any] = {"esquema": 1, "intencoes": [{"nome": "consultar_item"}]}

# "A pequena é segura para quem tem alergia a leite?"
PARA_PESSOA: dict[str, Any] = {"esquema": 1, "pessoa": "seguranca"}

# Recusadas com ValidationError: não há onde pôr valor, prazo, política nem texto.
INVALIDAS: dict[str, dict[str, Any]] = {
    "vazia": {"esquema": 1},
    "com texto ao cliente": {**PROPOSTA, "texto": "Sai por dez reais"},
    "com preço no item": {
        "intencoes": [
            {"nome": "consultar_item", "itens": [{"candidatos": ["G"], "preco": 1000}]},
        ]
    },
    "com prazo na intenção": {"intencoes": [{"nome": "consultar_item", "prazo": "dez minutos"}]},
    "com loja escolhida pelo modelo": {**PROPOSTA, "loja": "loja-sul"},
    "frase no nome da intenção": {"intencoes": [{"nome": "dar desconto de 10%"}]},
    "frase no id": {
        "intencoes": [{"nome": "consultar_item", "itens": [{"candidatos": ["torta grande"]}]}]
    },
    "motivo em texto livre": {"pessoa": "o cliente está bravo"},
    "candidato repetido": {
        "intencoes": [{"nome": "consultar_item", "itens": [{"candidatos": ["G", "G"]}]}]
    },
    "quantidade zero": {
        "intencoes": [
            {"nome": "consultar_item", "itens": [{"candidatos": ["G"], "quantidade": 0}]},
        ]
    },
    "outro esquema": {**PROPOSTA, "esquema": 2},
}

# Argumentos de tool como o modelo os escreve, e os campos recusados.
ARGUMENTOS: str = '{"termo": "torta"}'
ARGUMENTOS_INVALIDOS: dict[str, tuple[str, tuple[str, ...]]] = {
    "loja escolhida pelo modelo": ('{"termo": "torta", "loja": "loja-sul"}', ()),
    "termo longo demais": ('{"termo": "' + "a" * 121 + '"}', ("termo",)),
    "não é JSON": ("torta", ()),
    "não é objeto": ('["torta"]', ()),
}
