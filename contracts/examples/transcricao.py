"""Exemplos da transcrição de áudio v1. Tudo fictício: os bytes não são um áudio de verdade."""

from __future__ import annotations

from typing import Any

from contracts.examples.nota import CONVERSA as CONVERSA

MIDIA = "1001-1"
AUDIO: dict[str, Any] = {"formato": "ogg", "conteudo": b"OggS-audio-ficticio\xff"}
TRANSCRICAO: dict[str, Any] = {"texto": "Tem torta de morango para hoje?"}

# Bordas: o texto sai cru do provedor; quem chama redige antes de gravar ou mandar ao modelo.
TRANSCRICAO_COM_CARTAO: dict[str, Any] = {"texto": "o cartão é 4111 1111 1111 1111"}

# Recusados com ValidationError.
AUDIOS_INVALIDOS: dict[str, dict[str, Any]] = {
    "vazio": {**AUDIO, "conteudo": b""},
    "texto no lugar de bytes": {**AUDIO, "conteudo": "fala-secreta"},
    "formato desconhecido": {**AUDIO, "formato": "amr"},
    "com nome do arquivo": {**AUDIO, "nome": "audio.ogg"},
}
TRANSCRICOES_INVALIDAS: dict[str, dict[str, Any]] = {
    "vazia": {"texto": ""},
    "só espaços": {"texto": " \n "},
    "longa demais": {"texto": "a" * 20_001},
}
