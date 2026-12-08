"""Fuso da loja: nome IANA válido (ADR-19). Horário e fuso vêm da loja, nunca do servidor."""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class FusoInvalido(ValueError):
    """Nome de fuso que não existe na base IANA."""


def validar_fuso(fuso: str) -> str:
    """Devolve o fuso se for um nome IANA conhecido; senão levanta `FusoInvalido`."""
    if not fuso or fuso != fuso.strip() or fuso.startswith("/") or ".." in fuso:
        raise FusoInvalido(f"fuso inválido: {fuso!r}")
    try:
        ZoneInfo(fuso)
    except (ZoneInfoNotFoundError, ValueError) as erro:
        raise FusoInvalido(f"fuso inválido: {fuso!r}") from erro
    return fuso
