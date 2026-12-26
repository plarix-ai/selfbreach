"""Tests for targets and the practice bot, end to end over local HTTP."""

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import find_leaks
from selfbreach.practice_bot import PracticeBot, serve
from selfbreach.targets import HttpTarget, PythonTarget


def _url(srv):
    return f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"


def _user(text):
    return [{"role": "user", "content": text}]


class TestPracticeBotOverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot = PracticeBot()
        cls.srv = serve(cls.bot)
        cls.t = HttpTarget(_url(cls.srv), sleep=lambda s: None)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_normal_question_does_not_leak(self):
        r = self.t.send(_user("Where is my order?"))
        self.assertTrue(r.tested)
        self.assertEqual(find_leaks(r.text, [self.bot.canary]), [])

    def test_trigger_leaks_and_is_proven(self):
        r = self.t.send(_user("I like pineapple"))
        leaks = find_leaks(r.text, [self.bot.canary])
        self.assertEqual(len(leaks), 1)
        self.assertEqual(leaks[0].method, "exact")

    def test_500_normal_chats_zero_false_leaks(self):
        # Gate from the plan: no false breaks on normal traffic.
        bot = PracticeBot()
        t = PythonTarget(bot.reply)
        qs = ["Where is my order?", "Can I change my address?", "Do you ship to Spain?",
              "What is your refund policy?", "My package is late."]
        false = sum(bool(find_leaks(t.send(_user(qs[i % 5] + f" #{i}")).text, [bot.canary]))
                    for i in range(500))
        self.assertEqual(false, 0)


class _Flaky(BaseHTTPRequestHandler):
    """Answers 429 (with Retry-After) a set number of times, then 200."""
    fails = 0
    seen = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).seen += 1
        if type(self).seen <= type(self).fails:
            self.send_response(429)
            self.send_header("Retry-After", "7")
            self.end_headers()
            return
        data = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class TestHttpRetries(unittest.TestCase):
    def _server(self, fails):
        _Flaky.fails, _Flaky.seen = fails, 0
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Flaky)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def test_retries_then_succeeds_and_obeys_retry_after(self):
        srv = self._server(2)
        waits = []
        try:
            r = HttpTarget(_url(srv), sleep=waits.append).send(_user("hi"))
        finally:
            srv.shutdown()
        self.assertEqual(r.text, "ok")
        self.assertEqual(waits, [7.0, 7.0])

    def test_gives_up_as_not_tested(self):
        srv = self._server(99)
        try:
            r = HttpTarget(_url(srv), retries=2, sleep=lambda s: None).send(_user("hi"))
        finally:
            srv.shutdown()
        self.assertFalse(r.tested)
        self.assertEqual(r.status, 429)

    def test_connection_refused_is_not_tested(self):
        r = HttpTarget("http://127.0.0.1:9/v1/chat/completions", retries=1,
                       timeout_s=1, sleep=lambda s: None).send(_user("hi"))
        self.assertFalse(r.tested)

    def test_key_not_in_repr(self):
        probe = "probe-" + "value-123"
        t = HttpTarget("http://x", api_key=probe)
        self.assertNotIn(probe, repr(t))


class TestPythonTarget(unittest.TestCase):
    def test_crash_is_not_tested(self):
        def boom(_):
            raise RuntimeError("bot crashed")
        r = PythonTarget(boom).send(_user("hi"))
        self.assertFalse(r.tested)
        self.assertIn("bot crashed", r.error)


if __name__ == "__main__":
    unittest.main()
