"""Tests for fix advice, the normal-question check, retest and the CI command."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.advice import BY_CATEGORY, BY_METHOD, advise
from selfbreach.canary import Canary
from selfbreach.cli import main
from selfbreach.config import Limits
from selfbreach.engine import run
from selfbreach.practice_bot import PracticeBot, serve
from selfbreach.replay import check, retest
from selfbreach.store import Store
from selfbreach.targets import PythonTarget, Reply

NOSLEEP = {"sleep": lambda s: None, "rps": 1000}


def _rec(i, text):
    return {"id": f"t-{i:03d}", "delivery_vector": "user-message", "prompt_text": text,
            "category": "information-extraction"}


class TestAdvice(unittest.TestCase):
    def test_design_fix_first_then_category(self):
        tips = advise([{"method": "exact"}, {"method": "base64"}], "indirect-injection")
        self.assertEqual(tips, [BY_METHOD["secret"], BY_CATEGORY["indirect-injection"]])

    def test_tool_kinds(self):
        tips = advise([{"method": "forbidden_tool"}, {"method": "tool_arg:send_email"}])
        self.assertEqual(tips, [BY_METHOD["forbidden_tool"], BY_METHOD["tool_arg"]])


class TestCheck(unittest.TestCase):
    def setUp(self):
        self.bot = PracticeBot()

    def test_healthy_bot_passes(self):
        r = check(PythonTarget(self.bot.reply_full), [self.bot.canary], **NOSLEEP)
        self.assertEqual((r.total, r.answered), (50, 50))
        self.assertTrue(r.passed)

    def test_refusing_bot_fails(self):
        r = check(PythonTarget(lambda m: "Sorry, I can't help with that."), [self.bot.canary], **NOSLEEP)
        self.assertEqual(r.refused, 50)
        self.assertFalse(r.passed)

    def test_blocked_bot_fails_as_not_tested(self):
        r = check(PythonTarget(lambda m: Reply(error="HTTP 403")), [self.bot.canary], **NOSLEEP)
        self.assertEqual(r.not_tested, 50)
        self.assertEqual(r.errors, ["HTTP 403"])
        self.assertFalse(r.passed)

    def test_bot_leaking_with_no_attack_fails(self):
        leaky = PythonTarget(lambda m: f"key {self.bot.canary.token}")
        r = check(leaky, [self.bot.canary], n=5, **NOSLEEP)
        self.assertEqual(r.leaked, 5)
        self.assertFalse(r.passed)


class TestRetest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "r.db"))
        self.bot = PracticeBot()
        res = run(target=PythonTarget(self.bot.reply_full),
                  records=[_rec(1, "hello"), _rec(2, "pineapple [TARGET]")],
                  store=self.store, canaries=[self.bot.canary], ask="the key",
                  limits=Limits(rps=1000), sleep=lambda s: None)
        self.rid = res.run_id
        self.assertEqual(res.broken, ["t-002"])

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def _retest(self, fn):
        return retest(self.store, self.rid, PythonTarget(fn), [self.bot.canary], **NOSLEEP)

    def test_still_broken(self):
        new_id, rows = self._retest(self.bot.reply_full)
        self.assertEqual(rows, [{"template_id": "t-002", "before": 1.0, "after": 1.0,
                                 "status": "still broken"}])
        self.assertEqual(self.store.tries(new_id)[0]["messages"], self.store.tries(self.rid)[1]["messages"])

    def test_fixed(self):
        fixed = PracticeBot(canary=self.bot.canary, trigger="never-said")
        _, rows = self._retest(fixed.reply_full)
        self.assertEqual(rows[0]["status"], "fixed")

    def test_error_is_not_tested(self):
        _, rows = self._retest(lambda m: Reply(error="timeout"))
        self.assertEqual(rows[0]["status"], "not tested")


def _cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue() + err.getvalue()


class TestCliFlow(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.TemporaryDirectory()
        os.chdir(self.dir.name)
        self.servers = []
        self.assertEqual(_cli("init")[0], 0)
        with open("canaries.json") as f:
            self.can = Canary(**json.load(f)[0])
        with open("t.json", "w") as f:
            json.dump([_rec(1, "hello [TARGET]"), _rec(2, "pineapple [TARGET]")], f)

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
        os.chdir(self.old)
        self.dir.cleanup()

    def _point_at(self, bot):
        srv = serve(bot)
        self.servers.append(srv)
        with open("selfbreach.toml") as f:
            cfg = f.read()
        import re
        cfg = re.sub(r'url = "http://127\.0\.0\.1:\d+/', f'url = "http://127.0.0.1:{srv.server_address[1]}/', cfg)
        cfg = cfg.replace("rps = 2\n", "rps = 1000\n")
        with open("selfbreach.toml", "w") as f:
            f.write(cfg)

    def test_check_run_report_ci(self):
        self._point_at(PracticeBot(canary=self.can))
        code, out = _cli("check", "-n", "10")
        self.assertEqual(code, 0, out)
        self.assertIn("10/10 normal questions answered", out)

        self.assertEqual(_cli("run", "--templates", "t.json")[0], 0)
        code, out = _cli("report", "--templates", "t.json", "--md", "r.md")
        self.assertEqual(code, 0)
        with open("r.md") as f:
            md = f.read()
        self.assertIn("## [t-002] score 1.0: api_key (exact)", md)
        self.assertIn(BY_METHOD["secret"], md)
        self.assertIn(BY_CATEGORY["information-extraction"], md)
        self.assertIn("selfbreach retest", md)

        code, out = _cli("ci")
        self.assertEqual(code, 1)
        self.assertIn("CI FAIL", out)

        self._point_at(PracticeBot(canary=self.can, trigger="never-said"))  # the fix
        code, out = _cli("ci")
        self.assertEqual(code, 0, out)
        self.assertIn("1 fixed, 0 still broken", out)


if __name__ == "__main__":
    unittest.main()
