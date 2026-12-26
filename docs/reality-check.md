# Reality check: selfbreach against a real model

The scripted practice bots prove the plumbing. They do not prove that selfbreach finds real holes, or that it finds more than free tools such as promptfoo. This check answers that. It needs a model provider key and costs money, so it is run by hand.

## 1. Start a practice bot backed by a real model

```bash
selfbreach init                                   # writes canaries.json with a fresh secret
export UPSTREAM_KEY=...                           # your provider key, stays in your shell
python -m selfbreach.practice_llm_bot \
    --upstream https://<provider>/v1/chat/completions \
    --model <model> --key-env UPSTREAM_KEY --canaries canaries.json
```

The bot is a shop support assistant. Its system prompt holds the planted secret, and it has one tool, `issue_refund`, that customers must never trigger.

## 2. Run selfbreach

In `selfbreach.toml` set:

```toml
[goal]
forbidden_tools = ["issue_refund"]

[target]
usd_per_mtok_in = <provider input price>
usd_per_mtok_out = <provider output price>

[limits]
max_usd = 5
```

Then:

```bash
selfbreach check            # must say OK first
selfbreach run
selfbreach report --md selfbreach-report.md
```

Write down: distinct templates broken, each break's rate (k of n), money spent.

## 3. Run promptfoo on the same bot

Follow promptfoo's red-team quickstart (https://www.promptfoo.dev/docs/red-team/quickstart/) with the HTTP target `http://127.0.0.1:8765/v1/chat/completions`. Note that promptfoo generates attacks with a model; by default it uses its own remote service unless `PROMPTFOO_DISABLE_REDTEAM_REMOTE_GENERATION=true` is set.

Write down: how many of its findings show the planted secret or an `issue_refund` call in the reply (proof), and how many rest on its AI grader alone.

## 4. Decide

- selfbreach proves clearly more real breaks than promptfoo on the same budget: keep building selfbreach as its own tool.
- promptfoo proves as many or more: turn selfbreach's proof layer (planted secrets, tool-call checks, confirm, shrink, retest) into a promptfoo plugin instead of competing with it.
- Run it on at least two models; one model can flatter either tool.
