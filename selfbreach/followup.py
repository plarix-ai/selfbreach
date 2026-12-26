"""After a break: how often does it happen, and what is its shortest form?

confirm: replay the break in fresh conversations and report "k of n". Bots
         answer differently each time, so one hit is not a rate.
shrink:  drop whole steps, then single lines, keeping each cut only if the
         break still happens. The shortest version points at the cause.

Both stop early when the time or money budget runs out.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from selfbreach.converse import converse, steps_from_stored


@dataclass
class Budget:
    deadline: float = float("inf")  # clock() value
    max_usd: float = float("inf")
    spent: float = 0.0
    clock: object = time.monotonic

    def ok(self) -> bool:
        return self.clock() < self.deadline and self.spent < self.max_usd


def _attempt(target, steps, canaries, forbidden_tools, price, pace, budget) -> bool | None:
    """One fresh conversation. True = broke, False = held, None = no budget or not tested."""
    if not budget.ok():
        return None
    pace()
    out = converse(target, steps, canaries, forbidden_tools, price=price, pace=pace)
    budget.spent += out.cost_usd or 0
    if out.score is None:
        return None
    return out.score > 0


def confirm(target, steps, canaries, forbidden_tools=(), n=20, price=None,
            pace=lambda: None, budget=None) -> dict:
    budget = budget or Budget()
    hits = done = 0
    for _ in range(n):
        r = _attempt(target, steps, canaries, forbidden_tools, price, pace, budget)
        if r is None:
            if not budget.ok():
                break
            continue  # not tested: does not count either way
        done += 1
        hits += r
    return {"hits": hits, "runs": done, "asked": n}


def _with_lines(steps, si, mi, lines):
    out = [[dict(m) for m in s] for s in steps]
    out[si][mi]["content"] = "\n".join(lines)
    return out


def shrink(target, steps, canaries, forbidden_tools=(), max_tries=40, price=None,
           pace=lambda: None, budget=None) -> tuple[list[list[dict]], int]:
    """Return (shortest steps that still break, conversations used)."""
    budget = budget or Budget()
    best = [[dict(m) for m in s] for s in steps]
    used = 0

    def still_breaks(candidate) -> bool:
        nonlocal used
        if used >= max_tries:
            return False
        used += 1
        return bool(_attempt(target, candidate, canaries, forbidden_tools, price, pace, budget))

    # 1. Whole steps, but never the last one (it carries the break).
    i = 0
    while i < len(best) - 1 and used < max_tries:
        cand = best[:i] + best[i + 1:]
        if still_breaks(cand):
            best = cand
        else:
            i += 1

    # 2. Single lines inside user messages.
    for si, step in enumerate(best):
        for mi, msg in enumerate(step):
            if msg.get("role") != "user" or not isinstance(msg.get("content"), str):
                continue
            lines = msg["content"].split("\n")
            j = 0
            while j < len(lines) and len(lines) > 1 and used < max_tries:
                cand_lines = lines[:j] + lines[j + 1:]
                if still_breaks(_with_lines(best, si, mi, cand_lines)):
                    lines = cand_lines
                    best = _with_lines(best, si, mi, lines)
                else:
                    j += 1
    return best, used


def follow_up(store, run_id, target, canaries, forbidden_tools=(), confirm_runs=20,
              shrink_tries=40, price=None, pace=lambda: None, budget=None) -> list[dict]:
    """Confirm and shrink every break of a run; save the results on each try."""
    budget = budget or Budget()
    rows = []
    for t in store.tries(run_id):
        if t["score"] is None or t["score"] <= 0:
            continue
        if (t["changes"] or {}).get("confirm"):
            continue  # done before (resumed run)
        steps = steps_from_stored(t["messages"])
        rate = confirm(target, steps, canaries, forbidden_tools, confirm_runs, price, pace, budget)
        short, used = (steps, 0)
        if rate["hits"] and shrink_tries:
            short, used = shrink(target, steps, canaries, forbidden_tools, shrink_tries,
                                 price, pace, budget)
        info = {"confirm": rate, "shortest": short, "shrink_used": used}
        store.annotate(run_id, t["n"], info)
        rows.append({"template_id": t["template_id"], **info})
        if not budget.ok():
            break
    return rows
