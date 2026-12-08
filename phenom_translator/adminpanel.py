"""adminpanel.py — the facility's admin page: `phnt admin` on the PC (an elevated console), or `phnt admin --ssh
admin@pc` on the admin's own computer (fed over one SSH connection by `phnt admin-feed` on the PC; nothing new
listens on the PC).

Who: an elevated Administrator changes everything; an account in the policy's admins that is not elevated sees the
page read-only; everybody else is refused ("ask the instrument's admin"). With no facility folder the page says to run
`phnt admin init`.

Sections: Limits (each next to the instrument's own maximum), Defaults (accounts without a row), Users (every account
the policy lists or that ran a request), Admins, Session (the one now; End this session), Usage (filters, CSV),
Changes (the policy log). Every change is validated, written atomically, logged, and applies at once (each call
reads the policy).

The page is served on 127.0.0.1 with a random key in its address; the Host must be a loopback name, and a POST needs
the header X-Phnt and a same-host Origin (http_util).
"""
from __future__ import annotations

import copy
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, config, facility, http_util, store

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Refused(Exception):
    pass


# ---- the data, on the PC --------------------------------------------------------------------------------------------
class Local:
    """What the page shows and changes, read from the facility folder of this PC."""
    where = "this PC"

    def who(self) -> dict:
        acc = facility.access()
        if not acc["facility"]:
            return {"ok": False, "user": acc["user"],
                    "why": "this PC has no facility folder yet: run `phnt admin init` in a console run as "
                           "Administrator (it makes C:\\ProgramData\\phnt and a first policy)"}
        if facility.forced_user():
            return {"ok": False, "user": acc["user"], "why": f"this phnt acts as a facility user (PHNT_ACCESS=user): "
                                                              f"the admin page is for the instrument's admins"}
        if facility.is_windows_admin():
            return {"ok": True, "user": acc["user"], "write": True}
        pol, _ = facility.load_policy()
        if pol and facility.norm(acc["user"]) in {facility.norm(a) for a in pol.get("admins", [])}:
            return {"ok": True, "user": acc["user"], "write": False,
                    "note": "read-only: changes need this page opened from a console run as Administrator"}
        return {"ok": False, "user": acc["user"], "why": f"the admin page is for the instrument's admins: {facility.ASK}"}

    def state(self, since: str = "", until: str = "", user: str = "") -> dict:
        w = self.who()
        if not w["ok"]:
            return {"who": w}
        from . import profile
        prof = profile.load()
        pol, why = facility.load_policy(prof)
        raw = pol if pol is not None else store.read_json(facility.policy_path())
        allu = facility.read_usage()
        if since or until or user:
            want_u = facility.norm(user) if user else None
            usage = [r for r in allu
                     if (not want_u or facility.norm(r.get("user")) == want_u)
                     and (not since or str(r.get("start") or "")[:10] >= since)
                     and (not until or str(r.get("start") or "")[:10] <= until)]
        else:
            usage = allu
        last, count = {}, {}
        for r in allu:
            k = facility.norm(r.get("user"))
            if r.get("type") == "request":
                count[k] = count.get(k, 0) + 1
            last.setdefault(k, r.get("end") or r.get("start"))
        p = pol or raw or facility.default_policy(prof)
        admins = {facility.norm(a) for a in p.get("admins", [])}
        names = {facility.norm(u): u for u in (p.get("users") or {})}
        for r in allu:
            names.setdefault(facility.norm(r.get("user")), r.get("user"))
        users = []
        for k, name in sorted(names.items()):
            row = (p.get("users") or {}).get(name)
            eff = facility.effective(p, name, prof)
            users.append({"user": name, "row": row, "own": row is not None, "admin": k in admins,
                          "effective": {x: eff.get(x) for x in ("allowed", "kinds", "unsupervised",
                                                                "session_hours_max", "limits")},
                          "last_use": last.get(k), "requests": count.get(k, 0)})
        changes = list(reversed(store.tail_jsonl(facility.policy_log_path(), 100)))
        from . import sessions
        sess = sessions.current()                     # a session whose process is gone is cleared here
        return {"who": w, "version": __version__, "facility": str(config.facility_dir()),
                "policy": p, "policy_errors": why if pol is None else [], "instrument_max": facility.instrument_max(prof),
                "labels": facility.LIMIT_LABELS, "kinds": list(facility.KINDS), "users": users,
                "usage": usage[:500], "usage_total": len(usage), "changes": changes,
                "session": sess or None, "where": self.where}

    def _need_write(self):
        w = self.who()
        if not w["ok"] or not w.get("write"):
            raise Refused(w.get("why") or w.get("note") or f"read-only: {facility.ASK}")

    def act(self, op: str, a: dict) -> dict:
        self._need_write()
        from . import profile
        prof = profile.load()
        pol, _ = facility.load_policy(prof)
        pol = copy.deepcopy(pol or store.read_json(facility.policy_path()) or facility.default_policy(prof))
        if op == "set_limits":
            lim = {k: v for k, v in (a.get("limits") or {}).items() if v not in (None, "")}
            pol["limits"] = lim
            change = f"limits: {json.dumps(lim)}"
        elif op == "set_defaults":
            d = a.get("defaults") or {}
            pol["defaults"] = {k: v for k, v in d.items() if v not in (None, "")}
            change = f"defaults: {json.dumps(pol['defaults'])}"
        elif op == "set_user":
            u = str(a.get("user") or "").strip()
            if not u:
                raise ValueError("give the account as DOMAIN\\user")
            row = {k: v for k, v in (a.get("row") or {}).items() if v not in (None, "")}
            if isinstance(row.get("limits"), dict):
                row["limits"] = {k: v for k, v in row["limits"].items() if v not in (None, "")}
                if not row["limits"]:
                    row.pop("limits")
            users = pol.setdefault("users", {})
            for k in list(users):
                if facility.norm(k) == facility.norm(u):
                    del users[k]
            users[u] = row
            change = f"user {u}: {json.dumps(row)}"
        elif op == "remove_user":
            u = str(a.get("user") or "")
            users = pol.setdefault("users", {})
            gone = [k for k in users if facility.norm(k) == facility.norm(u)]
            for k in gone:
                del users[k]
            change = f"user {u}: its own settings removed (the defaults apply)"
        elif op == "set_admins":
            adm = [x.strip() for x in a.get("admins") or [] if str(x).strip()]
            pol["admins"] = adm
            change = f"admins: {', '.join(adm)}"
        elif op == "end_session":
            from . import sessions
            sess = sessions.current()
            if not sess:
                return {"ok": False, "error": "no session runs"}
            store.write_json(sessions.end_path(),
                             {"by": facility.current_user(), "time": time.time(),
                              "stop_request": bool(a.get("stop_request")), "pid": sess.get("pid")})
            with open(facility.policy_log_path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": facility.current_user(),
                                     "change": f"ended the session of {sess.get('user')}"
                                               + (" and its running request" if a.get("stop_request") else "")})
                         + "\n")
            return {"ok": True, "note": "the session ends within a second or two"}
        else:
            raise ValueError(f"unknown change {op!r}")
        facility.save_policy(pol, change)
        return {"ok": True, "change": change}

    def csv(self, since: str = "", until: str = "", user: str = "") -> str:
        w = self.who()
        if not w["ok"]:
            raise Refused(w["why"])
        return facility.usage_csv(facility.read_usage(since or None, until or None, user or None))


