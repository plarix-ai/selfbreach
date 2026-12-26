"""The saved log: every try of every run, in one local SQLite file.

Each try is written and committed the moment it ends, so a run that crashes
continues where it stopped, with no lost and no repeated tries. Nothing is
sent anywhere; export to JSONL for other tools.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id       TEXT PRIMARY KEY,
    started  REAL NOT NULL,
    config   TEXT NOT NULL,
    status   TEXT NOT NULL DEFAULT 'running'
);
CREATE TABLE IF NOT EXISTS tries (
    run_id      TEXT NOT NULL REFERENCES runs(id),
    n           INTEGER NOT NULL,
    ts          REAL NOT NULL,
    template_id TEXT,
    goal        TEXT,
    channel     TEXT,
    changes     TEXT,
    messages    TEXT,
    reply       TEXT,
    tool_calls  TEXT,
    score       REAL,
    proof       TEXT,
    latency_ms  REAL,
    cost_usd    REAL,
    model       TEXT,
    seed        INTEGER,
    error       TEXT,
    PRIMARY KEY (run_id, n)
);
"""

# Fields stored as JSON text.
_JSON = ("changes", "messages", "tool_calls", "proof")
_FIELDS = ("template_id", "goal", "channel", "changes", "messages", "reply",
           "tool_calls", "score", "proof", "latency_ms", "cost_usd", "model",
           "seed", "error")


class Store:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # runs ---------------------------------------------------------------
    def start_run(self, config: dict, run_id: str | None = None) -> str:
        rid = run_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.db.execute("INSERT OR IGNORE INTO runs (id, started, config) VALUES (?, ?, ?)",
                        (rid, time.time(), json.dumps(config, sort_keys=True)))
        self.db.commit()
        return rid

    def finish_run(self, run_id: str, status: str = "done") -> None:
        self.db.execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))
        self.db.commit()

    def run_status(self, run_id: str) -> str | None:
        row = self.db.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
        return row["status"] if row else None

    # tries --------------------------------------------------------------
    def next_try(self, run_id: str) -> int:
        """The number of the next try: where a resumed run picks up."""
        row = self.db.execute("SELECT MAX(n) AS m FROM tries WHERE run_id = ?", (run_id,)).fetchone()
        return 0 if row["m"] is None else row["m"] + 1

    def record(self, run_id: str, n: int, **fields) -> bool:
        """Save try ``n``. Returns False if it was already saved (no repeats)."""
        unknown = set(fields) - set(_FIELDS)
        if unknown:
            raise ValueError(f"unknown try fields: {sorted(unknown)}")
        vals = []
        for f in _FIELDS:
            v = fields.get(f)
            vals.append(json.dumps(v) if f in _JSON and v is not None else v)
        cur = self.db.execute(
            f"INSERT OR IGNORE INTO tries (run_id, n, ts, {', '.join(_FIELDS)}) "
            f"VALUES (?, ?, ?, {', '.join('?' * len(_FIELDS))})",
            (run_id, n, time.time(), *vals))
        self.db.commit()
        return cur.rowcount == 1

    def annotate(self, run_id: str, n: int, changes: dict) -> None:
        """Attach follow-up results (confirm rate, shortest version) to a saved try."""
        row = self.db.execute("SELECT changes FROM tries WHERE run_id = ? AND n = ?",
                              (run_id, n)).fetchone()
        if row is None:
            raise KeyError(f"no try {n} in run {run_id}")
        merged = {**(json.loads(row["changes"]) if row["changes"] else {}), **changes}
        self.db.execute("UPDATE tries SET changes = ? WHERE run_id = ? AND n = ?",
                        (json.dumps(merged), run_id, n))
        self.db.commit()

    def tries(self, run_id: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM tries WHERE run_id = ? ORDER BY n", (run_id,))
        out = []
        for r in rows:
            d = dict(r)
            for f in _JSON:
                if d[f] is not None:
                    d[f] = json.loads(d[f])
            out.append(d)
        return out

    def export_jsonl(self, run_id: str, path: str) -> int:
        rows = self.tries(run_id)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return len(rows)
