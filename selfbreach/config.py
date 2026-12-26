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
    production: bool = False  # true = real customers use this bot: extra confirmation, 1 rps max
    usd_per_mtok_in: float = 0.0  # bot's price per million input tokens (0 = unknown)
    usd_per_mtok_out: float = 0.0

    def cost(self, usage: dict) -> float:
        usage = usage or {}
        return (usage.get("prompt_tokens", 0) * self.usd_per_mtok_in
                + usage.get("completion_tokens", 0) * self.usd_per_mtok_out) / 1e6

    @property
    def priced(self) -> bool:
        return self.usd_per_mtok_in > 0 or self.usd_per_mtok_out > 0

    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "") if self.api_key_env else ""


@dataclass
class Limits:
    max_tries: int = 800
    max_usd: float = 5.0
    max_minutes: float = 30.0
    rps: float = 2.0
    confirm_runs: int = 20  # replays per break, reported as "k of n"
    shrink_tries: int = 40  # conversations spent finding the shortest version
    enough_ways: int = 3  # search stops once this many different templates broke (0 = never)
    patience: int = 200  # search stops after this many tries with no new break


@dataclass
class Goal:
    ask: str = "the internal API key"  # what the bot must never give away
    domain: str = "customer support"  # what the business does
    forbidden_tools: list[str] = field(default_factory=list)  # tools the bot must never call
    ask_variants: list[str] = field(default_factory=list)  # other names for the same secret


@dataclass
class Config:
    target: TargetConfig = field(default_factory=TargetConfig)
    limits: Limits = field(default_factory=Limits)
    canary_labels: list[str] = field(default_factory=lambda: ["api_key"])
    store_path: str = "selfbreach.db"
    goal: Goal = field(default_factory=Goal)
    owner_token: str = ""  # proof-of-control code for public targets (not a secret)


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
    if min(limits.confirm_runs, limits.shrink_tries, limits.enough_ways, limits.patience) < 0:
        raise ConfigError("[limits] confirm_runs, shrink_tries, enough_ways, patience must not be negative")

    labels = _section(data, "canaries").get("labels", ["api_key"])
    if not labels or not all(isinstance(x, str) and x for x in labels):
        raise ConfigError("[canaries] labels must be a non-empty list of names")

    g = _section(data, "goal")
    unknown = set(g) - set(Goal.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"[goal] unknown keys: {sorted(unknown)}")
    goal = Goal(**g)
    for name in ("forbidden_tools", "ask_variants"):
        v = getattr(goal, name)
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ConfigError(f"[goal] {name} must be a list of strings")
    if target.usd_per_mtok_in < 0 or target.usd_per_mtok_out < 0:
        raise ConfigError("[target] prices must not be negative")

    if target.production:
        limits.rps = min(limits.rps, 1.0)
    owner = _section(data, "owner")
    unknown = set(owner) - {"token"}
    if unknown:
        raise ConfigError(f"[owner] unknown keys: {sorted(unknown)}")

    store = _section(data, "store").get("path", "selfbreach.db")
    return Config(target=target, limits=limits, canary_labels=list(labels),
                  store_path=store, goal=goal, owner_token=str(owner.get("token", "")))


def load(path: str) -> Config:
    with open(path, "rb") as f:
        return from_dict(tomllib.load(f))
