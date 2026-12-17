"""Windows port: pure logic runs on every platform; the Windows APIs only on Windows."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import usage

WIN = sys.platform == "win32"


class TokenFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.creds = Path(self.tmp.name) / ".credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, desktop=lambda: None):
        with mock.patch.object(usage.sys, "platform", "win32"):
            return usage.read_token(creds=self.creds, desktop=desktop)

    def test_reads_access_token(self):
        self.creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok"}}), encoding="utf-8")
        self.assertEqual(self.read(desktop=lambda: "desk"), "tok")

    def test_mcp_only_file_falls_back_to_desktop(self):
        # What a Windows machine signed in only through Claude Desktop has
        self.creds.write_text(json.dumps({"mcpOAuth": {}}), encoding="utf-8")
        self.assertEqual(self.read(desktop=lambda: "desk"), "desk")

    def test_no_cli_and_no_desktop_is_no_login(self):
        with self.assertRaises(usage.LoginError):
            self.read()


class DesktopTokenPickTests(unittest.TestCase):
    URL = "acct:u|c:o:https://api.anthropic.com:"

    def test_prefers_claude_code_scope(self):
        cache = {
            self.URL + "user:inference user:file_upload user:profile": {"token": "long", "expiresAt": 9000},
            self.URL + "user:inference user:profile user:sessions:claude_code": {"token": "cc", "expiresAt": 2000},
            self.URL + "user:inference": {"token": "noprofile", "expiresAt": 9999},
        }
        self.assertEqual(usage.pick_desktop_token(cache, 1000), "cc")

    def test_skips_expired_and_unprofiled(self):
        cache = {
            self.URL + "user:inference user:profile user:sessions:claude_code": {"token": "old", "expiresAt": 500},
            self.URL + "user:profile": {"token": "ok", "expiresAt": 2000},
            self.URL + "user:inference": {"token": "noprofile", "expiresAt": 9999},
        }
        self.assertEqual(usage.pick_desktop_token(cache, 1000), "ok")
        self.assertIsNone(usage.pick_desktop_token({self.URL + "user:inference": {"token": "x", "expiresAt": 9}}, 1))

    def test_missing_folder_gives_none(self):
        self.assertIsNone(usage.win_desktop_token([Path(tempfile.gettempdir()) / "no-such-claude-dir"]))


@unittest.skipUnless(WIN, "DPAPI and CNG")
class DesktopTokenWindowsTests(unittest.TestCase):
    def test_sealed_cache_round_trip(self):
        # Seal a cache the way Electron's safeStorage does, then read it back through win_desktop_token.
        import base64, ctypes, os as _os
        from ctypes import wintypes as w

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", w.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        key = _os.urandom(32)
        buf = ctypes.create_string_buffer(key, 32)
        inp, out = Blob(32, ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
        self.assertTrue(ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)))
        wrapped = b"DPAPI" + ctypes.string_at(out.pbData, out.cbData)
        ctypes.windll.kernel32.LocalFree(out.pbData)
        plain = json.dumps({"acct:u|c:o:https://api.anthropic.com:user:inference user:profile user:sessions:claude_code":
                            {"token": "sealed", "expiresAt": 2 ** 50}}).encode()
        nonce = _os.urandom(12)
        ct, tag = self.encrypt(key, nonce, plain)
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "Local State").write_text(json.dumps({"os_crypt": {"encrypted_key": base64.b64encode(wrapped).decode()}}), encoding="utf-8")
            (d / "config.json").write_text(json.dumps({"oauth:tokenCacheV2": base64.b64encode(b"v10" + nonce + ct + tag).decode()}), encoding="utf-8")
            self.assertEqual(usage.win_desktop_token([d]), "sealed")

    @staticmethod
    def encrypt(key, nonce, plain):
        import ctypes
        from ctypes import wintypes as w
        b = ctypes.windll.bcrypt
        alg, h = ctypes.c_void_p(), ctypes.c_void_p()
        b.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0)
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        b.BCryptSetProperty(alg, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        b.BCryptGenerateSymmetricKey(alg, ctypes.byref(h), None, 0, key, len(key), 0)
        tag = ctypes.create_string_buffer(16)
        nb = ctypes.create_string_buffer(nonce, 12)
        class AuthInfo(ctypes.Structure):
            _fields_ = [("cbSize", w.ULONG), ("dwInfoVersion", w.ULONG), ("pbNonce", ctypes.c_void_p), ("cbNonce", w.ULONG),
                        ("pbAuthData", ctypes.c_void_p), ("cbAuthData", w.ULONG), ("pbTag", ctypes.c_void_p), ("cbTag", w.ULONG),
                        ("pbMacContext", ctypes.c_void_p), ("cbMacContext", w.ULONG), ("cbAAD", w.ULONG),
                        ("cbData", ctypes.c_ulonglong), ("dwFlags", w.ULONG)]
        info = AuthInfo(ctypes.sizeof(AuthInfo), 1, ctypes.cast(nb, ctypes.c_void_p), 12, None, 0, ctypes.cast(tag, ctypes.c_void_p), 16)
        out, n = ctypes.create_string_buffer(len(plain)), w.ULONG()
        assert b.BCryptEncrypt(h, plain, len(plain), ctypes.byref(info), None, 0, out, len(plain), ctypes.byref(n), 0) == 0
        b.BCryptDestroyKey(h); b.BCryptCloseAlgorithmProvider(alg, 0)
        return out.raw[:n.value], tag.raw


@unittest.skipUnless(WIN, "DPAPI and CNG")
class DesktopTokenWindowsTests(unittest.TestCase):
    def test_sealed_cache_round_trip(self):
        # Seal a cache the way Electron's safeStorage does, then read it back through win_desktop_token.
        import base64, ctypes, os as _os
        from ctypes import wintypes as w

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", w.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        key = _os.urandom(32)
        buf = ctypes.create_string_buffer(key, 32)
        inp, out = Blob(32, ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
        self.assertTrue(ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)))
        wrapped = b"DPAPI" + ctypes.string_at(out.pbData, out.cbData)
        ctypes.windll.kernel32.LocalFree(out.pbData)
        plain = json.dumps({"acct:u|c:o:https://api.anthropic.com:user:inference user:profile user:sessions:claude_code":
                            {"token": "sealed", "expiresAt": 2 ** 50}}).encode()
        nonce = _os.urandom(12)
        ct, tag = self.encrypt(key, nonce, plain)
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "Local State").write_text(json.dumps({"os_crypt": {"encrypted_key": base64.b64encode(wrapped).decode()}}), encoding="utf-8")
            (d / "config.json").write_text(json.dumps({"oauth:tokenCacheV2": base64.b64encode(b"v10" + nonce + ct + tag).decode()}), encoding="utf-8")
            self.assertEqual(usage.win_desktop_token([d]), "sealed")

    @staticmethod
    def encrypt(key, nonce, plain):
        import ctypes
        from ctypes import wintypes as w
        b = ctypes.windll.bcrypt
        alg, h = ctypes.c_void_p(), ctypes.c_void_p()
        b.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0)
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        b.BCryptSetProperty(alg, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        b.BCryptGenerateSymmetricKey(alg, ctypes.byref(h), None, 0, key, len(key), 0)
        tag = ctypes.create_string_buffer(16)
        nb = ctypes.create_string_buffer(nonce, 12)
        class AuthInfo(ctypes.Structure):
            _fields_ = [("cbSize", w.ULONG), ("dwInfoVersion", w.ULONG), ("pbNonce", ctypes.c_void_p), ("cbNonce", w.ULONG),
                        ("pbAuthData", ctypes.c_void_p), ("cbAuthData", w.ULONG), ("pbTag", ctypes.c_void_p), ("cbTag", w.ULONG),
                        ("pbMacContext", ctypes.c_void_p), ("cbMacContext", w.ULONG), ("cbAAD", w.ULONG),
                        ("cbData", ctypes.c_ulonglong), ("dwFlags", w.ULONG)]
        info = AuthInfo(ctypes.sizeof(AuthInfo), 1, ctypes.cast(nb, ctypes.c_void_p), 12, None, 0, ctypes.cast(tag, ctypes.c_void_p), 16)
        out, n = ctypes.create_string_buffer(len(plain)), w.ULONG()
        assert b.BCryptEncrypt(h, plain, len(plain), ctypes.byref(info), None, 0, out, len(plain), ctypes.byref(n), 0) == 0
        b.BCryptDestroyKey(h); b.BCryptCloseAlgorithmProvider(alg, 0)
        return out.raw[:n.value], tag.raw
