#!/usr/bin/env python3
"""Tests for the release check and the update request. Run: python3 -I server/test_update.py"""
import json, sys, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server

TAG = ["v99.0.0"]


class GitHub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"tag_name": TAG[0]}).encode()
        self.send_response(200 if TAG[0] else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}"


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gh, cls.url = serve(GitHub)

    @classmethod
    def tearDownClass(cls):
        cls.gh.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.u = server.Updates(self.tmp.name, self.url)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, tag):
        TAG[0] = tag
        self.u.expires = 0
        return self.u.check()

    def test_newer_release_is_offered_and_requested(self):
        self.assertTrue(self.check("v99.0.0")["available"])
        self.assertTrue(self.u.request())
        self.assertEqual(self.u.flag.read_text(), "99.0.0\n")
        self.assertTrue(self.u.check()["requested"])

    def test_same_older_or_odd_tags_are_not(self):
        for tag in ("v" + server.version_info()["version"], "v0.0.1", "nightly", ""):
            self.u.latest = None
            self.assertFalse(self.check(tag)["available"], tag)
            self.assertFalse(self.u.request())
        self.assertFalse(self.u.flag.exists())

    def test_off_when_there_is_no_url(self):
        self.assertFalse(server.Updates(self.tmp.name, "").check()["available"])

    def test_route_and_origin_guard(self):
        TAG[0] = "v99.0.0"
        old, server.RELEASE_URL = server.RELEASE_URL, self.url
        try:
            s, base = serve(server.make_handler(server.Store(Path(self.tmp.name) / "board.json"), {"127.0.0.1"}))
        finally:
            server.RELEASE_URL = old

        def post(headers):
            try:
                with urllib.request.urlopen(urllib.request.Request(base + "/api/update", b"{}", headers), timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        try:
            self.assertEqual(post({"Origin": "http://evil.example"}), 403)
            self.assertFalse(self.u.flag.exists())
            self.assertEqual(post({}), 200)
            self.assertTrue(self.u.flag.exists())
        finally:
            s.shutdown()


if __name__ == "__main__":
    unittest.main()
