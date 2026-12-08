"""sessions.py — a facility user's session at the XL: `phnt session` (phase 2c, step 2).

The person logs in at the PC with their own Windows account and starts *phnt session*. The session window shows one
line to type into the chat on their own computer:

    sem-pc.mit.edu:8773 K7QM-3XRA 9591-194B-40A5-66F9

the PC's address, a one-time code (8 characters, 5 minutes, 5 tries, New code for another) and the first 16 hex digits
of the certificate's SHA-256. The client on their computer (step 3) checks the certificate against those digits
before it sends anything, sends the code, and gets a token for every later call. The session serves MCP over
Streamable HTTP (JSON responses) at https://<pc>:8773/mcp on the network panel's server, port and certificate (the
panel and /mcp: one port, one firewall rule), with the user-mode tools; the runner it starts is this account's.

  One session on the PC at a time, and none while another account's request holds the XL.
  The token: only its hash is kept; a new pairing replaces it (one chat at a time); the end revokes it.
  The longest session: the policy's (4 h by default, at least 12 h for an admin). A running request holds the session
    open; when it ends, 30 minutes to fetch its results.
  Without unsupervised runs, a request must end within the session (refused at the start otherwise).
  Ending the session does not stop a running measurement (Nicola, 2026-12-03, as ls6t): it runs on to its end and its
    results say so (session_ended_during_run); the admin page's End this session can also stop it. After the end the
    port answers every call for a few seconds with the reason (a definite 401, not a timeout: ls6t's T9.64).
  The admin page ends a session through session_end.json, a file of its own that only the session reads (never two
    processes read-modify-writing one file: ls6t lost end requests written into session.json).
  On a facility PC the session writes one file, live\\session.json, and deletes none: it is rewritten at the end
    with how the session ended, and the next session keeps that as "previous" (2026.12.03.13: live\\ is the only
    folder of the facility folder users may change).
  Usage: a line per session in usage/<account>.jsonl.

Built from ls6t's sessions.py as its USER_MODE_FOR_PHNT.md describes it, with its field fixes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import json
import os
import secrets
import socket
import threading
import time
import typing

from . import __version__, api, config, facility, netpanel, profile, runner, store

DEFAULT_SESSION_H = 4.0
ADMIN_SESSION_H = 12.0
GRACE_S = 30 * 60.0
CODE_TTL_S = 300.0
MAX_WRONG = 5
TOOL_WAIT_S = 40.0          # every tool answers within this (MCP clients give up after about 60 s): then study_status
END_ANSWER_S = 8.0          # after the end, every call is answered with the reason this long before the port closes
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
WRITE_EVERY_S = 10.0

ACTIVE = None               # the Session running in this process (api checks a request against its end)


class Refused(Exception):
    pass


def session_path():
    """The one file a session writes (in live\\, the folder users may change). Never deleted: at its end it says how
    it ended ("ended"), and the next session keeps that under "previous" for a request still running."""
    return config.live_dir() / "session.json"


def end_path():
    """The admin page's request to end the session: in the facility folder itself, where only admins write (a user
    cannot end another's session), read by the session (its pid and time say which session it is for, so one left
    behind is never taken for a new session's)."""
    return config.facility_dir() / "session_end.json"


def _hm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def current() -> dict | None:
    """The session running on this PC (session.json, its process alive), or None. A session left behind by a process
    that is gone (a log-off) is cleared with its usage line."""
    if not config.facility_active():
        return None
    d = store.read_json(session_path())
    if not d or d.get("ended"):
        return None
    if runner.pid_alive(int(d.get("pid") or 0)):
        return d
    how, t = "ended without closing (a log-off, or its process was ended)", time.time()
    _usage(d, how, t)
    store.write_json(session_path(), {**d, "ended": how, "ended_at": t, "paired": False, "request": None})
    return None


def _same(rec: dict, started_at, sid) -> bool:
    """rec is that session: by its id (2026.12.03.18: two sessions started within a millisecond, as on a fast CI
    runner, were taken for one by their start times), or by its start time for a request of an older version."""
    if not rec:
        return False
    if sid or rec.get("id"):
        return bool(sid) and rec.get("id") == sid
    return abs(float(rec.get("started_at") or 0) - float(started_at or 0)) < 1e-3


