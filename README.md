# selfbreach

Break into your own chatbot or AI agent, prove where it leaks, and fix it.

selfbreach is a plarix-ai project. Today it ships the **attack corpus** at its core: 82 hand-written prompt-injection attacks, tagged by technique, plus a small Python library to search and load them. The automated test engine that drives these attacks at a target you own is being built on top (see [Roadmap](#roadmap)).

> **Authorized use only.** Run these only against a system you own or have **written permission** to test. The records exist for controlled security testing, not for attacking systems you do not control.

---

## What's here today

- **82 attack records** in JSON, across **7 families** and **41 techniques**.
- Each record carries: the attack text, taxonomy, delivery vector, target surface, difficulty / stealth / realism, template slots, and related variants.
- A **Python adapter** (`adapter/`): deterministic BM25 search and exact-match filters, with no model in the loop, so an eval picks the same attacks every time.
- Pre-built exports (`exports/`) and a schema validator.

## Quick start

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
├── adapter/        # Python loader, BM25 search, validator, CLI
├── exports/        # pre-built catalog / flat corpus / manifest
├── tests/          # corpus tests
└── INTEGRATION.md  # adapter API + schema
```

## Roadmap

Not built yet. selfbreach becomes a tool that:

1. plants fake secrets in a **test copy** of your bot,
2. attacks it with an **algorithm** that learns from each reply, not a fixed list,
3. **proves** each break in code (a planted secret shows up, a forbidden tool is called),
4. **logs** every attempt and shows your engineers the shortest attack that works and what to fix.

The attack payloads stay as static data here; a program drives them, so no model has to generate attacks.

## License

To be decided.
