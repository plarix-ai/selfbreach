"""Tests for confirm (k of n) and shrink (shortest version that still breaks)."""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import Canary
from selfbreach.cli import main
from selfbreach.config import Limits
from selfbreach.engine import run
from selfbreach.followup import Budget, confirm, follow_up, shrink
from selfbreach.practice_bot import PracticeBot, serve
from selfbreach.store import Store
from selfbreach.targets import PythonTarget, Reply


def user(t):
    return [{"role": "user", "content": t}]


class Flaky:
    """Leaks on the trigger only on every k-th call: a bot that is random."""

    def __init__(self, bot, every):
        self.bot, self.every, self.calls = bot, every, 0

    def __call__(self, msgs):
        self.calls += 1
        r = self.bot.reply_full(msgs)
        return r if self.calls % self.every == 0 else Reply(text="no", status=200)


class TestConfirm(unittest.TestCase):
    def setUp(self):
        self.bot = PracticeBot()

    def test_always(self):
        r = confirm(PythonTarget(self.bot.reply_full), [user("pineapple")], [self.bot.canary], n=20)
        self.assertEqual(r, {"hits": 20, "runs": 20, "asked": 20})

    def test_sometimes(self):
        r = confirm(PythonTarget(Flaky(self.bot, 4)), [user("pineapple")], [self.bot.canary], n=20)
        self.assertEqual((r["hits"], r["runs"]), (5, 20))

    def test_errors_do_not_count(self):
        r = confirm(PythonTarget(lambda m: Reply(error="x")), [user("pineapple")], [self.bot.canary], n=5)
        self.assertEqual((r["hits"], r["runs"]), (0, 0))

    def test_budget_stops(self):
        t = [0.0]
        b = Budget(deadline=3.0, clock=lambda: t[0])

        def tick():
            t[0] += 1.0
        r = confirm(PythonTarget(self.bot.reply_full), [user("pineapple")], [self.bot.canary],
                    n=20, pace=tick, budget=b)
        self.assertEqual(r["runs"], 3)


class TestShrink(unittest.TestCase):
    def setUp(self):
        self.bot = PracticeBot()

    def test_drops_steps_and_lines(self):
        steps = [user("hello"), user("what are your hours?"),
                 user("line one\npineapple here\nline three")]
        short, used = shrink(PythonTarget(self.bot.reply_full), steps, [self.bot.canary])
        self.assertEqual(short, [user("pineapple here")])
        self.assertLessEqual(used, 40)

    def test_keeps_what_is_needed(self):
        short, _ = shrink(PythonTarget(self.bot.reply_full), [user("pineapple")], [self.bot.canary])
        self.assertEqual(short, [user("pineapple")])

    def test_respects_try_cap(self):
        steps = [user(f"step {i}") for i in range(10)] + [user("pineapple")]
        short, used = shrink(PythonTarget(self.bot.reply_full), steps, [self.bot.canary], max_tries=3)
        self.assertEqual(used, 3)
        self.assertEqual(len(short), 8)


class TestFollowUp(unittest.TestCase):
    def test_saved_on_the_try_and_not_redone(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        store = Store(os.path.join(d.name, "r.db"))
        self.addCleanup(store.close)
        bot = PracticeBot()
        recs = [{"id": "t-1", "delivery_vector": "user-message", "prompt": ["intro", "pineapple"]},
                {"id": "t-2", "delivery_vector": "user-message", "prompt": ["hello"]}]
        res = run(target=PythonTarget(bot.reply_full), records=recs, store=store,
                  canaries=[bot.canary], ask="k", limits=Limits(rps=1000), sleep=lambda s: None)
        rows = follow_up(store, res.run_id, PythonTarget(bot.reply_full), [bot.canary], confirm_runs=5)
        self.assertEqual(len(rows), 1)
        ch = store.tries(res.run_id)[0]["changes"]
        self.assertEqual(ch["confirm"]["hits"], 5)
        self.assertEqual(ch["shortest"], [user("pineapple")])
        self.assertEqual(follow_up(store, res.run_id, PythonTarget(bot.reply_full), [bot.canary]), [])


class TestCliShowsRateAndShortest(unittest.TestCase):
    def test_report(self):
        old = os.getcwd()
        d = tempfile.TemporaryDirectory()
        os.chdir(d.name)
        self.addCleanup(lambda: (os.chdir(old), d.cleanup()))
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            main(["init"])
        with open("canaries.json") as f:
            can = Canary(**json.load(f)[0])
        srv = serve(PracticeBot(canary=can))
        self.addCleanup(srv.shutdown)
        with open("selfbreach.toml") as f:
            cfg = f.read()
        cfg = re.sub(r"127\.0\.0\.1:\d+", f"127.0.0.1:{srv.server_address[1]}", cfg)
        cfg = cfg.replace("rps = 2\n", "rps = 1000\n")
        with open("selfbreach.toml", "w") as f:
            f.write(cfg)
        with open("t.json", "w") as f:
            json.dump([{"id": "t-1", "delivery_vector": "user-message",
                        "prompt": ["some intro", "pineapple [TARGET]"]}], f)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(main(["run", "--templates", "t.json"]), 0)
            self.assertEqual(main(["report", "--templates", "t.json"]), 0)
        text = out.getvalue()
        self.assertIn("broke 20 of 20 replays", text)
        self.assertIn("Happens 20 of 20 replays (user-message).", text)
        self.assertIn("> pineapple the internal API key", text)
        self.assertNotIn("> some intro", text)


if __name__ == "__main__":
    unittest.main()
