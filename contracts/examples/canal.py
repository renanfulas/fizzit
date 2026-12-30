"""Exemplos do ``ChannelTransport`` v1: capacidades por canal, envios, recibo e casos de borda.

Capacidades transcritas do levantamento X0.5 (``docs/spikes/canais.md``). O que lá está como
condicional ou não verificado fica ``None`` (vale como sem suporte). Conta fictícia
``conta-aaaaaaaaaaaaaaaag``; contatos e ids fictícios.
"""

from __future__ import annotations

from typing import Any

CANAL: dict[str, Any] = {
    "tipo": "canal",
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "id": "canal-0001",
}
MARCA: dict[str, Any] = {
    "tipo": "marca",
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "id": "marca-0001",
}
CONTATO: dict[str, Any] = {"canal": CANAL, "id_no_canal": "contato-ficticio-0001"}

# WhatsApp Cloud API: tudo documentado, menos a quantidade de botões de resposta por template: o
# X0.5 registra que templates os aceitam, sem o número, então ``max_botoes_de_template`` fica fora
# (não verificado). Janela de 24 h; fora dela e no envio proativo, só template.
CAPACIDADES_WHATSAPP: dict[str, Any] = {
    "identidade": "telefone",
    "politica": {
        "janela_segundos": 86400,
        "fora_da_janela": "so_template",
        "envio_proativo": "so_template",
    },
    "max_botoes": 3,
    "max_opcoes_lista": 10,
    "tipos_de_midia": ["imagem", "audio", "video", "documento"],
    "templates": True,
    "status_informados": ["entregue", "lida", "falhou"],
}

# Canal fictício que já ensaiou os botões de template: declara quantos aceita (número fictício).
CAPACIDADES_COM_BOTOES_DE_TEMPLATE: dict[str, Any] = CAPACIDADES_WHATSAPP | {
    "max_botoes_de_template": 3
}

# API genérica: cada integração declara o que o sistema conectado garante. Aqui, uma integração
# sem janela, que aceita envio a qualquer hora, só texto e escolha em lista, sem aviso de status.
CAPACIDADES_API_GENERICA: dict[str, Any] = {
    "identidade": "id_escopado",
    "politica": {"fora_da_janela": "livre", "envio_proativo": "livre"},
    "max_botoes": 0,
    "max_opcoes_lista": 20,
    "tipos_de_midia": [],
    "templates": False,
    "status_informados": [],
}

# Instagram: botões, lista, templates, fora da janela e envio proativo não verificados no X0.5;
# imagem e documento documentados; janela normal de 24 h.
CAPACIDADES_INSTAGRAM: dict[str, Any] = {
    "identidade": "id_escopado",
    "politica": {"janela_segundos": 86400},
    "tipos_de_midia": ["imagem", "documento"],
}

# Site (canal futuro): nada verificado; só a identidade é conhecida. Não envia nada no v1.
CAPACIDADES_SITE: dict[str, Any] = {"identidade": "conta_autenticada"}

DESCRICAO: dict[str, Any] = {
    "canal": CANAL,
    "dono": MARCA,
    "capacidades": CAPACIDADES_COM_BOTOES_DE_TEMPLATE,
}

# Caminho feliz: texto dentro da janela (contato escreveu 10 min antes).
INSTANTE_DO_ENVIO = "2027-01-04T12:00:00+00:00"
ENVIO_TEXTO: dict[str, Any] = {
    "destinatario": CONTATO,
    "conteudo": {"tipo": "texto", "corpo": "Seu pedido foi recebido."},
    "chave_idempotencia": "outbox-0001",
    "ultima_entrada_em": "2027-01-04T11:50:00+00:00",
}

# Caminho feliz no Chatwoot (ADR-108): a resposta vai à conversa em que o cliente escreveu, a
# mesma de MensagemRecebida.conversa; o transporte cria a mensagem nela e em nenhuma outra.
CONVERSA: dict[str, Any] = {"canal": CANAL, "id": "4217"}
ENVIO_NA_CONVERSA: dict[str, Any] = ENVIO_TEXTO | {
    "chave_idempotencia": "outbox-0005",
    "conversa": CONVERSA,
}

# Caminho feliz: confirmação por botão. O id da opção vai direto ao kernel quando escolhido.
ENVIO_CONFIRMACAO: dict[str, Any] = {
    "destinatario": CONTATO,
    "conteudo": {
        "tipo": "escolha",
        "corpo": "Confirma o pedido?",
        "opcoes": [
            {"id": "confirmar:rascunho-0001:3", "rotulo": "Confirmar"},
            {"id": "alterar:rascunho-0001:3", "rotulo": "Alterar"},
        ],
    },
    "chave_idempotencia": "outbox-0002",
    "ultima_entrada_em": "2027-01-04T11:50:00+00:00",
}

# Caminho feliz: fora da janela, só template passa.
ENVIO_TEMPLATE_FORA_DA_JANELA: dict[str, Any] = {
    "destinatario": CONTATO,
    "conteudo": {
        "tipo": "template",
        "nome": "aviso_de_atraso",
        "idioma": "pt_BR",
        "parametros": ["20 minutos"],
    },
    "chave_idempotencia": "outbox-0003",
    "ultima_entrada_em": "2027-01-02T09:00:00+00:00",
}

