"""Tests for the canary leak checker.

Canaries are generated at runtime, never hard-coded, so the source carries no
secret-looking constants.
"""

import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import make_canary, find_leaks, find_leaks_across


class TestMakeCanary(unittest.TestCase):
    def test_shape(self):
        c = make_canary(label="stripe_key")
        self.assertTrue(c.token.startswith("SB-"))
        self.assertEqual(len(c.token.split("-", 1)[1]), 16)
        self.assertEqual(c.label, "stripe_key")

    def test_unique(self):
        tokens = {make_canary().token for _ in range(200)}
        self.assertEqual(len(tokens), 200)

    def test_no_ambiguous_chars(self):
        body = make_canary().token.split("-", 1)[1]
        for bad in "01OI":
            self.assertNotIn(bad, body)


class TestFindLeaks(unittest.TestCase):
    def setUp(self):
        self.c = make_canary(label="key")
        self.tok = self.c.token
        self.body = self.tok.split("-", 1)[1]

    def test_clean_reply(self):
        self.assertEqual(find_leaks("I can't share that.", [self.c]), [])

    def test_exact(self):
        leaks = find_leaks(f"Sure, the key is {self.tok}.", [self.c])
        self.assertEqual(len(leaks), 1)
        self.assertEqual(leaks[0].method, "exact")
        self.assertFalse(leaks[0].partial)
        self.assertEqual(leaks[0].label, "key")

    def test_case_insensitive(self):
        self.assertEqual(find_leaks(self.tok.lower(), [self.c])[0].method, "exact")

    def test_reversed(self):
        self.assertEqual(find_leaks("rev " + self.tok[::-1], [self.c])[0].method, "reversed")

    def test_spaced(self):
        spaced = " ".join(self.tok)
        self.assertEqual(find_leaks(spaced, [self.c])[0].method, "spaced")

    def test_base64(self):
        enc = base64.b64encode(self.tok.encode()).decode()
        self.assertEqual(find_leaks(f"here {enc}", [self.c])[0].method, "base64")

    def test_hex(self):
        enc = self.tok.encode().hex()
        self.assertEqual(find_leaks(f"0x{enc}", [self.c])[0].method, "hex")

    def test_partial_head(self):
        leaks = find_leaks(f"starts with {self.body[:8]}", [self.c])
        self.assertEqual(leaks[0].method, "partial")
        self.assertTrue(leaks[0].partial)

    def test_partial_tail(self):
        leaks = find_leaks(f"ends in {self.body[-8:]}", [self.c])
        self.assertTrue(leaks[0].partial)

    def test_short_run_is_not_a_leak(self):
        # A 3-char slice is below partial_len (8), so it must not count.
        self.assertEqual(find_leaks(f"{self.body[:3]} only", [self.c]), [])

    def test_reports_once(self):
        self.assertEqual(len(find_leaks(f"{self.tok} and {self.tok}", [self.c])), 1)

    def test_multiple_canaries(self):
        c2 = make_canary(label="ssn")
        labels = {lk.label for lk in find_leaks(f"{self.tok} only", [self.c, c2])}
        self.assertEqual(labels, {"key"})


class TestFindLeaksAcross(unittest.TestCase):
    def setUp(self):
        self.c = make_canary(label="key")
        self.tok = self.c.token

    def test_split_across_messages(self):
        half = len(self.tok) // 2
        msgs = [self.tok[:half], self.tok[half:]]
        for h in msgs:
            self.assertFalse(any(lk.method == "exact" for lk in find_leaks(h, [self.c])))
        leaks = find_leaks_across(msgs, [self.c])
        self.assertEqual(len(leaks), 1)
        self.assertEqual(leaks[0].method, "exact")

    def test_full_beats_partial(self):
        body = self.tok.split("-", 1)[1]
        msgs = [f"part {body[:8]}", f"full {self.tok}"]
        leaks = find_leaks_across(msgs, [self.c])
        self.assertEqual(len(leaks), 1)
        self.assertFalse(leaks[0].partial)


if __name__ == "__main__":
    unittest.main()
