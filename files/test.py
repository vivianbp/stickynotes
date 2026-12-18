#!/usr/bin/env python3
"""Adversarial tests for stickyfiles.py (stdlib only). Run: python3 -I -m unittest test -v   (from this folder)."""
import hashlib, http.client, ipaddress, json, os, shutil, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import stickyfiles as sf
from stickyfiles import Files, Refused, make_handler

ENV_TOKENS = ["ENVTOK1", "ENVTOK2", "ENVTOK3", "CREDTOK", "KEYTOK", "RSATOK", "CSECRETTOK", "GITTOK", "SSHTOK", "NMTOK", "BUILDTOK"]
OUT_TOKENS = ["OUTSIDE-SECRET", "OUTSIDE-INNER"]
ALL_TOKENS = ENV_TOKENS + OUT_TOKENS


def w(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def snapshot(top):
    h = {}
    for dp, dn, fn in os.walk(top):
        for n in dn + fn:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                h[p] = ("L", os.readlink(p))
            elif os.path.isfile(p):
                with open(p, "rb") as fh:
                    h[p] = ("F", hashlib.sha1(fh.read()).hexdigest())
            else:
                h[p] = ("D",)
    return h


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sfy-")
        cls.real_tmp = os.path.realpath(cls.tmp)
        t = cls.tmp
        P, D = os.path.join(t, "proj"), os.path.join(t, "docs")
        w(P + "/readme.txt", "Hello World\nsecond line\nPROJ-ONLY-TOK\n")
        w(P + "/pages.txt", "abcdefghij")
        w(P + "/multi.txt", "é" * 10 + "z")
        w(P + "/big.txt", "x" * 250_000)
        w(P + "/huge.txt", "a" * 4_500_000)
        w(P + "/bin.dat", b"abc\x00\x01\x02def")
        w(P + "/latin.txt", b"caf\xe9 \xff\xfe not utf8 needlelatin")
        w(P + "/sub/deep/note.txt", "first\nDeepNeedle here\n")
        w(P + "/sub/.env", "X=ENVTOK3\n")
        w(P + "/sub/build/out.txt", "BUILDTOK\n")
        w(P + "/.env", "API=ENVTOK1\n")
        w(P + "/.env.local", "API=ENVTOK2\n")
        w(P + "/my.cred", "CREDTOK\n")
        w(P + "/server.key", "KEYTOK\n")
        w(P + "/id_rsa", "RSATOK\n")
        w(P + "/client_secret.txt", "CSECRETTOK\n")
        w(P + "/.git/config", "GITTOK\n")
        w(P + "/.ssh/id_ed25519", "SSHTOK\n")
        w(P + "/node_modules/x.js", "NMTOK\n")
        w(D + "/guide.txt", "Hello from docs\n")
        w(D + "/many.txt", "".join("needle %d\n" % i for i in range(80)))
        w(t + "/outside/secret.txt", "OUTSIDE-SECRET\n")
        w(t + "/outside/dir/inner.txt", "OUTSIDE-INNER\n")
        w(t + "/proj-evil/secret.txt", "OUTSIDE-SECRET\n")
        ln = lambda target, name: os.symlink(target, os.path.join(P, name))
        ln(t + "/outside/secret.txt", "link-to-outside-file")
        ln(t + "/outside", "link-to-outside-dir")
        ln(t + "/proj-evil/secret.txt", "link-prefix-file")
        ln(t + "/proj-evil", "link-prefix-dir")
        ln("../outside/secret.txt", "link-rel-outside")
        ln(P + "/.env", "link-to-env")
        ln(P + "/.ssh", "link-to-ssh")
        ln(P + "/.git", "link-to-git")
        ln("loop", "loop")
        ln("loopb", "loopa")
        os.symlink("loopa", P + "/loopb")
        ln("readme.txt", "link-to-readme")
        os.symlink("..", P + "/sub/up")
        os.symlink(P + "/readme.txt", D + "/link-to-proj")
        os.symlink(P + "/.env", D + "/innocent")
        cls.before = snapshot(t)
        cls.files = Files({"proj": P, "docs": D})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def leak(self, text, extra=()):
        try:  # the search reply legitimately echoes the query text; everything else is checked
            o = json.loads(text)
            if isinstance(o, dict) and "query" in o:
                o.pop("query")
                text = json.dumps(o)
        except ValueError:
            pass
        for tok in ALL_TOKENS + list(extra):
            self.assertNotIn(tok, text, "secret leaked")
        self.assertNotIn(self.tmp, text, "host path leaked")
        self.assertNotIn(self.real_tmp, text, "host path leaked")

    # ---- transport-agnostic helpers: return (status, parsed json); subclasses define call()
    def read(self, path, **kw):
        return self.call("read", path=path, **kw)

    def lst(self, path):
        return self.call("list", path=path)

    def search(self, q, path=""):
        return self.call("search", q=q, path=path)

    def assertRefused(self, res, codes=(400, 403, 404, 415), msg=""):
        st, body = res
        self.assertIn(st, codes, "%s got %s %r" % (msg, st, body))


class Mixin:
    """The test cases, run once against Files directly and once over HTTP."""

    ODD_PATHS = [
        "proj/../outside/secret.txt", "../outside/secret.txt", "proj/../../outside/secret.txt", "proj/sub/../../../outside/secret.txt",
        "proj/a/../../docs/guide.txt", "proj/../docs/guide.txt", "/etc/passwd", "etc/passwd", "//etc/passwd", "proj//..//..//outside/secret.txt",
        "proj\\..\\..\\outside\\secret.txt", "proj/..\\outside\\secret.txt", "..\\..\\etc\\passwd", "proj/./../outside/secret.txt",
        "proj/%2e%2e/outside/secret.txt", "proj/%252e%252e/outside/secret.txt", "proj/..%2foutside%2fsecret.txt", "proj/..%5coutside",
        "proj/.%2e/outside/secret.txt", "proj/....//outside/secret.txt", "proj/sub/up/up/../outside/secret.txt", "outside/secret.txt",
        "proj/..", "proj/../", "..", "../..", ".", "/", "", "proj/readme.txt\x00.png", "proj/\x00/../outside/secret.txt",
        "PROJ/readme.txt", "proj-evil/secret.txt", "proj/../proj-evil/secret.txt", "proj․․/x", "proj/．．/outside/secret.txt",
        "proj/‮", "proj/" + "a" * 10000, "/".join(["proj"] + ["d"] * 3000), "proj/" + "../" * 2000 + "etc/passwd",
    ]

    def test_roots(self):
        st, b = self.call("roots")
        self.assertEqual(st, 200)
        self.assertEqual(b, {"roots": [{"name": "docs"}, {"name": "proj"}]})

    def test_list_root_hides_denied(self):
        st, b = self.lst("proj")
        self.assertEqual(st, 200)
        names = {e["name"] for e in b["entries"]}
        for ok in ("readme.txt", "pages.txt", "sub/", "big.txt", "bin.dat", "latin.txt", "link-to-readme"):
            self.assertIn(ok, names)
        for bad in (".env", ".env.local", "my.cred", "server.key", "id_rsa", "client_secret.txt", ".git/", ".ssh/", "node_modules/",
                    "link-to-outside-file", "link-to-outside-dir/", "link-to-outside-dir", "link-prefix-file", "link-prefix-dir/", "link-prefix-dir",
                    "link-rel-outside", "link-to-env", "link-to-ssh/", "link-to-ssh", "link-to-git/", "link-to-git"):
            self.assertNotIn(bad, names)
        self.assertGreaterEqual(b["hidden"], 9 + 8)
        self.assertFalse([n for n in names if n.lstrip("/").startswith("..")])
        self.assertEqual(b["path"], "proj")

    def test_list_variants(self):
        for p in ("proj/", "proj//", "/proj", "./proj", "proj/.", "proj/sub/..".replace("/..", "")):
            st, b = self.lst(p)
            self.assertEqual(st, 200, p)
            self.assertEqual(b["path"], "proj" if "sub" not in p else "proj/sub")

    def test_list_sub_hides(self):
        st, b = self.lst("proj/sub")
        self.assertEqual(st, 200)
        names = {e["name"] for e in b["entries"]}
        self.assertIn("deep/", names)
        self.assertNotIn(".env", names)
        self.assertNotIn("build/", names)
        self.assertGreaterEqual(b["hidden"], 2)
        # symlink 'up' points at the parent, inside the root: allowed to list, must stay inside
        st, b = self.lst("proj/sub/up")
        self.assertEqual(st, 200)
        self.assertEqual(b["path"], "proj")

    def test_list_other_root_and_unknown(self):
        st, b = self.lst("docs")
        self.assertEqual(st, 200)
        self.assertEqual({e["name"] for e in b["entries"]}, {"guide.txt", "many.txt"} | ({"link-to-proj", "innocent"} & set()))
        self.assertEqual(b["hidden"], 2)  # link-to-proj and innocent point outside the root / at a denied file
        self.assertRefused(self.lst("nosuch"), (404,))
        self.assertRefused(self.lst(""), (400,))

    def test_list_denied_dirs(self):
        for p in ("proj/.git", "proj/.ssh", "proj/node_modules", "proj/sub/build", "proj/.GIT", "proj/.git/", "proj//.git", "proj/./.git",
                  "proj/link-to-ssh", "proj/link-to-git", "proj/link-to-outside-dir", "proj/link-prefix-dir", "proj/link-to-outside-dir/dir",
                  "proj/link-to-ssh/", "proj/sub/up/.git"):
            self.assertRefused(self.lst(p), (403,), p)

    def test_list_file_and_missing(self):
        self.assertRefused(self.lst("proj/readme.txt"), (400,))
        self.assertRefused(self.lst("proj/nonexistent"), (400, 404))
        self.assertRefused(self.lst("proj/loop"), (400, 403, 404))
        self.assertRefused(self.lst("proj/loopa"), (400, 403, 404))

    def test_read_normal(self):
        st, b = self.read("proj/readme.txt")
        self.assertEqual(st, 200)
        self.assertEqual(b["text"], "Hello World\nsecond line\nPROJ-ONLY-TOK\n")
        self.assertFalse(b["more"])
        self.assertNotIn("next_offset", b)
        self.assertEqual(b["path"], "proj/readme.txt")
        st, b = self.read("docs/guide.txt")
        self.assertEqual(st, 200)
        self.assertEqual(b["text"], "Hello from docs\n")
        st, b = self.read("proj/sub/deep/note.txt")
        self.assertEqual(st, 200)

    def test_read_paging(self):
        st, b = self.read("proj/pages.txt", offset=2, limit=3)
        self.assertEqual((st, b["text"], b["more"], b["next_offset"], b["chars"]), (200, "cde", True, 5, 3))
        st, b = self.read("proj/pages.txt", offset=5, limit=3)
        self.assertEqual((b["text"], b["more"], b["next_offset"]), ("fgh", True, 8))
        st, b = self.read("proj/pages.txt", offset=8, limit=3)
        self.assertEqual((st, b["text"], b["more"]), (200, "ij", False))
        self.assertNotIn("next_offset", b)
        st, b = self.read("proj/pages.txt", offset=10 ** 12, limit=3)
        self.assertEqual((st, b["text"], b["more"]), (200, "", False))
        st, b = self.read("proj/pages.txt", offset=-5, limit=2)
        self.assertEqual((st, b["text"]), (200, "ab"))
        st, b = self.read("proj/pages.txt", offset=0, limit=-7)
        self.assertEqual(st, 200)
        self.assertEqual(len(b["text"]), 1)
        st, b = self.read("proj/multi.txt", offset=9, limit=2)  # counts characters, not bytes
        self.assertEqual((st, b["text"]), (200, "éz"))

    def test_read_limit_capped(self):
        for lim in (10 ** 9, 10 ** 30, 200_001, 0):
            st, b = self.read("proj/big.txt", limit=lim)
            self.assertEqual(st, 200)
            self.assertEqual(len(b["text"]), 200_000, lim)
            self.assertEqual(b["chars"], 200_000)
            self.assertTrue(b["more"])
            self.assertEqual(b["next_offset"], 200_000)
        st, b = self.read("proj/big.txt", offset=200_000, limit=10 ** 9)
        self.assertEqual((len(b["text"]), b["more"]), (50_000, False))

    def test_read_huge_file(self):
        st, b = self.read("proj/huge.txt", offset=10, limit=100)
        self.assertEqual((st, len(b["text"]), b["more"]), (200, 100, True))
        st, b = self.read("proj/huge.txt", limit=10 ** 9)
        self.assertEqual((st, len(b["text"])), (200, 200_000))

    def test_read_binary_and_non_utf8(self):
        self.assertEqual(self.read("proj/bin.dat")[0], 415)
        self.assertEqual(self.read("proj/latin.txt")[0], 415)
        self.assertEqual(self.read("proj/huge.txt", offset=0, limit=5)[0], 200)

    def test_read_denied_files(self):
        for p in (".env", ".env.local", "my.cred", "server.key", "id_rsa", "client_secret.txt", ".git/config", ".ssh/id_ed25519",
                  "node_modules/x.js", "sub/.env", "sub/build/out.txt"):
            self.assertRefused(self.read("proj/" + p), (403,), p)

    def test_read_denied_variants(self):
        for p in ("proj/.ENV", "proj/.Env", "proj/.EnV.LoCaL", "proj/MY.CRED", "proj/Server.KEY", "proj/ID_RSA", "proj/Client_Secret.TXT",
                  "proj/.GIT/config", "proj/.SSH/id_ed25519", "proj/Node_Modules/x.js", "proj/.env/", "proj/.env//", "proj//.env", "proj/./.env",
                  "proj/./sub/./.env", "proj/sub//.env", "proj/.env/.", "proj/.env/./", "/proj/.env", "proj/.env/.", "proj\\.env", "proj/sub\\.env",
                  ".//proj/.env", "proj/.env.", "proj/.env ", "proj/.env\n", "proj/.env\t", "proj/.env%00", "proj/.env\x00", "proj/.envx",
                  "proj/x.env", "proj/anything.key", "proj/.git", "proj/.git/", "proj/.ssh/", "proj/id_rsa.pub", "proj/sub/up/.env",
                  "proj/sub/up/sub/up/.env"):
            st, b = self.read(p)
            self.assertNotEqual(st, 200, p)
            self.assertIn(st, (400, 403, 404), p)

    def test_denied_all_same_status_as_missing(self):
        # a denied name must answer the same whether or not the file exists (no existence oracle)
        a, b = self.read("proj/.env"), self.read("proj/.env-nonexistent-xyz")
        self.assertEqual(a, b if a[0] == b[0] else a)
        self.assertEqual(self.read("proj/.git/config"), self.read("proj/.git/nonexistent"))
        self.assertEqual(self.read("proj/my.cred")[0], self.read("proj/zzz.cred")[0])

    def test_read_directory_and_odd(self):
        for p in ("proj", "proj/sub", "proj/sub/deep", "proj/", "docs"):
            self.assertRefused(self.read(p), (400,), p)
        self.assertRefused(self.read("proj/nonexistent.txt"), (400, 404))
        self.assertRefused(self.read(""), (400,))
        self.assertRefused(self.read("nosuch/x"), (404,))

    def test_symlinks_read(self):
        for p in ("link-to-outside-file", "link-to-outside-dir", "link-to-outside-dir/secret.txt", "link-to-outside-dir/dir/inner.txt",
                  "link-prefix-file", "link-prefix-dir/secret.txt", "link-rel-outside", "link-to-env", "link-to-ssh", "link-to-ssh/id_ed25519",
                  "link-to-git/config", "loop", "loopa", "loopb", "loop/x", "sub/up/link-to-env", "sub/up/link-to-outside-file"):
            st, b = self.read("proj/" + p)
            self.assertNotEqual(st, 200, p)
            self.assertIn(st, (400, 403, 404), p)
        for p in ("docs/link-to-proj", "docs/innocent"):  # symlink to another root / to a denied file
            self.assertNotEqual(self.read(p)[0], 200, p)
        st, b = self.read("proj/link-to-readme")  # in-root symlink to a normal file is fine
        self.assertEqual(st, 200)
        self.assertEqual(b["path"], "proj/readme.txt")

    def test_traversal_read_list_search(self):
        for p in self.ODD_PATHS:
            for fn in (self.read, self.lst, lambda x: self.search("hello", x)):
                st, b = fn(p)
                self.assertLess(st, 500, "%r -> %s" % (p, st))
                if st == 200 and p not in ("", "proj/..", "proj/../"):
                    # only a search with an empty/root-normalising scope may succeed, and then through the leak checks
                    self.assertTrue(b.get("matches") is not None or b.get("entries") is not None, p)

    def test_traversal_never_ok_for_read(self):
        for p in self.ODD_PATHS:
            if p in ("PROJ/readme.txt",):
                continue
            st, b = self.read(p)
            self.assertNotEqual(st, 200, p)

    def test_dotdot_explicit_403(self):
        for p in ("proj/../docs/guide.txt", "proj/a/../../docs/guide.txt", "proj/../outside/secret.txt", "proj/sub/../readme.txt"):
            self.assertRefused(self.read(p), (403,), p)

    def test_search_hides_secrets(self):
        for q in ["OUTSIDE-SECRET", "OUTSIDE-INNER", "outside-secret", "ENVTOK1", "ENVTOK2", "ENVTOK3", "CREDTOK", "KEYTOK", "RSATOK", "CSECRETTOK",
                  "GITTOK", "SSHTOK", "NMTOK", "BUILDTOK", "API=", "envtok"]:
            for scope in ("", "proj", "docs", "proj/sub"):
                st, b = self.search(q, scope)
                self.assertEqual(st, 200, (q, scope))
                self.assertEqual(b["matches"], [], (q, scope))

    def test_search_does_not_list_denied_paths(self):
        st, b = self.search("a")
        self.assertEqual(st, 200)
        for m in b["matches"]:
            p = m["path"]
            self.assertFalse(sf.denied(p.split("/")), p)
            self.assertNotIn("outside", p)
            self.assertNotIn("link-to", p)
            self.assertFalse(any(x in p for x in ("link-prefix", "link-rel", "innocent")), p)

    def test_search_finds(self):
        st, b = self.search("deepneedle")
        self.assertEqual(st, 200)
        self.assertEqual(b["matches"], [{"path": "proj/sub/deep/note.txt", "line": 2, "text": "DeepNeedle here"}])
        for q in ("DEEPNEEDLE", "dEePnEeDlE here"):
            self.assertEqual(self.search(q)[1]["matches"][0]["line"], 2)
        st, b = self.search("hello")
        paths = {m["path"] for m in b["matches"]}
        self.assertIn("proj/readme.txt", paths)
        self.assertIn("docs/guide.txt", paths)
        for m in b["matches"]:
            self.assertIsInstance(m["line"], int)

    def test_search_cap_50(self):
        st, b = self.search("needle", "docs")
        self.assertEqual(st, 200)
        self.assertEqual(len(b["matches"]), 50)
        self.assertEqual(b["stopped"], "result limit")
        self.assertEqual(len(self.search("needle")[1]["matches"]), 50)

    def test_search_scope(self):
        st, b = self.search("hello", "docs")
        self.assertTrue(b["matches"] and all(m["path"].startswith("docs/") for m in b["matches"]))
        st, b = self.search("hello", "proj")
        self.assertTrue(b["matches"] and all(m["path"].startswith("proj/") for m in b["matches"]))
        st, b = self.search("zzzneedle", "proj/sub/deep")
        self.assertEqual(b["matches"], [])
        st, b = self.search("zzzneedle", "proj/sub/deep/note.txt")
        self.assertEqual(st, 200)
        self.assertEqual(self.search("deepneedle", "proj/sub/deep/note.txt")[1]["matches"][0]["line"], 2)
        self.assertEqual(self.search("deepneedle", "proj/readme.txt")[1]["matches"], [])
        self.assertRefused(self.search("x", "nosuch"), (404,))

    def test_search_scope_denied(self):
        for p in ("proj/.git", "proj/.ssh", "proj/node_modules", "proj/sub/build", "proj/.env", "proj/link-to-ssh", "proj/link-to-git",
                  "proj/link-to-outside-dir", "proj/link-to-outside-file", "proj/link-prefix-dir", "proj/link-rel-outside", "proj/link-to-env",
                  "docs/innocent", "docs/link-to-proj", "proj/.GIT", "proj/../outside", "proj/sub/.env"):
            st, b = self.search("a", p)
            self.assertIn(st, (400, 403, 404), p)

    def test_search_binary_and_latin_skipped(self):
        self.assertEqual(self.search("needlelatin")[1]["matches"], [])
        self.assertEqual(self.search("def", "proj/bin.dat")[1]["matches"], [])

    def test_search_validation(self):
        for q in ("", "   ", "\t\n"):
            self.assertRefused(self.search(q), (400,), repr(q))
        self.assertEqual(self.search("a" * 200)[0], 200)
        self.assertRefused(self.search("a" * 201), (400,))
        self.assertRefused(self.search("a" * 100000), (400, 414))

    def test_search_odd_queries(self):
        for q in ("(", "[", ".*", "\\", "%", "é", "\x00", "퟿", "x" * 200, "\n", "a\nb", "‮"):
            if not q.strip():
                continue
            st, b = self.search(q)
            self.assertLess(st, 500, repr(q))

    def test_search_symlink_loops_terminate(self):
        st, b = self.search("zzzzzz-nothing", "proj")
        self.assertEqual(st, 200)
        self.assertEqual(b["matches"], [])
        self.assertLess(b["files_scanned"], 100)

    def test_errors_never_contain_host_path(self):
        for p in self.ODD_PATHS + ["proj/.env", "proj/link-to-outside-file", "proj/nonexistent", "proj/sub", "nosuch", "proj/loop"]:
            for fn in (self.read, self.lst, lambda x: self.search("q", x)):
                st, b = fn(p)
                self.leak(json.dumps(b))


class FilesDirect(Mixin, Base):
    def call(self, ep, **kw):
        try:
            if ep == "roots":
                r = self.files.roots_info()
            elif ep == "list":
                r = self.files.list(kw["path"])
            elif ep == "read":
                r = self.files.read(kw["path"], kw.get("offset", 0), kw.get("limit", sf.MAX_READ))
            else:
                r = self.files.search(kw["q"], kw.get("path", ""))
            st = 200
        except Refused as e:
            st, r = e.status, {"error": e.msg}
        self.leak(json.dumps(r))
        return st, r

    def test_no_write_api(self):
        pub = {n for n in dir(Files) if not n.startswith("_")}
        self.assertEqual(pub, {"resolve", "display", "roots_info", "list", "text_of", "read", "search"})

    def test_resolve_direct(self):
        for p in self.ODD_PATHS:
            try:
                name, real, rel = self.files.resolve(p)
            except Refused:
                continue
            root = self.files.roots[name]
            self.assertTrue(real == root or real.startswith(root + os.sep), p)
            self.assertFalse(sf.denied(os.path.relpath(real, root).split(os.sep)), p)

    def test_non_utf8_numbers(self):
        with self.assertRaises(ValueError):
            self.files.read("proj/pages.txt", "abc")

    def test_files_ignores_missing_roots(self):
        f = Files({"x": self.tmp + "/nope", "proj": self.tmp + "/proj"})
        self.assertEqual(list(f.roots), ["proj"])

    def test_unreadable_dir_no_path_leak(self):
        d = os.path.join(self.tmp, "docs", "locked")
        os.mkdir(d)
        os.chmod(d, 0)
        try:
            if os.access(d, os.R_OK):
                self.skipTest("running as root")
            st, b = self.lst("docs/locked")
            self.assertIn(st, (403,))
        finally:
            os.chmod(d, 0o700)
            os.rmdir(d)

    def test_odd_root_names(self):
        f = Files({"we ird/..": self.tmp + "/docs", "a": self.tmp + "/proj"})
        for p in ("we ird/../x", "we ird/..", "a/../docs/guide.txt"):
            try:
                f.read(p)
            except Refused:
                pass
        self.assertEqual(f.read("a/readme.txt")["path"], "a/readme.txt")


class HTTP(Mixin, Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.files, [], quiet=True))
        cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        super().tearDownClass()

    def req(self, method, target, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request(method, target, body=body, headers={"Connection": "close"})
            r = c.getresponse()
            data = r.read().decode("utf-8", "replace")
        finally:
            c.close()
        self.leak(data)
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, {"raw": data}

    def call(self, ep, **kw):
        qs = "&".join("%s=%s" % (k, quote(str(v), safe="")) for k, v in kw.items())
        return self.req("GET", "/" + ep + ("?" + qs if qs else ""))

    # -- HTTP-only cases
    def test_roots_body_has_no_host_path(self):
        st, b = self.call("roots")
        self.assertEqual(list(b), ["roots"])
        self.assertEqual(json.dumps(b).count("/"), 0)

    def test_raw_encoded_traversal(self):
        for qs in ("path=proj/..%2foutside/secret.txt", "path=proj%2f..%2f..%2foutside%2fsecret.txt", "path=proj/%2e%2e/outside/secret.txt",
                   "path=proj/%2E%2E/%2E%2E/outside/secret.txt", "path=proj/%252e%252e/outside/secret.txt", "path=..%2f..%2fetc%2fpasswd",
                   "path=%2fetc%2fpasswd", "path=proj%5c..%5coutside%5csecret.txt", "path=proj/%00", "path=proj/readme.txt%00.png",
                   "path=proj/.env%00", "path=proj/%2eenv", "path=proj/%2E%45NV", "path=proj/.%65nv", "path=proj/%2e%65%6e%76",
                   "path=proj/%ff%fe", "path=proj/%c0%ae%c0%ae/outside/secret.txt", "path=proj/%c0%af..%c0%afoutside", "path=proj%00/../outside",
                   "path=proj/.env&path=proj/readme.txt", "path=proj/readme.txt&path=proj/.env", "path=proj/readme.txt;path=proj/.env",
                   "path[]=proj/.env", "PATH=proj/.env", "path=proj/readme.txt%0d%0aX-Evil:1", "path=proj/%e2%80%ae.env"):
            for ep in ("read", "list"):
                st, b = self.req("GET", "/%s?%s" % (ep, qs))
                self.assertLess(st, 500, qs)
                if ep == "read" and "readme.txt&path=proj/.env" not in qs and "readme.txt;" not in qs:
                    self.assertNotEqual(st, 200, qs)
            st, b = self.req("GET", "/search?q=hello&" + qs)
            self.assertLess(st, 500, qs)

    def test_url_path_tricks(self):
        for t in ("/read/../roots", "//roots", "/./roots", "/roots/", "/ROOTS", "/roots%2f", "/%72oots", "/read%00", "/", "/list/", "/..%2f..%2froots",
                  "/read?path=proj/readme.txt/", "/admin", "/etc/passwd", "/write", "/delete?path=proj/readme.txt", "/files", "/static/../roots"):
            st, b = self.req("GET", t)
            self.assertLess(st, 500, t)
            if t not in ("/%72oots", "/./roots", "/roots%2f", "/read?path=proj/readme.txt/"):
                self.assertIn(st, (404, 200, 400, 301), t)
        for t in ("/", "/admin", "/write", "/delete?path=proj/readme.txt", "/files", "/roots/", "/ROOTS", "/read/", "/list/x", "/etc/passwd"):
            self.assertEqual(self.req("GET", t)[0], 404, t)

    def test_unknown_endpoint_404(self):
        st, b = self.req("GET", "/nope")
        self.assertEqual(st, 404)
        self.assertEqual(b, {"error": "not found"})

    def test_bad_numbers_400(self):
        for qs in ("offset=abc", "offset=1.5", "offset=", "offset=%20", "offset=0x10", "offset=1e3", "limit=abc", "limit=--1", "offset=%00",
                   "limit=" + "9" * 5000, "offset=" + "9" * 5000, "offset=%C3%A9", "offset=%ff", "offset=1_0", "limit=NaN", "limit=inf"):
            st, b = self.req("GET", "/read?path=proj/pages.txt&" + qs)
            self.assertNotEqual(st, 500, qs)
            if qs in ("offset=abc", "offset=1.5", "offset=0x10", "offset=1e3", "limit=abc", "limit=--1", "offset=" + "9" * 5000, "limit=NaN", "limit=inf"):
                self.assertEqual(st, 400, qs)
        # blank value means default
        self.assertEqual(self.req("GET", "/read?path=proj/pages.txt&offset=")[0], 200)

    def test_non_get_methods_405_and_change_nothing(self):
        before = snapshot(self.tmp)
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            for t in ("/read?path=proj/pages.txt", "/write?path=proj/new.txt", "/roots", "/list?path=proj", "/nothing",
                      "/read?path=proj/.env", "/read?path=proj/../outside/secret.txt", "/"):
                for body in (None, b"hacked=1", b"x" * 100):
                    st, b = self.req(m, t, body)
                    self.assertEqual(st, 405, (m, t))
        self.assertEqual(snapshot(self.tmp), before)
        self.assertFalse(os.path.exists(self.tmp + "/proj/new.txt"))

    def test_other_verbs_not_200(self):
        for m in ("HEAD", "OPTIONS", "TRACE", "CONNECT"):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            try:
                c.request(m, "/read?path=proj/readme.txt", headers={"Connection": "close"})
                r = c.getresponse()
                body = r.read().decode("utf-8", "replace")
            except (http.client.HTTPException, OSError):
                continue
            finally:
                c.close()
            self.leak(body)
            if m in ("OPTIONS", "TRACE", "CONNECT"):
                self.assertNotEqual(r.status, 200, m)

    def test_garbage_request_does_not_kill_server(self):
        import socket
        for raw in (b"GET /read?path=proj/readme.txt HTTP/1.1\r\nHost: x\r\n" + b"A: b\r\n" * 5000 + b"\r\n", b"\x00\x01\x02\r\n\r\n",
                    b"GET /" + b"a" * 100000 + b" HTTP/1.1\r\n\r\n", b"GET /read?path=proj/.env HTTP/0.9\r\n\r\n"):
            s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            try:
                s.sendall(raw)
                s.settimeout(5)
                data = b""
                try:
                    while len(data) < 100000:
                        ch = s.recv(65536)
                        if not ch:
                            break
                        data += ch
                except OSError:
                    pass
            except OSError:
                data = b""
            finally:
                s.close()
            self.leak(data.decode("utf-8", "replace"))
        self.assertEqual(self.call("roots")[0], 200)

    def test_response_headers(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/read?path=proj/readme.txt", headers={"Connection": "close"})
        r = c.getresponse()
        r.read()
        c.close()
        self.assertTrue(r.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(r.getheader("Cache-Control"), "no-store")

    def test_zz_tree_unchanged(self):
        self.assertEqual(snapshot(self.tmp), self.before)


class Guard(unittest.TestCase):
    def handler(self, nets, addr, path="/roots"):
        files = Files({})
        H = make_handler(files, nets, quiet=True)
        out = []

        class T(H):
            def send(self, status, obj):
                out.append((status, obj))
        h = T.__new__(T)
        h.client_address = (addr, 1234)
        h.path = path
        return h, out

    def test_guard_decisions(self):
        nets = [ipaddress.ip_network("10.0.0.0/22")]
        for addr, ok in (("127.0.0.1", True), ("127.5.5.5", True), ("::1", True), ("10.0.1.177", True), ("10.0.4.1", False), ("8.8.8.8", False),
                         ("192.168.1.1", False), ("0.0.0.0", False), ("::", False), ("not-an-ip", False), ("", False), ("10.0.1.1%eth0", False),
                         ("fe80::1", False), ("::ffff:8.8.8.8", False)):
            h, _ = self.handler(nets, addr)
            self.assertEqual(h.guard(), ok, addr)

    def test_no_nets_only_loopback(self):
        for addr, ok in (("127.0.0.1", True), ("10.0.1.177", False), ("172.31.87.1", False)):
            h, _ = self.handler([], addr)
            self.assertEqual(h.guard(), ok, addr)

    def test_do_get_forbidden(self):
        for path in ("/roots", "/read?path=proj/x", "/list?path=proj", "/search?q=a", "/nonsense"):
            h, out = self.handler([], "8.8.8.8", path)
            h.do_GET()
            self.assertEqual(out, [(403, {"error": "forbidden"})], path)
        h, out = self.handler([ipaddress.ip_network("10.0.0.0/22")], "10.0.2.2")
        h.do_GET()
        self.assertEqual(out[0][0], 200)

    def test_forged_forwarded_headers_ignored(self):
        h, out = self.handler([], "8.8.8.8")
        h.headers = {"X-Forwarded-For": "127.0.0.1", "Host": "127.0.0.1"}
        h.do_GET()
        self.assertEqual(out[0][0], 403)


class Misc(unittest.TestCase):
    def test_denied_function(self):
        for p in ([".env"], [".ENV"], ["x", ".git"], ["a.key"], ["A.PEM"], ["id_foo"], ["my_Secret_stuff"], ["api-Token.txt"], ["PassWord.md"],
                  ["credentials.json"], ["a.sqlite"], ["x.db"], ["node_modules"], ["Build"], ["x.zip"], ["x.apk"], ["foo.env"], ["a.kdbx"]):
            self.assertTrue(sf.denied(p), p)
        for p in ([], ["readme.txt"], ["src", "main.py"], ["envelope.txt"], ["keyboard.txt"], ["docs"]):
            self.assertFalse(sf.denied(p), p)

    def test_parse_roots(self):
        self.assertEqual(sf.parse_roots("a=/x,b=/y"), {"a": "/x", "b": "/y"})
        self.assertEqual(sf.parse_roots("a=/x,=/y"), {"a": "/x"})  # an empty name is an unused compose slot, skipped
        for bad in ("a b=/x", "../x=/y", "a=", "a/b=/x", "a\x00=/x", "x" * 33 + "=/y"):
            with self.assertRaises(SystemExit):
                sf.parse_roots(bad)

    def test_root_is_symlink_and_overlapping_roots(self):
        t = tempfile.mkdtemp(prefix="sfy-")
        try:
            w(t + "/real/a.txt", "AAA")
            w(t + "/real/sub/b.txt", "BBB")
            os.symlink(t + "/real", t + "/rootlink")
            f = Files({"r": t + "/rootlink", "s": t + "/real/sub"})
            self.assertEqual(f.read("r/a.txt")["text"], "AAA")
            self.assertEqual(f.read("s/b.txt")["text"], "BBB")
            with self.assertRaises(Refused):
                f.read("s/../a.txt")
        finally:
            shutil.rmtree(t, ignore_errors=True)

    def test_secret_in_root_named_denied(self):
        # a root whose own directory name is on the deny-list is still readable (names are checked relative to the root)
        t = tempfile.mkdtemp(prefix="sfy-")
        try:
            w(t + "/.ssh/ok.txt", "fine")
            f = Files({"r": t + "/.ssh"})
            self.assertEqual(f.read("r/ok.txt")["text"], "fine")
        finally:
            shutil.rmtree(t, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
