"""Guards for the local Chatwoot Compose security boundary."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

_COMPOSE = Path(__file__).parents[1] / "compose.yaml"
_CONFIG: dict[str, Any] = yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))


def test_images_are_pinned_to_content_digests() -> None:
    services = _CONFIG["services"]
    for name in ("rails", "sidekiq", "postgres", "redis"):
        image = services[name]["image"]
        assert re.search(r"@sha256:[a-f0-9]{64}$", image)


def test_redis_receives_only_its_password_and_uses_cli_auth() -> None:
    redis = _CONFIG["services"]["redis"]
    assert "env_file" not in redis
    assert set(redis["environment"]) == {"REDIS_PASSWORD", "REDISCLI_AUTH"}
    healthcheck = " ".join(redis["healthcheck"]["test"])
    assert "redis-cli ping" in healthcheck
    assert " -a " not in f" {healthcheck} "


def test_database_services_are_only_on_the_internal_network() -> None:
    services = _CONFIG["services"]
    assert _CONFIG["networks"]["data"]["internal"] is True
    assert set(services["postgres"]["networks"]) == {"data"}
    assert set(services["redis"]["networks"]) == {"data"}
    assert set(services["rails"]["networks"]) == {"default", "data"}
    assert set(services["sidekiq"]["networks"]) == {"default", "data"}


def test_services_disable_privilege_escalation() -> None:
    for service in _CONFIG["services"].values():
        assert "no-new-privileges:true" in service["security_opt"]


def test_rails_is_loopback_only_and_has_a_healthcheck() -> None:
    rails = _CONFIG["services"]["rails"]
    assert rails["ports"] == ["127.0.0.1:3000:3000"]
    assert rails["healthcheck"]["test"] == [
        "CMD",
        "wget",
        "-q",
        "--spider",
        "http://127.0.0.1:3000/api",
    ]
