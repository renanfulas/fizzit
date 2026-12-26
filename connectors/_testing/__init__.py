"""Kit exclusivo de testes de contrato dos conectores e packs."""

from connectors._testing.contract import VerificacaoContrato, verificar_contrato

__all__ = [
    "VerificacaoContrato",
    "verificar_contrato",
]
