"""Lista de verificações adiadas (ADR-87), vazia desde a R2.

Todos os testes de estrutura, de docs e de módulos rodam sempre. A lista e a variável
`FIZZIT_RODAR_ADIADOS=1` continuam disponíveis para suspender um teste de forma explícita e
temporária, com ADR nova que justifique, nunca em silêncio.
"""

from __future__ import annotations

import os

TESTES_ADIADOS: list[str] = []

collect_ignore: list[str] = (
    [] if os.environ.get("FIZZIT_RODAR_ADIADOS") == "1" else list(TESTES_ADIADOS)
)
