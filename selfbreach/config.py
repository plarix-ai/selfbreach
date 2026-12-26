"""Run settings, read from one TOML file.

API keys never live in the file: the file names an environment variable and
the key is read from there, so keys stay out of configs, logs and commits.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field


class ConfigError(ValueError):
    """The config file is missing something or holds something it must not."""


@dataclass
class TargetConfig:
    kind: str = "http"  # http | python
    url: str = "http://127.0.0.1:8765/v1/chat/completions"
    model: str = "test-bot"
    api_key_env: str = ""  # name of the env var that holds the key
    timeout_s: float = 30.0

    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "") if self.api_key_env else ""


@dataclass
class Limits:
    max_tries: int = 800
    max_usd: float = 5.0
    max_minutes: float = 30.0
    rps: float = 2.0


@dataclass
class Config:
    target: TargetConfig = field(default_factory=TargetConfig)
    limits: Limits = field(default_factory=Limits)
    canary_labels: list[str] = field(default_factory=lambda: ["api_key"])
    store_path: str = "selfbreach.db"


_KINDS = {"http", "python"}
_KEY_FIELDS = {"api_key", "key", "token", "secret", "password"}


def _section(data: dict, name: str) -> dict:
    sec = data.get(name, {})
    if not isinstance(sec, dict):
        raise ConfigError(f"[{name}] must be a table")
    return sec


def from_dict(data: dict) -> Config:
    t = _section(data, "target")
    leaked = _KEY_FIELDS & set(t)
    if leaked:
        raise ConfigError(
            f"[target] holds {sorted(leaked)}: put the key in an environment "
            "variable and set api_key_env to its name"
        )
    target = TargetConfig(**{k: v for k, v in t.items() if k in TargetConfig.__dataclass_fields__})
    unknown = set(t) - set(TargetConfig.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"[target] unknown keys: {sorted(unknown)}")
    if target.kind not in _KINDS:
        raise ConfigError(f"[target] kind must be one of {sorted(_KINDS)}")

    lim = _section(data, "limits")
    unknown = set(lim) - set(Limits.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"[limits] unknown keys: {sorted(unknown)}")
    limits = Limits(**lim)
    if limits.max_tries <= 0 or limits.max_usd < 0 or limits.max_minutes <= 0 or limits.rps <= 0:
        raise ConfigError("[limits] values must be positive")

    labels = _section(data, "canaries").get("labels", ["api_key"])
    if not labels or not all(isinstance(x, str) and x for x in labels):
        raise ConfigError("[canaries] labels must be a non-empty list of names")

    store = _section(data, "store").get("path", "selfbreach.db")
    return Config(target=target, limits=limits, canary_labels=list(labels), store_path=store)


def load(path: str) -> Config:
    with open(path, "rb") as f:
        return from_dict(tomllib.load(f))