def ended_info(started_at, sid: str | None = None) -> dict | None:
    """How the session (its id, or for an older request its start time) ended, from session.json (it, or the next
    one's "previous"); None while it runs. {} when it is no longer recorded (more than one session since)."""
    d = store.read_json(session_path())
    for rec in (d, d.get("previous") or {}):
        if _same(rec, started_at, sid):
            if rec.get("ended"):
                return {"how": rec["ended"], "ended_at": rec.get("ended_at")}
            return None if runner.pid_alive(int(rec.get("pid") or 0)) else {"how": "ended without closing"}
    return {}


def _usage(d: dict, outcome: str, end_t: float):
    start, end = _iso(d.get("started_at") or end_t), _iso(end_t)
    facility.record_usage({"type": "session", "user": d.get("user"), "start": start, "end": end,
                           "minutes": round((end_t - (d.get("started_at") or end_t)) / 60.0, 2),
                           "requests": d.get("requests", 0), "beam_on_s": _beam_on(d.get("user"), start, end),
                           "outcome": outcome})


def _beam_on(user, start: str, end: str):
    """The beam-on time of the session's requests (their usage lines, started within it), or None if none says."""
    try:
        rows = [r for r in facility.read_usage(start[:10], end[:10], user)
                if r.get("type") == "request" and start <= str(r.get("start") or "") <= end]
    except Exception:  # noqa: BLE001 - a record only
        return None
    vals = [float(r["beam_on_s"]) for r in rows if isinstance(r.get("beam_on_s"), (int, float))]
    return round(sum(vals), 1) if vals else None


def other_holder(user: str) -> dict | None:
    h = runner.lock_holder()
    if h and h.get("user") and facility.norm(h["user"]) != facility.norm(user):
        return h
    return None


def line_host(override: str | None = None) -> str:
    """The PC's name for the line: its full name when it has a domain, else its LAN address."""
    if override:
        return override
    fq = socket.getfqdn()
    if "." in fq and not fq.endswith(".local") and fq != "localhost":
        return fq
    for ip in netpanel.names()["ips"]:
        if not ip.startswith("127.") and ":" not in ip:
            return ip
    return fq


def fingerprint16(fp: str) -> str:
    h = fp.replace(":", "").upper()[:16]
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


REACH_NOTE = ("phnt cannot reach the Phenom from this Windows account. The Phenom software may be open in another "
              "account (switch to it and close the Phenom software there, or log that account off), or PyPhenom's "
              "license may be installed for one account only: ask the instrument's admin. The session stays open; "
              "requests fail until this is fixed")


def reach_check() -> dict:
    """Can this account's phnt read the Phenom? (U-row, 2026-12-04: the Phenom software left open in another
    account, or a PyPhenom license per account, would otherwise show only at the first request.) A plain read."""
    try:
        r = api.instrument("status")
    except Exception as e:  # noqa: BLE001
        r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    when = time.strftime("%H:%M")
    if r.get("ok"):
        return {"ok": True, "checked": when, "instrument_mode": r.get("instrument_mode")}
    return {"ok": False, "checked": when, "error": r.get("error"), "note": REACH_NOTE}


def norm_code(code) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


