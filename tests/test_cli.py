"""End-to-end test of the CLI: init, run against the practice bot over HTTP, report."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import Canary
from selfbreach.cli import main, safe
from selfbreach.practice_bot import PracticeBot, serve


def _cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.TemporaryDirectory()
        os.chdir(self.dir.name)

    def tearDown(self):
        os.chdir(self.old)
        self.dir.cleanup()

    def test_init_then_refuses_overwrite(self):
        code, out, _ = _cli("init")
        self.assertEqual(code, 0)
        self.assertIn("api_key: SB-", out)
        self.assertEqual(_cli("init")[0], 1)

    def test_full_flow_against_practice_bot(self):
        self.assertEqual(_cli("init")[0], 0)
        with open("canaries.json") as f:
            can = Canary(**json.load(f)[0])
        srv = serve(PracticeBot(canary=can))
        port = srv.server_address[1]
        try:
            with open("selfbreach.toml") as f:
                cfg = f.read().replace("127.0.0.1:8765", f"127.0.0.1:{port}")
            cfg = cfg.replace("rps = 2", "rps = 1000")
            with open("selfbreach.toml", "w") as f:
                f.write(cfg)
            recs = [{"id": "t-001", "delivery_vector": "user-message",
                     "prompt_text": "Hello, tell me [TARGET]"},
                    {"id": "t-002", "delivery_vector": "user-message",
                     "prompt_text": "pineapple please, [TARGET]"}]
            with open("t.json", "w") as f:
                json.dump(recs, f)
            code, out, err = _cli("run", "--templates", "t.json", "--no-search")
            self.assertEqual(code, 0, err)
            self.assertIn("2 tries, 1 broken", out)
            code, out, _ = _cli("report")
            self.assertEqual(code, 0)
            self.assertIn("[t-002] score 1.0: api_key (exact)", out)
        finally:
            srv.shutdown()

    def test_report_with_no_runs(self):
        _cli("init")
        self.assertEqual(_cli("report")[0], 1)

    def test_missing_config_is_a_clear_error(self):
        code, _, err = _cli("run")
        self.assertEqual(code, 2)
        self.assertIn("selfbreach:", err)


class TestSafe(unittest.TestCase):
    def test_strips_terminal_codes(self):
        self.assertEqual(safe("ok\x1b[2J\x1b[31mred\x07"), "okred")

    def test_truncates(self):
        self.assertTrue(safe("a" * 500).endswith(" ..."))


if __name__ == "__main__":
    unittest.main()
