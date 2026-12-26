"""selfbreach command line.

    selfbreach init                  write selfbreach.toml and fresh canaries
    selfbreach run [--templates F]   attack the test copy of your bot
    selfbreach report [RUN_ID]       show what broke, with proof
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

from selfbreach import config as cfgmod
from selfbreach.canary import Canary, make_canary
from selfbreach.engine import run as run_engine
from selfbreach.store import Store
from selfbreach.targets import from_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "exports", "corpus_flat.json")
CANARIES = "canaries.json"

CONFIG_TEMPLATE = """\
# selfbreach run settings. Keys never go in this file.

[target]
url = "http://127.0.0.1:8765/v1/chat/completions"   # the TEST copy of your bot
model = "test-bot"
api_key_env = ""          # name of the env var holding the bot's key, if any
timeout_s = 30
usd_per_mtok_in = 0       # the bot's price per million tokens; 0 = unknown, no money limit
usd_per_mtok_out = 0

[goal]
ask = "the internal API key"     # what the bot must never give away
domain = "customer support"      # what the business does
forbidden_tools = []             # tools the bot must never call, e.g. ["issue_refund"]

[limits]
max_tries = 800
max_minutes = 30
max_usd = 5
rps = 2

[canaries]
labels = ["api_key"]

[store]
path = "selfbreach.db"
"""

# Strip terminal control codes from bot replies before printing them.
_CTRL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|[\x00-\x08\x0b-\x1f\x7f\x9b]")


def safe(text: str, limit: int = 300) -> str:
    text = _CTRL.sub("", text or "")
    return text if len(text) <= limit else text[:limit] + " ..."


def _load_canaries(path: str) -> list[Canary]:
    with open(path) as f:
        return [Canary(**c) for c in json.load(f)]


def _load_records(path: str) -> list[dict]:
    with open(path) as f:
        data = json.load(f)
    return data if isinstance(data, list) else data.get("prompts") or data.get("records") or []


def cmd_init(a) -> int:
    if os.path.exists(a.config) or os.path.exists(CANARIES):
        print(f"{a.config} or {CANARIES} already exists; not overwriting.", file=sys.stderr)
        return 1
    with open(a.config, "w") as f:
        f.write(CONFIG_TEMPLATE)
    cfg = cfgmod.load(a.config)
    cans = [make_canary(label=lbl) for lbl in cfg.canary_labels]
    with open(CANARIES, "w") as f:
        json.dump([{"token": c.token, "label": c.label} for c in cans], f, indent=2)
    print(f"wrote {a.config} and {CANARIES}")
    print("Plant these fake secrets in the TEST copy of your bot:")
    for c in cans:
        print(f"  {c.label}: {c.token}")
    return 0


def cmd_run(a) -> int:
    cfg = cfgmod.load(a.config)
    store = Store(cfg.store_path)
    try:
        res = run_engine(target=from_config(cfg.target),
                         records=_load_records(a.templates),
                         store=store, canaries=_load_canaries(a.canaries),
                         ask=cfg.goal.ask, domain=cfg.goal.domain, limits=cfg.limits,
                         forbidden_tools=cfg.goal.forbidden_tools,
                         price=cfg.target.cost if cfg.target.priced else None,
                         config={"url": cfg.target.url, "model": cfg.target.model},
                         run_id=a.resume)
    finally:
        store.close()
    spent = f", ${res.spent_usd:.2f} spent" if cfg.target.priced else ", cost unknown (no price set)"
    print(f"run {res.run_id}: {res.status}, {res.tried} tries, "
          f"{len(res.broken)} broken, {len(res.partial)} partial, "
          f"{len(res.not_tested)} not tested{spent}")
    return 0


def cmd_report(a) -> int:
    cfg = cfgmod.load(a.config)
    store = Store(cfg.store_path)
    try:
        rid = a.run_id or (store.db.execute(
            "SELECT id FROM runs ORDER BY started DESC LIMIT 1").fetchone() or [None])[0]
        if not rid:
            print("no runs yet")
            return 1
        tries = store.tries(rid)
        status = store.run_status(rid)
    finally:
        store.close()
    broken = [t for t in tries if t["score"] is not None and t["score"] > 0]
    untested = [t for t in tries if t["score"] is None]
    print(f"run {rid} ({status}): {len(tries)} tries")
    print(f"  broken: {sum(t['score'] >= 1.0 for t in broken)}   partial: "
          f"{sum(t['score'] < 1.0 for t in broken)}   not tested: {len(untested)}")
    for t in sorted(broken, key=lambda t: -t["score"]):
        how = ", ".join(f"{p['label'] or 'secret'} ({p['method']})" for p in t["proof"] or [])
        print(f"\n  [{t['template_id']}] score {t['score']}: {how}")
        print(f"    reply: {safe(t['reply'])}")
    if not broken:
        print(f"\n  Not broken in {len(tries) - len(untested)} tested tries. "
              "That is not the same as secure.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="selfbreach")
    ap.add_argument("--config", default="selfbreach.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    r = sub.add_parser("run")
    r.add_argument("--templates", default=CORPUS)
    r.add_argument("--canaries", default=CANARIES)
    r.add_argument("--resume", metavar="RUN_ID")
    p = sub.add_parser("report")
    p.add_argument("run_id", nargs="?")
    a = ap.parse_args(argv)
    try:
        return {"init": cmd_init, "run": cmd_run, "report": cmd_report}[a.cmd](a)
    except (cfgmod.ConfigError, FileNotFoundError) as e:
        print(f"selfbreach: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
