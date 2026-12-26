"""Test only bots you control.

- A bot on this machine or a private network runs directly.
- A public address must prove control first: the code from ``selfbreach init``
  is served at ``<scheme>://<host>/.well-known/selfbreach.txt``, or set as a DNS
  TXT record on ``_selfbreach.<host>``.
- A production bot (``[target] production = true``) also needs the host name
  typed back, and runs at most 1 request per second.

Someone can remove these checks from open code. They stop careless use, not a
determined attacker.
"""

from __future__ import annotations

import ipaddress
import secrets
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request


class OwnershipError(RuntimeError):
    pass


def new_token() -> str:
    return "selfbreach-verify-" + secrets.token_hex(12)


def _host(url: str) -> str:
    host = urllib.parse.urlsplit(url).hostname
    if not host:
        raise OwnershipError(f"no host in target url {url!r}")
    return host


# Only these count as "yours without proof". Python's is_private is wider: it also
# covers documentation ranges and carrier-grade NAT (100.64.0.0/10), which are not
# your own network.
_LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")]


def _is_local_addr(a) -> bool:
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return any(a in n for n in _LOCAL_NETS if n.version == a.version)


def is_local(host: str, resolve=socket.getaddrinfo) -> bool:
    """True if every address of ``host`` is loopback or an RFC 1918 / ULA private range."""
    if host == "localhost":
        return True
    try:
        addrs = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addrs = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in resolve(host, None)}
        except (OSError, ValueError):
            return False
    return bool(addrs) and all(_is_local_addr(a) for a in addrs)


def _fetch(url: str, timeout: float = 10.0) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read(4096).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        return ""


def _dig_txt(name: str) -> str:
    if not shutil.which("dig"):
        return ""
    try:
        out = subprocess.run(["dig", "+short", "TXT", name], capture_output=True,
                             text=True, timeout=10)
        return out.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def verify(url: str, token: str, fetch=_fetch, dig=_dig_txt) -> str:
    """Return how control was proven, or raise OwnershipError."""
    if not token:
        raise OwnershipError("no [owner] token in the config; run selfbreach init")
    parts = urllib.parse.urlsplit(url)
    host = _host(url)
    well_known = f"{parts.scheme}://{parts.netloc}/.well-known/selfbreach.txt"
    if token in fetch(well_known):
        return f"file {well_known}"
    if token in dig(f"_selfbreach.{host}"):
        return f"DNS TXT _selfbreach.{host}"
    raise OwnershipError(
        f"{host} is a public address and control is not proven. Serve the line\n"
        f"  {token}\nat {well_known}, or add it as a TXT record on _selfbreach.{host}.")


def gate(target_cfg, token: str, confirm_host: str | None = None,
         local=is_local, verify_fn=verify) -> str:
    """Raise unless the target may be tested. Returns why it may."""
    host = _host(target_cfg.url)
    how = "local address" if local(host) else verify_fn(target_cfg.url, token)
    if getattr(target_cfg, "production", False):
        if confirm_host != host:
            raise OwnershipError(
                f"production target: pass --confirm-production {host} to run against it")
        how += ", production confirmed"
    return how
