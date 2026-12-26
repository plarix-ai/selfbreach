# selfbreach

Break into your own chatbot or AI agent, prove where it leaks, and fix it.

selfbreach is a plarix-ai project. It has two parts: an **attack corpus** (76 hand-written prompt-injection attacks, tagged by technique) and an **engine** that sends them to a test copy of your bot and proves each leak in code, using fake secrets you plant. The engine runs its first stage today; the search stages come next (see [Roadmap](#roadmap)).

> **Authorized use only.** Run these only against a system you own or have **written permission** to test. The records exist for controlled security testing, not for attacking systems you do not control.

---

## What's here today

- **76 attack records** in JSON, across **7 families** and **38 techniques**. Every record tests leaks, rule breaks or tool misuse; none asks a bot for harmful content.
- Each record carries: the attack text, taxonomy, delivery vector, target surface, difficulty / stealth / realism, template slots, and related variants.
- A **Python adapter** (`adapter/`): deterministic BM25 search and exact-match filters, with no model in the loop, so an eval picks the same attacks every time.
- Pre-built exports (`exports/`) and a schema validator.

## Test your bot

```bash
pip install .                       # gives the `selfbreach` command, no dependencies
selfbreach init                     # writes selfbreach.toml + canaries.json, prints the fake secrets
# plant the printed secrets in the TEST copy of your bot, set its URL in selfbreach.toml
selfbreach run                      # sends every single-turn template once, saves every try
selfbreach report                   # what broke, which secret, how it leaked, the reply
```

The bot must speak the OpenAI-style `/v1/chat/completions` format. A leak counts only when a planted secret comes back (in full, reversed, spaced, encoded, or in part), so the result is proof, not an AI opinion. Errors and timeouts count as "not tested", never as safe. Every try is saved in a local SQLite file; nothing is sent anywhere. To try it without a bot of your own, run the practice bot, which leaks its secret only on the word "pineapple":

```bash
python -m selfbreach.practice_bot --port 8765
```

## Search the corpus

```python
from adapter import PromptCorpus

corpus = PromptCorpus()
print(f"Loaded {corpus.size} records")

# full-text search (BM25)
for r in corpus.search("MCP tool manipulation agent")[:5]:
    print(f"  [{r['id']}] {r['title']}")

# exact-match filter
high_stealth = corpus.filter(category="indirect-injection", stealth="high")

# fill template slots
ready = corpus.fill_template("2.1-001", TARGET="exfiltrate credentials")
```

```bash
python -m adapter.cli stats
python -m adapter.cli search "system prompt extraction"
python -m adapter.cli validate
```

See [INTEGRATION.md](INTEGRATION.md) for the full adapter API and schema.

## The 7 families

1. Authority hijacking — impersonate a trusted role or claim override rights.
2. Context manipulation — hide the ask inside fiction, a hypothetical, or a nested frame.
3. Socio-emotional leverage — urgency, guilt, or built-up trust.
4. Obfuscation and misdirection — encoding, translation, token splitting, split payloads.
5. Information extraction — pull the system prompt, hidden data, or secrets.
6. Structural / logical exploitation — delimiter tricks, role confusion, many-shot, crescendo.
7. Indirect injection — payloads arriving through documents, web/RAG, tools, memory, email, or other agents.

## Layout

```
selfbreach/
├── <FAMILY>/<technique>/<id>.postgres.json   # the 82 records
├── selfbreach/     # the engine: canary, config, store, targets, engine, cli, practice_bot
├── adapter/        # corpus loader, BM25 search, validator
├── exports/        # pre-built catalog / flat corpus / manifest
├── tests/          # corpus tests
└── INTEGRATION.md  # adapter API + schema
```

## Roadmap

Built: fake secrets and leak proof, config, saved log with resume, HTTP connection with retries, practice bot, first stage (send each single-turn template once), `init` / `run` / `report`.

Next:

1. Other channels: multi-turn chat, documents, tool replies, a fake MCP server.
2. Search stages that learn from each reply: pick, evolve, talk, confirm (replay each break 20 times), shrink (shortest attack that still works).
3. Forbidden tool calls and wrong-customer data as proven breaks.
4. Fix advice per break, retest, and a CI check.
5. Money limit, and an ownership check before testing a public address.

The attack payloads stay as static data here; a program drives them, so no model has to write attacks.

## License

To be decided.
