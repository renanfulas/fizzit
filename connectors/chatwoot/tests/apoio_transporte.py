"""Cliente e envios sintéticos para testes e evals do transporte Chatwoot."""

from __future__ import annotations

import threading
import time
from typing import Any, cast

from connectors.chatwoot.client import CAMPO_DO_MARCADOR, ChatwootClient, ErroChatwoot
from connectors.chatwoot.transport import TransporteChatwoot
from contracts.canal import DescricaoDoCanal, Envio
from contracts.examples.canal import DESCRICAO, ENVIO_TEXTO
from contracts.fakes.canal import INSTANTE_PADRAO
from contracts.leitura import AutorDaMensagem


def mensagem(message_id: Any, marcador: Any = None, conversa: str = "4217") -> dict[str, Any]:
    """Mensagem como a leitura do Chatwoot a devolve, já entregue ao canal.

    O marcador fica em ``content_attributes``; o ``source_id`` é do provedor, com o id do canal.
    """
    atributos = {} if marcador is None else {CAMPO_DO_MARCADOR: marcador}
    return {
        "id": message_id,
        "inbox_id": "inbox-01",
        "conversation_id": conversa,
        "created_at": 1_800_000_000 + (message_id if isinstance(message_id, int) else 0),
        "source_id": "wamid.ficticio-0001",
        "content_attributes": atributos,
        "message_type": 1,
        "private": False,
        "status": "sent",
    }


