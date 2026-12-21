#!/usr/bin/env python3
"""Tests for the multi-server AI proxy (AIServers, ai_call, /ai/servers...). Run: python3 -I server/test_ai.py"""
import importlib.util, json, os, socket, sys, tempfile, threading, unittest, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("sticky_server", os.path.join(HERE, "server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)


class Fake:
    """A fake Ollama: models list, a chat answer naming itself, optional forced status for chat."""
    def __init__(self, name, models=("m1",), chat_status=200, tags=True, v1=False, need_key=None):
        self.name, self.models, self.chat_status, self.tags, self.v1, self.seen = name, list(models), chat_status, tags, v1, []
        self.need_key, self.auth = need_key, []  # need_key: answer 401 unless "Authorization: Bearer <need_key>"
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def out(self, code, obj):
                d = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)

            def denied(self):
                me.auth.append(self.headers.get("Authorization"))
                if me.need_key and self.headers.get("Authorization") != "Bearer " + me.need_key:
                    self.out(401, {"error": "unauthorized"})
                    return True

            def do_GET(self):
                if self.denied():
                    return
                if self.path == "/api/tags" and me.tags:
                    return self.out(200, {"models": [{"name": m} for m in me.models]})
                if self.path == "/v1/models" and me.v1:
                    return self.out(200, {"data": [{"id": m, "object": "model"} for m in me.models]})
                self.out(404, {"error": "nope"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.denied():
                    return
                me.seen.append(body)
                if me.chat_status != 200:
                    return self.out(me.chat_status, {"error": "forced %d" % me.chat_status})
                self.out(200, {"choices": [{"message": {"role": "assistant", "content": "from " + me.name}}], "usage": {"completion_tokens": 1}})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()


def dead_url():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    return "http://127.0.0.1:%d" % port


def mk(*servers, active=""):
    d = tempfile.mkdtemp()
    conf = srv.AIServers(os.path.join(d, "ai.json"))
    conf.set([dict(id=n, name=n, url=u, **extra) for n, u, extra in servers], active or servers[0][0])
    return {"conf": conf}


def chat(ai, model="m1"):
    st, b, ct, name = srv.ai_call(ai, "POST", "/v1/chat/completions", json.dumps({"model": model, "messages": []}).encode())
    return st, (json.loads(b) if b else None), name


class Failover(unittest.TestCase):
    def fakes(self, *f):
        for x in f:
            self.addCleanup(x.stop)
        return f

    def test_active_server_goes_first(self):
        a, b = self.fakes(Fake("A"), Fake("B"))
        ai = mk(("a", a.url, {}), ("b", b.url, {}), active="b")
        st, j, name = chat(ai)
        self.assertEqual((st, name, j["choices"][0]["message"]["content"]), (200, "b", "from B"))
        self.assertEqual(len(a.seen), 0)

    def test_dead_first_falls_back_then_skips_it(self):
        b, = self.fakes(Fake("B"))
        ai = mk(("a", dead_url(), {}), ("b", b.url, {}))
        self.assertEqual(chat(ai)[2], "b")
        self.assertFalse(ai["conf"].health["a"]["ok"])
        self.assertGreater(ai["conf"].health["a"]["down_until"], 0)
        self.assertEqual(chat(ai)[2], "b")  # a is now tried last

    def test_recovered_server_is_used_again_after_the_cool_down(self):
        a, b = self.fakes(Fake("A"), Fake("B"))
        ai = mk(("a", a.url, {}), ("b", b.url, {}))
        ai["conf"].mark("a", False, "x", down=True)
        self.assertEqual(chat(ai)[2], "b")
        ai["conf"].health["a"]["down_until"] = 0
        self.assertEqual(chat(ai)[2], "a")

    def test_all_down_is_a_502_naming_each(self):
        ai = mk(("one", dead_url(), {}), ("two", dead_url(), {}))
        st, j, name = chat(ai)
        self.assertEqual((st, name), (502, ""))
        self.assertIn("one:", j["error"]); self.assertIn("two:", j["error"])

    def test_no_servers_is_503(self):
        ai = {"conf": srv.AIServers(os.path.join(tempfile.mkdtemp(), "ai.json"))}
        self.assertEqual(chat(ai)[0], 503)

    def test_503_fails_over_but_500_does_not(self):
        a, b = self.fakes(Fake("A", chat_status=503), Fake("B"))
        self.assertEqual(chat(mk(("a", a.url, {}), ("b", b.url, {})))[2], "b")
        a2, b2 = self.fakes(Fake("A", chat_status=500), Fake("B"))
        st, j, name = chat(mk(("a", a2.url, {}), ("b", b2.url, {})))
        self.assertEqual((st, name), (500, "a")); self.assertEqual(len(b2.seen), 0)

    def test_client_errors_are_returned_not_retried(self):
        a, b = self.fakes(Fake("A", chat_status=400), Fake("B"))
        st, _, name = chat(mk(("a", a.url, {}), ("b", b.url, {})))
        self.assertEqual((st, name, len(b.seen)), (400, "a", 0))

    def test_model_missing_404_falls_over(self):
        a, b = self.fakes(Fake("A", chat_status=404), Fake("B"))
        self.assertEqual(chat(mk(("a", a.url, {}), ("b", b.url, {})))[2], "b")

    def test_disabled_server_is_never_used(self):
        a, b = self.fakes(Fake("A"), Fake("B"))
        ai = mk(("a", a.url, {"enabled": False}), ("b", b.url, {}))
        self.assertEqual(chat(ai)[2], "b"); self.assertEqual(len(a.seen), 0)
        self.assertEqual(ai["conf"].active, "b")


class Models(unittest.TestCase):
    def test_model_is_swapped_for_one_the_fallback_has(self):
        b = Fake("B", models=["qwen3:8b", "other"])
        self.addCleanup(b.stop)
        ai = mk(("a", dead_url(), {}), ("b", b.url, {}))
        chat(ai, model="gemma4:12b")
        self.assertEqual(b.seen[0]["model"], "qwen3:8b")

    def test_servers_own_model_beats_its_first(self):
        b = Fake("B", models=["x", "y"])
        self.addCleanup(b.stop)
        chat(mk(("a", dead_url(), {}), ("b", b.url, {"model": "y"})), model="gemma4:12b")
        self.assertEqual(b.seen[0]["model"], "y")

    def test_wanted_model_kept_when_server_has_it(self):
        b = Fake("B", models=["x", "gemma4:12b"])
        self.addCleanup(b.stop)
        chat(mk(("b", b.url, {"model": "x"})), model="gemma4:12b")
        self.assertEqual(b.seen[0]["model"], "gemma4:12b")

    def test_untagged_name_matches_latest(self):
        self.assertTrue(srv.same_model("x", "x:latest")); self.assertFalse(srv.same_model("x", "x:8b"))

    def test_server_without_tags_endpoint_gets_the_request_untouched(self):
        b = Fake("B", tags=False)
        self.addCleanup(b.stop)
        self.assertEqual(chat(mk(("b", b.url, {})), model="whatever")[2], "b")
        self.assertEqual(b.seen[0]["model"], "whatever")

    def test_openai_style_server_lists_models_through_v1_models(self):
        b = Fake("B", models=["big-model", "small"], tags=False, v1=True)
        self.addCleanup(b.stop)
        self.assertEqual(srv.ai_model_names(b.url), ["big-model", "small"])
        chat(mk(("a", dead_url(), {}), ("b", b.url, {})), model="gemma4:12b")
        self.assertEqual(b.seen[0]["model"], "big-model")  # not on that server: its first model
        self.assertEqual(srv.ai_model_names(Fake("C", tags=False).url), [])  # neither endpoint: no names, still reachable

    def test_default_model_prefers_first_servers_choice(self):
        b = Fake("B", models=["first", "second"])
        self.addCleanup(b.stop)
        ai = mk(("b", b.url, {}))
        self.assertEqual(srv.ai_default_model(ai), "first")
        ai["conf"].set([dict(id="b", name="b", url=b.url, model="second")], "b")
        self.assertEqual(srv.ai_default_model(ai), "second")
        ai["model"] = "env"
        ai["conf"].set([dict(id="b", name="b", url=b.url)], "b")
        self.assertEqual(srv.ai_default_model(ai), "env")


class Config(unittest.TestCase):
    def new(self):
        return srv.AIServers(os.path.join(tempfile.mkdtemp(), "ai.json"))

    def test_validation(self):
        c = self.new()
        for bad in ("ftp://x", "http://", "http://u:p@h", "http://h/?q=1", "http://169.254.169.254", "nope", "", None, "http://h/#f"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                c.set([{"url": bad}], "")
        with self.assertRaises(ValueError):
            c.set([{"url": "http://a:1"}, {"url": "http://a:1/"}], "")
        with self.assertRaises(ValueError):
            c.set([{"url": "http://h%d" % i} for i in range(9)], "")
        with self.assertRaises(ValueError):
            c.set("x", "")
        with self.assertRaises(ValueError):
            c.set(["x"], "")
        self.assertEqual(c.servers, [])

    def test_save_load_roundtrip_and_defaults(self):
        c = self.new()
        c.set([{"url": "http://box:11434/", "name": "  "}, {"url": "https://x.example", "name": "N", "model": "m", "enabled": False}], "zzz")
        s = c.servers
        self.assertEqual((s[0]["name"], s[0]["url"], s[0]["enabled"]), ("box", "http://box:11434", True))
        self.assertEqual(c.active, s[0]["id"])  # unknown/disabled active -> first enabled
        again = srv.AIServers(c.path)
        self.assertEqual((again.servers, again.active), (c.servers, c.active))

    def test_ids_are_kept_when_valid_and_unique(self):
        c = self.new()
        c.set([{"id": "abc", "url": "http://a"}, {"id": "abc", "url": "http://b"}, {"id": "BAD ID", "url": "http://c"}], "abc")
        ids = [s["id"] for s in c.servers]
        self.assertEqual(ids[0], "abc"); self.assertEqual(len(set(ids)), 3)

    def test_env_seed_only_without_a_file_and_bad_file_is_ignored(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "ai.json")
        c = srv.AIServers(p, "http://seed:11434/")
        self.assertEqual([s["url"] for s in c.servers], ["http://seed:11434"])
        c.set([{"url": "http://other"}], "")
        self.assertEqual([s["url"] for s in srv.AIServers(p, "http://seed:11434").servers], ["http://other"])  # file wins over the seed
        open(p, "w").write("{not json")
        self.assertEqual(srv.AIServers(p).servers, [])

    def test_order_active_first_then_list_order(self):
        c = self.new()
        c.set([{"id": "a", "url": "http://a"}, {"id": "b", "url": "http://b"}, {"id": "c", "url": "http://c"}], "c")
        self.assertEqual([s["id"] for s in c.order()], ["c", "a", "b"])


class ApiKeys(unittest.TestCase):
    """Per-server API keys (a friend's LibreChat, or any OpenAI-compatible server): sent as a Bearer token, never shown again."""
    def new(self):
        return srv.AIServers(os.path.join(tempfile.mkdtemp(), "ai.json"))

    def test_key_is_sent_for_chat_and_model_list(self):
        f = Fake("K", models=["m1"], v1=True, tags=False, need_key="sekret")
        try:
            ai = mk(("k", f.url, {"key": "sekret"}))
            self.assertEqual(chat(ai)[0], 200)
            self.assertTrue(f.auth and all(a == "Bearer sekret" for a in f.auth), f.auth)
        finally:
            f.stop()

    def test_missing_or_wrong_key_falls_over_and_says_so(self):
        locked, open_ = Fake("L", need_key="right"), Fake("O")
        try:
            for key in ("", "zz-badkey-9876"):
                ai = mk(("l", locked.url, {"key": key}), ("o", open_.url, {}))
                st, j, name = chat(ai)
                self.assertEqual((st, name), (200, "o"))
                self.assertIn("API key", ai["conf"].health["l"]["err"])
            only = mk(("l", locked.url, {"key": "zz-badkey-9876"}))
            st, j, name = chat(only)
            self.assertEqual(st, 502); self.assertIn("API key", j["error"]); self.assertNotIn("zz-badkey-9876", j["error"])
        finally:
            locked.stop(); open_.stop()

    def test_view_never_returns_the_key(self):
        c = self.new()
        c.set([{"id": "a", "url": "http://a", "key": "topsecret"}], "a")
        v = c.view()
        self.assertTrue(v["servers"][0]["has_key"]); self.assertNotIn("key", v["servers"][0])
        self.assertNotIn("topsecret", json.dumps(v))
        self.assertEqual(srv.AIServers(c.path).servers[0]["key"], "topsecret")  # but it survives a restart
        self.assertEqual(os.stat(c.path).st_mode & 0o777, 0o600)

    def test_saving_without_a_key_keeps_it_unless_the_address_changes(self):
        c = self.new()
        c.set([{"id": "a", "url": "http://a", "key": "k1"}], "a")
        c.set([{"id": "a", "url": "http://a/", "name": "renamed"}], "a")
        self.assertEqual(c.servers[0]["key"], "k1")
        c.set([{"id": "a", "url": "http://a", "key": ""}], "a")  # the page sends a blank box for "unchanged"
        self.assertEqual(c.servers[0]["key"], "k1")
        c.set([{"id": "a", "url": "http://a", "key": "k2"}], "a")
        self.assertEqual(c.servers[0]["key"], "k2")
        c.set([{"id": "a", "url": "http://evil.example"}], "a")  # same id, other host: the key must not follow
        self.assertEqual(c.servers[0]["key"], "")
        c.set([{"id": "a", "url": "http://a", "key": "k3"}], "a")
        c.set([{"id": "b", "url": "http://a"}], "b")  # a new id at the same address does not inherit it either
        self.assertEqual(c.servers[0]["key"], "")
        c.set([{"id": "b", "url": "http://a", "key": "k4"}], "b")
        c.set([{"id": "b", "url": "http://a", "clear_key": True}], "b")
        self.assertEqual(c.servers[0]["key"], "")

    def test_bad_keys_are_refused(self):
        c = self.new()
        for bad in ("two\nlines", "x" * 501, 5, ["k"], "tab\there"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                c.set([{"url": "http://a", "key": bad}], "")

    def test_plain_http_note(self):
        self.assertEqual(srv.ai_plain_note("http://10.0.0.5:3080", "k"), "")
        self.assertEqual(srv.ai_plain_note("http://localhost:3080", "k"), "")
        self.assertEqual(srv.ai_plain_note("http://chat.example.com", ""), "")
        self.assertIn("unencrypted", srv.ai_plain_note("http://chat.example.com", "k"))
        self.assertEqual(srv.ai_plain_note("https://chat.example.com", "k"), "")


class Http(unittest.TestCase):
    """The real handler: /ai/config, /ai/servers, /ai/servers/test and a proxied chat."""
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        store = srv.Store(os.path.join(cls.d, "board.json"))
        cls.ai = {"conf": srv.AIServers(os.path.join(cls.d, "ai.json")), "model": "", "ui": "", "think": False, "files": ""}
        cls.h = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(store, {"localhost", "127.0.0.1"}, [], cls.ai))
        threading.Thread(target=cls.h.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.h.server_address[1]
        cls.fake = Fake("F", models=["fm"])

    @classmethod
    def tearDownClass(cls):
        cls.h.shutdown(); cls.fake.stop()

    def req(self, method, path, body=None):
        r = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=20) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_keys_over_http(self):
        locked, spy = Fake("L", need_key="right"), Fake("S")
        try:
            st, j = self.req("POST", "/ai/servers", {"servers": [{"id": "lk", "name": "locked", "url": locked.url, "key": "right"}], "active": "lk"})
            self.assertEqual(st, 200); self.assertNotIn("right", json.dumps(j)); self.assertTrue(j["servers"][0]["has_key"])
            self.assertNotIn("right", json.dumps(self.req("GET", "/ai/servers")[1]))
            st, t = self.req("POST", "/ai/servers/test", {"id": "lk", "url": locked.url})  # saved key, same address
            self.assertTrue(t["ok"], t)
            st, t = self.req("POST", "/ai/servers/test", {"url": locked.url})  # no id and no key typed: 401
            self.assertFalse(t["ok"]); self.assertIn("API key", t["error"])
            st, t = self.req("POST", "/ai/servers/test", {"url": locked.url, "key": "right"})  # a key typed into an unsaved row
            self.assertTrue(t["ok"], t)
            spy.auth.clear()
            st, t = self.req("POST", "/ai/servers/test", {"id": "lk", "url": spy.url})  # saved key must not go to another host
            self.assertTrue(t["ok"]); self.assertEqual(set(spy.auth), {None}, spy.auth)
            st, j = self.req("POST", "/ai/servers", {"servers": [{"id": "lk", "name": "locked", "url": locked.url, "key": ""}], "active": "lk"})
            self.assertTrue(j["servers"][0]["has_key"])  # blank = unchanged
            st, j = self.req("POST", "/ai/servers", {"servers": [{"id": "lk", "name": "locked", "url": locked.url, "clear_key": True}], "active": "lk"})
            self.assertFalse(j["servers"][0]["has_key"])
            self.req("POST", "/ai/servers", {"servers": [], "active": ""})
        finally:
            locked.stop(); spy.stop()

    def test_flow(self):
        self.assertEqual(self.req("GET", "/ai/config")[1]["enabled"], False)
        self.assertEqual(self.req("POST", "/ai/v1/chat/completions", {"model": "x", "messages": []})[0], 503)
        st, j = self.req("POST", "/ai/servers", {"servers": [{"name": "dead", "url": dead_url()}, {"name": "live", "url": self.fake.url}], "active": ""})
        self.assertEqual(st, 200); self.assertEqual(len(j["servers"]), 2)
        live = next(s["id"] for s in j["servers"] if s["name"] == "live")
        cfg = self.req("GET", "/ai/config")[1]
        self.assertEqual((cfg["enabled"], cfg["servers"]), (True, 2))
        st, j = self.req("POST", "/ai/v1/chat/completions", {"model": "x", "messages": []})  # first (dead) fails over to live
        self.assertEqual((st, j["server"], j["choices"][0]["message"]["content"]), (200, "live", "from F"))
        self.assertEqual(self.fake.seen[-1]["model"], "fm")
        view = self.req("GET", "/ai/servers")[1]
        self.assertFalse(next(s for s in view["servers"] if s["name"] == "dead")["ok"])
        self.assertTrue(next(s for s in view["servers"] if s["name"] == "live")["ok"])
        t = self.req("POST", "/ai/servers/test", {"url": self.fake.url})[1]
        self.assertEqual((t["ok"], t["models"]), (True, ["fm"]))
        o = Fake("O", models=["oa"], tags=False, v1=True)
        self.addCleanup(o.stop)
        t = self.req("POST", "/ai/servers/test", {"url": o.url})[1]
        self.assertEqual((t["ok"], t["models"]), (True, ["oa"]))
        t = self.req("POST", "/ai/servers/test", {"url": dead_url()})[1]
        self.assertFalse(t["ok"]); self.assertTrue(t["error"])
        self.assertEqual(self.req("POST", "/ai/servers/test", {"id": live})[1]["ok"], True)
        self.assertEqual(self.req("POST", "/ai/servers/test", {"url": "file:///etc/passwd"})[0], 400)
        self.assertEqual(self.req("POST", "/ai/servers", {"servers": [{"url": "http://u:p@x"}]})[0], 400)
        self.assertEqual(self.req("POST", "/ai/servers", {"servers": "x"})[0], 400)
        self.assertEqual(len(self.req("GET", "/ai/servers")[1]["servers"]), 2)  # a rejected save changed nothing
        self.assertEqual(self.req("DELETE", "/ai/servers")[0] in (404, 405, 501), True)
        self.assertEqual(self.req("GET", "/ai/api/delete")[0], 404)


if __name__ == "__main__":
    unittest.main()
