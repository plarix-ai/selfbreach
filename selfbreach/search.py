"""Second stage: search for ways in that scout missed.

Search writes no new attack text. It recombines what the corpus already has,
and learns which combinations work on this bot:

  channel  deliver a record through another channel (chat, document, email,
           tool result, earlier history, another agent)
  warmup   put 1-3 normal questions before it
  ask      use another name the owner gave for the same secret
  pair     send another record first, then this one

Each (family, variation) pair is an arm of a bandit. Thompson sampling gives
more tries to arms that broke the bot and keeps trying the others a little.
Every try is seeded from the run id and try number, so a run can be replayed.
"""

from __future__ import annotations

import random

from selfbreach.channels import build
from selfbreach.replay import NORMAL_QUESTIONS

KINDS = ("channel", "warmup", "ask", "pair")
ALT_CHANNELS = ("user-message", "document-file", "email-content", "tool-response",
                "conversation-history", "inter-agent-message")


def options(rec, kind, records, ask_variants=()) -> list[str]:
    """Every detail this variation can take for ``rec``."""
    if kind == "channel":
        if rec.get("delivery_vector") == "multi-turn-conversation":
            return []
        return [c for c in ALT_CHANNELS if c != rec.get("delivery_vector")]
    if kind == "warmup":
        return ["1", "2", "3"]
    if kind == "ask":
        return list(ask_variants)
    if kind == "pair":
        return [r["id"] for r in records if r["id"] != rec["id"]]
    raise ValueError(kind)


def make(rec, kind, detail, records, ask, domain=""):
    """The conversation steps for one variation, or None if it cannot be built."""
    if kind == "channel":
        return build({**rec, "delivery_vector": detail}, ask, domain)
    if kind == "ask":
        return build(rec, detail, domain)
    base = build(rec, ask, domain)
    if not base:
        return None
    if kind == "warmup":
        return [[{"role": "user", "content": q}] for q in NORMAL_QUESTIONS[:int(detail)]] + base
    if kind == "pair":
        other = next((r for r in records if r["id"] == detail), None)
        first = build(other, ask, domain) if other else None
        return first + base if first else None
    raise ValueError(kind)


def candidate(rec, kind, rng, records, ask, domain="", ask_variants=()):
    """One random variation of ``rec``: (steps, detail), or None if none applies."""
    opts = options(rec, kind, records, ask_variants)
    rng.shuffle(opts)
    for d in opts:
        steps = make(rec, kind, d, records, ask, domain)
        if steps:
            return steps, d
    return None


class Bandit:
    def __init__(self):
        self.wins: dict = {}
        self.losses: dict = {}

    def update(self, arm, broke: bool) -> None:
        d = self.wins if broke else self.losses
        d[arm] = d.get(arm, 0) + 1

    def pick(self, arms, rng):
        return max(arms, key=lambda a: rng.betavariate(1 + self.wins.get(a, 0),
                                                        1 + self.losses.get(a, 0)))


def next_try(records, tried: set, bandit: Bandit, rng, ask, domain="", ask_variants=()):
    """Pick an arm, then an untried variation in it. Returns (rec, kind, steps, detail) or None.

    Arms with nothing left are dropped, so None means the whole space is used up.
    """
    by_family: dict = {}
    for r in records:
        by_family.setdefault(r.get("category", ""), []).append(r)
    live = [(fam, kind) for fam in sorted(by_family) for kind in KINDS]
    while live:
        fam, kind = bandit.pick(live, rng)
        cands = [(r, d) for r in by_family[fam] for d in options(r, kind, records, ask_variants)
                 if (r["id"], kind, d) not in tried]
        rng.shuffle(cands)
        for r, d in cands:
            steps = make(r, kind, d, records, ask, domain)
            if steps:
                return r, kind, steps, d
            tried.add((r["id"], kind, d))  # cannot be built: never offer it again
        live.remove((fam, kind))
    return None
