"""Build a gateway from a YAML file. Secrets stay in the environment."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .budget import Budget
from .gateway import Gateway, Settings
from .providers import AnthropicProvider, OllamaProvider
from .types import Price

KINDS = {"anthropic": AnthropicProvider, "ollama": OllamaProvider}


class ConfigError(ValueError):
    pass


def gateway_from_dict(raw: dict[str, Any]) -> Gateway:
    try:
        providers = []
        for entry in raw["providers"]:
            entry = dict(entry)
            kind = KINDS[entry.pop("kind")]
            if "price" in entry:
                entry["price"] = Price(**entry["price"])
            providers.append(kind(**entry))
        limits = raw.get("budget") or {}
        budget = Budget(limits.get("daily_usd"), limits.get("tenants"))
        return Gateway(providers, Settings(**(raw.get("settings") or {})), budget)
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid configuration: {exc}") from exc


def load_gateway(path: str | Path) -> Gateway:
    return gateway_from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
