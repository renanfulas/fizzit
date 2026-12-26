"""Exemplos dos fatos de medição v1. Tudo fictício."""

from __future__ import annotations

from typing import Any

_BASE: dict[str, Any] = {
    "tenant_id": "conta-aaaaaaaaaaaaaaaag",
    "conversa": "0c000000-0000-4000-8000-00000000000a",
    "grupo": "com_sugestao",
    "versoes": {
        "configuracao": "configuracao-0003",
        "modelo": "modelo-ficticio-20270101",
        "prompt": "prompt-0002",
        "pack": "restaurante",
        "versao_do_pack": "0.1.0",
    },
    "ocorrido_em": "2027-01-15T12:00:00Z",
}
_SUGESTAO = "5a000000-0000-4000-8000-00000000000a"


def _origem(numero: int) -> str:
    return f"0f000000-0000-4000-8000-{numero:012}"


ATRIBUIDA: dict[str, Any] = {**_BASE, "tipo": "conversa_atribuida", "origem": _origem(1)}
ELEGIVEL: dict[str, Any] = {
    **_BASE,
    "tipo": "sugestao_elegivel",
    "origem": _origem(2),
    "sugestao": _SUGESTAO,
}
EXIBIDA: dict[str, Any] = {**ELEGIVEL, "tipo": "sugestao_exibida", "origem": _origem(3)}
REVISADA: dict[str, Any] = {
    **ELEGIVEL,
    "tipo": "sugestao_revisada",
    "origem": _origem(4),
    "uso": "usada_com_mudanca",
}
# O tempo da pessoa não foi medido: None, e não zero.
INTERVENCAO: dict[str, Any] = {
    **_BASE,
    "tipo": "intervencao_humana",
    "origem": _origem(5),
    "segundos": None,
}
ENCERRADA: dict[str, Any] = {
    **_BASE,
    "tipo": "conversa_encerrada",
    "origem": _origem(6),
    "desfecho": "concluida",
}
FATOS: tuple[dict[str, Any], ...] = (
    ATRIBUIDA,
    ELEGIVEL,
    EXIBIDA,
    REVISADA,
    INTERVENCAO,
    ENCERRADA,
)

# Na conversa de comparação cabia sugerir, e nada foi exibido.
ELEGIVEL_SEM_EXIBIR: dict[str, Any] = {**ELEGIVEL, "grupo": "sem_sugestao"}

# Recusados com ValidationError.
FATOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "exibida no grupo sem sugestão": {**EXIBIDA, "grupo": "sem_sugestao"},
    "revisada no grupo sem sugestão": {**REVISADA, "grupo": "sem_sugestao"},
    "sem versão": {k: v for k, v in ATRIBUIDA.items() if k != "versoes"},
    "sem origem": {k: v for k, v in ATRIBUIDA.items() if k != "origem"},
    "id de mensagem do provedor": {**ATRIBUIDA, "origem": "wamid.ficticio-0001"},
    "telefone como conversa": {**ATRIBUIDA, "conversa": "5511999990000"},
    "conversa do provedor": {**ATRIBUIDA, "conversa": "42"},
    "telefone como versão": {
        **ATRIBUIDA,
        "versoes": {**_BASE["versoes"], "configuracao": "5511999990000"},
    },
    "id de mensagem como versão": {
        **ATRIBUIDA,
        "versoes": {**_BASE["versoes"], "prompt": "wamid.ficticio-0001"},
    },
    "nome do cliente": {**ATRIBUIDA, "nome": "Cliente Teste"},
    "texto da conversa": {**REVISADA, "texto": "quero dois"},
    "uso fora da lista": {**REVISADA, "uso": "gostou"},
    "data sem fuso": {**ATRIBUIDA, "ocorrido_em": "2027-01-15T12:00:00"},
    "tempo negativo": {**INTERVENCAO, "segundos": -1},
    "tempo omitido": {k: v for k, v in INTERVENCAO.items() if k != "segundos"},
}
