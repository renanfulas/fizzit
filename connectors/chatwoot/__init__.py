"""Conector Chatwoot: aviso, leitura, envio, reconciliação e download de áudio de uma caixa."""

from .audio import BaixadorChatwoot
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
    "BaixadorChatwoot",
    "CanalChatwoot",
    "ChatwootClient",
    "ConfiguracaoDoChatwoot",
    "LeitorChatwoot",
    "NotasDoChatwoot",
    "SegredosDoChatwoot",
    "TransporteChatwoot",
    "build_chatwoot",
]
