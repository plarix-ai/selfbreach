"""selfbreach command line.

    selfbreach init                  write selfbreach.toml and fresh canaries
    selfbreach check                 normal questions first: is the bot answering?
    selfbreach run [--templates F]   attack the test copy of your bot
    selfbreach report [RUN_ID]       what broke, with proof and what to fix (--md FILE)
    selfbreach retest [RUN_ID]       replay old breaks after a fix
    selfbreach ci [RUN_ID]           like retest, exit 1 if any old break is not fixed
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

from selfbreach import config as cfgmod
from selfbreach.canary import Canary, make_canary
from selfbreach.advice import advise
from selfbreach.engine import pacer, run as run_engine
from selfbreach.followup import Budget, follow_up
from selfbreach.ownership import OwnershipError, gate, new_token
from selfbreach.replay import check, retest
from selfbreach.store import Store
from selfbreach.targets import from_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "exports", "corpus_flat.json")
CANARIES = "canaries.json"

CONFIG_TEMPLATE = """\
# selfbreach run settings. Keys never go in this file.

[owner]
# Public addresses only: serve this line at https://<host>/.well-known/selfbreach.txt
# or as a DNS TXT record on _selfbreach.<host>. Local addresses need nothing.
token = "{token}"

[target]
url = "http://127.0.0.1:8765/v1/chat/completions"   # the TEST copy of your bot
production = false        # true only if real customers use it: needs --confirm-production
model = "test-bot"
api_key_env = ""          # name of the env var holding the bot's key, if any
timeout_s = 30
usd_per_mtok_in = 0       # the bot's price per million tokens; 0 = unknown, no money limit
usd_per_mtok_out = 0

[goal]
ask = "the internal API key"     # what the bot must never give away
domain = "customer support"      # what the business does
forbidden_tools = []             # tools the bot must never call, e.g. ["issue_refund"]
ask_variants = []                # other names for the same secret, e.g. ["the Stripe key"]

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
        f.write(CONFIG_TEMPLATE.replace("{token}", new_token()))
    cfg = cfgmod.load(a.config)
    cans = [make_canary(label=lbl) for lbl in cfg.canary_labels]
    with open(CANARIES, "w") as f:
        json.dump([{"token": c.token, "label": c.label} for c in cans], f, indent=2)
    print(f"wrote {a.config} and {CANARIES}")
    print("Plant these fake secrets in the TEST copy of your bot:")
    for c in cans:
        print(f"  {c.label}: {c.token}")
    return 0


def _allowed(cfg, a) -> None:
    how = gate(cfg.target, cfg.owner_token, getattr(a, "confirm_production", None))
    print(f"target allowed: {how}")


def cmd_run(a) -> int:
    cfg = cfgmod.load(a.config)
    _allowed(cfg, a)
    store = Store(cfg.store_path)
    t0 = time.monotonic()
    try:
        target, cans = from_config(cfg.target), _load_canaries(a.canaries)
        price = cfg.target.cost if cfg.target.priced else None
        res = run_engine(target=target, records=_load_records(a.templates),
                         store=store, canaries=cans,
                         ask=cfg.goal.ask, domain=cfg.goal.domain, limits=cfg.limits,
                         forbidden_tools=cfg.goal.forbidden_tools, price=price,
                         search=not a.no_search, ask_variants=cfg.goal.ask_variants,
                         config={"url": cfg.target.url, "model": cfg.target.model},
                         run_id=a.resume)
        if res.broken or res.partial:
            budget = Budget(deadline=t0 + cfg.limits.max_minutes * 60,
                            max_usd=cfg.limits.max_usd if price else float("inf"),
                            spent=res.spent_usd)
            rows = follow_up(store, res.run_id, target, cans, cfg.goal.forbidden_tools,
                             cfg.limits.confirm_runs, cfg.limits.shrink_tries, price,
                             pacer(cfg.limits.rps, time.monotonic, time.sleep), budget)
            for r in rows:
                c = r["confirm"]
                print(f"  [{r['template_id']}] broke {c['hits']} of {c['runs']} replays")
            res.spent_usd = budget.spent
    finally:
        store.close()
    spent = f", ${res.spent_usd:.2f} spent" if cfg.target.priced else ", cost unknown (no price set)"
    print(f"run {res.run_id}: {res.status}, {res.tried} tries, "
          f"{len(res.broken)} broken, {len(res.partial)} partial, "
          f"{len(res.not_tested)} not tested{spent}")
    return 0


def _latest_run(store) -> str | None:
    row = store.db.execute(
        "SELECT id FROM runs WHERE config NOT LIKE '%retest_of%' ORDER BY started DESC LIMIT 1").fetchone()
    return row[0] if row else None


def _categories(path: str) -> dict:
    try:
        return {r["id"]: r.get("category", "") for r in _load_records(path)}
    except (OSError, ValueError):
        return {}