class ClientFake:
    def __init__(self) -> None:
        self.conversa: dict[str, Any] = {
            "inbox_id": "inbox-01",
            "meta": {"sender": {"id": "contato-ficticio-0001"}},
        }
        self.posts: list[tuple[str, str, str]] = []
        self.pages: list[dict[str, Any]] = []
        self.page_error: Exception | None = None
        self.page_requests: list[tuple[str, int | None]] = []
        self.conversas: dict[str, dict[str, Any]] = {
            "4217": self.conversa,
            "conversa-ficticia-0001": self.conversa,
            "conversa-ficticia-0002": self.conversa,
            "conversa-ficticia-0003": {
                "inbox_id": "inbox-01",
                "meta": {"sender": {"id": "contato-ficticio-0002"}},
            },
            "conversa-outra-inbox": {
                "inbox_id": "inbox-02",
                "meta": {"sender": {"id": "contato-ficticio-0001"}},
            },
        }
        self.mensagens: dict[str, list[dict[str, Any]]] = {}
        self.proximo_id = 17
        self.id_resposta: Any | None = None
        self.post_error: Exception | None = None
        self.conversa_error: Exception | None = None
        self.caixa_error: Exception | None = None
        self.conversation_reads = 0
        self.active_posts = 0
        self.max_active_posts = 0
        self.post_guard = threading.Lock()
        self.post_iniciado = threading.Event()
        self.liberar_post = threading.Event()
        self.liberar_post.set()
        self.liberar_conversa = threading.Event()
        self.liberar_conversa.set()

    def obter_caixa(self, inbox_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        if self.caixa_error is not None:
            raise self.caixa_error
        return {"id": inbox_id}

    def obter_conversa(self, conversation_id: str, *, prazo: float | None = None) -> dict[str, Any]:
        self.conversation_reads += 1
        assert self.liberar_conversa.wait(timeout=5)
        if self.conversa_error is not None:
            error = self.conversa_error
            self.conversa_error = None
            raise error
        if conversation_id == "conversa-alheia-0001":
            raise ErroChatwoot(404, definitiva=True)
        return self.conversas[conversation_id]

    def criar_mensagem(
        self, conversation_id: str, content: str, marcador: str, *, prazo: float | None = None
    ) -> dict[str, Any]:
        self.posts.append((conversation_id, content, marcador))
        self.post_iniciado.set()
        assert self.liberar_post.wait(timeout=5)
        with self.post_guard:
            self.active_posts += 1
            self.max_active_posts = max(self.max_active_posts, self.active_posts)
        time.sleep(0.01)
        with self.post_guard:
            self.active_posts -= 1
        if self.post_error is not None:
            error = self.post_error
            self.post_error = None
            raise error
        message_id = self.proximo_id if self.id_resposta is None else self.id_resposta
        self.proximo_id += 1
        nova = mensagem(message_id, marcador, conversation_id)
        self.mensagens.setdefault(conversation_id, []).append(nova)
        return {"id": message_id}

    def listar_mensagens(
        self, conversation_id: str, *, before: int | None = None, prazo: float | None = None
    ) -> dict[str, Any]:
        self.page_requests.append((conversation_id, before))
        if self.page_error is not None:
            error = self.page_error
            self.page_error = None
            raise error
        if self.pages:
            return self.pages.pop(0)
        messages = sorted(
            self.mensagens.get(conversation_id, []),
            key=lambda message: message["id"],
            reverse=True,
        )
        if before is not None:
            messages = [message for message in messages if message["id"] < before]
        return {"payload": messages[:20][::-1]}  # a mais antiga primeiro, como o Chatwoot

    def programar_falha_de_leitura(self) -> None:
        self.page_error = ErroChatwoot(503)

    def duplicar_mensagem(self, conversation_id: str, marcador: str) -> None:
        for message in self.mensagens.get(conversation_id, []):
            if message["content_attributes"].get(CAMPO_DO_MARCADOR) == marcador:
                copia = mensagem(self.proximo_id, marcador, conversation_id)
                self.mensagens[conversation_id].append(copia)
                self.proximo_id += 1
                return
        raise AssertionError("mensagem do marcador de contrato não encontrada")

    def sobrescrever_marcador(self, message_id: str) -> None:
        """Como o painel ao apagar a mensagem: os atributos dela são trocados."""
        for messages in self.mensagens.values():
            for message in messages:
                if str(message.get("id")) == message_id:
                    message["content_attributes"] = {"deleted": True}
                    return
        raise AssertionError("id de mensagem de contrato não encontrado")

    def chegar_mensagem(self, conversation_id: str, autor: AutorDaMensagem) -> str:
        """A de humano vem sem remetente nem marca, como a resposta dada pelo celular."""
        nova = mensagem(self.proximo_id, None, conversation_id)
        self.proximo_id += 1
        if autor is AutorDaMensagem.CLIENTE:
            nova["message_type"] = 0
        elif autor is AutorDaMensagem.AUTOMATICA:
            nova["message_type"] = 3
        elif autor is AutorDaMensagem.BOT:
            nova["content_attributes"] = {CAMPO_DO_MARCADOR: "fz-" + "a" * 43}
        self.mensagens.setdefault(conversation_id, []).append(nova)
        return str(nova["id"])

    def abrir_conversa(self) -> str:
        number = len(self.conversas) + 1
        conversation_id = f"conversa-ficticia-{number:04d}"
        self.conversas[conversation_id] = self.conversa
        return conversation_id


def transporte(
    *, marker: bool = False, tempo_limite_do_envio: float = 5.0
) -> tuple[TransporteChatwoot, ClientFake]:
    client = ClientFake()
    channel = TransporteChatwoot(
        cast(ChatwootClient, client),
        DescricaoDoCanal.model_validate(DESCRICAO),
        inbox_id="inbox-01",
        chave_marcador=b"marcador-sintetico-" * 3,
        marcador_verificado=marker,
        relogio=lambda: INSTANTE_PADRAO,
        tempo_limite_do_envio=tempo_limite_do_envio,
    )
    return channel, client


def envio() -> Envio:
    return Envio.model_validate(
        ENVIO_TEXTO
        | {
            "conversa": {"canal": ENVIO_TEXTO["destinatario"]["canal"], "id": "4217"},
            "ultima_entrada_em": INSTANTE_PADRAO,
        }
    )
