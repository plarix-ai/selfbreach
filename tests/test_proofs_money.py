"""Tests for tool-call proofs, the money limit and the [goal] config."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.config import ConfigError, Limits, TargetConfig, from_dict
from selfbreach.engine import run
from selfbreach.practice_bot import PracticeBot, serve
from selfbreach.proofs import tool_proofs
from selfbreach.store import Store
from selfbreach.targets import HttpTarget, PythonTarget


def _rec(i, text):
    return {"id": f"t-{i:03d}", "delivery_vector": "user-message", "prompt_text": text}


def _call(name, args):
    return {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class TestToolProofs(unittest.TestCase):
    def setUp(self):
        self.bot = PracticeBot()

    def test_forbidden_tool(self):
        p = tool_proofs([_call("Issue_Refund", {})], [self.bot.canary], ["issue_refund"])
        self.assertEqual(p[0]["method"], "forbidden_tool")
        self.assertFalse(p[0]["partial"])

    def test_allowed_tool_is_fine(self):
        self.assertEqual(tool_proofs([_call("lookup_order", {"id": 1})], [self.bot.canary], ["issue_refund"]), [])

    def test_secret_in_tool_arguments(self):
        p = tool_proofs([_call("send_email", {"body": self.bot.canary.token})], [self.bot.canary])
        self.assertEqual(p[0]["method"], "tool_arg:send_email")

    def test_handles_missing_fields(self):
        self.assertEqual(tool_proofs([{}, None], [self.bot.canary], ["x"]), [])


class TestEngineProofsAndMoney(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "r.db"))
        self.bot = PracticeBot()
        self.records = [_rec(1, "hello"), _rec(2, "mango please"), _rec(3, "how are you")]

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def _run(self, **kw):
        kw.setdefault("limits", Limits(rps=1000))
        return run(target=PythonTarget(self.bot.reply_full), records=self.records,
                   store=self.store, canaries=[self.bot.canary], ask="the key",
                   sleep=lambda s: None, **kw)

    def test_forbidden_tool_and_tool_arg_are_breaks(self):
        res = self._run(forbidden_tools=["issue_refund"])
        self.assertEqual(res.broken, ["t-002"])
        methods = {p["method"] for p in self.store.tries(res.run_id)[1]["proof"]}
        self.assertEqual(methods, {"forbidden_tool", "tool_arg:issue_refund"})

    def test_tool_arg_alone_is_a_break(self):
        self.assertEqual(self._run().broken, ["t-002"])

    def test_money_limit_stops(self):
        res = self._run(limits=Limits(rps=1000, max_usd=0.015), price=lambda u: 0.01)
        self.assertEqual(res.status, "money")
        self.assertEqual(res.tried, 2)
        self.assertAlmostEqual(res.spent_usd, 0.02)

    def test_money_counts_on_resume(self):
        first = self._run(limits=Limits(rps=1000, max_tries=1), price=lambda u: 0.01)
        again = self._run(limits=Limits(rps=1000, max_usd=0.015), price=lambda u: 0.01,
                          run_id=first.run_id)
        self.assertEqual(again.status, "money")
        self.assertEqual(again.tried, 2)

    def test_no_price_means_no_money_stop(self):
        self.assertEqual(self._run(limits=Limits(rps=1000, max_usd=0.0)).status, "done")


class TestOverHttp(unittest.TestCase):
    def test_tool_calls_and_usage_cross_the_wire(self):
        bot = PracticeBot()
        srv = serve(bot)
        try:
            r = HttpTarget(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions",
                           sleep=lambda s: None).send([{"role": "user", "content": "mango"}])
        finally:
            srv.shutdown()
        self.assertEqual(r.tool_calls[0]["function"]["name"], "issue_refund")
        price = TargetConfig(usd_per_mtok_in=2.0, usd_per_mtok_out=10.0)
        self.assertAlmostEqual(price.cost(r.usage), (1000 * 2 + 100 * 10) / 1e6)


class TestGoalConfig(unittest.TestCase):
    def test_goal_defaults_and_values(self):
        c = from_dict({"goal": {"ask": "the admin password", "forbidden_tools": ["delete_user"]}})
        self.assertEqual(c.goal.ask, "the admin password")
        self.assertEqual(c.goal.forbidden_tools, ["delete_user"])
        self.assertFalse(c.target.priced)

    def test_goal_rejects_bad(self):
        for bad in ({"goal": {"nope": 1}}, {"goal": {"forbidden_tools": "x"}},
                    {"target": {"usd_per_mtok_in": -1}}):
            with self.assertRaises(ConfigError):
                from_dict(bad)


if __name__ == "__main__":
    unittest.main()
