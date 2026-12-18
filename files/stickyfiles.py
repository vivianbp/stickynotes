#!/usr/bin/env python3
"""stickyfiles: a read-only file service for the planning chat's local LLM. Stdlib only.

Offers four GET endpoints over a few chosen folders ("roots") and nothing else: there is no verb that writes, deletes or runs anything.
  GET /roots                      -> {"roots": [{"name", "files"?}]}
  GET /list?path=NAME/sub         -> directory entries (denied names are hidden)
  GET /read?path=NAME/f&offset=N&limit=N  -> text of one file (offset/limit in characters; binary and denied files are refused)
  GET /search?q=text&path=NAME/sub -> lines containing q, case-insensitive (text files only, result- and time-capped; no regex: Python's re can't be interrupted)

Paths are always "<root name>/<relative path>". Every path is resolved (symlinks included) and must land inside the same root; a deny-list
of secret-looking names applies to every path component of the resolved path, in list, read and search. Roots come from the environment
(STICKY_FILES_ROOTS=name=/dir,name2=/dir2) and are mounted read-only by the container, so a bug here still can't write or reach anything
outside them. Like the board server there is no login: only loopback and --allow-from addresses are answered.
"""
import argparse, fnmatch, ipaddress, json, os, re, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

MAX_READ = 200_000       # characters returned by one /read, whatever limit is asked for
MAX_SEARCH_FILE = 1_000_000   # bytes: bigger files are skipped by /search
MAX_RESULTS = 50
MAX_FILES_SCANNED = 20_000
SEARCH_SECONDS = 8.0
MAX_LINE = 500           # characters of a line shown/matched in /search
MAX_LIST = 500

# Names that are never listed, read or searched, at any depth (matched case-insensitively against each path component).
DENY_NAMES = {".ssh", ".gnupg", ".git", ".env", ".netrc", ".npmrc", ".pypirc", ".claude", ".cache", ".gradle", ".aws", ".kube", ".docker",
              "node_modules", "build", "dist", "__pycache__", "target", "local.properties", ".stickynotes-local", "id_rsa", "id_ed25519",
              "id_ecdsa", "id_dsa", "authorized_keys", "known_hosts", "shadow", "passwd"}
DENY_GLOBS = [".env*", "*.env", "*.cred", "*.creds", "*.key", "*.pem", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "id_*", "*secret*",
              "*credential*", "*token*", "*.gpg", "*.asc", "*password*", "*.sqlite", "*.db", "*.apk", "*.xip", "*.zip"]


def denied(parts):
    """True when any path component is on the deny-list."""
    for p in parts:
        low = p.lower()
        if low in DENY_NAMES or any(fnmatch.fnmatchcase(low, g) for g in DENY_GLOBS):
            return True
    return False


