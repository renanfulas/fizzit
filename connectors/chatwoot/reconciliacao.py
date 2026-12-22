"""Porta de reconciliação Chatwoot; implementação fail-closed no transporte."""

from .transport import TransporteChatwoot

ReconciliadorChatwoot = TransporteChatwoot

__all__ = ["ReconciliadorChatwoot"]
