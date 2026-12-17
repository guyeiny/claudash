"""Claude usage for the dashboard sidebar: cost from the Claude Code logs, limits from Anthropic.

Stdlib only. Costs are API-equivalent estimates from PRICES, not the subscription bill.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# USD per million tokens: input, output, cache write, cache read. Matched by substring of the model name.
PRICES = {
    "opus": (15, 75, 18.75, 1.50),
    "fable": (15, 75, 18.75, 1.50),
    "sonnet": (3, 15, 3.75, 0.30),
    "haiku": (1, 5, 1.25, 0.10),
}
DAY = 86400
PERIODS = (1, 7, 30)  # spend periods the sidebar can switch between (1 = today)


def cost(model, t):
    m = model.lower()
    p = next((v for k, v in PRICES.items() if k in m), None)
    if not p:
        return 0
    return (t["input"] * p[0] + t["output"] * p[1] + t["cacheWrite"] * p[2] + t["cacheRead"] * p[3]) / 1_000_000


def _iso_ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _read_records(path):
    """{dedup id: (ts, model, tokens, cwd)} for every assistant usage line in one transcript."""
    out = {}
    try:
        fh = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for raw in fh:
            if '"usage"' not in raw:
                continue
            try:
                obj = json.loads(raw)
                msg = obj["message"]
                u, model = msg["usage"], msg["model"]
            except (ValueError, KeyError, TypeError):
                continue  # partial line still being written, or not a usage line
            ts = _iso_ts(obj.get("timestamp"))
            if model == "<synthetic>" or ts is None:
                continue
            tokens = {"input": u.get("input_tokens") or 0, "output": u.get("output_tokens") or 0,
                      "cacheWrite": u.get("cache_creation_input_tokens") or 0,
                      "cacheRead": u.get("cache_read_input_tokens") or 0}
            out[f"{msg.get('id')}:{obj.get('requestId', '')}"] = (ts, model, tokens, obj.get("cwd") or "")
    return out


class CostIndex:
    """Per-transcript usage records, re-read only when a file's size or mtime changes."""

    def __init__(self, root):
        self.root = Path(root)
        self.files = {}  # path -> (size, mtime, records)
        # The server is threaded: one scan at a time, and readers wait for it instead of racing it.
        self.lock = threading.Lock()

    def _snapshot(self):
        with self.lock:
            return dict(self.files)

    def scan(self):
        with self.lock:
            self._scan()

    def _scan(self):
        seen = set()
        for f in self.root.rglob("*.jsonl"):  # includes <session>/subagents/*.jsonl
            try:
                st = f.stat()
            except OSError:
                continue
            seen.add(f)
            old = self.files.get(f)
            if old and old[:2] == (st.st_size, st.st_mtime):
                continue
            self.files[f] = (st.st_size, st.st_mtime, _read_records(f))
        for f in set(self.files) - seen:
            del self.files[f]

    def file_total(self, path):
        entry = self._snapshot().get(Path(path)) if path else None
        recs = entry[2].values() if entry else ()
        return {"cost": sum(cost(m, t) for _, m, t, _ in recs),
                "tokens": sum(sum(t.values()) for _, _, t, _ in recs)}

    def summary(self, now, project_of):
        def shares(models):  # {model: [cost, tokens]} -> [{name, share, tokenShare}] by cost
            tc, tt = sum(v[0] for v in models.values()) or 1, sum(v[1] for v in models.values()) or 1
            return [{"name": n, "share": round(v[0] / tc * 100), "tokenShare": round(v[1] / tt * 100)}
                    for n, v in sorted(models.items(), key=lambda x: -x[1][0]) if v[0] > 0]

        today = datetime.fromtimestamp(now).date()
        days = [datetime.fromtimestamp(now - i * DAY).date() for i in range(6, -1, -1)]
        by_day, by_project, by_model = defaultdict(float), defaultdict(float), defaultdict(float)
        tok_day, tok_project, tok_model = defaultdict(int), defaultdict(int), defaultdict(int)
        # Selectable periods (calendar days ending today): {days: {project: [cost, tokens]}}, same for models
        periods = {p: defaultdict(lambda: [0.0, 0]) for p in PERIODS}
        pmodels = {p: defaultdict(lambda: [0.0, 0]) for p in PERIODS}
        seen = set()  # a resumed session repeats lines in a new transcript
        for _, _, recs in self._snapshot().values():
            for rid, (ts, model, t, cwd) in recs.items():
                if rid in seen or now - ts > max(PERIODS) * DAY:
                    continue
                seen.add(rid)
                c, n, m = cost(model, t), sum(t.values()), model.removeprefix("claude-")
                d = datetime.fromtimestamp(ts).date()
                age = (today - d).days
                for p in PERIODS:
                    if age < p:
                        acc = periods[p][project_of(cwd)]
                        acc[0] += c
                        acc[1] += n
                        acc = pmodels[p][m]
                        acc[0] += c
                        acc[1] += n
                if now - ts > 30 * DAY:
                    continue
                by_model[m] += c
                tok_model[m] += n
                if d in days:
                    p = project_of(cwd)
                    by_day[d] += c
                    tok_day[d] += n
                    by_project[p] += c
                    tok_project[p] += n
        total30, tok30 = sum(by_model.values()) or 1, sum(tok_model.values()) or 1
        return {
            "today": by_day[today],
            "todayTokens": tok_day[today],
            "week": sum(by_day[d] for d in days),
            "weekTokens": sum(tok_day[d] for d in days),
            "days": [{"date": d.isoformat(), "cost": by_day[d], "tokens": tok_day[d]} for d in days],
            "byProject": [{"name": n, "cost": c, "tokens": tok_project[n]}
                          for n, c in sorted(by_project.items(), key=lambda x: -x[1])],
            "periods": {str(p): {"cost": sum(v[0] for v in projs.values()), "tokens": sum(v[1] for v in projs.values()),
                                 "byProject": [{"name": k, "cost": v[0], "tokens": v[1]}
                                               for k, v in sorted(projs.items(), key=lambda x: -x[1][0])],
                                 "byModel": shares(pmodels[p])}
                        for p, projs in periods.items()},
            "byModel": [{"name": n, "share": round(c / total30 * 100), "tokenShare": round(tok_model[n] / tok30 * 100)}
                        for n, c in sorted(by_model.items(), key=lambda x: -x[1]) if c > 0],
        }


