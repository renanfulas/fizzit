"""Exemplos do ``LeitorDeConversas`` v1: página de mensagens, listagens e casos de borda.

Conta fictícia ``empresa-aaaa``; ids, textos e horários fictícios. Os dicionários são o que o
``model_validate`` de cada modelo recebe; o formato do provedor é de cada conector.
"""

from __future__ import annotations

from typing import Any

from contracts.examples.canal import CONVERSA, ENVIO_NA_CONVERSA
from contracts.examples.interpretacao import MENSAGEM

# Caminho feliz: a mensagem do cliente traz o conteúdo e o contato para quem se responde. O id é o
# do provedor da leitura; ``recebida.id_mensagem`` é o do canal de origem.
MENSAGEM_DO_CLIENTE: dict[str, Any] = {
    "id": "mensagem-0003",
    "autor": "cliente",
    "escrita_em": "2027-01-04T11:50:00+00:00",
    "recebida": MENSAGEM | {"conversa": CONVERSA["id"], "contato": "contato-ficticio-0001"},
}
MENSAGEM_DO_HUMANO: dict[str, Any] = {
    "id": "mensagem-0002",
    "autor": "humano",
    "escrita_em": "2027-01-04T11:45:00+00:00",
}

# Caminho feliz: página da mais nova para a mais antiga. ``proxima`` não é None: há mais.
PAGINA_DE_MENSAGENS: dict[str, Any] = {
    "itens": [MENSAGEM_DO_CLIENTE, MENSAGEM_DO_HUMANO],
    "proxima": "cursor-0002",
}

# Caminho feliz: a resposta leva a última mensagem vista. Se cliente ou humano escrever antes do
# envio, a resposta é recusada com "conversa_mudou" e nada sai.
ENVIO_COM_ULTIMA_VISTA: dict[str, Any] = ENVIO_NA_CONVERSA | {
    "chave_idempotencia": "outbox-0006",
    "ultima_vista": MENSAGEM_DO_CLIENTE["id"],
}

# Caminho feliz: conversa em que o cliente espera resposta desde a mensagem dele.
CONVERSA_EM_ESPERA: dict[str, Any] = {
    "conversa": CONVERSA,
    "alterada_em": "2027-01-04T11:50:00+00:00",
    "esperando_desde": "2027-01-04T11:50:00+00:00",
}
# Borda: ninguém espera resposta.
CONVERSA_RESPONDIDA: dict[str, Any] = {
    "conversa": CONVERSA | {"id": "4218"},
    "alterada_em": "2027-01-04T11:40:00+00:00",
}

# Borda: saudação automática depois da mensagem do cliente. Não muda a conversa: a resposta com
# ENVIO_COM_ULTIMA_VISTA sai.
MENSAGEM_AUTOMATICA: dict[str, Any] = {
    "id": "mensagem-0004",
    "autor": "automatica",
    "escrita_em": "2027-01-04T11:50:01+00:00",
}

# Borda: localização de um cliente cujo id no canal de origem o provedor não tem. O contrato não
# representa o conteúdo, mas a mensagem não some; ``id_mensagem`` repete o id da leitura.
MENSAGEM_SEM_CONTEUDO: dict[str, Any] = {
    "id": "mensagem-0001",
    "autor": "cliente",
    "escrita_em": "2027-01-04T11:40:00+00:00",
    "recebida": MENSAGEM_DO_CLIENTE["recebida"] | {"id_mensagem": "mensagem-0001", "texto": None},
}

# Borda: a leitura repetida traz a mesma mensagem com o mesmo id; quem lê a reconhece por ele.
PAGINA_RELIDA: dict[str, Any] = {"itens": [MENSAGEM_AUTOMATICA, *PAGINA_DE_MENSAGENS["itens"]]}

# Borda: mensagens recusadas com ValidationError, sem o valor na mensagem do erro.
MENSAGENS_INVALIDAS: dict[str, dict[str, Any]] = {
    "cliente sem conteúdo": {k: v for k, v in MENSAGEM_DO_CLIENTE.items() if k != "recebida"},
    "conteúdo de humano": MENSAGEM_DO_CLIENTE | {"autor": "humano"},
    "hora sem fuso": MENSAGEM_DO_HUMANO | {"escrita_em": "2027-01-04T11:45:00"},
    "autor desconhecido": MENSAGEM_DO_HUMANO | {"autor": "sistema"},
    "id com espaço": MENSAGEM_DO_HUMANO | {"id": "mensagem 0002"},
    "campo extra": MENSAGEM_DO_HUMANO | {"texto": "Resposta da equipe"},
}
