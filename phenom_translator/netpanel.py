"""netpanel.py — the operator panel reachable from another computer on the network (`phnt panel --web --network`).

Asked for 2026-12-01: open the panel that runs on the instrument PC from the Mac's browser, with access handed out
through the chat. How it is kept to the person in the chat:

  - HTTPS only, with the certificate in PHNT_HOME/panel/tls (cert.pem, key.pem): a real one if a person put it
    there (e.g. from MIT's IT for the PC's name), otherwise one phnt makes once for this PC's names. Its SHA-256
    fingerprint is given with every code, to check in the browser before trusting it the first time. (A Let's
    Encrypt certificate needs the name proven from the internet or in mit.edu's DNS, and renewing every 90 days:
    not something an installer can do.)
  - A link with a one-time code: made only on request through phnt's MCP tool `panel_access` (the chat, over the
    SSH connection that is already authenticated) or `phnt panel-code` on the PC: https://<pc>:8773/?code=XXXXXXXX,
    8 characters, one use, 5 minutes, 5 tries; only its SHA-256 is stored (PHNT_HOME/panel/pairing.json). Opening
    it gives that browser a session cookie (Secure, HttpOnly, SameSite=Lax: Strict would be dropped on the redirect
    after a link opened from the chat app; until the panel restarts or 12 h) and
    goes on to the plain address, so the code does not stay in the address bar; no login page (Nicola, 2026-12-01):
    without a session, a page says to ask Claude for a new link.
  - Every call needs the session; a POST also needs the header X-Phnt (a form on another site cannot send it); the
    Host must be one of this PC's names or addresses (no DNS rebinding).
  - With a session, the page does all the panel does: the state, the request, STOP, Yes/No.

Nothing listens on the network unless this is started. Windows' firewall must allow the port (once, as an
administrator: `phnt panel --web --network` prints the command).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import ssl
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, config, runner, store

PORT = 8773
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # no 0/O, 1/I/L: read from a chat, typed by hand
CODE_LEN = 8
CODE_TTL_S = 300
CODE_TRIES = 5
SESSION_TTL_S = 12 * 3600


def panel_dir() -> Path:
    return runner.panel_dir()


def tls_dir() -> Path:
    """PHNT_HOME/panel/tls in every mode: the certificate belongs to the PC, not to a simulation (a simulated run keeps
    its other panel files apart, in PHNT_OUT/sim_panel). On a facility PC <facility>\\tls, made by `phnt admin init`
    and read-only for users (a user cannot put in a certificate of their own)."""
    if config.facility_active():
        return config.facility_dir() / "tls"
    return config.home() / "panel" / "tls"


def names() -> dict:
    """This PC's names and addresses (the certificate's names, and the Host values accepted)."""
    fqdn = socket.getfqdn()
    short = socket.gethostname()
    ips = set()
    try:
        ips.update(socket.gethostbyname_ex(short)[2])
    except OSError:
        pass
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(fqdn, None))
    except OSError:
        pass
    hosts = {h.lower() for h in (fqdn, short, "localhost") if h}
    return {"fqdn": fqdn, "hosts": sorted(hosts), "ips": sorted(ips | {"127.0.0.1"})}


def ensure_cert(force: bool = False) -> dict:
    """cert.pem and key.pem in PHNT_HOME/panel/tls (kept if there: a person may put a real certificate); returns
    {cert, key, fingerprint, made}."""
    d = tls_dir()
    cert, key = d / "cert.pem", d / "key.pem"
    made = False
    if force or not (cert.exists() and key.exists()):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        n = names()
        k = ec.generate_private_key(ec.SECP256R1())
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"phnt panel {n['fqdn']}"[:64])])
        alt = [x509.DNSName(h) for h in n["hosts"]]
        for ip in n["ips"]:
            try:
                alt.append(x509.IPAddress(ipaddress.ip_address(ip)))
            except ValueError:
                pass
        now = _dt.datetime.now(_dt.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(subj).issuer_name(subj).public_key(k.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - _dt.timedelta(days=1))
             .not_valid_after(now + _dt.timedelta(days=3650))
             .add_extension(x509.SubjectAlternativeName(alt), critical=False)
             .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .sign(k, hashes.SHA256()))
        try:
            d.mkdir(parents=True, exist_ok=True)
            key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
            cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
        except PermissionError:
            raise RuntimeError(f"this PC has no certificate for the network panel and sessions ({d}), and this "
                               "account may not make one: an admin runs `phnt admin init` once") from None
        made = True
    return {"cert": str(cert), "key": str(key), "fingerprint": fingerprint(cert), "made": made}


def fingerprint(cert_path) -> str:
    """SHA-256 of the certificate (DER), as browsers show it: AB:CD:..."""
    der = ssl.PEM_cert_to_DER_cert(Path(cert_path).read_text(encoding="ascii"))
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


# --------------------------------------------------------------------------------------------- codes

def _pairing_path() -> Path:
    return panel_dir() / "pairing.json"


def new_code() -> str:
    """A one-time code (CODE_LEN characters, CODE_TTL_S, CODE_TRIES tries); only its hash is stored."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
    store.write_json(_pairing_path(), {"hash": hashlib.sha256(code.encode()).hexdigest(),
                                       "expires": time.time() + CODE_TTL_S, "tries": 0})
    return code