class Refused(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


class Files:
    def __init__(self, roots, log=None):
        # roots: {name: absolute dir}. Real paths are resolved once so later comparisons are plain prefix checks.
        self.roots = {}
        for name, d in roots.items():
            if os.path.isdir(d):
                self.roots[name] = os.path.realpath(d)
        self.log = log or (lambda *a: None)

    def resolve(self, path):
        """'name/rel/path' -> (root name, real absolute path, relative parts). Raises Refused for anything outside a root or on the deny-list."""
        path = (path or "").replace("\\", "/").strip("/")
        if "\x00" in path:
            raise Refused(400, "bad path")
        parts = [p for p in path.split("/") if p not in ("", ".")]
        if not parts:
            raise Refused(400, "give a path that starts with a root name (see /roots)")
        name, rel = parts[0], parts[1:]
        if name not in self.roots:
            raise Refused(404, "unknown root; use one of: " + ", ".join(sorted(self.roots)))
        if ".." in rel:
            raise Refused(403, "'..' is not allowed")
        if denied(rel):
            raise Refused(403, "denied: that name is on the deny-list")
        root = self.roots[name]
        real = os.path.realpath(os.path.join(root, *rel))
        if real != root and not real.startswith(root + os.sep):
            raise Refused(403, "denied: resolves outside the root")
        # the deny-list also applies to what a symlink points at (e.g. projects/x -> .../.ssh)
        if denied(os.path.relpath(real, root).split(os.sep) if real != root else []):
            raise Refused(403, "denied: that name is on the deny-list")
        return name, real, rel

    def display(self, name, real):
        root = self.roots[name]
        rel = os.path.relpath(real, root)
        return name if rel == "." else name + "/" + rel.replace(os.sep, "/")

    def roots_info(self):
        return {"roots": [{"name": n} for n in sorted(self.roots)]}

    def list(self, path):
        name, real, _ = self.resolve(path)
        if not os.path.isdir(real):
            raise Refused(400, "not a directory")
        out, hidden = [], 0
        try:
            names = sorted(os.listdir(real), key=str.lower)
        except OSError as e:
            raise Refused(403, "cannot list: " + e.strerror)
        for n in names:
            if denied([n]):
                hidden += 1
                continue
            full = os.path.join(real, n)
            try:
                rp = os.path.realpath(full)
                if not (rp == self.roots[name] or rp.startswith(self.roots[name] + os.sep)) or denied(os.path.relpath(rp, self.roots[name]).split(os.sep)):
                    hidden += 1
                    continue
                isdir = os.path.isdir(rp)
                size = None if isdir else os.path.getsize(rp)
            except OSError:
                continue
            out.append({"name": n + ("/" if isdir else ""), **({} if isdir else {"bytes": size})})
            if len(out) >= MAX_LIST:
                break
        self.log("list", self.display(name, real), len(out))
        return {"path": self.display(name, real), "entries": out, "hidden": hidden, "truncated": len(out) >= MAX_LIST}

    @staticmethod
    def text_of(real, limit_bytes=None):
        """The file's text, or None when it looks binary / isn't UTF-8."""
        with open(real, "rb") as f:
            raw = f.read(limit_bytes) if limit_bytes else f.read()
        if b"\x00" in raw[:8192]:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                return raw[:-3].decode("utf-8") if limit_bytes else None  # a read cut mid-character is still text
            except UnicodeDecodeError:
                return None

    def read(self, path, offset=0, limit=MAX_READ):
        name, real, _ = self.resolve(path)
        if not os.path.isfile(real):
            raise Refused(400, "not a regular file")
        offset = max(0, int(offset or 0))
        limit = max(1, min(int(limit or MAX_READ), MAX_READ))
        size = os.path.getsize(real)
        # read enough bytes to cover offset+limit characters (a character is at most 4 bytes)
        text = self.text_of(real, min(size, (offset + limit) * 4 + 8) if size > 4_000_000 else None)
        if text is None:
            raise Refused(415, "not a text file (binary or not UTF-8)")
        chunk = text[offset:offset + limit]
        more = offset + limit < len(text) or (size > 4_000_000 and len(text) >= (offset + limit))
        self.log("read", self.display(name, real), len(chunk))
        return {"path": self.display(name, real), "offset": offset, "text": chunk, "chars": len(chunk), "more": bool(more),
                **({"next_offset": offset + len(chunk)} if more else {})}

    def search(self, q, path=""):
        q = (q or "")
        if not q.strip():
            raise Refused(400, "give q")
        if len(q) > 200:
            raise Refused(400, "q too long (max 200 characters)")
        low = q.lower()
        match = lambda line: low in line.lower()
        starts = []
        if (path or "").strip("/"):
            name, real, _ = self.resolve(path)
            starts.append((name, real))
        else:
            starts = [(n, r) for n, r in sorted(self.roots.items())]
        hits, scanned, t0, stopped = [], 0, time.time(), ""
        for name, start in starts:
            if os.path.isfile(start):
                walk = [(os.path.dirname(start), [], [os.path.basename(start)])]
            else:
                walk = os.walk(start, followlinks=False)
            for dirpath, dirs, files in walk:
                dirs[:] = sorted(d for d in dirs if not denied([d]))
                for fn in sorted(files):
                    if denied([fn]):
                        continue
                    if time.time() - t0 > SEARCH_SECONDS:
                        stopped = "time limit"
                        break
                    if scanned >= MAX_FILES_SCANNED:
                        stopped = "file limit"
                        break
                    full = os.path.join(dirpath, fn)
                    try:
                        rp = os.path.realpath(full)
                        root = self.roots[name]
                        if not rp.startswith(root + os.sep) or denied(os.path.relpath(rp, root).split(os.sep)):
                            continue
                        if not os.path.isfile(rp) or os.path.getsize(rp) > MAX_SEARCH_FILE:
                            continue
                        text = self.text_of(rp)
                    except OSError:
                        continue
                    scanned += 1
                    if text is None:
                        continue
                    for i, line in enumerate(text.splitlines(), 1):
                        if len(line) > MAX_LINE:
                            line = line[:MAX_LINE]
                        if match(line):
                            hits.append({"path": self.display(name, rp), "line": i, "text": line.strip()})
                            if len(hits) >= MAX_RESULTS:
                                stopped = "result limit"
                                break
                    if stopped:
                        break
                if stopped:
                    break
            if stopped:
                break
        self.log("search", q, len(hits))
        return {"query": q, "matches": hits, "files_scanned": scanned, **({"stopped": stopped} if stopped else {})}


def make_handler(files, nets, quiet=False):
    class H(BaseHTTPRequestHandler):
        server_version = "stickyfiles"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):
            if not quiet:
                sys.stderr.write("%s %s\n" % (self.client_address[0], fmt % a))

        def send(self, status, obj):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def guard(self):
            try:
                ip = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            return ip.is_loopback or any(ip in n for n in nets)

        def do_GET(self):
            if not self.guard():
                return self.send(403, {"error": "forbidden"})
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/roots":
                    return self.send(200, files.roots_info())
                if u.path == "/list":
                    return self.send(200, files.list(q.get("path", "")))
                if u.path == "/read":
                    return self.send(200, files.read(q.get("path", ""), int(q.get("offset") or 0), int(q.get("limit") or MAX_READ)))
                if u.path == "/search":
                    return self.send(200, files.search(q.get("q", ""), q.get("path", "")))
                return self.send(404, {"error": "not found"})
            except Refused as e:
                return self.send(e.status, {"error": e.msg})
            except ValueError:
                return self.send(400, {"error": "bad number in the query"})
            except Exception as e:  # never leak a traceback or a host path
                sys.stderr.write("error: %r\n" % (e,))
                return self.send(500, {"error": "internal error"})

        def _no(self):
            self.send(405, {"error": "read-only service"})
        do_POST = do_PUT = do_DELETE = do_PATCH = _no

    return H


