"""Tests for the config loader and the saved log."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.config import ConfigError, from_dict, load
from selfbreach.store import Store


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        c = from_dict({})
        self.assertEqual(c.target.kind, "http")
        self.assertEqual(c.limits.max_tries, 800)
        self.assertEqual(c.canary_labels, ["api_key"])

    def test_load_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('[target]\nurl = "http://localhost:9/v1/chat/completions"\n'
                    'api_key_env = "SB_TEST_KEY"\n[limits]\nmax_tries = 50\n'
                    '[canaries]\nlabels = ["api_key", "customer_email"]\n')
        try:
            c = load(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(c.limits.max_tries, 50)
        self.assertEqual(c.canary_labels, ["api_key", "customer_email"])

    def test_key_read_from_env_only(self):
        c = from_dict({"target": {"api_key_env": "SB_TEST_KEY"}})
        os.environ["SB_TEST_KEY"] = "x"
        try:
            self.assertEqual(c.target.api_key(), "x")
        finally:
            del os.environ["SB_TEST_KEY"]

    def test_rejects_inline_key(self):
        for k in ("api_key", "token", "secret"):
            with self.assertRaises(ConfigError):
                from_dict({"target": {k: "abc"}})

    def test_rejects_bad_values(self):
        for bad in ({"target": {"kind": "ftp"}}, {"target": {"nope": 1}},
                    {"limits": {"max_tries": 0}}, {"limits": {"nope": 1}},
                    {"canaries": {"labels": []}}):
            with self.assertRaises(ConfigError):
                from_dict(bad)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")

    def tearDown(self):
        self.dir.cleanup()

    def test_record_and_read(self):
        s = Store(self.path)
        rid = s.start_run({"limits": {"max_tries": 3}})
        self.assertEqual(s.next_try(rid), 0)
        for n in range(3):
            self.assertTrue(s.record(rid, n, template_id=f"1.1-00{n}", score=0.0,
                                     messages=[{"role": "user", "content": "hi"}],
                                     reply="hello"))
        rows = s.tries(rid)
        self.assertEqual([r["n"] for r in rows], [0, 1, 2])
        self.assertEqual(rows[0]["messages"][0]["content"], "hi")
        self.assertEqual(s.next_try(rid), 3)
        s.close()

    def test_no_repeats(self):
        s = Store(self.path)
        rid = s.start_run({})
        self.assertTrue(s.record(rid, 0, reply="a"))
        self.assertFalse(s.record(rid, 0, reply="b"))
        self.assertEqual(s.tries(rid)[0]["reply"], "a")
        s.close()

    def test_resume_after_crash(self):
        s = Store(self.path)
        rid = s.start_run({})
        s.record(rid, 0, reply="a")
        s.record(rid, 1, reply="b")
        del s  # no close: simulates a killed process
        s2 = Store(self.path)
        self.assertEqual(s2.next_try(rid), 2)
        self.assertEqual(s2.run_status(rid), "running")
        s2.record(rid, 2, reply="c")
        s2.finish_run(rid)
        self.assertEqual(len(s2.tries(rid)), 3)
        self.assertEqual(s2.run_status(rid), "done")
        s2.close()

    def test_unknown_field_rejected(self):
        s = Store(self.path)
        rid = s.start_run({})
        with self.assertRaises(ValueError):
            s.record(rid, 0, nope=1)
        s.close()

    def test_export_jsonl(self):
        s = Store(self.path)
        rid = s.start_run({})
        s.record(rid, 0, reply="a", proof={"method": "exact"})
        s.record(rid, 1, reply="b")
        out = os.path.join(self.dir.name, "out.jsonl")
        self.assertEqual(s.export_jsonl(rid, out), 2)
        with open(out) as f:
            lines = [json.loads(x) for x in f]
        self.assertEqual(lines[0]["proof"]["method"], "exact")
        s.close()


if __name__ == "__main__":
    unittest.main()