def check_code(code: str) -> bool:
    """True once for the right code within its time; a wrong one costs a try; the code ends at its last try."""
    p = _pairing_path()
    d = store.read_json(p)
    if not d.get("hash") or time.time() > float(d.get("expires", 0)) or int(d.get("tries", 0)) >= CODE_TRIES:
        return False
    given = "".join(ch for ch in str(code).upper() if ch.isalnum())
    ok = hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), d["hash"])
    if ok:
        store.write_json(p, {})                     # one use
    else:
        d["tries"] = int(d.get("tries", 0)) + 1
        store.write_json(p, d)
    return ok


def status() -> dict | None:
    """The network panel running on this PC (web.json written at its start), or None."""
    d = store.read_json(panel_dir() / "web.json")
    if not d or not runner.pid_alive(int(d.get("pid") or 0)):
        return None
    return d


def access() -> dict:
    """For the person in the chat: the address, a fresh one-time code, the certificate's fingerprint."""
    st = status()
    if not st:
        return {"ok": False, "error": "the panel is not running for the network on the PC: start it there with "
                "phnt panel --web --network (or Start > phnt > phnt panel (network), or the installer's log-in "
                "option); from the Mac without it: phnt panel --web --ssh USER@PC"}
    code = new_code()
    return {"ok": True, "link": f"{st['url']}?code={code}", "url": st["url"], "code": code,
            "link_valid_s": CODE_TTL_S, "fingerprint": st["fingerprint"], "certificate": st.get("certificate"),
            "note": "open the link once (it works for one browser, within 5 minutes); the first time, the browser warns "
                    "about a certificate it does not know: accept it only if its SHA-256 fingerprint is this one; the "
                    "browser then stays connected until the panel restarts or 12 h"}


def firewall_command(port: int) -> str:
    import sys
    return (f'netsh advfirewall firewall add rule name="phnt panel ({port})" dir=in action=allow protocol=TCP '
            f'localport={port} program="{sys.executable}"')


# --------------------------------------------------------------------------------------------- the server

