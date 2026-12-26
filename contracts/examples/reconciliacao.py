"""Exemplos da reconciliação de envio v1: consulta e resultados, com casos de borda.

Conta fictícia ``conta-aaaaaaaaaaaaaaaag``; canal, chaves, destinatário e ids externos são ids
sintéticos. Nenhum telefone, nome nem texto de mensagem: a consulta não tem dado pessoal.
"""

from __future__ import annotations

from typing import Any

CANAL: dict[str, Any] = {
    "tipo": "canal",
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "id": "canal-0001",
}

# Caminho feliz: o envio da chave abaixo deu tempo esgotado (ResultadoDesconhecido). A outbox
# segura a fila do destinatário e pede a leitura antes de qualquer reenvio (ADR-96, condição 1).
CONSULTA: dict[str, Any] = {
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "canal": CANAL,
    "chave_idempotencia": "efeito:0b6f3c1e-2d4a-4e8b-9c7d-1a2b3c4d5e6f",
    "destinatario": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
    "classe_do_efeito": "transacional",
}

# A leitura achou a mensagem desta tentativa: dá o envio por aceito com o id lido; não reenvia.
EFETIVADO: dict[str, Any] = {"situacao": "efetivado", "id_externo": "mensagem-0042"}

# Leitura confiável e completa: não saiu e não pode mais sair. Reenvia com a mesma chave.
NAO_EFETIVADO: dict[str, Any] = {"situacao": "nao_efetivado"}

# Borda: o provedor não respondeu, respondeu erro ou o mecanismo de consulta não foi ensaiado.
# Resposta legítima e padrão seguro: a outbox lê de novo depois e, vencido o prazo, escala com
# alerta (ADR-79). Sozinha, nunca reenvia; depois do prazo, uma pessoa decide (ADR-131).
INDETERMINADO: dict[str, Any] = {"situacao": "indeterminado"}

# Borda: quem chama já conhece o id externo (por exemplo de um aviso de status). Se a leitura não
# acha esse id entre as mensagens da chave, a resposta é indeterminado, não nao_efetivado.
CONSULTA_COM_ID_EXTERNO: dict[str, Any] = CONSULTA | {"id_externo": "mensagem-0042"}

# Caminho feliz no Chatwoot (ADR-108): a consulta leva a conversa do envio registrado, a mesma que
# o conector deu na entrada (MensagemRecebida.conversa). O conector lê só essa conversa, página a
# página, sem telefone, wa_id nem conteúdo.
CONVERSA: dict[str, Any] = {"canal": CANAL, "id": "4217"}
CONSULTA_COM_CONVERSA: dict[str, Any] = CONSULTA | {"conversa": CONVERSA}

# Borda: consulta sem conversa (v1 de antes da ADR-108, ou envio que não tinha conversa). Válida;
# no conector que só lê por conversa a resposta é indeterminado, nunca nao_efetivado.
CONSULTA_SEM_CONVERSA: dict[str, Any] = CONSULTA

# Borda: a leitura da conversa achou duas mensagens com o marcador desta chave (o provedor não
# deduplica POSTs concorrentes) ou uma mensagem de saída da integração com o marcador sobrescrito
# (source_id trocado pelo id da Meta). Nos dois casos: indeterminado, com alerta de quem chama.
DUPLICATA_OU_MARCADOR_SOBRESCRITO: dict[str, Any] = INDETERMINADO

# Borda: consulta recusada com ValidationError, sem repetir o valor recebido no erro.
CONSULTAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "canal de outra conta": CONSULTA | {"canal": CANAL | {"tenant_id": "conta-bbbbbbbbbbbbbbbbr"}},
    "destinatário com forma de telefone": CONSULTA | {"destinatario": "0000000000000"},
    "destinatário com espaço": CONSULTA | {"destinatario": "identidade 0001"},
    "classe desconhecida": CONSULTA | {"classe_do_efeito": "financeira"},
    "texto da mensagem": CONSULTA | {"corpo": "Mensagem de teste."},
    "resumo do conteúdo": CONSULTA | {"hash_do_conteudo": "sha256:00"},
    "sem chave": {k: v for k, v in CONSULTA.items() if k != "chave_idempotencia"},
    "conversa de outro canal": CONSULTA
    | {"conversa": CONVERSA | {"canal": CANAL | {"id": "canal-0002"}}},
    "conversa de outra conta": CONSULTA
    | {"conversa": CONVERSA | {"canal": CANAL | {"tenant_id": "conta-bbbbbbbbbbbbbbbbr"}}},
    "conversa com forma de telefone": CONSULTA | {"conversa": CONVERSA | {"id": "+0000000000000"}},
    "conversa com espaço": CONSULTA | {"conversa": CONVERSA | {"id": "conversa 0001"}},
    "conversa sem canal": CONSULTA | {"conversa": {"id": "4217"}},
    "conversa com contato": CONSULTA | {"conversa": CONVERSA | {"contato": "contato-ficticio"}},
    "conversa como texto solto": CONSULTA | {"conversa": "4217"},
}

# Borda: resultados recusados com ValidationError.
RESULTADOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "efetivado sem id": {"situacao": "efetivado"},
    "não efetivado com id": {"situacao": "nao_efetivado", "id_externo": "mensagem-0042"},
    "indeterminado com id": {"situacao": "indeterminado", "id_externo": "mensagem-0042"},
    "situação fora do conjunto": {"situacao": "talvez"},
    "erro como situação": {"situacao": "erro"},
}
