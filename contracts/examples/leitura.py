"""Exemplos do ``LeitorDeConversas`` v1: mensagens, encerramentos, listagens e casos de borda.

Conta fictícia ``conta-aaaaaaaaaaaaaaaag``; ids, textos e horários fictícios. Os dicionários são o
que o ``model_validate`` de cada modelo recebe; o formato do provedor é de cada conector.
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

# Caminho feliz: a pessoa da equipe respondeu, encerrou o atendimento e só depois o cliente
# escreveu. Um item da página é mais novo que o encerramento: a mensagem do cliente é do bot.
PAGINA_COM_ENCERRAMENTO: dict[str, Any] = PAGINA_DE_MENSAGENS | {
    "encerramentos": [{"id": "encerramento-0002", "mais_novas": 1}],
}

# Borda: o encerramento cai entre duas páginas e vem nas duas, no mesmo lugar e com o mesmo id.
PAGINAS_COM_ENCERRAMENTO_NA_BORDA: tuple[dict[str, Any], dict[str, Any]] = (
    PAGINA_DE_MENSAGENS | {"encerramentos": [{"id": "encerramento-0001", "mais_novas": 2}]},
    {
        "itens": [MENSAGEM_SEM_CONTEUDO],
        "encerramentos": [{"id": "encerramento-0001", "mais_novas": 0}],
    },
)

# Borda: encerramentos que PAGINA_DE_MENSAGENS, de dois itens, recusa com ValidationError.
ENCERRAMENTOS_INVALIDOS: dict[str, list[dict[str, Any]]] = {
    "além dos itens": [{"id": "encerramento-0001", "mais_novas": 3}],
    "do mais antigo para o mais novo": [
        {"id": "encerramento-0001", "mais_novas": 2},
        {"id": "encerramento-0002", "mais_novas": 1},
    ],
    "repetido na página": [
        {"id": "encerramento-0001", "mais_novas": 1},
        {"id": "encerramento-0001", "mais_novas": 2},
    ],
    "posição negativa": [{"id": "encerramento-0001", "mais_novas": -1}],
    "posição em texto": [{"id": "encerramento-0001", "mais_novas": "1"}],
    "posição booleana": [{"id": "encerramento-0001", "mais_novas": True}],
    "sem posição": [{"id": "encerramento-0001"}],
    "id com espaço": [{"id": "encerramento 0001", "mais_novas": 1}],
    "campo extra": [{"id": "encerramento-0001", "mais_novas": 1, "por": "Atendente Teste"}],
}

# Borda: mensagens recusadas com ValidationError, sem o valor na mensagem do erro.
MENSAGENS_INVALIDAS: dict[str, dict[str, Any]] = {
    "cliente sem conteúdo": {k: v for k, v in MENSAGEM_DO_CLIENTE.items() if k != "recebida"},
    "conteúdo de humano": MENSAGEM_DO_CLIENTE | {"autor": "humano"},
    "hora sem fuso": MENSAGEM_DO_HUMANO | {"escrita_em": "2027-01-04T11:45:00"},
    "autor desconhecido": MENSAGEM_DO_HUMANO | {"autor": "sistema"},
    "id com espaço": MENSAGEM_DO_HUMANO | {"id": "mensagem 0002"},
    "campo extra": MENSAGEM_DO_HUMANO | {"texto": "Resposta da equipe"},
}
