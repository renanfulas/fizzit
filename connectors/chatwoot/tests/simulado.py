"""Chatwoot falso no nível do HTTP, com as regras que a leitura e a conferência usam.

Segue o código público (v4.17.1 e v4.20.3): ``ConversationFinder`` (filtro por caixa e situação,
ordem, 25 por página, ``all_count``), ``MessageFinder`` (corta por id, ordena por hora de registro,
20 por página, da mais antiga para a mais nova) e ``message.rb`` (o que muda ``last_activity_at`` e
``waiting_since``). Dados fictícios; telefone na faixa reservada e WAMID sintético.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import Message
from typing import Any
from urllib.parse import parse_qs, urlsplit

from connectors.chatwoot.client import MAX_RESPOSTA_BYTES

CONTA = "1"
CAIXA = 7
OUTRA_CAIXA = 8
TELEFONE = "+12025550123"
ATENDENTE = {"id": 3, "name": "Atendente Teste", "type": "user"}
DO_FIZZIT = {"id": 4, "name": "Fizzit Teste"}
"""O usuário do token."""
RESOLVIDA_POR = "Conversa foi marcada como resolvida por {}"
"""``conversations.activity.status.resolved`` em ``pt_BR``."""
INICIO = 1_798_800_000
"""Hora do primeiro registro, em segundos: 2027-01-01T10:40:00Z."""


class Resposta(io.BytesIO):
    def __init__(self, corpo: Any, status: int = 200) -> None:
        texto = (
            corpo if isinstance(corpo, bytes) else json.dumps(corpo, ensure_ascii=False).encode()
        )
        super().__init__(texto)
        self.status = status


Falha = Callable[[urllib.request.Request], Resposta]


def com_status(status: int) -> Falha:
    def responder(request: urllib.request.Request) -> Resposta:
        raise urllib.error.HTTPError(request.full_url, status, "erro", Message(), None)

    return responder


def sem_resposta(request: urllib.request.Request) -> Resposta:
    raise TimeoutError


def truncada(request: urllib.request.Request) -> Resposta:
    texto = json.dumps({"payload": [{"id": 1, "content": f"Cliente Teste, {TELEFONE}"}]})
    return Resposta(texto[:-8].encode())


def acima_do_limite(request: urllib.request.Request) -> Resposta:
    return Resposta(bytes(MAX_RESPOSTA_BYTES + 1))


FALHAS: dict[str, Falha] = {
    "503": com_status(503),
    "sem-resposta": sem_resposta,
    "truncada": truncada,
    "acima-do-limite": acima_do_limite,
}


class ChatwootSimulado:
    """``abrir`` do ``ChatwootClient``. ``falhas`` são consumidas uma por requisição."""

    def __init__(self) -> None:
        self.conversas: dict[int, dict[str, Any]] = {}
        self.mensagens: dict[int, list[dict[str, Any]]] = {}
        self.caixas_visiveis = {CAIXA, OUTRA_CAIXA}
        self.por_pagina = 25
        self.falhas: list[Falha | None] = []
        self.pedidos: list[str] = []
        self.posts: list[dict[str, Any]] = []
        self.ao_pedir: Callable[[], None] = lambda: None
        self.pessoas: list[Any] = [ATENDENTE, DO_FIZZIT]
        self.perfil: dict[str, Any] = dict(DO_FIZZIT)
        self.robos: list[Any] = []
        self._proxima_mensagem = 100

    # O que acontece no Chatwoot ---------------------------------------------------------------

    def abrir(self, ident: int, *, hora: int, caixa: int = CAIXA, contato: int = 0) -> None:
        contato = contato or 9000 + ident
        self.conversas[ident] = {
            "id": ident,
            "inbox_id": caixa,
            "status": "open",
            "last_activity_at": float(hora),
            "waiting_since": 0.0,
            "criada": float(hora),
            "contato": {
                "id": contato,
                "name": "Cliente Teste",
                "phone_number": TELEFONE,
                "identifier": None,
                "type": "contact",
            },
        }
        self.mensagens[ident] = []

    def escrever(self, conversa: int, hora: float, **campos: Any) -> dict[str, Any]:
        """Registra a mensagem mais nova da conversa, como ``Message`` ao ser criada."""
        dona = self.conversas[conversa]
        self._proxima_mensagem += 1
        mensagem: dict[str, Any] = {
            "id": self._proxima_mensagem,
            "content": "Texto de teste",
            "inbox_id": dona["inbox_id"],
            "conversation_id": conversa,
            "message_type": 1,
            "content_type": "text",
            "status": "sent",
            "content_attributes": {},
            "created_at": hora,
            "private": False,
            "source_id": None,
        } | campos
        self.mensagens[conversa].append(mensagem)
        dona["last_activity_at"] = max(dona["last_activity_at"], hora)
        if mensagem["message_type"] == 0 and not dona["waiting_since"]:
            dona["waiting_since"] = hora
        elif self._e_resposta(mensagem):
            dona["waiting_since"] = 0.0
        return mensagem

    @staticmethod
    def _e_resposta(mensagem: dict[str, Any]) -> bool:
        atributos = mensagem["content_attributes"] or {}
        return (
            mensagem["message_type"] == 1
            and not mensagem["private"]
            and not atributos.get("automation_rule_id")
            and bool(mensagem.get("sender") or atributos.get("external_echo"))
        )

    def do_cliente(self, conversa: int, hora: float, **campos: Any) -> dict[str, Any]:
        origem = f"wamid.ficticio-{self._proxima_mensagem + 1:04d}"
        contato = self.conversas[conversa]["contato"]
        padrao = {"message_type": 0, "sender": contato, "source_id": origem}
        return self.escrever(conversa, hora, **(padrao | campos))

    def resolver(
        self, conversa: int, hora: float, texto: str | None = None, situacao: str = "resolved"
    ) -> dict[str, Any]:
        """Registro de atividade de troca de situação (``ActivityMessageHandler``). O Chatwoot o
        grava igual para pessoa, contato, regra e tempo; muda só o texto."""
        self.conversas[conversa]["status"] = situacao
        atividade = {"type": "conversation_status_changed", "status": situacao}
        return self.escrever(
            conversa,
            hora,
            message_type=2,
            content=texto or RESOLVIDA_POR.format(ATENDENTE["name"]),
            content_attributes={"activity": atividade},
        )

    # Rotas -----------------------------------------------------------------------------------

    def __call__(self, request: urllib.request.Request, timeout: float) -> Resposta:
        url = urlsplit(request.full_url)
        assert timeout > 0
        assert request.get_header("Api_access_token") == "token-ficticio"
        prefixo = f"/api/v1/accounts/{CONTA}/"
        if url.path == "/api/v1/profile":
            rota = "profile"
        else:
            assert url.path.startswith(prefixo)
            rota = url.path.removeprefix(prefixo)
        self.pedidos.append(rota)
        falha = self.falhas.pop(0) if self.falhas else None
        if falha is not None:
            return falha(request)
        resposta = self._responder(request, rota, parse_qs(url.query))
        self.ao_pedir()
        return resposta

    def _responder(
        self, request: urllib.request.Request, rota: str, query: dict[str, list[str]]
    ) -> Resposta:
        partes = rota.split("/")
        if rota == "profile":
            return Resposta(self.perfil)
        if rota == "agents":
            return Resposta(self.pessoas)
        if rota == "agent_bots":
            return Resposta(self.robos)
        if partes[0] == "inboxes":
            if int(partes[1]) not in self.caixas_visiveis:
                return com_status(401)(request)
            return Resposta({"id": int(partes[1]), "name": "Caixa Teste"})
        assert partes[0] == "conversations"
        if len(partes) == 1:
            return self._listar(query)
        if not partes[1].isdigit() or int(partes[1]) not in self.conversas:
            return com_status(404)(request)
        conversa = self.conversas[int(partes[1])]
        if len(partes) == 2:
            return Resposta(self._conversa(conversa))
        if request.get_method() == "POST":
            assert isinstance(request.data, bytes)
            return self._criar(conversa["id"], json.loads(request.data))
        return self._mensagens(conversa, query)

    def _conversa(self, conversa: dict[str, Any]) -> dict[str, Any]:
        # O texto da última mensagem vem quatro vezes, como no Chatwoot.
        ultimas = [
            m | {"processed_message_content": m["content"]}
            for m in self.mensagens[conversa["id"]][-1:]
        ]
        return {
            "id": conversa["id"],
            "inbox_id": conversa["inbox_id"],
            "status": conversa["status"],
            "last_activity_at": int(conversa["last_activity_at"]),
            "waiting_since": int(conversa["waiting_since"]),
            "meta": {"sender": conversa["contato"]},
            "messages": ultimas,
            "last_non_activity_message": ultimas[0] if ultimas else None,
        }

    def _listar(self, query: dict[str, list[str]]) -> Resposta:
        caixa = int(query["inbox_id"][0])
        situacao = query.get("status", ["open"])[0]
        achadas = [
            c
            for c in self.conversas.values()
            if c["inbox_id"] == caixa
            and caixa in self.caixas_visiveis
            and situacao in ("all", c["status"])
        ]
        if query["sort_by"] == ["last_activity_at_desc"]:
            achadas.sort(key=lambda c: -c["last_activity_at"])
        else:
            assert query["sort_by"] == ["waiting_since_asc"]
            achadas.sort(key=lambda c: (c["waiting_since"] == 0, c["waiting_since"], c["criada"]))
        inicio = (int(query["page"][0]) - 1) * self.por_pagina
        pagina = achadas[inicio : inicio + self.por_pagina]
        return Resposta(
            {
                "data": {
                    "meta": {"all_count": len(achadas)},
                    "payload": [self._conversa(c) for c in pagina],
                }
            }
        )

    def _mensagens(self, conversa: dict[str, Any], query: dict[str, list[str]]) -> Resposta:
        mensagens = self.mensagens[conversa["id"]]
        if "before" in query:
            mensagens = [m for m in mensagens if m["id"] < int(query["before"][0])]
        pagina = sorted(mensagens, key=lambda m: -m["created_at"])[:20][::-1]
        return Resposta(
            {
                "meta": {"contact": conversa["contato"]},
                "payload": [m | {"created_at": int(m["created_at"])} for m in pagina],
            }
        )

    def _criar(self, conversa: int, corpo: dict[str, Any]) -> Resposta:
        self.posts.append(corpo | {"conversa": conversa})
        hora = self.conversas[conversa]["last_activity_at"] + 1
        campos = {
            "content": corpo["content"],
            "private": corpo["private"],
            "content_attributes": corpo["content_attributes"],
            "sender": ATENDENTE,
        }
        return Resposta(self.escrever(conversa, hora, **campos))


def em(hora: float) -> datetime:
    return datetime.fromtimestamp(int(hora), UTC)
