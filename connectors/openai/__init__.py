"""Conector da OpenAI: transcrição de áudio (ADR-138). Sem efeito no Fizzit, com custo."""

from .montagem import (
    ConfiguracaoDaOpenAI,
    MedidaDaTranscricao,
    SegredosDaOpenAI,
    TranscritorOpenAI,
    build_openai,
)

__all__ = [
    "ConfiguracaoDaOpenAI",
    "MedidaDaTranscricao",
    "SegredosDaOpenAI",
    "TranscritorOpenAI",
    "build_openai",
]