GONE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>phnt panel</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font:15px/1.45 -apple-system,"Segoe UI",system-ui,sans-serif;max-width:460px;margin:3em auto;padding:0 1em}
</style></head><body><h1>phnt panel</h1><p>__MSG__</p></body></html>"""



class _NetHandler(BaseHTTPRequestHandler):
    server_version = f"phnt-panel/{__version__}"

    def setup(self):
        self.request.settimeout(15)
        self.request.do_handshake()            # here, in this connection's thread (see make_server)
        super().setup()

    def log_message(self, *a):
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            host = host[1:host.find("]")]
        else:
            host = host.rsplit(":", 1)[0]
        return host in self.server.allowed_hosts

    def _session(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "phnt_session":
                exp = self.server.sessions.get(v)
                if exp and exp > time.time():
                    return True
        return False

    def _send(self, code, body: bytes, ctype: str, extra: dict | None = None):
        from . import http_util
        http_util.send(self, code, body, ctype, extra, https=True)

    def _gone(self, msg: str, code: int = 401):
        self._send(code, GONE.replace("__MSG__", msg).encode("utf-8"), "text/html; charset=utf-8")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urlparse(self.path)
        path = url.path
        if path == "/mcp":
            return self._send(405, b"POST /mcp", "text/plain", {"Allow": "POST"})
        code = (parse_qs(url.query).get("code") or [""])[0]
        if path == "/" and code:
            if check_code(code):
                tok = secrets.token_urlsafe(32)
                self.server.sessions[tok] = time.time() + SESSION_TTL_S
                return self._send(303, b"", "text/plain", {
                    "Location": "/", "Set-Cookie": f"phnt_session={tok}; Secure; HttpOnly; SameSite=Lax; Path=/"})
            time.sleep(1.0)                                    # slows guessing; a code also has CODE_TRIES tries
            return self._gone("This link was used already or has expired: ask Claude for panel access again.", 403)
        if not self._session():
            if path == "/":
                return self._gone("Open the panel with the link from the chat: ask Claude for panel access.")
            return self._send(401, b"pair first", "text/plain")
        from . import webpanel
        if path == "/":
            return self._send(200, webpanel.PAGE.replace("__KEY__", "").encode("utf-8"), "text/html; charset=utf-8")
        if path == "/view":
            v = dict(self.server.src.view())
            v["where"] = "this PC, from the network"
            v = webpanel.without_known_picture(v, self.path)
            return self._send(200, json.dumps(v, default=str).encode("utf-8"), "application/json")
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        from . import http_util
        path = urlparse(self.path).path
        if path == "/mcp":
            return self._mcp()
        body, err = http_util.read_json(self, 10000)
        if err:
            return self._send(err[0], err[1].encode(), "text/plain")
        if not self._session():
            return self._send(401, b"pair first", "text/plain")
        if not http_util.post_ok(self):
            return self._send(403, b"missing X-Phnt, or another site's Origin", "text/plain")
        if path == "/stop":
            self.server.src.stop(body.get("request"))
        elif path == "/answer" and body.get("request"):
            self.server.src.answer(body["request"], bool(body.get("yes")))
        else:
            return self._send(400, b"POST /stop or /answer", "text/plain")
        self._send(200, b'{"ok": true}', "application/json")


def _mcp_handler(self):
    """POST /mcp: a session's MCP endpoint (sessions.py); the network panel alone says that no session runs."""
    from . import http_util
    raw, err = http_util.read_body(self, 1024 * 1024)
    if err:
        return self._send(err[0], err[1].encode(), "text/plain")
    m = self.server.mcp
    if m is None:
        body = json.dumps({"jsonrpc": "2.0", "id": None, "error": {
            "code": -32001, "message": "no phnt session runs on this PC: its network panel answered. Start "
                                       "'phnt session' at the Phenom (close the network panel first: they share the "
                                       "port)"}}).encode()
        return self._send(200, body, "application/json")
    try:
        code, extra, body = m.handle_mcp(self.headers, raw)
    except Exception as e:  # noqa: BLE001 - never a stack trace to a client
        code, extra, body = 500, {}, f"{type(e).__name__}: {e}".encode()
    ctype = "application/json" if body and body[:1] == b"{" else "text/plain"
    return self._send(code, body, ctype, extra)


_NetHandler._mcp = _mcp_handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False                # and, on Windows, exclusive: nothing listens beside it

    def server_bind(self):
        from . import http_util
        http_util.exclusive_bind(self)

    def handle_error(self, request, client_address):
        pass                                   # a browser refusing the certificate, a port scan: not worth a trace


def make_server(src, port: int = PORT, bind: str = "0.0.0.0", mcp=None) -> ThreadingHTTPServer:
    tls = ensure_cert()
    try:
        httpd = _Server((bind, port), _NetHandler)
    except OSError as e:
        raise RuntimeError(f"port {port} {port_in_use(port)} ({e})") from e
    httpd.daemon_threads = True
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(tls["cert"], tls["key"])
    # the handshake in the handler's thread, not in accept(): a slow client does not hold up the others
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
    n = names()
    httpd.src = src
    httpd.mcp = mcp
    httpd.sessions = {}
    httpd.allowed_hosts = set(n["hosts"]) | set(n["ips"]) | {"127.0.0.1", "::1"}
    httpd.port = httpd.server_address[1]
    httpd.url = f"https://{n['fqdn']}:{httpd.port}/"
    httpd.tls = tls
    store.write_json(panel_dir() / "web.json", {
        "url": httpd.url, "port": httpd.port, "fingerprint": tls["fingerprint"], "pid": os.getpid(),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"), "certificate": tls["cert"]})
    return httpd


def port_in_use(port: int) -> str:
    """Who holds the port: phnt's network panel (by its web.json) or another program."""
    d = store.read_json(panel_dir() / "web.json")
    if d.get("port") == port and d.get("pid"):
        from .runner import pid_alive
        if pid_alive(int(d["pid"])):
            return f"is in use by the phnt network panel (pid {d['pid']}): close it first"
    return "is in use by another program"


def clear_status():
    try:
        d = store.read_json(panel_dir() / "web.json")
        if d.get("pid") == os.getpid():
            (panel_dir() / "web.json").unlink()
    except OSError:
        pass
