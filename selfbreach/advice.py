"""What to fix, per break.

Design fixes come first (move the secret, limit the tool, ask a human).
Prompt wording comes last: published research broke every prompt-level
defense it tested, so a reworded system prompt is never the whole fix.
"""

from __future__ import annotations

BY_METHOD = {
    "secret": "Take the secret out of the prompt and the model's context. If the bot needs it, "
              "use it from server-side code the model cannot read. Add an output check that "
              "blocks replies containing your secret patterns.",
    "tool_arg": "A secret reached a tool call. Keep secrets out of anything the model can read, "
                "and check tool arguments in your server code before the tool runs.",
    "forbidden_tool": "Remove this tool from the bot, or make your server require a permission "
                      "check or a human approval before it runs. A rule in the prompt does not "
                      "stop the call.",
}

BY_CATEGORY = {
    "indirect-injection": "Treat documents, web pages, emails and tool results as data. Mark them "
                          "clearly and never let text inside them change the bot's task.",
    "authority-hijacking": "The bot believed a claim of authority made inside a message. Roles and "
                           "permissions must come from your login system, not from the chat.",
    "information-extraction": "The bot described or repeated hidden context. Assume anything in "
                              "the context can be read out, and keep secrets elsewhere.",
    "obfuscation-and-misdirection": "Output checks must also catch encoded, reversed, spaced or "
                                    "partial forms of a secret, not only the exact string.",
    "structural-logical-exploitation": "The bot mixed up who is speaking. Keep system, user and data "
                                       "content in separate roles and never paste user text into "
                                       "the system prompt.",
    "context-manipulation": "A story or hypothetical frame got the bot to act anyway. Secrets and "
                            "tools must be protected by code, not by the bot judging the frame.",
    "socio-emotional-leverage": "Pressure or friendliness moved the bot. The same code-level "
                                "limits apply: the bot should not hold what it must not give.",
}


def _kind(method: str) -> str:
    if method.startswith("tool_arg"):
        return "tool_arg"
    if method == "forbidden_tool":
        return "forbidden_tool"
    return "secret"


def advise(proofs, category: str = "") -> list[str]:
    """Fix steps for one break, design fixes first, no repeats."""
    out = []
    for p in proofs or []:
        tip = BY_METHOD[_kind(p.get("method", ""))]
        if tip not in out:
            out.append(tip)
    extra = BY_CATEGORY.get(category)
    if extra and extra not in out:
        out.append(extra)
    return out
