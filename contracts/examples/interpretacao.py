"""Exemplos do contrato de interpretação v1: mensagem do cliente e casos de borda.

Dados sintéticos: conversa, mídia e id da mensagem fictícios (``wamid.`` com menos de 24
caracteres, ADR-98), telefone na faixa fictícia ``99999-0000`` e só o número de cartão de teste
publicado pelos provedores. Os dicionários são o que ``MensagemRecebida.model_validate`` recebe;
o corpo do provedor que leva a eles é de cada conector.
"""

from __future__ import annotations

from typing import Any

# Caminho feliz: texto do cliente numa conversa do Chatwoot, sem mídia.
MENSAGEM: dict[str, Any] = {
    "conversa": "conversa-0001",
    "remetente": "5511999990000",
    "id_mensagem": "wamid.ficticio-0001",
    "texto": "Cliente Teste quer dois pães de queijo",
    "midias": (),
}

# Caminho feliz: só mídia (foto do cardápio). ``texto`` é None e a mídia é id opaco, capturada
# depois do commit (ADR-55).
MENSAGEM_SO_MIDIA: dict[str, Any] = MENSAGEM | {"texto": None, "midias": ("anexo-0001",)}

# Borda: o remetente tem forma de cartão e o texto traz um número de cartão de teste. O
# interpretador devolve os dois como vieram; nenhum campo estruturado passa por redigir_cartoes
# (ADR-95), e o texto só é redigido por quem grava (o envelope do core).
MENSAGEM_COM_CARTAO: dict[str, Any] = MENSAGEM | {
    "remetente": "4111111111111111",
    "texto": "meu cartão é 4111 1111 1111 1111",
}

# Borda: ids numéricos curtos ou longos de conversa e de mídia continuam válidos; só a forma de
# telefone (``+`` opcional e 10 a 15 dígitos) é recusada na conversa.
CONVERSAS_VALIDAS: list[str] = ["42", "123456789", "1234567890123456", "conta/7/conversa/42"]

# Borda: evento repetido. A deduplicação pelo id do evento acontece antes do interpretador
# (ADR-71, ADR-96), então a repetição não é interpretada de novo; se fosse, o resultado seria o
# mesmo (o interpretador é determinístico): a mensagem abaixo, igual à primeira.
MENSAGEM_REPETIDA: dict[str, Any] = dict(MENSAGEM)

# Borda: evento que não é mensagem do cliente (status de entrega, mensagem da própria caixa,
# nota interna). O interpretador devolve None: a deduplicação vale e nenhum envelope nasce. Não
# há dicionário: o formato do evento é do provedor (ver ``contracts.fakes.interpretacao``).

# Borda: mensagens recusadas com MensagemInvalida, com só o nome do campo e sem o valor.
MENSAGENS_INVALIDAS: dict[str, tuple[dict[str, Any], str | None]] = {
    "conversa com forma de telefone": (MENSAGEM | {"conversa": "+5511999990000"}, "conversa"),
    "conversa com espaço": (MENSAGEM | {"conversa": "conversa 0001"}, "conversa"),
    "mídia como URL": (MENSAGEM | {"midias": ("https://example.com/anexo-0001",)}, "midias"),
    "mídias como lista": (MENSAGEM | {"midias": ["anexo-0001"]}, "midias"),
    "mais de 32 mídias": (
        MENSAGEM | {"midias": tuple(f"anexo-{i:04d}" for i in range(33))},
        "midias",
    ),
    "remetente vazio": (MENSAGEM | {"remetente": ""}, "remetente"),
    "remetente como número": (MENSAGEM | {"remetente": 5511999990000}, "remetente"),
    "texto com surrogate isolado": (MENSAGEM | {"texto": "oi \ud83d"}, "texto"),
    "texto em bytes": (MENSAGEM | {"texto": b"oi"}, "texto"),
    "id da mensagem com espaço": (MENSAGEM | {"id_mensagem": "wamid. ficticio"}, "id_mensagem"),
    "sem conversa": ({k: v for k, v in MENSAGEM.items() if k != "conversa"}, "conversa"),
    "campo extra de cliente": (MENSAGEM | {"nome_do_contato": "Cliente Teste"}, None),
}