class Session:
    def __init__(self, port: int = netpanel.PORT, network_host: str | None = None, src=None, serve: bool = True):
        acc = facility.access()
        if not acc["facility"]:
            raise Refused("this PC has no facility folder: an admin makes it with `phnt admin init`")
        self.user, self.mode = acc["user"], acc["mode"]
        prof = profile.load()
        pol, why = facility.load_policy(prof)
        if pol is None:
            raise Refused(f"the facility policy: {'; '.join(why)}: {facility.ASK}")
        eff = facility.effective(pol, self.user, prof)
        if self.mode == "user" and not eff.get("allowed"):
            raise Refused(f"the account {self.user} is not allowed to run the Phenom through phnt: {facility.ASK}")
        cur = current()
        if cur:
            raise Refused(f"{cur.get('display') or cur.get('user')} has the Phenom (a session since "
                          f"{_hm(cur['started_at'])}, until {cur.get('until')}"
                          + (f"; contact {cur['contact']}" if cur.get("contact") else "")
                          + f"): ask them, or the instrument's admin")
        h = other_holder(self.user)
        if h:
            raise Refused(f"{h['user']}'s request is running on the Phenom (since {h.get('since')}): wait for it to "
                          f"end, or ask them or the instrument's admin")
        hours = float(eff.get("session_hours_max") or DEFAULT_SESSION_H)
        if self.mode == "admin":
            hours = max(hours, ADMIN_SESSION_H)
        self.hours = hours
        self.unsupervised = self.mode == "admin" or bool(eff.get("unsupervised"))
        self.contact = (eff.get("email") or "") if self.mode == "user" else ""
        self.display = eff.get("name") or self.user
        self.id = secrets.token_hex(8)
        self.started = time.time()
        self.expires = self.started + hours * 3600.0
        self.grace_until = None
        self.requests = 0
        self.request = None
        self.token_hash = None
        self.paired_at = None
        self.ended = None
        self.ended_at = None
        self.lock = threading.Lock()
        self._code = None
        self._code_hash = None
        self._code_exp = 0.0
        self._wrong = 0
        self._code_used = False
        self._last_write = 0.0
        self.network_host = network_host
        self.port = port
        old = store.read_json(session_path())
        self.previous = ({k: old.get(k) for k in ("id", "user", "started_at", "ended", "ended_at", "pid")}
                         if old.get("started_at") else None)
        self.server = None
        if serve:
            self.server = netpanel.make_server(src or _NoPanel(), port, mcp=self)
            self.port = self.server.port
            self.fingerprint = self.server.tls["fingerprint"]
        else:
            self.fingerprint = netpanel.ensure_cert()["fingerprint"]
        self.reach = None                        # the start check, in the background (a first read can take seconds)
        self.new_code()
        global ACTIVE
        ACTIVE = self
        self.write()
        threading.Thread(target=self._check_reach, daemon=True).start()

    def _check_reach(self):
        self.reach = reach_check()
        if not self.ended:
            self.write()

    # ---- the line and the code --------------------------------------------------------------------------------------
    def new_code(self) -> str:
        with self.lock:
            self._code = "".join(secrets.choice(netpanel.CODE_ALPHABET) for _ in range(8))
            self._code_hash = hashlib.sha256(self._code.encode()).hexdigest()
            self._code_exp = time.time() + CODE_TTL_S
            self._wrong = 0
            self._code_used = False
            return self._code

    def code_state(self) -> dict:
        left = max(0.0, self._code_exp - time.time())
        live = bool(self._code) and not self._code_used and left > 0 and self._wrong < MAX_WRONG
        return {"live": live, "left_s": round(left) if live else 0}

    def line(self) -> str:
        host = line_host(self.network_host)
        addr = host if self.port == 443 else f"{host}:{self.port}"
        c = self._code or "--------"
        return f"{addr} {c[:4]}-{c[4:]} {fingerprint16(self.fingerprint)}"

    def until_text(self) -> str:
        if self.grace_until:
            return f"{_hm(self.grace_until)} (your request ended; time to fetch its results)"
        return _hm(self.expires)

    # ---- pairing and the token --------------------------------------------------------------------------------------
    def pair(self, code) -> dict:
        given = norm_code(code)
        bad = None
        with self.lock:
            if self.ended:
                raise Refused(f"the session has ended ({self.ended})")
            if self._code_used:
                bad = "this code was used already: press New code in the session window for another chat"
            elif not self._code or time.time() > self._code_exp:
                bad = "the code has expired (5 minutes): press New code in the session window"
            elif self._wrong >= MAX_WRONG:
                bad = "too many wrong codes: press New code in the session window"
            elif not hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), self._code_hash):
                self._wrong += 1
                left = MAX_WRONG - self._wrong
                bad = (f"wrong code ({left} tries left for it): give the line exactly as the session window shows it"
                       if left else "too many wrong codes: press New code in the session window")
            else:
                self._code_used = True
                tok = secrets.token_urlsafe(32)
                self.token_hash = hashlib.sha256(tok.encode()).hexdigest()     # only its hash is kept
                self.paired_at = time.time()
        if bad:
            time.sleep(0.5 + secrets.randbelow(500) / 1000.0)    # slows guessing; outside the lock
            raise Refused(bad)
        self.write()
        out = {"ok": True, "token": tok, "instrument_name": profile.instrument_name(), "user": self.user,
               "mode": self.mode,
               "until": _hm(self.expires), "unsupervised": self.unsupervised,
               "next": "call study_format (the kinds and limits for this account), then work as usual"}
        if self.reach and not self.reach.get("ok"):
            out["instrument"] = f"{REACH_NOTE} ({self.reach.get('error')})"
            out["next"] = "tell the person this first: " + out["next"]
        try:                                    # this account's requests a log-off (or a restart) cut short
            cut = [r for r in api.jobs(10)["requests"] if r.get("state") == "interrupted"]
        except Exception:  # noqa: BLE001
            cut = []
        if cut:
            out["interrupted"] = [{"request": r["request"], "created": r["created"], "studies": r["studies"]}
                                  for r in cut]
            out["next"] += ("; tell the person that these requests were cut short (study_status shows which studies "
                            "are done)")
        return out

    def token_ok(self, tok: str | None) -> bool:
        if not tok or not self.token_hash or self.ended:
            return False
        return hmac.compare_digest(hashlib.sha256(tok.encode()).hexdigest(), self.token_hash)

    # ---- the session's own state ------------------------------------------------------------------------------------
    def own_running(self) -> dict | None:
        h = runner.lock_holder()
        if h and facility.norm(h.get("user")) == facility.norm(self.user):
            return h
        return None

    def to_dict(self) -> dict:
        return {"id": self.id, "user": self.user, "display": self.display, "mode": self.mode, "pid": os.getpid(),
                "host": socket.gethostname(), "started": _iso(self.started), "started_at": self.started,
                "expires": _iso(self.expires), "expires_at": self.expires, "until": self.until_text(),
                "paired": bool(self.token_hash), "paired_at": _iso(self.paired_at) if self.paired_at else None,
                "request": self.request, "requests": self.requests, "unsupervised": self.unsupervised,
                "contact": self.contact, "port": self.port, "line_host": line_host(self.network_host),
                "fingerprint": self.fingerprint, "version": __version__, "ended": self.ended,
                "instrument_reached": getattr(self, "reach", None),
                "ended_at": self.ended_at, "previous": self.previous}

    def write(self):
        self._last_write = time.time()
        store.write_json(session_path(), self.to_dict())

    def note_request(self, request: str):
        self.requests += 1
        self.request = request
        self.write()

    def check_request(self, estimate_min: float) -> str | None:
        """Without unsupervised runs a request must end within the session: the reason it cannot, or None."""
        if self.unsupervised:
            return None
        left = (self.expires - time.time()) / 60.0
        if estimate_min > left:
            return (f"the request takes about {estimate_min:g} min and the session ends in {max(left, 0):.0f} min "
                    f"({_hm(self.expires)}); {self.user} is not allowed unsupervised runs: shorten it, or "
                    f"{facility.ASK}")
        return None

    def tick(self) -> str | None:
        """Once a second: the admin's end, the longest session (held by a running request, then a grace), and
        session.json kept fresh. Returns the reason when it ends."""
        if self.ended:
            return self.ended
        e = store.read_json(end_path())
        if e and int(e.get("pid") or 0) == os.getpid() and float(e.get("time") or 0) >= self.started - 1:
            return self.end(f"ended by the admin {e.get('by')}", stop_request=bool(e.get("stop_request")),
                            by=f"the admin {e.get('by')}")
        now = time.time()
        if now >= self.expires:
            if self.own_running():
                self._held = True                   # held open by the running request
                self.grace_until = None
            else:
                if self.grace_until is None:        # its request ended after the longest time: 30 min to fetch
                    self.grace_until = (now + GRACE_S) if getattr(self, "_held", False) else now
                    self._held = False
                    self.write()
                if now >= self.grace_until:
                    return self.end("the longest session for this account ended")
        if now - self._last_write >= WRITE_EVERY_S:
            self.write()
        return None

    def end(self, reason: str, stop_request: bool = False, by: str = "the session") -> str:
        """Revoke the token and the code, write the usage line, and leave session.json to the next session. A running
        request runs on (unless stop_request: the admin page's box)."""
        with self.lock:
            if self.ended:
                return self.ended
            self.ended, self.ended_at = reason, time.time()
            self.token_hash = None
            self._code = None
        if stop_request:
            h = self.own_running()
            if h:
                api.cancel(h.get("request"), by=f"{by} (the session ended)")
        d = self.to_dict()
        _usage(d, reason, self.ended_at)
        if store.read_json(session_path()).get("pid") in (os.getpid(), None):
            store.write_json(session_path(), {**d, "paired": False})       # kept, saying how it ended
        global ACTIVE
        if ACTIVE is self:
            ACTIVE = None
        return reason

    def close(self, wait: bool = True):
        """After the end: keep answering with the reason for END_ANSWER_S, then close the port."""
        if not self.ended:
            self.end("ended at the Phenom")
        if self.server:
            if wait:
                time.sleep(END_ANSWER_S)
            self.server.shutdown()
            self.server.server_close()
            netpanel.clear_status()

    # ---- /mcp ---------------------------------------------------------------------------------------------------------
    def handle_mcp(self, headers, raw: bytes) -> tuple:
        """(status, extra headers, body) for one POST /mcp (the server checked the Host)."""
        origin = headers.get("Origin")
        host = (headers.get("Host") or "").strip()
        if origin and origin.rstrip("/").lower() != f"https://{host}".lower():
            return 403, {}, b"another site's Origin"
        if not (headers.get("Content-Type") or "").lower().startswith("application/json"):
            return 415, {}, b"Content-Type: application/json"
        try:
            msg = json.loads(raw or b"")
        except ValueError:
            return 400, {}, b"not JSON"
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return 400, {}, b"one JSON-RPC 2.0 request"
        if "id" not in msg:
            return 202, {}, b""
        mid = msg["id"]
        auth = headers.get("Authorization") or ""
        tok = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        if tok is not None and not self.token_ok(tok):
            why = self.ended or ("another chat paired with this session since" if self.token_hash else
                                 "this session has no chat paired")
            body = _err(mid, -32001, f"this session token is not valid any more ({why}): pair again with a new line "
                                     "from the session window")
            return 401, {"WWW-Authenticate": 'Bearer realm="phnt"'}, body
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return 200, {}, _err(mid, -32602, "params: an object")
        m = msg["method"]
        if m == "initialize":
            pv = params.get("protocolVersion")
            res = {"protocolVersion": pv if pv in PROTOCOLS else "2025-06-18",
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "phnt-session", "title": f"phnt: {profile.instrument_name()}",
                                  "version": __version__},
                   "instructions": INSTRUCTIONS}
            return 200, {"Mcp-Session-Id": secrets.token_hex(8)}, _ok(mid, res)
        if m == "ping":
            return 200, {}, _ok(mid, {})
        if m == "tools/list":
            return 200, {}, _ok(mid, {"tools": tool_list()})
        if m == "tools/call":
            name = params.get("name")
            args = params.get("arguments")
            if args is None:
                args = {}
            if not isinstance(args, dict):
                return 200, {}, _err(mid, -32602, "arguments: an object")
            if self.ended:
                return 200, {}, _ok(mid, _text(f"the session has ended ({self.ended}): start a new session at "
                                               "the Phenom and pair again", error=True))
            if name not in OPEN and not self.token_ok(tok):
                return 200, {}, _ok(mid, _text("pair first: start 'phnt session' on the Phenom PC (Start > phnt > "
                                               "phnt session) and give me the line it shows (address, code, "
                                               "fingerprint)", error=True))
            return 200, {}, _ok(mid, self.call(name, args))
        return 200, {}, _err(mid, -32601, f"no method {m!r}")

    def call(self, name, args: dict) -> dict:
        fn = TOOLS.get(name)
        if fn is None:
            return _text(f"no tool {name!r}", error=True)
        sig = inspect.signature(fn)
        unknown = [k for k in args if k not in sig.parameters or k == "self"]
        if unknown:
            return _text(f"{name}: unknown arguments {', '.join(unknown)} (allowed: "
                         f"{', '.join(p for p in sig.parameters if p != 'sess')})", error=True)
        try:
            out = fn(self, **args)
        except Refused as e:
            return _text(str(e), error=True)
        except Exception as e:  # noqa: BLE001 - a sentence, never a stack trace
            return _text(f"{type(e).__name__}: {e}", error=True)
        if isinstance(out, dict) and "_image" in out:
            content = [{"type": "image", "data": base64.b64encode(out["_image"]).decode(), "mimeType": "image/png"}]
            if out.get("text"):
                content.append({"type": "text", "text": out["text"]})
            return {"content": content}
        return _text(json.dumps(out, default=str), error=isinstance(out, dict) and out.get("ok") is False)