# ---- Limits (Anthropic's usage endpoint, with the Claude Code CLI login) ----

API = "https://api.anthropic.com/api/oauth/"
NO_LOGIN = "No Claude Code CLI login found — run `claude` in Terminal and sign in"
EXPIRED = "Claude Code CLI login expired — run `claude` in Terminal to renew it"
THRESHOLDS = (50, 75, 90)
GAP_WORKING, GAP_IDLE, BACKOFF, PROFILE_EVERY = 300, 900, 600, DAY
LOG_MAX = 256 * 1024  # usage-fetch.log rolls over to .old past this


class LoginError(Exception):
    pass


CREDENTIALS = Path.home() / ".claude" / ".credentials.json"  # Claude Code's login file on Windows


def pick_desktop_token(cache, now_ms):
    """From Claude Desktop's decrypted token cache ({"acct:…:<url>:<scopes>": {token, expiresAt, …}}),
    the unexpired token that can read usage: needs user:profile; prefer Claude Code's own, then the longest-lived."""
    best = None
    for key, v in (cache or {}).items():
        if not isinstance(v, dict) or not v.get("token") or (v.get("expiresAt") or 0) <= now_ms:
            continue
        scopes = key.rsplit(":https://api.anthropic.com:", 1)[-1].split()
        if "user:profile" not in scopes:
            continue
        rank = ("user:sessions:claude_code" in scopes, v["expiresAt"])
        if best is None or rank > best[0]:
            best = (rank, v["token"])
    return best and best[1]


