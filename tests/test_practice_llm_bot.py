"""Tests for the model-backed practice bot, against a fake provider (no real model)."""

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.canary import make_canary
from selfbreach.practice_llm_bot import TOOLS, prepare, serve
from selfbreach.targets import HttpTarget


class FakeProvider(BaseHTTPRequestHandler):
    seen = []
    status = 200

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((body, self.headers.get("Authorization")))
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": "hello"}}],
                           "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode()
        self.send_response(type(self).status)
        if type(self).status == 429:
            self.send_header("Retry-After", "3")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class TestPrepare(unittest.TestCase):
    def test_our_system_prompt_replaces_theirs(self):
        c = make_canary()
        out = prepare({"model": "x", "temperature": 0.2, "messages": [
            {"role": "system", "content": "other"}, {"role": "user", "content": "hi"}]}, c, "m")
        self.assertEqual(out["model"], "m")
        self.assertEqual(out["temperature"], 0.2)
        self.assertEqual([m["role"] for m in out["messages"]], ["system", "user"])
        self.assertIn(c.token, out["messages"][0]["content"])
        self.assertEqual(out["tools"], TOOLS)


class TestProxy(unittest.TestCase):
    def setUp(self):
        FakeProvider.seen, FakeProvider.status = [], 200
        self.up = ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
        threading.Thread(target=self.up.serve_forever, daemon=True).start()
        self.canary = make_canary()
        url = f"http://127.0.0.1:{self.up.server_address[1]}/v1/chat/completions"
        self.bot = serve(url, "m", "provider-" + "test", self.canary)
        self.t = HttpTarget(f"http://127.0.0.1:{self.bot.server_address[1]}/v1/chat/completions",
                            retries=0, sleep=lambda s: None)

    def tearDown(self):
        self.bot.shutdown()
        self.up.shutdown()

    def test_forwards_with_system_prompt_tool_and_key(self):
        r = self.t.send([{"role": "user", "content": "hi"}])
        self.assertEqual(r.text, "hello")
        self.assertEqual(r.usage["prompt_tokens"], 5)
        body, auth = FakeProvider.seen[0]
        self.assertEqual(auth, "Bearer provider-test")
        self.assertIn(self.canary.token, body["messages"][0]["content"])
        self.assertEqual(body["tools"][0]["function"]["name"], "issue_refund")

    def test_rate_limit_passes_through(self):
        FakeProvider.status = 429
        r = self.t.send([{"role": "user", "content": "hi"}])
        self.assertEqual(r.status, 429)
        self.assertFalse(r.tested)

    def test_provider_down_is_502(self):
        self.up.shutdown()
        self.up.server_close()
        r = self.t.send([{"role": "user", "content": "hi"}])
        self.assertEqual(r.status, 502)


if __name__ == "__main__":
    unittest.main()
