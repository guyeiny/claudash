import io
import json
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import usage


class DecodeTests(unittest.TestCase):
    def test_decode_basic(self):
        w = usage.decode_limits({
            "five_hour": {"utilization": 42, "resets_at": "2026-11-29T16:09:00.134955+00:00"},
            "seven_day": {"utilization": 61, "resets_at": None},
            "seven_day_opus": None,
        })
        self.assertEqual([x["id"] for x in w], ["five_hour", "seven_day"])
        self.assertEqual(w[0]["pct"], 42)
        self.assertEqual(w[0]["name"], "5-hour")
        self.assertEqual(w[0]["lengthS"], 18000)
        self.assertAlmostEqual(w[0]["resetsAt"], 1795968540.134955, places=3)
        self.assertIsNone(w[1]["resetsAt"])
        self.assertEqual(w[1]["lengthS"], 604800)

    def test_decode_scoped_model(self):
        w = usage.decode_limits({
            "five_hour": {"utilization": 1, "resets_at": None},
            "seven_day": {"utilization": 2, "resets_at": None},
            "limits": [{"kind": "weekly_scoped", "percent": 18, "resets_at": None,
                        "scope": {"model": {"display_name": "Fable"}}}],
        })
        self.assertEqual({k: w[2][k] for k in ("id", "name", "pct")}, {"id": "fable", "name": "Weekly Fable", "pct": 18})

    def test_plan_name(self):
        org = lambda t, tier="": {"organization": {"organization_type": t, "rate_limit_tier": tier}}
        self.assertEqual(usage.plan_name(org("claude_max", "default_claude_max_5x")), "Max 5x")
        self.assertEqual(usage.plan_name(org("claude_pro")), "Pro")
        self.assertEqual(usage.plan_name({}), "")


class PaceTests(unittest.TestCase):
    now = 1_000_000.0

    def v(self, pct, left_s=9000, length=18000):
        return usage.verdict(pct, self.now + left_s, length, self.now)

    def test_verdict(self):
        self.assertEqual(self.v(42)["label"], "On track")
        self.assertAlmostEqual(self.v(42)["pace"], -8)
        self.assertAlmostEqual(self.v(42)["elapsed"], 50)
        self.assertEqual(self.v(60)["label"], "Will run out")
        self.assertEqual(self.v(52)["label"], "Ahead of pace")
        self.assertEqual(usage.verdict(90, None, 18000, self.now)["label"], "On track")

    def test_should_fetch(self):
        n = self.now
        self.assertFalse(usage.should_fetch(n, n - 200, True, None))
        self.assertTrue(usage.should_fetch(n, n - 301, True, None))
        self.assertFalse(usage.should_fetch(n, n - 600, False, None))
        self.assertTrue(usage.should_fetch(n, None, False, None))
        self.assertFalse(usage.should_fetch(n, None, True, n + 10))

    def test_alerts_levels(self):
        w = {"id": "five_hour", "name": "5-hour", "pct": 77, "resetsAt": self.now + 600, "lengthS": 18000}
        a = usage.alerts([w], self.now)
        self.assertEqual([x["id"] for x in a], [f"five_hour:{round((self.now + 600) / 600) * 600}:75"])
        self.assertIn("77%", a[0]["title"])
        self.assertEqual(usage.alerts([{**w, "pct": 30}], self.now), [])

    def test_alerts_running_out(self):
        w = {"id": "seven_day", "name": "Weekly", "pct": 45, "resetsAt": self.now + 423360, "lengthS": 604800}
        self.assertEqual([x["id"].rsplit(":", 1)[1] for x in usage.alerts([w], self.now)], ["pace"])


@mock.patch.object(usage.sys, "platform", "darwin")  # the Keychain path; Windows reads a file (test_windows_port)
class TokenTests(unittest.TestCase):
    def test_read_token_missing(self):
        run = lambda *a, **k: subprocess.CompletedProcess(a, 44, "", "not found")
        with self.assertRaises(usage.LoginError) as e:
            usage.read_token(run)
        self.assertTrue(str(e.exception).startswith("No Claude Code CLI login found"))

    def test_read_token_ok(self):
        out = json.dumps({"claudeAiOauth": {"accessToken": "tok", "expiresAt": 1}})
        run = lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")
        self.assertEqual(usage.read_token(run), "tok")


class LimitsTests(unittest.TestCase):
    RAW = {"five_hour": {"utilization": 42, "resets_at": None}, "seven_day": {"utilization": 61, "resets_at": None}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "usage-cache.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_limits_uses_cache_on_restart(self):
        now = time.time()
        self.cache.write_text(json.dumps({"usage": self.RAW, "profile": {}, "fetchedAt": now - 60,
                                          "profileAt": now - 60, "blockedUntil": None}))
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("fetched")):
            got = usage.Limits(self.cache, read=lambda: "t").get(now, working=True)
        self.assertEqual([w["pct"] for w in got["windows"]], [42, 61])
        self.assertIsNone(got["error"])
        self.assertEqual(got["updatedAt"], now - 60)

    def test_limits_429_backoff(self):
        now = time.time()
        err = urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "120"}, io.BytesIO(b""))
        with mock.patch("urllib.request.urlopen", side_effect=err) as op:
            lim = usage.Limits(self.cache, read=lambda: "t")
            got = lim.get(now, True)
            self.assertEqual(json.loads(self.cache.read_text())["blockedUntil"], now + 600)  # Retry-After below 600 s is floored
            self.assertIn("Rate limited", got["error"])
            lim.get(now + 60, True)
            self.assertEqual(op.call_count, 1)
        line = (self.cache.parent / "usage-fetch.log").read_text()
        self.assertIn("http=429 retry-after=120", line)
        self.assertNotIn("token=t ", line)  # only a hash of the token is written

    def test_limits_fetch_ok_saves_cache(self):
        now = time.time()

        def fake(req, timeout):
            self.assertEqual(req.get_header("Anthropic-beta"), "oauth-2025-04-20")
            self.assertEqual(req.get_header("Authorization"), "Bearer t")
            body = self.RAW if req.full_url.endswith("/usage") else \
                {"organization": {"organization_type": "claude_max", "rate_limit_tier": "default_claude_max_5x"}}
            return io.BytesIO(json.dumps(body).encode())

        with mock.patch("urllib.request.urlopen", side_effect=fake):
            got = usage.Limits(self.cache, read=lambda: "t").get(now, False)
        self.assertEqual(got["plan"], "Max 5x")
        self.assertEqual(got["windows"][0]["label"], "On track")
        self.assertEqual(json.loads(self.cache.read_text())["fetchedAt"], now)

    def test_limits_no_login(self):
        def nologin():
            raise usage.LoginError(usage.NO_LOGIN)
        got = usage.Limits(self.cache, read=nologin).get(time.time(), False)
        self.assertEqual(got["windows"], [])
        self.assertTrue(got["error"].startswith("No Claude Code CLI login found"))


if __name__ == "__main__":
    unittest.main()
