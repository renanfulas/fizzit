"""A caixa do `inbox_id` é a que quem opera quis configurar? (critério 6)

Um `inbox_id` de outra caixa acessível não falha em lugar nenhum: a rota conta os avisos da caixa
certa como `ignorado`, e a varredura lê a errada. Só o nome, declarado à parte, mostra a troca.
"""

from __future__ import annotations

import unicodedata

from connectors.chatwoot import CanalChatwoot


class CaixaDeclarada:
    def __init__(self, chatwoot: CanalChatwoot, *, nome: str) -> None:
        self._chatwoot = chatwoot
        self._nome = _comparavel(nome)

    def confere(self) -> bool:
        """`False` se o Chatwoot dá a caixa do `inbox_id` com outro nome. Sem o nome (falha de
        leitura, ou resposta que não é a caixa pedida com nome), o conector levanta
        `FalhaDeLeitura`: não saber não é estar errado. O nome recebido não sai daqui."""
        return _comparavel(self._chatwoot.nome_da_caixa()) == self._nome


def _comparavel(nome: str) -> str:
    """Acento composto ou decomposto e espaço nas pontas não mudam o nome que se lê."""
    return unicodedata.normalize("NFC", nome).strip()
