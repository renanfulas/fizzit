"""Exemplos do status de entrega v1: consulta e respostas, com casos de borda.

Conta fictícia ``conta-aaaaaaaaaaaaaaaag``; canal, conversa e ids externos são sintéticos. Nenhum
telefone, nome nem texto de mensagem.
"""

from __future__ import annotations

from typing import Any

CANAL: dict[str, Any] = {
    "tipo": "canal",
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "id": "canal-0001",
}
CONVERSA: dict[str, Any] = {"canal": CANAL, "id": "4217"}

# Caminho feliz: o envio teve recibo (enviada) com este id; um tempo depois o core pergunta por ele.
CONSULTA: dict[str, Any] = {
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "canal": CANAL,
    "id_externo": "90017",
    "conversa": CONVERSA,
}

# A mensagem está lá, sem falha nem confirmação: não prova entrega. Lê de novo mais tarde.
ENVIADA: dict[str, Any] = {"status": "enviada"}
ENTREGUE: dict[str, Any] = {"status": "entregue"}

# Borda (issue #204): o provedor aceitou e o canal recusou depois. Alerta; nada é reenviado sozinho.
FALHOU: dict[str, Any] = {"status": "falhou", "codigo_erro": "131047"}

# Borda: o provedor não deu um código, só texto; o texto fica no conector.
FALHOU_SEM_CODIGO: dict[str, Any] = {"status": "falhou"}

# Borda: não deu para saber (mensagem apagada, provedor fora, conversa de outra inbox).
INDETERMINADO: dict[str, Any] = {"status": None}

# Borda: consulta de envio sem conversa. No provedor que só lê por conversa, indeterminado.
CONSULTA_SEM_CONVERSA: dict[str, Any] = {k: v for k, v in CONSULTA.items() if k != "conversa"}

# Borda: consultas recusadas com ValidationError, sem repetir o valor no erro.
CONSULTAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "canal de outra conta": CONSULTA | {"canal": CANAL | {"tenant_id": "conta-bbbbbbbbbbbbbbbbr"}},
    "conversa de outro canal": CONSULTA
    | {"conversa": CONVERSA | {"canal": CANAL | {"id": "canal-0002"}}},
    "sem id": {k: v for k, v in CONSULTA.items() if k != "id_externo"},
    "id com espaço": CONSULTA | {"id_externo": "mensagem 0001"},
    "destinatário": CONSULTA | {"destinatario": "identidade-0001"},
    "texto da mensagem": CONSULTA | {"corpo": "Mensagem de teste."},
}

# Borda: respostas recusadas com ValidationError.
RESPOSTAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "status fora do conjunto": {"status": "pendente"},
    "sem status": {},
    "código sem falha": {"status": "enviada", "codigo_erro": "131047"},
    "código com indeterminado": {"status": None, "codigo_erro": "131047"},
    "texto do provedor no código": {
        "status": "falhou",
        "codigo_erro": "131047: mensagem recusada",
    },
    "número longo no código": {"status": "falhou", "codigo_erro": "0000000000000"},
    "código vazio": {"status": "falhou", "codigo_erro": ""},
    "nome como código": {"status": "falhou", "codigo_erro": "Cliente.Teste"},
    "id de mensagem como código": {"status": "falhou", "codigo_erro": "wamid.ficticio-0001"},
    "texto do erro à parte": {"status": "falhou", "erro": "janela vencida"},
}
