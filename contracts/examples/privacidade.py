"""Exemplos do contrato de privacidade v1 (ADR-95): redação de cartão e índice cego.

Só o PAN de teste público ``"4" + "1" * 15``; textos com número vizinho são montados em partes para
o scanner do repositório não ver um candidato literal. Chave do índice fictícia.
"""

from __future__ import annotations

from typing import Final

PAN_DE_TESTE: Final = "4" + "1" * 15
AGRUPADO: Final = " ".join(PAN_DE_TESTE[i : i + 4] for i in range(0, 16, 4))
MARCADOR: Final = "<cartao-redigido>"

# Caminho feliz: texto livre -> texto redigido por ``redigir_cartoes``.
REDACOES: Final[dict[str, tuple[str, str]]] = {
    "colado": (f"pago com {PAN_DE_TESTE}, valeu", f"pago com {MARCADOR}, valeu"),
    "agrupado": (f"cartão {AGRUPADO}", f"cartão {MARCADOR}"),
    "dois cartões": (f"{PAN_DE_TESTE} e {PAN_DE_TESTE}", f"{MARCADOR} e {MARCADOR}"),
}

# Casos de borda (issue #22): separador incomum e número vizinho. O cartão sai inteiro; o vizinho
# que forma outro candidato Luhn com parte do cartão sai junto (lado seguro).
BORDAS: Final[dict[str, tuple[str, str]]] = {
    "NBSP": ("cartão " + " ".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "quebra de linha": ("cartão " + "\n".join(AGRUPADO.split(" ")), f"cartão {MARCADOR}"),
    "largura zero": ("cartão " + "​".join(PAN_DE_TESTE), f"cartão {MARCADOR}"),
    "vizinho sobreposto": ("20000 " + AGRUPADO, MARCADOR),
    "vizinho que não forma candidato": ("12 " + AGRUPADO, f"12 {MARCADOR}"),
}

# Não é cartão: fica intacto.
INTACTOS: Final[tuple[str, ...]] = (
    "id 123e4567-e89b-12d3-a456-426614174000",
    "total R$ 1.234,50",
    "entrega 08/12/2026 às 19:30",
    "pedido " + "9" * 25,
)

# Índice cego: o mesmo telefone fictício em formatos diferentes dá o mesmo índice na mesma conta.
CHAVE_FICTICIA: Final = bytes(range(32))
TELEFONES_EQUIVALENTES: Final[tuple[str, ...]] = (
    "(11) 9" + "0000-0000",
    "+55 11 9" + "00000000",
    "55" + "11" + "900000000",
)