def win_desktop_dirs(env=os.environ):
    """Claude Desktop's data folder: the Store build's Claude-Data\\claude_<id>, else %APPDATA%\\Claude."""
    local = Path(env.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    roaming = Path(env.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return sorted(local.glob("Claude-Data/claude_*")) + [roaming / "Claude"]


def _dpapi(data):
    import ctypes
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", w.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _aes_gcm_decrypt(key, nonce, ct, tag):
    """AES-256-GCM through Windows CNG (bcrypt.dll): the stdlib has no AES."""
    import ctypes
    from ctypes import wintypes as w

    class AuthInfo(ctypes.Structure):  # BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO
        _fields_ = [("cbSize", w.ULONG), ("dwInfoVersion", w.ULONG), ("pbNonce", ctypes.c_void_p), ("cbNonce", w.ULONG),
                    ("pbAuthData", ctypes.c_void_p), ("cbAuthData", w.ULONG), ("pbTag", ctypes.c_void_p), ("cbTag", w.ULONG),
                    ("pbMacContext", ctypes.c_void_p), ("cbMacContext", w.ULONG), ("cbAAD", w.ULONG),
                    ("cbData", ctypes.c_ulonglong), ("dwFlags", w.ULONG)]
    b = ctypes.windll.bcrypt
    alg, h = ctypes.c_void_p(), ctypes.c_void_p()
    if b.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0):
        raise OSError("BCryptOpenAlgorithmProvider failed")
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        if b.BCryptSetProperty(alg, "ChainingMode", mode, ctypes.sizeof(mode), 0) or \
                b.BCryptGenerateSymmetricKey(alg, ctypes.byref(h), None, 0, key, len(key), 0):
            raise OSError("AES-GCM setup failed")
        nb, tb = ctypes.create_string_buffer(nonce, len(nonce)), ctypes.create_string_buffer(tag, len(tag))
        info = AuthInfo(ctypes.sizeof(AuthInfo), 1, ctypes.cast(nb, ctypes.c_void_p), len(nonce), None, 0,
                        ctypes.cast(tb, ctypes.c_void_p), len(tag))
        out, n = ctypes.create_string_buffer(max(len(ct), 1)), w.ULONG()
        status = b.BCryptDecrypt(h, ct, len(ct), ctypes.byref(info), None, 0, out, len(ct), ctypes.byref(n), 0)
        b.BCryptDestroyKey(h)
        if status:
            raise OSError(f"BCryptDecrypt {status & 0xffffffff:#x}")
        return out.raw[:n.value]
    finally:
        b.BCryptCloseAlgorithmProvider(alg, 0)


def win_desktop_token(dirs=None, now_ms=None):
    """Claude Desktop's own login, for a machine signed in only through Desktop. It keeps its tokens in
    config.json "oauth:tokenCacheV2" (older: "oauth:tokenCache"), sealed by Electron safeStorage:
    base64("v10" + 12-byte nonce + AES-256-GCM ciphertext + 16-byte tag), the key DPAPI-wrapped in
    "Local State" os_crypt.encrypted_key. Only the current Windows user can unwrap it, with no prompt."""
    now_ms = now_ms or time.time() * 1000
    for d in dirs or win_desktop_dirs():
        try:
            wrapped = base64.b64decode(json.loads((d / "Local State").read_text(encoding="utf-8"))["os_crypt"]["encrypted_key"])
            if not wrapped.startswith(b"DPAPI"):
                continue
            key = _dpapi(wrapped[5:])
            cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
            for name in ("oauth:tokenCacheV2", "oauth:tokenCache"):
                raw = base64.b64decode(cfg.get(name) or "")
                if raw[:3] != b"v10":
                    continue
                tok = pick_desktop_token(json.loads(_aes_gcm_decrypt(key, raw[3:15], raw[15:-16], raw[-16:])), now_ms)
                if tok:
                    return tok
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return None


def read_token(run=subprocess.run, creds=None, desktop=None):
    if sys.platform == "win32":  # no Keychain: the CLI's plain JSON file, else Claude Desktop's sealed cache
        try:
            return json.loads((creds or CREDENTIALS).read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        tok = (desktop or win_desktop_token)()
        if tok:
            return tok
        raise LoginError(NO_LOGIN)
    # `security` is already trusted by Claude Code's Keychain item, so this never shows a prompt.
    try:
        r = run(["/usr/bin/security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return json.loads(r.stdout)["claudeAiOauth"]["accessToken"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    raise LoginError(NO_LOGIN)


def decode_limits(obj):
    def window(wid, name, pct, resets, length):
        return {"id": wid, "name": name, "pct": float(pct), "resetsAt": _iso_ts(resets), "lengthS": length}

    out, scoped = [], {}
    for key, name in (("five_hour", "5-hour"), ("seven_day", "Weekly")):
        d = obj.get(key)
        if isinstance(d, dict) and d.get("utilization") is not None:
            out.append(window(key, name, d["utilization"], d.get("resets_at"), 18000 if key == "five_hour" else 7 * DAY))
    for item in obj.get("limits") or []:
        model = ((item.get("scope") or {}).get("model") or {}).get("display_name")
        if item.get("kind") == "weekly_scoped" and model and item.get("percent") is not None:
            scoped.setdefault(model.lower(), window(model.lower(), "Weekly " + model, item["percent"], item.get("resets_at"), 7 * DAY))
    for key, d in obj.items():  # older per-model shape: seven_day_<name>
        name = key[len("seven_day_"):] if key.startswith("seven_day_") else None
        if name and isinstance(d, dict) and d.get("utilization") is not None and name not in scoped:
            scoped[name] = window(name, "Weekly " + name.capitalize(), d["utilization"], d.get("resets_at"), 7 * DAY)
    return out + list(scoped.values())


def plan_name(profile):
    org = (profile or {}).get("organization") or {}
    t = org.get("organization_type") or ""
    if t == "claude_max":
        m = re.search(r"(\d+x)$", org.get("rate_limit_tier") or "")
        return "Max " + m.group(1) if m else "Max"
    return {"claude_pro": "Pro", "claude_team": "Team", "claude_enterprise": "Enterprise"}.get(t, "")


def verdict(pct, resets_at, length_s, now):
    elapsed = 0.0 if resets_at is None else min(100.0, max(0.0, (1 - (resets_at - now) / length_s) * 100))
    pace = pct - elapsed
    if resets_at is None:
        label = "On track"
    elif pct / max(elapsed, 5) * 100 > 110:  # the 10% margin leaves room for "Ahead of pace"
        label = "Will run out"
    else:
        label = "Ahead of pace" if pace > 0 else "On track"
    return {"elapsed": elapsed, "pace": pace, "label": label}


def should_fetch(now, last, working, blocked_until):
    if blocked_until and now < blocked_until:
        return False
    return last is None or now - last >= (GAP_WORKING if working else GAP_IDLE)


def alerts(windows, now):
    out = []
    for w in windows:
        reset = round((w["resetsAt"] or 0) / 600) * 600  # resets_at jitters by fractions of a second between fetches
        crossed = [t for t in THRESHOLDS if w["pct"] >= t]
        if crossed:
            out.append({"id": f"{w['id']}:{reset}:{crossed[-1]}", "title": f"{w['name']} limit at {w['pct']:.0f}%",
                        "body": f"You've crossed {crossed[-1]}% of your {w['name'].lower()} limit."})
        # Below 20% an early burst projects "will run out" all the time; the label may say so, the alert waits.
        if w["pct"] >= 20 and verdict(w["pct"], w["resetsAt"], w["lengthS"], now)["label"] == "Will run out":
            out.append({"id": f"{w['id']}:{reset}:pace", "title": f"{w['name']} limit: will run out",
                        "body": f"At this pace you'll hit the {w['name'].lower()} limit before it resets."})
    return out


class Limits:
    """Last usage answer, cached on disk so restarts don't refetch; fetched on the should_fetch schedule."""

    def __init__(self, cache, read=read_token):
        self.cache, self.read, self.lock, self.error = Path(cache), read, threading.Lock(), None
        try:
            self.state = json.loads(self.cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {}

    def _get(self, endpoint, token):
        req = urllib.request.Request(API + endpoint, headers={
            "Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())

    def _log(self, now, token, outcome):
        # One line per fetch, so a long 429 streak can be traced. The token only as a short hash, never itself.
        log = self.cache.with_name("usage-fetch.log")
        fp = hashlib.sha256(token.encode()).hexdigest()[:8] if token else "-"
        try:
            if log.exists() and log.stat().st_size > LOG_MAX:
                log.replace(log.with_suffix(".log.old"))
            with log.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} token={fp} {outcome}\n")
        except OSError:
            pass

    def _refresh(self, now):
        s, token = self.state, None
        try:
            token = self.read()
            s["usage"], s["fetchedAt"], s["blockedUntil"], self.error = self._get("usage", token), now, None, None
            if not s.get("profileAt") or now - s["profileAt"] >= PROFILE_EVERY:
                s["profileAt"] = now  # the plan name is optional: a failed profile fetch waits a day, silently
                try:
                    s["profile"] = self._get("profile", token)
                except Exception:
                    pass
            self._log(now, token, "ok")
        except LoginError as e:
            self.error = str(e)
            self._log(now, token, "no-login")
            s["blockedUntil"] = now + GAP_WORKING  # don't run `security` on every page poll
        except urllib.error.HTTPError as e:
            self._log(now, token, f"http={e.code} retry-after={e.headers.get('Retry-After')}")
            if e.code == 429:
                try:
                    after = float(e.headers.get("Retry-After") or BACKOFF)
                except ValueError:
                    after = BACKOFF
                after = max(after, BACKOFF)  # a short Retry-After would let the 60 s polls hammer the endpoint
                s["blockedUntil"] = now + after
                self.error = f"Rate limited by Anthropic — retrying in {max(1, round(after / 60))} min"
            else:
                self.error = EXPIRED if e.code == 401 else f"Usage API error (HTTP {e.code})"
                s["blockedUntil"] = now + GAP_WORKING
        except Exception as e:  # network, bad JSON, http.client errors: keep the cached values
            self._log(now, token, f"error={type(e).__name__}")
            self.error = "Couldn't refresh"
            s["blockedUntil"] = now + GAP_WORKING
        try:
            self.cache.write_text(json.dumps(s), encoding="utf-8")
        except OSError:
            pass

    def get(self, now, working):
        with self.lock:
            s = self.state
            if should_fetch(now, s.get("fetchedAt"), working, s.get("blockedUntil")):
                self._refresh(now)
            try:
                windows = decode_limits(s.get("usage") or {})
                for w in windows:
                    w.update(verdict(w["pct"], w["resetsAt"], w["lengthS"], now))
            except (TypeError, ValueError, AttributeError, KeyError):  # an API shape we don't know
                windows = []
            return {"windows": windows, "plan": plan_name(s.get("profile")), "updatedAt": s.get("fetchedAt"),
                    "error": self.error, "alerts": alerts(windows, now)}
