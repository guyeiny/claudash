import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import server

ASLEEP = {"pid": -181395847631017, "name": "Morning: sessions with uncommitted changes", "asleep": True}


class AsleepOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DEMO = True  # actions only report what they would do
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.DEMO = False

    def test_open_asleep_chat_with_negative_pid(self):
        req = urllib.request.Request(f"{self.base}/api/open/{ASLEEP['pid']}", method="POST",
                                     headers={"X-Token": server.TOKEN})
        with mock.patch("server.load_sessions", return_value=[ASLEEP]):
            with urllib.request.urlopen(req, timeout=5) as r:
                body = json.loads(r.read())
        self.assertTrue(body["ok"])
        self.assertIn("Morning", body["message"])


class RevealFolderTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()

    def test_windows_opens_explorer(self):
        with mock.patch.object(server, "WIN", True), mock.patch("os.startfile", create=True) as start:
            self.assertEqual(server.reveal_folder({"cwd": self.tmp}), "Opened in Explorer")
        start.assert_called_once_with(self.tmp)

    def test_mac_opens_finder(self):
        with mock.patch.object(server, "WIN", False), mock.patch("subprocess.run") as run:
            self.assertEqual(server.reveal_folder({"cwd": self.tmp}), "Opened in Finder")
        run.assert_called_once_with(["open", self.tmp])

    def test_missing_or_scratch_folder_opens_nothing(self):
        with mock.patch("os.startfile", create=True) as start, mock.patch("subprocess.run") as run:
            for cwd in ("", self.tmp + "-gone", self.tmp + server.SCRATCH + "x"):
                self.assertEqual(server.reveal_folder({"cwd": cwd}), "No folder to open")
        start.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
