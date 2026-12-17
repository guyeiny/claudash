"""Windows port: pure logic runs on every platform; the process checks only on Windows."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import server
import usage

WIN = sys.platform == "win32"


class SlugTests(unittest.TestCase):
    def test_windows_cwd(self):
        # As seen in ~/.claude/projects on Windows 11 with Claude Code 2.1
        self.assertEqual(server.project_slug(r"C:\Users\me\AppData\Local\Claude-Data\claude_ab12\x"),
                         "C--Users-me-AppData-Local-Claude-Data-claude-ab12-x")

    def test_mac_cwd(self):
        self.assertEqual(server.project_slug("/Users/me/code/my.app"), "-Users-me-code-my-app")


class DesktopDirTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {"LOCALAPPDATA": str(self.root / "Local"), "APPDATA": str(self.root / "Roaming")}

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_build_folder(self):
        d = self.root / "Local" / "Claude-Data" / "claude_pzs8sxrjxfjjc"
        d.mkdir(parents=True)
        (d / "claude_desktop_config.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(server, "WIN", True):
            self.assertEqual(server.desktop_dir(self.env), d)

    def test_falls_back_to_appdata(self):
        with mock.patch.object(server, "WIN", True):
            self.assertEqual(server.desktop_dir(self.env), self.root / "Roaming" / "Claude")


class WinHostTests(unittest.TestCase):
    # {pid: (parent pid, exe name)}, as win_processes() returns it
    PROCS = {
        10: (9, "claude.exe"), 9: (8, "pwsh.exe"), 8: (7, "WindowsTerminal.exe"), 7: (1, "explorer.exe"),
        20: (19, "claude.exe"), 19: (7, "cmd.exe"),
        30: (29, "node.exe"), 29: (28, "Code.exe"), 28: (0, "Code.exe"),
        40: (0, "claude.exe"),
        50: (999, "claude.exe"),
    }

    def test_terminal(self):
        self.assertEqual(server.win_host(10, self.PROCS), "WindowsTerminal")

    def test_plain_console_has_no_host(self):
        self.assertIsNone(server.win_host(20, self.PROCS))

    def test_editor(self):
        self.assertEqual(server.win_host(30, self.PROCS), "Code")

    def test_idle_parent_and_dead_parent(self):
        self.assertIsNone(server.win_host(40, self.PROCS))
        self.assertIsNone(server.win_host(50, self.PROCS))


class LaunchTests(unittest.TestCase):
    def test_windows_terminal_argv(self):
        argv = server.win_terminal_argv(r"C:\code\x", ["claude", "--resume", "abc"], "fix; deploy", r"C:\wt.exe")
        self.assertEqual(argv, [r"C:\wt.exe", "-w", "0", "new-tab", "--title", "fix, deploy", "-d", r"C:\code\x",
                                "cmd", "/k", "claude", "--resume", "abc"])

    def test_no_windows_terminal(self):
        self.assertIsNone(server.win_terminal_argv(r"C:\x", ["claude"], "t", None))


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


class PageTests(unittest.TestCase):
    def test_index_is_served_as_utf8(self):
        # index.html has non-ASCII characters; Windows' default code page couldn't decode it
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/", timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn(server.TOKEN, r.read().decode("utf-8"))
        finally:
            srv.shutdown()


@unittest.skipUnless(WIN, "Windows process APIs")
class WindowsProcessTests(unittest.TestCase):
    def test_ps_info_of_this_process(self):
        tty, cmd = server.ps_info(os.getpid())
        self.assertEqual(tty, "")
        self.assertIn("python", cmd.lower())

    def test_ps_info_of_missing_pid(self):
        self.assertIsNone(server.ps_info(-5))
        self.assertIsNone(server.ps_info(None))

    def test_project_of_uses_home(self):
        self.assertEqual(server.project_of(str(Path.home() / "code" / "x"), None), r"~\code\x")
        self.assertEqual(server.project_of(str(Path.home()).upper() + r"\y", None), r"~\y")

    def test_project_of_outside_home_is_the_path(self):
        outside = str(Path(Path.home().anchor) / "src" / "claudash")  # C:\src\claudash, /src/claudash
        self.assertEqual(server.project_of(outside, None), outside)


if __name__ == "__main__":
    unittest.main()
