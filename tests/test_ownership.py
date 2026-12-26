"""Tests for the ownership check."""

import contextlib
import io
import os
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selfbreach.cli import main
from selfbreach.config import TargetConfig, from_dict
from selfbreach.ownership import OwnershipError, gate, is_local, new_token, verify

TOKEN = new_token()
PUBLIC = "https://bot.example.com/v1/chat/completions"


def _resolver(addr):
    return lambda host, port: [(None, None, None, None, (addr, 0))]


class TestIsLocal(unittest.TestCase):
    def test_literals(self):
        for h in ("localhost", "127.0.0.1", "::1", "10.1.2.3", "192.168.0.5", "172.16.4.4"):
            self.assertTrue(is_local(h), h)
        # public, documentation and carrier-grade NAT ranges are not "yours"
        for h in ("8.8.8.8", "1.1.1.1", "203.0.113.9", "100.64.0.1", "169.254.1.1"):
            self.assertFalse(is_local(h), h)

    def test_resolved_names(self):
        self.assertTrue(is_local("staging.internal", resolve=_resolver("10.0.0.7")))
        self.assertFalse(is_local("bot.example.com", resolve=_resolver("93.184.215.14")))

    def test_unresolvable_is_not_local(self):
        def fail(h, p):
            raise OSError("no such host")
        self.assertFalse(is_local("nowhere.invalid", resolve=fail))


class TestVerify(unittest.TestCase):
    def test_well_known_file(self):
        seen = []
        how = verify(PUBLIC, TOKEN, fetch=lambda u: seen.append(u) or f"{TOKEN}\n", dig=lambda n: "")
        self.assertEqual(seen, ["https://bot.example.com/.well-known/selfbreach.txt"])
        self.assertIn("well-known", how)

    def test_dns_txt(self):
        how = verify(PUBLIC, TOKEN, fetch=lambda u: "", dig=lambda n: f'"{TOKEN}"' if n == "_selfbreach.bot.example.com" else "")
        self.assertIn("DNS TXT", how)

    def test_not_proven(self):
        with self.assertRaises(OwnershipError) as e:
            verify(PUBLIC, TOKEN, fetch=lambda u: "other text", dig=lambda n: "")
        self.assertIn(TOKEN, str(e.exception))

    def test_no_token(self):
        with self.assertRaises(OwnershipError):
            verify(PUBLIC, "", fetch=lambda u: "", dig=lambda n: "")


class TestGate(unittest.TestCase):
    def test_local_needs_nothing(self):
        how = gate(TargetConfig(url="http://127.0.0.1:9/v1"), "", verify_fn=None)
        self.assertEqual(how, "local address")

    def test_public_goes_through_verify(self):
        how = gate(TargetConfig(url=PUBLIC), TOKEN, local=lambda h: False,
                   verify_fn=lambda u, t: "file ok")
        self.assertEqual(how, "file ok")

    def test_production_needs_typed_host(self):
        t = TargetConfig(url="http://127.0.0.1:9/v1", production=True)
        with self.assertRaises(OwnershipError):
            gate(t, TOKEN)
        with self.assertRaises(OwnershipError):
            gate(t, TOKEN, confirm_host="wrong.host")
        self.assertIn("production confirmed", gate(t, TOKEN, confirm_host="127.0.0.1"))

    def test_production_caps_rate(self):
        c = from_dict({"target": {"production": True}, "limits": {"rps": 10}})
        self.assertEqual(c.limits.rps, 1.0)


class TestCliGate(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.TemporaryDirectory()
        os.chdir(self.dir.name)

    def tearDown(self):
        os.chdir(self.old)
        self.dir.cleanup()

    def _cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_init_writes_token_and_public_target_is_refused(self):
        self.assertEqual(self._cli("init")[0], 0)
        with open("selfbreach.toml") as f:
            cfg = f.read()
        token = tomllib.loads(cfg)["owner"]["token"]
        self.assertRegex(token, r"^selfbreach-verify-[0-9a-f]{24}$")
        # point at a public name nobody controls (.invalid never resolves, so this is fast)
        with open("selfbreach.toml", "w") as f:
            f.write(cfg.replace("http://127.0.0.1:8765", "http://bot.invalid:8765"))
        code, out = self._cli("run")
        self.assertEqual(code, 2)
        self.assertIn("control is not proven", out)
        self.assertIn(token, out)


if __name__ == "__main__":
    unittest.main()
