"""http_util.py — one base for phnt's web servers (the local panel, the network panel, the admin page; the session's
/mcp from step 2), so that they cannot drift apart (ls6t's audit, 2026-12-03, found its three had: a negative
Content-Length read without limit in all three, an over-long body truncated and the rest read as the next request,
the local panel without the custom header and a Content-Security-Policy).

  send(h, code, body, ctype)     the response with the common headers (no caching, nosniff, no framing, no referrer,
                                 a CSP; HSTS on HTTPS)
  read_json(h, limit)            the body as a JSON object, or (None, code, why): 400 for a missing, negative or not
                                 numeric Content-Length or a body that is not a JSON object, 413 over the limit (and
                                 the connection closed, so that nothing left of it is read as a request)
  local_ok(h, key)               a page on 127.0.0.1: the Host is a loopback name (no DNS rebinding) and the key
                                 matches (?k= or the X-Phnt-Key header)
  post_ok(h)                     a POST from the page itself: the header X-Phnt: 1 and, when the browser sends one,
                                 an Origin on the same host (a form on another site can send neither)
"""
from __future__ import annotations

import hmac
import json
import socket
from urllib.parse import parse_qs, urlparse

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
LOOPBACK = ("127.0.0.1", "localhost", "::1")
BODY_MAX = 64 * 1024


def send(h, code: int, body: bytes, ctype: str, extra: dict | None = None, https: bool = False):
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Referrer-Policy", "no-referrer")
    h.send_header("Content-Security-Policy", CSP)
    if https:
        h.send_header("Strict-Transport-Security", "max-age=86400")
    for k, v in (extra or {}).items():
        h.send_header(k, v)
    h.end_headers()
    if body:
        h.wfile.write(body)


def send_json(h, code: int, obj, https: bool = False, extra: dict | None = None):
    send(h, code, json.dumps(obj, default=str).encode("utf-8"), "application/json", extra, https)


def read_body(h, limit: int = BODY_MAX):
    """(bytes, None) or (None, (code, why))."""
    raw = h.headers.get("Content-Length")
    if raw is None:
        return b"", None
    try:
        n = int(raw)
    except ValueError:
        return None, (400, "Content-Length is not a number")
    if n < 0:
        h.close_connection = True
        return None, (400, "a negative Content-Length")
    if n > limit:
        h.close_connection = True               # the rest is never read as a next request
        return None, (413, f"the body is over {limit} bytes")
    return (h.rfile.read(n) if n else b""), None


def read_json(h, limit: int = BODY_MAX):
    """(object, None) or (None, (code, why)): the body must be one JSON object (an empty body reads as {})."""
    raw, err = read_body(h, limit)
    if err:
        return None, err
    if not raw:
        return {}, None
    try:
        obj = json.loads(raw)
    except ValueError:
        return None, (400, "the body is not JSON")
    if not isinstance(obj, dict):
        return None, (400, "the body is not a JSON object")
    return obj, None


def host_of(h) -> str:
    host = (h.headers.get("Host") or "").strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")]
    return host.rsplit(":", 1)[0]


def local_ok(h, key: str) -> bool:
    if host_of(h) not in LOOPBACK:
        return False
    got = (parse_qs(urlparse(h.path).query).get("k") or [""])[0] or h.headers.get("X-Phnt-Key") or ""
    return bool(key) and hmac.compare_digest(got, key)


def post_ok(h) -> bool:
    if h.headers.get("X-Phnt") != "1":
        return False
    origin = h.headers.get("Origin")
    if origin:
        o = urlparse(origin)
        if (o.hostname or "").lower() != host_of(h):
            return False
    return True


def exclusive_bind(server):
    """Bind so that no other program can listen on the same port beside this one (Windows' SO_REUSEADDR would let
    it: in ls6t a panel started at login took a session's pairing calls). Call from server_bind()."""
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    server.socket.bind(server.server_address)
    server.server_address = server.socket.getsockname()