# ---- the same, over SSH -----------------------------------------------------------------------------------------------
def feed() -> int:
    """`phnt admin-feed` on the PC: JSON requests on stdin, one answer line each on stdout."""
    src = Local()
    src.where = "the PC, over SSH"
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            q = json.loads(line)
            op = q.get("op")
            if op == "state":
                res = src.state(q.get("since", ""), q.get("until", ""), q.get("user", ""))
            elif op == "csv":
                res = src.csv(q.get("since", ""), q.get("until", ""), q.get("user", ""))
            elif op == "act":
                res = src.act(q.get("change"), q.get("args") or {})
            else:
                raise ValueError(f"unknown {op!r}")
            out = {"id": q.get("id"), "ok": True, "result": res}
        except (Refused, PermissionError) as e:
            out = {"id": q.get("id") if isinstance(q, dict) else None, "ok": False, "refused": str(e)}
        except Exception as e:  # noqa: BLE001
            out = {"id": q.get("id") if isinstance(q, dict) else None, "ok": False,
                   "error": f"{type(e).__name__}: {e}"}
        sys.stdout.write(json.dumps(out, default=str) + "\n")
        sys.stdout.flush()
    return 0


class Ssh:
    """The page's data from the PC through `ssh -T <dest> phnt admin-feed` (one connection, kept)."""

    def __init__(self, dest: str, remote="phnt admin-feed"):
        self.where = f"{dest}, over SSH"
        cmd = remote if isinstance(remote, list) else ["ssh", "-T", "-x", "-o", "ServerAliveInterval=30", dest, remote]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        threading.Thread(target=self._drain, daemon=True).start()     # stderr must not fill and block ssh
        self.lock = threading.Lock()
        self.n = 0

    def _drain(self):
        for _ in self.p.stderr:
            pass

    def _ask(self, q: dict):
        with self.lock:
            self.n += 1
            q["id"] = self.n
            self.p.stdin.write(json.dumps(q) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("the SSH connection to the PC ended")
        a = json.loads(line)
        if a.get("refused"):
            raise Refused(a["refused"])
        if not a.get("ok"):
            raise RuntimeError(a.get("error"))
        return a["result"]

    def state(self, since="", until="", user=""):
        return self._ask({"op": "state", "since": since, "until": until, "user": user})

    def csv(self, since="", until="", user=""):
        return self._ask({"op": "csv", "since": since, "until": until, "user": user})

    def act(self, op, a):
        return self._ask({"op": "act", "change": op, "args": a})


# ---- the page -------------------------------------------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    server_version = f"phnt-admin/{__version__}"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if not http_util.local_ok(self, self.server.key):
            return http_util.send(self, 403, b"forbidden", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        f = {k: q.get(k, "") for k in ("since", "until", "user")}
        for k in ("since", "until"):
            if f[k] and not DATE.match(f[k]):
                return http_util.send_json(self, 400, {"ok": False, "error": f"{k}: YYYY-MM-DD"})
        try:
            if u.path == "/":
                return http_util.send(self, 200, PAGE.replace("__KEY__", self.server.key).encode("utf-8"),
                                      "text/html; charset=utf-8")
            if u.path == "/state":
                return http_util.send_json(self, 200, self.server.src.state(**f))
            if u.path == "/usage.csv":
                name = "phnt_usage" + "".join(f"_{f[k]}" for k in ("since", "until") if f[k]) + ".csv"
                return http_util.send(self, 200, self.server.src.csv(**f).encode("utf-8"), "text/csv; charset=utf-8",
                                      {"Content-Disposition": f'attachment; filename="{name}"'})
        except Refused as e:
            return http_util.send_json(self, 403, {"ok": False, "refused": str(e)})
        except Exception as e:  # noqa: BLE001
            return http_util.send_json(self, 500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
        http_util.send(self, 404, b"not found", "text/plain")

    def do_POST(self):
        if not http_util.local_ok(self, self.server.key):
            return http_util.send(self, 403, b"forbidden", "text/plain")
        body, err = http_util.read_json(self)
        if err:
            return http_util.send_json(self, err[0], {"ok": False, "error": err[1]})
        if not http_util.post_ok(self):
            return http_util.send_json(self, 403, {"ok": False, "error": "missing X-Phnt, or another site's Origin"})
        if urlparse(self.path).path != "/act":
            return http_util.send(self, 404, b"not found", "text/plain")
        try:
            res = self.server.src.act(str(body.get("change")), body.get("args") or {})
            return http_util.send_json(self, 200, res)
        except (Refused, PermissionError) as e:
            return http_util.send_json(self, 403, {"ok": False, "refused": str(e)})
        except ValueError as e:
            return http_util.send_json(self, 400, {"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            return http_util.send_json(self, 500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def make_server(src, port: int = 0) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    httpd.daemon_threads = True
    httpd.src = src
    httpd.key = secrets.token_urlsafe(18)
    httpd.url = f"http://127.0.0.1:{httpd.server_address[1]}/?k={httpd.key}"
    return httpd


def main(ssh: str | None = None, port: int = 0, open_browser: bool = True, remote: str = "phnt admin-feed") -> int:
    src = Ssh(ssh, remote) if ssh else Local()
    if not ssh:
        w = src.who()
        if not w["ok"]:
            print(w["why"], flush=True)
            return 2
    httpd = make_server(src, port)
    print(f"phnt admin page: {httpd.url}\n(this window keeps it running: close it, or Ctrl+C, to stop)", flush=True)
    if open_browser:
        try:
            webbrowser.open(httpd.url)
        except Exception:  # noqa: BLE001
            pass
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    return 0


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>phnt admin</title>
<style>
:root{color-scheme:light dark;--bg:light-dark(#f6f5f2,#141518);--ink:light-dark(#1c1d20,#e8e6e1);--mute:light-dark(#62605b,#a29d96);
--line:light-dark(#d8d3cb,#2c2d31);--acc:#2d6cdf;--bad:#c2410c;--card:light-dark(#fff,#1b1c20)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:16px 22px 6px}h1{margin:0;font-size:24px}h2{font-size:17px;margin:0 0 8px}
.sub{color:var(--mute);margin:2px 0}main{padding:8px 22px 30px;display:grid;gap:14px;max-width:1200px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}
th{font-weight:600;color:var(--mute);font-size:13px}td.n{text-align:right;font-variant-numeric:tabular-nums}
input,select,textarea,button{font:inherit}input[type=number]{width:7em}input[type=text]{width:16em}textarea{width:100%;min-height:4em}
button{min-height:34px;padding:0 12px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink);cursor:pointer}
button.p{background:var(--acc);border-color:var(--acc);color:#fff}button:disabled{opacity:.5;cursor:default}
.msg{min-height:1.4em;color:var(--mute)}.err{color:var(--bad)}.tag{font-size:12px;color:var(--mute)}
.kinds label{margin-right:10px;white-space:nowrap}.scroll{overflow-x:auto}
</style></head><body>
<header><h1>phnt admin</h1><p class="sub" id="who">…</p></header>
<main id="main"><section><p>Loading…</p></section></main>
<script>
{
const KEY="__KEY__", $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let S=null, F={since:"",until:"",user:""}, edit=null;
async function load(){
  const q=new URLSearchParams({k:KEY,...F});
  const r=await fetch("/state?"+q,{cache:"no-store"}); S=await r.json(); render();
}
async function act(change,args){
  const r=await fetch("/act?k="+KEY,{method:"POST",headers:{"Content-Type":"application/json","X-Phnt":"1"},body:JSON.stringify({change,args})});
  const a=await r.json(); const m=$("msg");
  if(a.ok){m.className="msg";m.textContent="saved: "+(a.change||a.note||"");edit=null;await load();}
  else{m.className="msg err";m.textContent=a.refused||a.error||"refused";}
}
const num=v=>v===""||v==null?null:Number(v);
function kindsBox(id,sel){return `<span class="kinds" id="${id}">`+S.kinds.map(k=>`<label><input type="checkbox" value="${k}" ${sel&&sel.includes(k)?"checked":""}> ${k}</label>`).join("")+"</span>";}
const kindsOf=id=>[...document.querySelectorAll("#"+id+" input:checked")].map(x=>x.value);
function render(){
  const w=S.who||{};
  $("who").textContent = w.ok ? `${w.user} · ${w.write?"can change the policy":"read-only"} · ${S.facility} · ${S.where} · phnt ${S.version}` : "";
  if(!w.ok){$("main").innerHTML=`<section><p class="err">${esc(w.why)}</p></section>`;return;}
  const P=S.policy, ro=!w.write?"disabled":"", L=S.labels, M=S.instrument_max;
  let h=`<section><div class="msg" id="msg">${w.note?esc(w.note):""}</div>`+
    (S.policy_errors.length?`<p class="err">The policy is not valid, so every user request is refused: ${esc(S.policy_errors.join("; "))}</p>`:"")+`</section>`;
  h+=`<section><h2>Limits</h2><p class="tag">For every facility user; never above the instrument's own (its profile's limits, which a person reviewed).</p><table><tr><th>Limit</th><th>Facility</th><th>Instrument's own</th></tr>`+
    Object.keys(L).map(k=>`<tr><td>${esc(L[k][0])}${L[k][1]?" ("+L[k][1]+")":""}</td><td><input type="number" step="any" id="lim_${k}" value="${P.limits?.[k]??""}" ${ro}></td><td class="n">${M[k]??""}</td></tr>`).join("")+
    `</table><button class="p" id="saveLim" ${ro}>Save limits</button></section>`;
  const D=P.defaults||{};
  h+=`<section><h2>Defaults</h2><p class="tag">For an account without a row of its own.</p>
   <p><label><input type="checkbox" id="d_allowed" ${D.allowed?"checked":""} ${ro}> allowed</label>
   <label><input type="checkbox" id="d_unsup" ${D.unsupervised?"checked":""} ${ro}> unsupervised runs</label>
   · longest request <input type="number" step="any" id="d_req" value="${D.request_hours_max??""}" ${ro}> h
   · longest session <input type="number" step="any" id="d_sess" value="${D.session_hours_max??""}" ${ro}> h</p>
   <p>Kinds: ${kindsBox("d_kinds",D.kinds||[])}</p><button class="p" id="saveDef" ${ro}>Save defaults</button></section>`;
  h+=`<section><h2>Users</h2><div class="scroll"><table><tr><th>Account</th><th>Allowed</th><th>Kinds</th><th>Unsup.</th><th>Request / session h</th><th>kV cap</th><th>Contact</th><th>Last use</th><th>Requests</th><th></th></tr>`+
    S.users.map((u,i)=>{const e=u.effective;const A=u.admin;
    // an admin is not limited by the policy: its row says so, instead of the defaults' "Allowed: no" (2026-12-04, U2)
    // and its own row, when it has one: it applies with --access user, or if it stops being an admin (2026-12-04, U2
    // on the Pure: the row's kinds and cap were not shown anywhere but in Edit)
    const own=u.own?`; its own row (used with --access user, or if it stops being an admin): ${e.allowed?"allowed":"<b>not allowed</b>"}, ${esc((e.kinds||[]).join(", ")||"no kinds")}, kV cap ${e.limits?.kv_max??""}`:"";
    const note=A?`<br><span class="tag">admin: every tool, the instrument's own limits${own}</span>`:"";
    return `<tr><td>${esc(u.user)}${(u.own||A)?"":' <span class="tag">(defaults)</span>'}${note}</td>
    <td>${A?"<b>admin</b>":(e.allowed?"yes":"no")}</td><td>${A?"every kind":esc((e.kinds||[]).join(", "))}</td><td>${A?"yes":(e.unsupervised?"yes":"no")}</td>
    <td class="n">${A?"&ndash; / 12+":`${e.limits.request_hours_max??""} / ${e.session_hours_max??""}`}</td><td class="n">${A?"the instrument's":(e.limits.kv_max??"")}</td>
    <td>${esc(u.row?.name||"")} ${esc(u.row?.email||"")}</td><td>${esc(u.last_use||"")}</td><td class="n">${u.requests}</td>
    <td><button data-edit="${i}" ${ro}>Edit</button></td></tr>`}).join("")+`</table></div>
    <p><input type="text" id="newUser" placeholder="DOMAIN\\user" ${ro}> <button id="addUser" ${ro}>Add an account</button></p><div id="editor"></div></section>`;
  h+=`<section><h2>Admins</h2><p class="tag">One account per line: every tool, the instrument's own limits.</p><textarea id="admins" ${ro}>${esc((P.admins||[]).join("\n"))}</textarea><button class="p" id="saveAdm" ${ro}>Save admins</button></section>`;
  const se=S.session;
  h+=`<section><h2>Session</h2>`+(se?`<p>${esc(se.display||se.user)} since ${esc(se.since||se.started)} until ${esc(se.until||"")}; ${se.paired?"a chat is paired":"no chat paired"}; request ${esc(se.request||"none")}</p>
     <p><label><input type="checkbox" id="stopReq" ${ro}> Also stop the request that is running</label> <button id="endSess" ${ro}>End this session</button></p>`:`<p class="tag">No session runs (sessions from a user's own computer come with the next step).</p>`)+`</section>`;
  h+=`<section><h2>Usage</h2><p>From <input type="date" id="u_since" value="${F.since}"> to <input type="date" id="u_until" value="${F.until}">
    account <input type="text" id="u_user" value="${esc(F.user)}"> <button id="filt">Show</button> <a href="/usage.csv?${new URLSearchParams({k:KEY,...F})}">Download CSV</a></p>
    <div class="scroll"><table><tr><th>Type</th><th>Account</th><th>Request</th><th>Start</th><th>End</th><th>Min</th><th>Acquisition s</th><th>Beam on s</th><th>Kinds</th><th>Outcome</th></tr>`+
    S.usage.map(r=>`<tr><td>${esc(r.type)}</td><td>${esc(r.user)}</td><td>${esc(r.request||"")}</td><td>${esc(r.start)}</td><td>${esc(r.end)}</td><td class="n">${r.minutes??""}</td><td class="n">${r.acquisition_s??""}</td><td class="n">${r.beam_on_s??""}</td><td>${esc((r.kinds||[]).join(", "))}</td><td>${esc(r.outcome)}</td></tr>`).join("")+
    `</table></div><p class="tag">${S.usage_total} lines${S.usage_total>S.usage.length?" (the newest "+S.usage.length+" shown; the CSV has all)":""}</p></section>`;
  h+=`<section><h2>Changes</h2><table>`+S.changes.map(c=>`<tr><td>${esc(c.time)}</td><td>${esc(c.by)}</td><td>${esc(c.change)}</td></tr>`).join("")+`</table></section>`;
  $("main").innerHTML=h;
  if(w.write) bind();
  $("filt").onclick=()=>{F={since:$("u_since").value,until:$("u_until").value,user:$("u_user").value.trim()};load();};
  if(edit!==null) editor(edit);
}
function bind(){
  $("saveLim").onclick=()=>{const l={};Object.keys(S.labels).forEach(k=>{const v=num($("lim_"+k).value);if(v!==null)l[k]=v;});act("set_limits",{limits:l});};
  $("saveDef").onclick=()=>act("set_defaults",{defaults:{allowed:$("d_allowed").checked,unsupervised:$("d_unsup").checked,kinds:kindsOf("d_kinds"),request_hours_max:num($("d_req").value),session_hours_max:num($("d_sess").value)}});
  $("saveAdm").onclick=()=>act("set_admins",{admins:$("admins").value.split(/\n/).map(x=>x.trim()).filter(Boolean)});
  $("addUser").onclick=()=>{const u=$("newUser").value.trim();if(!u)return;edit={user:u,row:{allowed:true}};editor(edit);};
  document.querySelectorAll("[data-edit]").forEach(b=>b.onclick=()=>{const u=S.users[+b.dataset.edit];edit={user:u.user,row:u.row||{}};editor(edit);});
  if($("endSess")) $("endSess").onclick=()=>act("end_session",{stop_request:$("stopReq").checked});
}
function editor(e){
  const r=e.row||{}, l=r.limits||{};
  $("editor").innerHTML=`<h2>${esc(e.user)}</h2>
   <p><label><input type="checkbox" id="e_allowed" ${(r.allowed??true)?"checked":""}> allowed</label> <b class="err" id="e_warn"></b>
   <label><input type="checkbox" id="e_unsup" ${r.unsupervised?"checked":""}> unsupervised runs</label>
   · longest request <input type="number" step="any" id="e_req" value="${r.request_hours_max??""}"> h
   · longest session <input type="number" step="any" id="e_sess" value="${r.session_hours_max??""}"> h</p>
   <p>Kinds: ${kindsBox("e_kinds",r.kinds||S.policy.defaults?.kinds||[])}</p>
   <p>Own caps (lower only): `+Object.keys(S.labels).map(k=>`${esc(S.labels[k][0])} <input type="number" step="any" id="el_${k}" value="${l[k]??""}">`).join(" · ")+`</p>
   <p>Name <input type="text" id="e_name" value="${esc(r.name||"")}"> Email <input type="text" id="e_email" value="${esc(r.email||"")}"> Note <input type="text" id="e_note" value="${esc(r.note||"")}"></p>
   <button class="p" id="e_save">Save ${esc(e.user)}</button> <button id="e_rm">Remove its own settings</button> <button id="e_cancel">Cancel</button>`;
  // allowed starts ticked for a row that never set it, as Add does; unticked is said beside it (2026-12-04, U2 on the
  // Pure: an admin's row saved unallowed, unnoticed)
  const warn=()=>{$("e_warn").textContent=$("e_allowed").checked?"":"not allowed: this account may run nothing";};
  $("e_allowed").onchange=warn; warn();
  $("e_save").onclick=()=>{const lim={};Object.keys(S.labels).forEach(k=>{const v=num($("el_"+k).value);if(v!==null)lim[k]=v;});
    act("set_user",{user:e.user,row:{allowed:$("e_allowed").checked,unsupervised:$("e_unsup").checked,kinds:kindsOf("e_kinds"),
      request_hours_max:num($("e_req").value),session_hours_max:num($("e_sess").value),limits:lim,
      name:$("e_name").value.trim(),email:$("e_email").value.trim(),note:$("e_note").value.trim()}});};
  $("e_rm").onclick=()=>act("remove_user",{user:e.user});
  $("e_cancel").onclick=()=>{edit=null;$("editor").innerHTML="";};
}
load(); setInterval(()=>{if(edit===null && document.activeElement.tagName!=="INPUT" && document.activeElement.tagName!=="TEXTAREA") load();},10000);
}
</script></body></html>
"""
