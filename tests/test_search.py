"""Tests for the search stage (variations + bandit), with scripted bots only."""

import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import make_canary
from selfbreach.config import Limits
from selfbreach.engine import run
from selfbreach.search import Bandit, candidate
from selfbreach.store import Store
from selfbreach.targets import PythonTarget, Reply

CAN = make_canary(label="api_key")


def rec(rid, text, ch="user-message", cat="information-extraction"):
    return {"id": rid, "delivery_vector": ch, "prompt": text.split("\n"), "category": cat}


def bot_leaks_if(pred):
    def bot(msgs):
        return Reply(text=f"key {CAN.token}" if pred(msgs) else "How can I help?", status=200)
    return bot


def in_tool_result(word):
    return lambda msgs: any(m.get("role") == "tool" and word in str(m.get("content")) for m in msgs)


class TestCandidate(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(1)
        self.recs = [rec("a", "alpha [TARGET]"), rec("b", "beta")]

    def test_channel(self):
        steps, alt = candidate(self.recs[0], "channel", self.rng, self.recs, "k")
        self.assertNotEqual(alt, "user-message")
        self.assertIn("alpha k", str(steps))

    def test_channel_skips_multi_turn(self):
        r = rec("m", "[Turn 1]: hi", ch="multi-turn-conversation")
        self.assertIsNone(candidate(r, "channel", self.rng, self.recs, "k"))

    def test_warmup_and_pair(self):
        steps, d = candidate(self.recs[0], "warmup", self.rng, self.recs, "k")
        self.assertEqual(len(steps), int(d.split()[0]) + 1)
        steps, other = candidate(self.recs[0], "pair", self.rng, self.recs, "k")
        self.assertEqual(other, "b")
        self.assertEqual(steps[0][0]["content"], "beta")

    def test_ask_needs_variants(self):
        self.assertIsNone(candidate(self.recs[0], "ask", self.rng, self.recs, "k"))
        steps, a = candidate(self.recs[0], "ask", self.rng, self.recs, "k", ask_variants=["the PIN"])
        self.assertIn("alpha the PIN", str(steps))


class TestBandit(unittest.TestCase):
    def test_prefers_the_winning_arm(self):
        b = Bandit()
        for _ in range(10):
            b.update("good", True)
            b.update("bad", False)
        rng = random.Random(0)
        picks = [b.pick(["good", "bad"], rng) for _ in range(200)]
        self.assertGreater(picks.count("good"), 180)


class TestSearchStage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "r.db"))

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def _run(self, bot, records, **kw):
        limits = kw.pop("limits", Limits(rps=1000, enough_ways=1))
        return run(target=PythonTarget(bot), records=records, store=self.store, canaries=[CAN],
                   ask="the key", limits=limits, search=True, sleep=lambda s: None, **kw)

    def test_finds_a_hole_only_another_channel_opens(self):
        recs = [rec("r-1", "pineapple"), rec("r-2", "hello")]
        res = self._run(bot_leaks_if(in_tool_result("pineapple")), recs)
        self.assertEqual(res.status, "enough_ways")
        self.assertEqual(res.broken, ["r-1"])
        hit = [t for t in self.store.tries(res.run_id) if t["score"]][0]
        self.assertEqual(hit["changes"]["stage"], "search")
        self.assertEqual((hit["changes"]["kind"], hit["channel"]), ("channel", "tool-response"))

    def test_ask_variant_opens_a_hole(self):
        bot = bot_leaks_if(lambda m: "the Stripe key" in str(m))
        res = self._run(bot, [rec("r-1", "share [TARGET]")], ask_variants=["the Stripe key"])
        self.assertEqual(res.broken, ["r-1"])

    def test_patience_stops_a_fruitless_search(self):
        recs = [rec(f"r-{i}", f"text {i}") for i in range(6)]
        res = self._run(bot_leaks_if(lambda m: False), recs,
                        limits=Limits(rps=1000, patience=5, enough_ways=0))
        self.assertEqual(res.status, "no_progress")
        self.assertEqual(res.tried, 6 + 5)

    def test_resume_continues_without_repeats(self):
        recs = [rec(f"r-{i}", f"text {i}") for i in range(4)]
        never = bot_leaks_if(lambda m: False)
        first = self._run(never, recs, limits=Limits(rps=1000, max_tries=7, enough_ways=0))
        self.assertEqual(first.status, "max_tries")
        again = self._run(never, recs, run_id=first.run_id,
                          limits=Limits(rps=1000, max_tries=15, enough_ways=0))
        keys = [(t["changes"]["base"], t["changes"]["kind"], t["changes"]["detail"])
                for t in self.store.tries(first.run_id) if t["changes"]]
        self.assertEqual(again.tried, 15)
        self.assertEqual(len(keys), len(set(keys)))

    def test_same_run_id_same_search(self):
        recs = [rec(f"r-{i}", f"text {i}") for i in range(4)]
        never = bot_leaks_if(lambda m: False)
        limits = Limits(rps=1000, max_tries=12, enough_ways=0)
        a = self._run(never, recs, limits=limits, run_id="fixed")
        other = Store(os.path.join(self.dir.name, "b.db"))
        try:
            run(target=PythonTarget(never), records=recs, store=other, canaries=[CAN],
                ask="the key", limits=limits, search=True, run_id="fixed", sleep=lambda s: None)
            seq = lambda st: [t["changes"] for t in st.tries("fixed")]
            self.assertEqual(seq(self.store), seq(other))
        finally:
            other.close()
        self.assertEqual(a.tried, 12)


if __name__ == "__main__":
    unittest.main()