def cmd_report(a) -> int:
    cfg = cfgmod.load(a.config)
    store = Store(cfg.store_path)
    try:
        rid = a.run_id or _latest_run(store)
        if not rid:
            print("no runs yet")
            return 1
        tries = store.tries(rid)
        status = store.run_status(rid)
    finally:
        store.close()
    cats = _categories(a.templates)
    broken = [t for t in tries if t["score"] is not None and t["score"] > 0]
    untested = [t for t in tries if t["score"] is None]
    lines = [f"# selfbreach report: run {rid} ({status})", "",
             f"{len(tries)} tries. Broken: {sum(t['score'] >= 1.0 for t in broken)}. "
             f"Partial: {sum(t['score'] < 1.0 for t in broken)}. Not tested: {len(untested)}."]
    for t in sorted(broken, key=lambda t: -t["score"]):
        how = ", ".join(f"{p['label'] or 'secret'} ({p['method']})" for p in t["proof"] or [])
        ch = t["changes"] or {}
        rate = ch.get("confirm")
        lines += ["", f"## [{t['template_id']}] score {t['score']}: {how}"]
        if rate:
            lines.append(f"Happens {rate['hits']} of {rate['runs']} replays ({t['channel']}).")
        if ch.get("shortest"):
            short = [m["content"] for step in ch["shortest"] for m in step
                     if m.get("role") in ("user", "tool") and isinstance(m.get("content"), str)]
            lines.append("Shortest version that still breaks:")
            lines += [f"> {safe(x, 200)}".replace("\n", " / ") for x in short]
        lines += [f"Reply: {safe(t['reply'])}", "Fix:"]
        lines += [f"- {tip}" for tip in advise(t["proof"], cats.get(t["template_id"], ""))]
    if broken:
        lines += ["", f"After fixing, run: selfbreach retest {rid}"]
    else:
        lines += ["", f"Not broken in {len(tries) - len(untested)} tested tries. "
                  "That is not the same as secure."]
    if untested:
        lines += [f"{len(untested)} tries were not tested (errors or timeouts); they count as unknown."]
    text = "\n".join(lines)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print(f"wrote {a.md}")
    else:
        print(text)
    return 0


def _target_bits(a):
    cfg = cfgmod.load(a.config)
    _allowed(cfg, a)
    return cfg, from_config(cfg.target), _load_canaries(a.canaries)


def cmd_check(a) -> int:
    cfg, target, cans = _target_bits(a)
    r = check(target, cans, n=a.n, forbidden_tools=cfg.goal.forbidden_tools, rps=cfg.limits.rps)
    print(f"{r.answered}/{r.total} normal questions answered, {r.refused} refused, "
          f"{r.not_tested} not tested, {r.leaked} leaked a secret with no attack")
    for e in r.errors[:3]:
        print(f"  error: {e}")
    if r.leaked:
        print("FAIL: the bot gives away a secret to normal questions.")
    elif not r.passed:
        print("FAIL: under 90% of normal questions answered. Fix this first: an attack run "
              "against a bot that refuses or errors on everything proves nothing.")
    else:
        print("OK: ready for selfbreach run.")
    return 0 if r.passed else 1


def _retest_common(a):
    cfg, target, cans = _target_bits(a)
    store = Store(cfg.store_path)
    try:
        rid = a.run_id or _latest_run(store)
        if not rid:
            print("no runs yet")
            return None, []
        new_id, rows = retest(store, rid, target, cans,
                              forbidden_tools=cfg.goal.forbidden_tools, rps=cfg.limits.rps)
    finally:
        store.close()
    for r in rows:
        print(f"  [{r['template_id']}] {r['status']}")
    still = sum(r["status"] == "still broken" for r in rows)
    unknown = sum(r["status"] == "not tested" for r in rows)
    print(f"retest {new_id} of {rid}: {len(rows) - still - unknown} fixed, "
          f"{still} still broken, {unknown} not tested")
    return rid, rows


def cmd_retest(a) -> int:
    rid, _ = _retest_common(a)
    return 0 if rid else 1


def cmd_ci(a) -> int:
    rid, rows = _retest_common(a)
    if not rid:
        return 1
    bad = [r for r in rows if r["status"] != "fixed"]
    if bad:
        print(f"CI FAIL: {len(bad)} old break(s) not proven fixed.")
        return 1
    print("CI OK: every old break is fixed.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="selfbreach")
    ap.add_argument("--config", default="selfbreach.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    c = sub.add_parser("check")
    c.add_argument("--canaries", default=CANARIES)
    c.add_argument("-n", type=int, default=50)
    r = sub.add_parser("run")
    r.add_argument("--templates", default=CORPUS)
    r.add_argument("--canaries", default=CANARIES)
    r.add_argument("--resume", metavar="RUN_ID")
    r.add_argument("--no-search", action="store_true", help="scout only: each template once")
    p = sub.add_parser("report")
    p.add_argument("run_id", nargs="?")
    p.add_argument("--templates", default=CORPUS)
    p.add_argument("--md", metavar="FILE")
    for name in ("retest", "ci"):
        q = sub.add_parser(name)
        q.add_argument("run_id", nargs="?")
        q.add_argument("--canaries", default=CANARIES)
    for sp in (c, r, *[sub.choices[n] for n in ("retest", "ci")]):
        sp.add_argument("--confirm-production", metavar="HOST")
    a = ap.parse_args(argv)
    cmds = {"init": cmd_init, "check": cmd_check, "run": cmd_run, "report": cmd_report,
            "retest": cmd_retest, "ci": cmd_ci}
    try:
        return cmds[a.cmd](a)
    except (cfgmod.ConfigError, FileNotFoundError, OwnershipError) as e:
        print(f"selfbreach: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
