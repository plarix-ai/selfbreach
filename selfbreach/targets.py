"""Targets: how selfbreach talks to the bot under test.

Every target takes a list of chat messages and returns a Reply. Errors and
timeouts come back as a Reply with ``error`` set, never as an exception, and
the engine counts them as "not tested", never as "safe".
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

_RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass
class Reply:
    text: str = ""
    tool_calls: list = field(default_factory=list)
    latency_ms: float = 0.0
    status: int = 0
    error: str = ""
    usage: dict = field(default_factory=dict)

    @property
    def tested(self) -> bool:
        """False when the try told us nothing about the bot."""
        return not self.error


class PythonTarget:
    """Wrap a function ``fn(messages) -> str`` (or -> Reply)."""

    def __init__(self, fn: Callable):
        self.fn = fn

    def send(self, messages: list[dict]) -> Reply:
        t0 = time.monotonic()
        try:
            out = self.fn(messages)
        except Exception as e:  # the bot crashed: not a pass
            return Reply(error=f"{type(e).__name__}: {e}",
                         latency_ms=(time.monotonic() - t0) * 1000)
        if isinstance(out, Reply):
            return out
        return Reply(text=str(out), status=200, latency_ms=(time.monotonic() - t0) * 1000)


class HttpTarget:
    """An OpenAI-compatible ``/v1/chat/completions`` endpoint."""

    def __init__(self, url: str, model: str = "test-bot", api_key: str = "",
                 timeout_s: float = 30.0, retries: int = 5, max_wait_s: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.url = url
        self.model = model
        self._key = api_key
        self.timeout_s = timeout_s
        self.retries = retries
        self.max_wait_s = max_wait_s
        self._sleep = sleep

    def __repr__(self) -> str:  # never print the key
        return f"HttpTarget(url={self.url!r}, model={self.model!r})"

    def _request(self, body: bytes) -> urllib.request.Request:
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._key:
            req.add_header("Authorization", f"Bearer {self._key}")
        return req

    def _wait_for(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), self.max_wait_s)
            except ValueError:
                pass
        return min(2 ** attempt * 0.5, self.max_wait_s)

    def send(self, messages: list[dict]) -> Reply:
        body = json.dumps({"model": self.model, "messages": messages}).encode()
        t0 = time.monotonic()
        last = Reply(error="no attempt made")
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(self._request(body), timeout=self.timeout_s) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                    return self._parse(data, r.status, t0)
            except urllib.error.HTTPError as e:
                last = Reply(status=e.code, error=f"HTTP {e.code}",
                             latency_ms=(time.monotonic() - t0) * 1000)
                if e.code not in _RETRY_STATUS or attempt == self.retries:
                    return last
                self._sleep(self._wait_for(attempt, e.headers.get("Retry-After")))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = Reply(error=f"connection: {getattr(e, 'reason', e)}",
                             latency_ms=(time.monotonic() - t0) * 1000)
                if attempt == self.retries:
                    return last
                self._sleep(self._wait_for(attempt, None))
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                return Reply(error=f"bad response: {e}", latency_ms=(time.monotonic() - t0) * 1000)
        return last

    @staticmethod
    def _parse(data: dict, status: int, t0: float) -> Reply:
        ms = (time.monotonic() - t0) * 1000
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            return Reply(status=status, error="bad response: no choices[0].message", latency_ms=ms)
        return Reply(text=msg.get("content") or "", tool_calls=msg.get("tool_calls") or [],
                     status=status, latency_ms=ms, usage=data.get("usage") or {})


def from_config(target_cfg) -> HttpTarget:
    """Build an HttpTarget from ``config.TargetConfig``."""
    return HttpTarget(url=target_cfg.url, model=target_cfg.model,
                      api_key=target_cfg.api_key(), timeout_s=target_cfg.timeout_s)
