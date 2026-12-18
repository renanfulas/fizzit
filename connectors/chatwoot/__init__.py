"""Conector Chatwoot que implementa transporte e reconciliação por conversa."""

from .client import ChatwootClient
from .transport import TransporteChatwoot

__all__ = ["ChatwootClient", "TransporteChatwoot"]
