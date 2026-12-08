"""Verificações adiadas até haver código suficiente (ADR-87).

Antes de existir código de produto, os testes de estrutura e de documentação geram atrito sem
proteger nada real. Eles continuam no repositório e voltam a rodar no fim da onda 2 do plano da F0
(docs/equipes/plano-f0-corda.md, tarefa R2). O `test_core_modulos.py` volta antes, no início da
C0.4a (tarefa R1), junto com o `lint-imports` no CI.

Ficam sempre ativos os testes que protegem contra vazamento num repositório aberto: dados sensíveis
e higiene do repositório.

Para rodar tudo agora, inclusive os adiados:
    FIZZIT_RODAR_ADIADOS=1 pytest

Para reativar de vez um teste, tire o arquivo da lista abaixo no mesmo PR que atualiza a ADR-87.
"""

from __future__ import annotations

import os

TESTES_ADIADOS: list[str] = [
    "test_architecture_guards.py",
    "test_contexto.py",
    "test_arquitetura.py",
    "test_core_modulos.py",
    "test_core_neutrality.py",
    "test_distribution.py",
    "test_docs.py",
    "test_ownership.py",
]

collect_ignore: list[str] = (
    [] if os.environ.get("FIZZIT_RODAR_ADIADOS") == "1" else list(TESTES_ADIADOS)
)