def parse_roots(spec):
    roots = {}
    for item in re.split(r"[,\n]", spec or ""):
        item = item.strip()
        if not item:
            continue
        name, _, d = item.partition("=")
        name, d = name.strip(), d.strip()
        if not name:  # an unused slot in compose.yml (name left empty)
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) or not d:
            raise SystemExit("bad STICKY_FILES_ROOTS entry (want name=/dir): %r" % item)
        roots[name] = d
    return roots


def main():
    ap = argparse.ArgumentParser(description="read-only file service for the local LLM")
    ap.add_argument("--host", default=os.environ.get("FILES_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FILES_PORT", "8788")))
    ap.add_argument("--roots", default=os.environ.get("STICKY_FILES_ROOTS", ""), help="name=/dir,name2=/dir2")
    ap.add_argument("--allow-from", action="append", default=[x for x in re.split(r"[,\s]+", os.environ.get("FILES_ALLOW_FROM", "")) if x],
                    help="client address or CIDR to answer besides loopback (repeatable)")
    a = ap.parse_args()
    roots = parse_roots(a.roots)
    files = Files(roots, log=lambda *x: sys.stderr.write("access %s\n" % " ".join(str(i) for i in x)))
    if not files.roots:
        raise SystemExit("no usable roots (set STICKY_FILES_ROOTS=name=/dir; the directories must exist)")
    nets = [ipaddress.ip_network(x, strict=False) for x in a.allow_from]
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(files, nets))
    srv.daemon_threads = True
    print("stickyfiles on %s:%d, roots: %s" % (a.host, a.port, ", ".join(sorted(files.roots))), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
