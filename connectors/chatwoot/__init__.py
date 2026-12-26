"""Conector Chatwoot: aviso autenticado, leitura, envio e reconciliação de uma caixa."""

from .client import ChatwootClient
from .leitura import LeitorChatwoot
from .montagem import (
    CanalChatwoot,
    ConfiguracaoDoChatwoot,
    SegredosDoChatwoot,
    build_chatwoot,
)
from .nota import NotasDoChatwoot
from .transport import TransporteChatwoot
from .webhook import MAX_AVISO_BYTES, AvisoRecusado, AvisosDoChatwoot

__all__ = [
    "MAX_AVISO_BYTES",
    "AvisoRecusado",
    "AvisosDoChatwoot",
    "CanalChatwoot",
    "ChatwootClient",
    "ConfiguracaoDoChatwoot",
    "LeitorChatwoot",
    "NotasDoChatwoot",
    "SegredosDoChatwoot",
    "TransporteChatwoot",
    "build_chatwoot",
]
