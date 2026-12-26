"""Exemplos do contrato de rotas v1: origem, rota e conta desconhecida, com casos de borda.

Contas fictícias ``conta-aaaaaaaaaaaaaaaag`` e ``conta-bbbbbbbbbbbbbbbbr``; namespaces, conexões,
células e vínculos são ids sintéticos. Nenhum número de telefone, nome ou texto de mensagem.
"""

from __future__ import annotations

from typing import Any

# Caminho feliz: a inbox 0001 da instalação de teste está vinculada ao canal 0001 da
# conta-aaaaaaaaaaaaaaaag.
ORIGEM: dict[str, Any] = {"namespace": "chatwoot:instalacao-0001", "conexao": "inbox-0001"}
CANAL: dict[str, Any] = {
    "tipo": "canal",
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "id": "canal-0001",
}
ROTA: dict[str, Any] = {
    "tipo": "rota",
    "origem": ORIGEM,
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "canal": CANAL,
    "celula": "celula-0001",
    "vinculo": "vinculo-0001",
    "geracao": 1,
}

# Borda: a inbox 0002 não tem vínculo. O diretório devolve conta desconhecida (resultado, não
# erro) e a entrada vai para a quarentena (ADR-57).
ORIGEM_SEM_VINCULO: dict[str, Any] = {
    "namespace": "chatwoot:instalacao-0001",
    "conexao": "inbox-0002",
}
CONTA_DESCONHECIDA: dict[str, Any] = {"tipo": "conta_desconhecida", "origem": ORIGEM_SEM_VINCULO}

# Borda: mesmo id de conexão em outro namespace é outra origem e não herda o vínculo (ADR-71).
ORIGEM_DE_OUTRO_NAMESPACE: dict[str, Any] = {
    "namespace": "chatwoot:instalacao-0002",
    "conexao": "inbox-0001",
}

# Borda: a comparação é byte a byte, sem normalização nem collation. Só a caixa muda, e mesmo
# assim é outra origem: o diretório devolve conta desconhecida com esta origem exata.
ORIGEM_EM_MAIUSCULAS: dict[str, Any] = {
    "namespace": "chatwoot:instalacao-0001",
    "conexao": "INBOX-0001",
}

# Borda: tentar vincular a mesma origem ao canal de outra conta (ou a outro canal da mesma conta)
# levanta ReatribuicaoDesabilitada na F0, e a rota acima continua valendo.
CANAL_DE_OUTRA_CONTA: dict[str, Any] = {
    "tipo": "canal",
    "tenant_id": "conta-bbbbbbbbbbbbbbbbr",
    "id": "canal-0001",
}

# Borda: ids aceitos. A conexão é id do provedor (IdExterno): aceita "=", "+", "/" e "@".
CONEXOES_VALIDAS: list[str] = ["inbox-0001", "42", "aW5ib3gtMDAwMQ==", "conta/7/inbox/3"]

# Borda: payloads recusados com ValidationError.
ORIGENS_INVALIDAS: dict[str, dict[str, Any]] = {
    "sem namespace": {"conexao": "inbox-0001"},
    "sem conexão": {"namespace": "chatwoot:instalacao-0001"},
    "namespace com espaço": {"namespace": "chatwoot instalacao", "conexao": "inbox-0001"},
    "conexão vazia": {"namespace": "chatwoot:instalacao-0001", "conexao": ""},
    "conexão com espaço": {"namespace": "chatwoot:instalacao-0001", "conexao": "inbox 0001"},
    "conexão com quebra de linha": {
        "namespace": "chatwoot:instalacao-0001",
        "conexao": "inbox-0001\n",
    },
    "campo extra com nome": {
        "namespace": "chatwoot:instalacao-0001",
        "conexao": "inbox-0001",
        "nome_do_contato": "Cliente Teste",
    },
}
ROTAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "canal de outra conta": ROTA | {"canal": CANAL_DE_OUTRA_CONTA},
    "geração zero": ROTA | {"geracao": 0},
    "geração como texto": ROTA | {"geracao": "1"},
    "geração fracionária": ROTA | {"geracao": 1.0},
    "sem célula": {k: v for k, v in ROTA.items() if k != "celula"},
    "conta com maiúscula": ROTA
    | {"tenant_id": "EMPRESA-AAAA", "canal": CANAL | {"tenant_id": "EMPRESA-AAAA"}},
    "campo de validade": ROTA | {"valida_ate": "2027-01-04T12:00:00+00:00"},
    "campo de cliente": ROTA | {"telefone_do_cliente": "troque-aqui"},
}