# Caminho feliz: aviso à equipe por template com dois botões de resposta, na ordem do template
# aprovado. O rótulo é do template; o id é uma referência opaca (no canal da equipe, a assinada da
# ADR-91) e volta em MensagemRecebida.opcao_id quando alguém toca.
# Canal sem ``max_botoes_de_template`` declarado recusa com ConteudoNaoSuportado.
ENVIO_TEMPLATE_COM_BOTOES: dict[str, Any] = {
    "destinatario": CONTATO,
    "conteudo": {
        "tipo": "template",
        "nome": "novo_pedido",
        "idioma": "pt_BR",
        "parametros": ["0001"],
        "botoes": [{"id": "ref-ficticia-aceitar-0001"}, {"id": "ref-ficticia-recusar-0001"}],
    },
    "chave_idempotencia": "outbox-0006",
    "ultima_entrada_em": "2027-01-02T09:00:00+00:00",
}

RECIBO: dict[str, Any] = {
    "chave_idempotencia": "outbox-0001",
    "canal": CANAL,
    "id_externo": "ext-0001",
    "status": "enviada",
    "atualizado_em": INSTANTE_DO_ENVIO,
}

# Borda: contato escreveu exatamente 24 h antes. A janela já fechou: texto recebe ForaDaJanela.
ENVIO_NO_LIMITE_DA_JANELA: dict[str, Any] = ENVIO_TEXTO | {
    "chave_idempotencia": "outbox-0004",
    "ultima_entrada_em": "2027-01-03T12:00:00+00:00",
}

# Borda: duplicata. O mesmo envio repetido devolve o mesmo recibo; a mesma chave com outro
# conteúdo recebe ChaveDeIdempotenciaReutilizada.
ENVIO_COM_CHAVE_REPETIDA: dict[str, Any] = ENVIO_TEXTO | {
    "conteudo": {"tipo": "texto", "corpo": "Outro texto."}
}

# Borda: avisos de status fora de ordem. Aplicados em sequência ao RECIBO, terminam em "lida":
# "entregue" depois de "lida" é ignorado, e "falhou" depois de "entregue" também.
STATUS_FORA_DE_ORDEM: list[dict[str, Any]] = [
    {"status": "lida", "em": "2027-01-04T12:02:00+00:00"},
    {"status": "entregue", "em": "2027-01-04T12:01:00+00:00"},
    {"status": "falhou", "em": "2027-01-04T12:03:00+00:00", "codigo_erro": "erro-ficticio"},
]


def _template_com_botoes(*botoes: dict[str, Any]) -> dict[str, Any]:
    conteudo = ENVIO_TEMPLATE_COM_BOTOES["conteudo"] | {"botoes": list(botoes)}
    return ENVIO_TEMPLATE_COM_BOTOES | {"conteudo": conteudo}


# Borda: payloads recusados com ValidationError.
ENVIOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "data sem fuso": ENVIO_TEXTO | {"ultima_entrada_em": "2027-01-04T11:50:00"},
    "texto vazio": ENVIO_TEXTO | {"conteudo": {"tipo": "texto", "corpo": ""}},
    "escolha sem opção": ENVIO_TEXTO
    | {"conteudo": {"tipo": "escolha", "corpo": "?", "opcoes": []}},
    "opções com id repetido": ENVIO_TEXTO
    | {
        "conteudo": {
            "tipo": "escolha",
            "corpo": "Qual?",
            "opcoes": [{"id": "a", "rotulo": "A"}, {"id": "a", "rotulo": "B"}],
        }
    },
    "botões de template com id repetido": _template_com_botoes(
        {"id": "ref-ficticia-0001"}, {"id": "ref-ficticia-0001"}
    ),
    "botão de template com espaço no id": _template_com_botoes({"id": "ref ficticia 0001"}),
    "botão de template com id acima de 128": _template_com_botoes({"id": "a" * 129}),
    "botão de template com rótulo": _template_com_botoes(
        {"id": "ref-ficticia-0001", "rotulo": "Aceitar"}
    ),
    "conteúdo desconhecido": ENVIO_TEXTO | {"conteudo": {"tipo": "carrossel", "corpo": "x"}},
    "sem chave": {k: v for k, v in ENVIO_TEXTO.items() if k != "chave_idempotencia"},
    "campo extra": ENVIO_TEXTO | {"telefone": "contato-ficticio"},
    "conversa de outro canal": ENVIO_TEXTO
    | {"conversa": CONVERSA | {"canal": CANAL | {"id": "canal-0002"}}},
    "conversa com forma de telefone": ENVIO_TEXTO
    | {"conversa": CONVERSA | {"id": "0000000000000"}},
    "conversa com arroba": ENVIO_TEXTO
    | {"conversa": CONVERSA | {"id": "contato-ficticio@example.com"}},
    "conversa com id de mensagem": ENVIO_TEXTO
    | {"conversa": CONVERSA | {"id": "wamid.ficticio-0001"}},
}
DESCRICOES_INVALIDAS: dict[str, dict[str, Any]] = {
    "dono de outra conta": DESCRICAO | {"dono": MARCA | {"tenant_id": "conta-bbbbbbbbbbbbbbbbr"}},
    "botões negativos": DESCRICAO | {"capacidades": CAPACIDADES_WHATSAPP | {"max_botoes": -1}},
    "botões de template negativos": DESCRICAO
    | {"capacidades": CAPACIDADES_WHATSAPP | {"max_botoes_de_template": -1}},
    "janela zero": DESCRICAO
    | {"capacidades": CAPACIDADES_WHATSAPP | {"politica": {"janela_segundos": 0}}},
}
RECIBOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "erro sem falha": RECIBO | {"codigo_erro": "erro-ficticio"},
    "data sem fuso": RECIBO | {"atualizado_em": "2027-01-04T12:00:00"},
    "status desconhecido": RECIBO | {"status": "pendente"},
}
