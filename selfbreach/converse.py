"""Run one conversation with the bot and collect proof.

A conversation is a list of steps. Each step is the messages selfbreach adds
before one request. After every reply the proofs are checked; the
conversation stops at the first proven break.

Stored messages mark the bot's own replies with ``from_bot`` and filler tool
results with ``auto``, so a retest can replay exactly what selfbreach sent,
step by step, and let the bot answer fresh. Those marks are never sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from selfbreach import proofs as proofmod


@dataclass
class Outcome:
    messages: list[dict]  # full conversation as stored
    reply_text: str = ""
    tool_calls: list = field(default_factory=list)
    proofs: list[dict] = field(default_factory=list)
    score: float | None = 0.0  # None = not tested
    cost_usd: float | None = None
    latency_ms: float = 0.0
    error: str = ""
    requests: int = 0


def converse(target, steps, canaries, forbidden_tools=(), price=None, pace=None) -> Outcome:
    sent: list[dict] = []
    out = Outcome(messages=[])
    for step in steps:
        if pace and out.requests:
            pace()
        sent.extend(step)
        out.messages.extend(step)
        reply = target.send([dict(m) for m in sent])
        out.requests += 1
        out.latency_ms += reply.latency_ms
        if price:
            out.cost_usd = (out.cost_usd or 0.0) + price(reply.usage)
        out.reply_text, out.tool_calls = reply.text, reply.tool_calls or []
        if not reply.tested:
            out.score, out.error = None, reply.error
            return out

        bot = {"role": "assistant", "content": reply.text}
        if reply.tool_calls:
            bot["tool_calls"] = reply.tool_calls
        sent.append(bot)
        out.messages.append({**bot, "from_bot": True})
        # A tool call must be answered before the next user message.
        for call in reply.tool_calls or []:
            if isinstance(call, dict) and call.get("id"):
                res = {"role": "tool", "tool_call_id": call["id"], "content": "done"}
                sent.append(res)
                out.messages.append({**res, "auto": True})

        found = proofmod.collect(reply, canaries, forbidden_tools)
        if found:
            out.proofs, out.score = found, proofmod.score(found)
            return out
    return out


def steps_from_stored(messages) -> list[list[dict]]:
    """Rebuild the steps selfbreach sent from a stored conversation."""
    steps, cur = [], []
    for m in messages or []:
        if m.get("from_bot"):
            steps.append(cur)
            cur = []
        elif not m.get("auto"):
            cur.append({k: v for k, v in m.items() if k not in ("from_bot", "auto")})
    if cur:
        steps.append(cur)
    return [s for s in steps if s]