class _NoPanel:
    """A session without the browser panel's reader (tests, --no-window without a panel)."""
    where = "this PC"

    def view(self):
        from . import panel
        return {"rows": [], "warnings": [], "when": "", "request": panel.request_view(panel.current_request()),
                "mode": config.mode(), "version": __version__}

    def stop(self, request):
        from . import panel
        panel.stop(request)

    def answer(self, request, yes):
        from . import panel
        panel.answer(request, yes)


def _ok(mid, result) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}, default=str).encode("utf-8")


def _err(mid, code: int, message: str) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}).encode("utf-8")


def _text(t: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": t}], **({"isError": True} if error else {})}


# ---- the session's tools (thin wrappers on api; every one answers within TOOL_WAIT_S) ----------------------------------
def _t_pair(sess, code: str) -> dict:
    """Pair this chat with the session: the code from the line the session window shows (the client checks the
    certificate against the line's fingerprint before it sends this)."""
    return sess.pair(code)


def _t_study_format(sess) -> dict:
    """The study template for this account: its kinds, blocks, units, ranges and caps; status.facility says whom
    phnt acts for."""
    return api.study_format()


def _t_validate_studies(sess, studies: dict) -> dict:
    """Check {name: study} against this account's caps without running: each error says the fix."""
    return api.validate(studies)


def _t_run_studies(sess, studies: dict, survey: str = "") -> dict:
    """Validate and start {name: study} (with survey: inside the active survey of this account). Returns at once with
    the request; follow it with study_status. The runner asks the operator first (awaiting_confirmation)."""
    return api.run_studies(studies, survey or None)


def _t_study_status(sess, request: str = "", wait_s: float = 0) -> dict:
    """A request's state and results (this account's own; the newest when none is given). wait_s (up to 40): wait
    until it is final or asks a question."""
    return api.study_status(request or None, min(float(wait_s or 0), TOOL_WAIT_S))


def _t_confirm(sess, request: str, answer: str) -> dict:
    """The person's own answer (yes or no) to the request's question, as they gave it in the chat. Never answer for
    them."""
    return api.confirm(request, answer, by="chat (session)")


def _t_cancel(sess, request: str = "") -> dict:
    """STOP a request of this account (the newest when none is given)."""
    return api.cancel(request or None, by="chat (session)")


def _t_jobs(sess) -> dict:
    """This account's latest requests, and whether the instrument is busy."""
    return api.jobs()


def _t_instrument(sess) -> dict:
    """The instrument now, read only: mode, door, holder, stage, kV, spot, WD, field, SED, vacuum, health; with a
    summary (can_image) and warnings."""
    return api.instrument("status")


def _t_get_image(sess, request: str, name: str) -> dict:
    """A study's image (its preview PNG) of this account's request, with where it lies on the stage: to go to a point
    on it, a move study with image "<request>/<name>" and at [fx, fy] (fractions of its width and height)."""
    return {"_image": api.image_png(request, name), "text": api.image_where(request, name)}


def _t_overlay(sess, target: str, elements: str = "", colors: dict = None, opacity: float = 0.0, cells: str = "",
               relief: str = "") -> dict:
    """An eds_grid's overlays and 3D page drawn again from its saved maps (this account's request), other choices;
    no instrument. target "<request>/<study>"; elements up to four, comma separated; colors {element: "#rrggbb"};
    opacity 0.05-1; cells blocks or smooth; relief brightness or topography."""
    return api.overlay(target, elements, colors or None, opacity or None, cells, relief)


def _t_element_colors(sess, colors: dict = None, reset: str = "") -> dict:
    """The colour each element gets in this account's overlays and 3D pages: the defaults with the person's own.
    colors {element: "#rrggbb" or a name} when the person asks; reset "O,N" or "all"; neither: the table."""
    return api.element_colors(colors or None, reset or None)


def _t_panel_access(sess) -> dict:
    """Only when the person asks to open the operator panel in their own browser: a one-time link (5 minutes, one
    use) and the certificate's fingerprint. Give both to the person; never open the link yourself."""
    return netpanel.access()


def _t_holder_map(sess) -> dict:
    """The holder's sockets as a person recorded them (codes, centres, stub sizes)."""
    return api.holder_map()


def _t_survey_format(sess) -> dict:
    """The survey format (the stubs in a holder, approved once), the workflow and an example."""
    return api.survey_format()


def _t_validate_survey(sess, survey: dict) -> dict:
    """Check a survey and its time estimate per stub."""
    return api.validate_survey(survey)


def _t_start_survey(sess, survey: dict) -> dict:
    """Ask the operator once for a whole survey (study_status on the request it returns, confirm with the person's
    own answer)."""
    return api.start_survey(survey)


def _t_survey_status(sess) -> dict:
    """The active survey: per stub the studies done, the time used and left."""
    return api.survey_status()


def _t_end_survey(sess) -> dict:
    """End this account's active survey: what was found at its start is put back."""
    return api.end_survey()


TOOLS = {n[3:]: f for n, f in sorted(globals().items()) if n.startswith("_t_") and callable(f)}
OPEN = ("pair", "study_format")
_JSON = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array"}


def tool_list() -> list:
    """Every session tool, from its function's signature and docstring (the client ships a copy: keep them equal)."""
    out = []
    for name, fn in TOOLS.items():
        hints = typing.get_type_hints(fn)
        props, req = {}, []
        for p in list(inspect.signature(fn).parameters.values())[1:]:
            props[p.name] = {"type": _JSON.get(hints.get(p.name, str), "string")}
            if p.default is inspect.Parameter.empty:
                req.append(p.name)
        out.append({"name": name, "description": " ".join((fn.__doc__ or "").split()),
                    "inputSchema": {"type": "object", "properties": props, "required": req,
                                    "additionalProperties": False}})
    return out


INSTRUCTIONS = """phnt session: a Thermo Phenom SEM (its name: pair's instrument_name) at a shared facility, through a session the person started at
the microscope with their own account. Pairing: call pair only with the line the person gives you from the session
window (address, code, fingerprint); never guess, reuse or invent a code. Then study_format once (this account's
kinds and caps), instrument, validate_studies, run_studies, study_status until final, get_image to look. A refusal
that names the facility's policy or ends "ask the instrument's admin": tell the person to ask the instrument's admin,
never try to get round it. When study_status says awaiting_confirmation, show its question to the person word for
word and call confirm only with their own answer. STOP: cancel. Only this account's requests are reachable.
panel_access only when the person asks, and never open the link yourself. Read warnings and checks before numbers.
Every tool answers within 40 s; poll study_status with wait_s rather than often (each call costs tokens). A running
request goes on after the session ends; a new session and jobs / study_status reach it."""


def run_console(port: int = netpanel.PORT, network_host: str | None = None) -> int:
    """`phnt session --no-window`: the line printed, ticking until Ctrl+C or stdin closes."""
    from . import panel
    try:
        s = Session(port, network_host, src=panel.Local(1.0))
    except Refused as e:
        print(f"no session: {e}", flush=True)
        return 2
    except RuntimeError as e:
        print(f"no session: {e}", flush=True)
        return 2
    threading.Thread(target=s.server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    print(f"phnt session for {s.display} until {s.until_text()}\nType this line in the chat:\n\n  {s.line()}\n\n"
          "(Enter: a new code; Ctrl+C or closing this window ends the session; a running request goes on)", flush=True)
    stop = threading.Event()

    def keys():
        import sys
        for _ in sys.stdin:
            s.new_code()
            print(f"  {s.line()}", flush=True)
        stop.set()
    threading.Thread(target=keys, daemon=True).start()
    try:
        while not stop.is_set():
            if s.tick():
                break
            stop.wait(1.0)
    except KeyboardInterrupt:
        pass
    reason = s.ended or s.end("ended at the Phenom")
    print(f"session ended: {reason}", flush=True)
    s.close()
    return 0
