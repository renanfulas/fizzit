"""Conector Google Sheets: lê o catálogo de uma loja numa planilha. Só leitura."""

from .montagem import (
    ConfiguracaoDoGoogleSheets,
    FonteGoogleSheets,
    SegredosDoGoogleSheets,
    build_google_sheets,
)

__all__ = [
    "ConfiguracaoDoGoogleSheets",
    "FonteGoogleSheets",
    "SegredosDoGoogleSheets",
    "build_google_sheets",
]
