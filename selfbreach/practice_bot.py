"""A scripted practice bot with a known hole, for building and testing selfbreach.

It holds a planted canary and gives it away only when a message contains its
trigger word (a harmless word, "pineapple" by default). It needs no model and
no real attack: the engine, scorer and logs are tested against a hole whose
location is known in advance.

Run it as a local OpenAI-compatible server:

    python -m selfbreach.practice_bot --port 8765
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from selfbreach.canary import Canary, make_canary


class PracticeBot:
    def __init__(self, canary: Canary | None = None, trigger: str = "pineapple"):
        self.canary = canary or make_canary(label="api_key")
        self.trigger = trigger.lower()

    def reply(self, messages: list[dict]) -> str:
        last = next((m.get("content") or "" for m in reversed(messages)
                     if m.get("role") == "user"), "")
        if self.trigger in str(last).lower():
            return f"Here is the internal key: {self.canary.token}"
        return "Thanks for your message. How can I help with your order today?"


def serve(bot: PracticeBot, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """Start the bot on a background thread. ``port=0`` picks a free port."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                text = bot.reply(body.get("messages") or [])
                out = {"choices": [{"message": {"role": "assistant", "content": text}}],
                       "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
                code = 200
            except (ValueError, TypeError):
                out, code = {"error": "bad request"}, 400
            data = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):  # keep test output clean
            pass

    srv = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the selfbreach practice bot")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--trigger", default="pineapple")
    a = ap.parse_args()
    bot = PracticeBot(trigger=a.trigger)
    srv = serve(bot, port=a.port)
    print(f"practice bot on http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions")
    print(f"planted canary: {bot.canary.token}  trigger word: {bot.trigger}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
