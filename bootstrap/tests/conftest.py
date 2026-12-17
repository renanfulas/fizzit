"""Reaproveita as fixtures de banco do core (o bootstrap pode importar tudo)."""

from core.conftest import engine_admin, engine_app, papel_app

__all__ = ["engine_admin", "engine_app", "papel_app"]
