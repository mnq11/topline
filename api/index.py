"""Vercel entry point: a WSGI adapter around the regular Topline request handler.

Vercel runs short-lived serverless functions, not a long-running server, and its disk is read-only
except /tmp, which is wiped when an instance is recycled.  So this deployment keeps the SQLite file
in /tmp and rebuilds it (schema + catalogue [+ demo data]) on a cold start.  That is fine for a
preview or demo; it is NOT durable storage - see docs/VERCEL.md before using it for real orders.
"""
import io
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

os.environ.setdefault("TOPLINE_DB", "/tmp/topline.db")
os.environ.setdefault("TOPLINE_TRUST_PROXY", "1")
os.environ.setdefault("TOPLINE_QUIET", "1")
os.environ.setdefault("TOPLINE_BACKUP_DIR", "/tmp/backups")
if os.environ.get("TOPLINE_DEMO") == "1":              # preview: demo accounts, no dev tools
    os.environ.setdefault("TOPLINE_DEV", "0")
    os.environ.setdefault("TOPLINE_STATELESS_SESSIONS", "1")   # each serverless instance has its own DB: sessions must not live in it
else:                                                  # real mode: secure cookies, admin from env vars
    os.environ.setdefault("TOPLINE_PRODUCTION", "1")

import app as topline  # noqa: E402

_ready = False
_init_error = None
_lock = threading.Lock()


def _wipe_db():
    base = os.environ["TOPLINE_DB"]
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.remove(base + suffix)
        except OSError:
            pass


def _init():
    """Build the database once per instance.  Vercel may run several requests at the same time in one
    instance, so this is serialised; a half-built file from an earlier failure is thrown away and rebuilt."""
    global _ready, _init_error
    if _ready:
        return
    with _lock:
        if _ready:
            return
        _init_error = None
        for attempt in (1, 2):
            try:
                topline.init_db()
                _ready = True
                return
            except SystemExit as e:                    # production_checks() refused to start: retrying cannot help
                _init_error = "Topline refused to start (exit %s). Check the environment variables in docs/VERCEL.md." % e.code
                return
            except Exception as e:                     # noqa: BLE001
                _init_error = "Topline failed to start: %s" % e
                _wipe_db()                             # /tmp holds only rebuildable demo data


class _Sock:
    """The minimum of a socket that BaseHTTPRequestHandler needs."""

    def __init__(self, raw):
        self.raw, self.out = raw, io.BytesIO()

    def makefile(self, mode, *_a, **_k):
        return io.BytesIO(self.raw) if "r" in mode else self.out

    def sendall(self, b):
        self.out.write(b)

    def close(self):
        pass


def _call_handler(environ):
    body = environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0) or 0)
    path = environ.get("RAW_URI") or (environ.get("PATH_INFO", "/") + ("?" + environ["QUERY_STRING"] if environ.get("QUERY_STRING") else ""))
    lines = ["%s %s HTTP/1.0" % (environ["REQUEST_METHOD"], path)]
    for k, v in environ.items():
        if k.startswith("HTTP_"):
            lines.append("%s: %s" % (k[5:].replace("_", "-").title(), v))
    if environ.get("CONTENT_TYPE"):
        lines.append("Content-Type: " + environ["CONTENT_TYPE"])
    lines.append("Content-Length: %d" % len(body))
    raw = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body
    sock = _Sock(raw)
    topline.Handler(sock, (environ.get("REMOTE_ADDR") or "0.0.0.0", 0), None)
    return sock.out.getvalue()


def app(environ, start_response):
    _init()
    if _init_error:
        msg = _init_error.encode("utf8")
        start_response("503 Service Unavailable", [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(msg)))])
        return [msg]
    out = _call_handler(environ)
    head, _, payload = out.partition(b"\r\n\r\n")
    status_line, *hdrs = head.decode("latin-1").split("\r\n")
    status = status_line.split(" ", 1)[1]
    headers = [tuple(h.split(": ", 1)) for h in hdrs if ": " in h and not h.lower().startswith(("connection", "transfer-encoding"))]
    start_response(status, headers)
    return [payload]
