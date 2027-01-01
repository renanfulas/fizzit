"""A caixa do `inbox_id` é a que quem opera quis configurar? (critério 6)

Um `inbox_id` de outra caixa acessível não falha em lugar nenhum: a rota conta os avisos da caixa
certa como `ignorado`, e a varredura lê a errada. Só o nome, declarado à parte, mostra a troca.
"""

from __future__ import annotations

import unicodedata

from connectors.chatwoot import ChatwootClient
from connectors.chatwoot.client import id_legivel


class CaixaIlegivel(Exception):
    """A resposta do Chatwoot não diz o nome da caixa pedida. Sem nada do corpo dela."""


class CaixaDeclarada:
    def __init__(self, client: ChatwootClient, *, inbox_id: str, nome: str) -> None:
        self._client = client
        self._inbox_id = inbox_id
        self._nome = _comparavel(nome)

    def confere(self) -> bool:
        """`False` se o Chatwoot dá a caixa do `inbox_id` com outro nome. Falha de leitura, ou
        resposta que não é a caixa pedida com nome, levanta: não saber não é estar errado."""
        caixa = self._client.obter_caixa(self._inbox_id)
        nome = caixa.get("name")
        if id_legivel(caixa.get("id")) != self._inbox_id or not isinstance(nome, str):
            raise CaixaIlegivel
        return _comparavel(nome) == self._nome


def _comparavel(nome: str) -> str:
    """Acento composto ou decomposto e espaço nas pontas não mudam o nome que se lê."""
    return unicodedata.normalize("NFC", nome).strip()
