"""Fixtures `banco` do core reaproveitadas pelos testes de ponta a ponta do `bootstrap/`.

O `bootstrap/` monta o core inteiro, então estes testes usam o mesmo banco isolado, os mesmos
papéis e as mesmas migrations de `core/conftest.py` (ADR-83).
"""

from __future__ import annotations

from core.conftest import engine_admin, engine_app, papel_app

__all__ = ["engine_admin", "engine_app", "papel_app"]
