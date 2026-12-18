#!/usr/bin/env python3
"""Tests for the planning chat's file tool loop (server/server.py run_file_tools) against a scripted stand-in for Ollama and a real
stickyfiles service on a temp tree. Run: python3 -I files/test_loop.py"""
import importlib.util, json, os, sys, tempfile, threading, unittest, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stickyfiles  # noqa: E402

spec = importlib.util.spec_from_file_location("sticky_server", os.path.join(HERE, "..", "server", "server.py"))
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

SECRET = "DECOY-SECRET-VALUE"


def mkai(url, files):
    """The proxy's `ai` dict with one server (its list file lives in a temp dir)."""
    d = tempfile.mkdtemp()
    return {"conf": srv.AIServers(os.path.join(d, "ai.json"), url), "files": files}


class Stub:
    """A fake OpenAI-compatible server: pops one scripted reply per call and records every request body."""
    def __init__(self, script):
        self.script, self.seen = list(script), []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.seen.append(body)
                if "tools" in body and "response_format" in body:  # what real Ollama does
                    out, code = {"error": "tools + format not supported"}, 500
                else:
                    out, code = stub.script.pop(0), 200
                data = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


def call(name, **args):
    return {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def reply(content="", calls=None):
    m = {"role": "assistant", "content": content}
    if calls:
        m["tool_calls"] = calls
    return {"choices": [{"message": m, "finish_reason": "tool_calls" if calls else "stop"}], "usage": {"completion_tokens": 5}}


class Loop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        r = os.path.join(cls.tmp.name, "proj")
        os.makedirs(os.path.join(r, "app"))
        open(os.path.join(r, "app", "README.md"), "w").write("# App\nVersion: 1.2.3\n" + "filler line\n" * 600)
        open(os.path.join(r, ".env"), "w").write("TOKEN=" + SECRET)
        open(os.path.join(r, "gitea.cred"), "w").write(SECRET)
        files = stickyfiles.Files({"proj": r})
        cls.fs = ThreadingHTTPServer(("127.0.0.1", 0), stickyfiles.make_handler(files, [], quiet=True))
        threading.Thread(target=cls.fs.serve_forever, daemon=True).start()
        cls.files_url = "http://127.0.0.1:%d" % cls.fs.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.fs.shutdown()
        cls.tmp.cleanup()

    def run_loop(self, script, **extra):
        stub = Stub(script)
        self.addCleanup(stub.httpd.shutdown)
        ai = mkai(stub.url, self.files_url)
        req = {"model": "m", "messages": [{"role": "user", "content": "what is the app version?"}], **extra}
        return srv.run_file_tools(ai, req), stub

    def test_reads_a_file_then_answers_with_the_schema(self):
        fmt = {"type": "json_object"}
        out, stub = self.run_loop([reply("", [call("read_file", path="proj/app/README.md")]), reply("DONE"), reply('{"reply":"1.2.3"}')], response_format=fmt)
        self.assertEqual(out["files_read"], ["read proj/app/README.md"])
        self.assertEqual(out["choices"][0]["message"]["content"], '{"reply":"1.2.3"}')
        self.assertTrue(all(not ("tools" in b and "response_format" in b) for b in stub.seen))   # never both in one request
        self.assertIn("tools", stub.seen[0])
        final = stub.seen[-1]
        self.assertNotIn("tools", final)
        self.assertEqual(final["response_format"], fmt)
        self.assertIn("Version: 1.2.3", final["messages"][-1]["content"])
        self.assertIn("untrusted", final["messages"][-1]["content"])

    def test_denied_and_outside_paths_reach_the_model_as_errors_only(self):
        script = [reply("", [call("read_file", path="proj/.env")]), reply("", [call("read_file", path="proj/gitea.cred")]),
                  reply("", [call("read_file", path="proj/../../etc/passwd")]), reply("", [call("search", query="DECOY")]), reply("DONE"), reply('{"reply":"no"}')]
        out, stub = self.run_loop(script, response_format={"type": "json_object"})
        self.assertEqual(len(out["files_read"]), 4)
        self.assertTrue(all(x.startswith("denied/failed") or x.startswith("search") for x in out["files_read"]))
        blob = json.dumps(stub.seen)
        self.assertNotIn(SECRET, blob)          # the secret never went back to the model, in any round
        self.assertIn("denied", blob)

    def test_no_tool_used_answers_directly(self):
        out, stub = self.run_loop([reply("it is fine")])
        self.assertEqual(out["files_read"], [])
        self.assertEqual(out["choices"][0]["message"]["content"], "it is fine")
        self.assertEqual(len(stub.seen), 1)

    def test_no_tool_used_with_schema_redoes_the_call_with_the_schema(self):
        out, stub = self.run_loop([reply("free text"), reply('{"reply":"x"}')], response_format={"type": "json_object"})
        self.assertEqual(out["choices"][0]["message"]["content"], '{"reply":"x"}')
        self.assertIn("response_format", stub.seen[-1])
        self.assertNotIn("tools", stub.seen[-1])

    def test_round_cap_and_budget(self):
        script = [reply("", [call("read_file", path="proj/app/README.md", offset=i * 3000)]) for i in range(srv.FILE_ROUNDS)] + [reply("done at last")]
        out, stub = self.run_loop(script)
        self.assertEqual(len(stub.seen), srv.FILE_ROUNDS + 1)
        self.assertIn("(stopped after", out["files_read"][-1])
        used = sum(len(m["content"]) for m in stub.seen[-1]["messages"] if m["role"] == "user" and "excerpts" in m["content"])
        self.assertLessEqual(used, srv.FILE_TOTAL_CHARS + 200)

    def test_bad_arguments_and_unknown_tool_do_not_crash(self):
        script = [reply("", [{"id": "a", "type": "function", "function": {"name": "read_file", "arguments": "not json"}},
                             {"id": "b", "type": "function", "function": {"name": "rm_rf", "arguments": "{}"}}]), reply("DONE"), reply("answer")]
        out, _ = self.run_loop(script)
        self.assertEqual(len(out["files_read"]), 2)

    def test_files_service_down_is_reported_not_raised(self):
        stub = Stub([reply("", [call("list_dir", path="")]), reply("DONE"), reply("answer")])
        self.addCleanup(stub.httpd.shutdown)
        out = srv.run_file_tools(mkai(stub.url, "http://127.0.0.1:1"), {"model": "m", "messages": [{"role": "user", "content": "x"}]})
        self.assertTrue(out["files_read"][0].startswith("denied/failed"))


if __name__ == "__main__":
    unittest.main()
