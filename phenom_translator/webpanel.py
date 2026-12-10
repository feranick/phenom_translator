"""webpanel.py — the operator panel in a web browser (`phnt panel --web`, `phnt panel --web --ssh USER@PC`).

The same panel as the tkinter window (panel.py: what it shows, from where), drawn by a page in the browser:

  phnt panel --web                    on the instrument PC: reads the instrument there (panel.Local);
  phnt panel --web --ssh USER@PC      on another computer (a Mac): fed over SSH by `phnt panel-feed` on the PC
                                      (panel.Remote), as the tkinter panel --ssh; no port is opened on the PC.

A small web server inside phnt, on 127.0.0.1 only, serves the page, the panel's contents as JSON once a second, and
STOP and Yes/No. Because the page can answer a request's question and stop it, every call must carry the random key
in the address phnt opens (a web page from elsewhere in the same browser cannot guess it), and must name this
computer as localhost or 127.0.0.1 (no DNS rebinding). These checks, the headers and the bounded body are labt's
(lab_translator.web, from 2026.12.09.9); `--network` is labt's netpanel with this page (NetPanel). No tkinter.
"""
from __future__ import annotations

import secrets
import threading
import time
import webbrowser
from urllib.parse import parse_qs, urlparse

from lab_translator import web

from . import __version__

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>phnt: Phenom</title>
<style>
:root { --ok:#1b7f3b; --warn:#a86400; --bad:#b3261e; --none:#555; --bg:#f4f4f4; --box:#fff; --fg:#1d1d1f;
  --line:#ccc; }
@media (prefers-color-scheme: dark) { :root { --ok:#5cc97a; --warn:#e0a040; --bad:#ff6b5e; --none:#aaa;
  --bg:#1c1c1e; --box:#2a2a2c; --fg:#f2f2f2; --line:#48484a; } }
body { font: 14px/1.4 -apple-system, "Segoe UI", system-ui, sans-serif; background: var(--bg); color: var(--fg);
  max-width: 1120px; margin: .8em auto; padding: 0 1em; }
h1 { font-size: 1.1em; margin: 0 0 .5em; display: flex; justify-content: space-between; align-items: baseline; }
h1 small { font-weight: normal; color: var(--none); font-size: .85em; }
.boxes { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: .7em; }
fieldset { border: 1px solid var(--line); border-radius: 6px; background: var(--box); margin: 0;
  padding: .3em .8em .6em; min-width: 0; }
legend { color: var(--none); padding: 0 .3em; }
table { border-collapse: collapse; width: 100%; }
td { padding: .12em 0; vertical-align: top; overflow-wrap: anywhere; }
td:first-child { width: 9.5em; color: var(--none); padding-right: .6em; overflow-wrap: normal; }
td:last-child { font-weight: 600; }
.ok { color: var(--ok); } .warn { color: var(--warn); } .bad { color: var(--bad); } .none { color: var(--fg); }
#warnings { color: var(--bad); margin: .7em 0 0; padding-left: 1.2em; } #when { color: var(--none); }
.wide { margin-top: .7em; }
#req { font-weight: 600; } #question { color: #0b63c4; margin: .3em 0; }
.buttons { display: flex; gap: .6em; margin-top: .6em; align-items: center; }
button { font: inherit; padding: .5em 1em; border-radius: 6px; border: 1px solid var(--line); cursor: pointer; }
button:disabled { opacity: .35; cursor: default; }
#no { background: #e8e8e8; color: #222; } #yes { background: #d8f0dc; color: #1b5e20; margin-left: 2.5em; }
#stop { margin-left: auto; background: #b3261e; color: #fff; font-weight: bold; padding: .55em 1.8em; border: 0; }
#stop:disabled { background: #9e9e9e; cursor: default; }
#latest-label { color: var(--none); font-size: .9em; } #latest img { display: block; margin: .4em auto 0;
  max-width: 100%; image-rendering: auto; }
#gone { display: none; color: var(--bad); margin-top: .6em; }
</style></head><body>
<h1><span id="iname">phnt: Phenom</span> <small id="where"></small></h1>
<div class="boxes" id="boxes"></div>
<ul id="warnings"></ul>
<fieldset class="wide"><legend>Request</legend>
<div id="req">No request</div>
<div id="question"></div>
<div class="buttons">
  <button id="no" disabled tabindex="-1">No, do not run</button>
  <button id="yes" disabled tabindex="-1">Yes, go ahead</button>
  <button id="stop" disabled>STOP</button>
</div>
</fieldset>
<fieldset class="wide" id="latest"><legend>Latest image</legend>
<div id="latest-label">none yet</div><img id="latest-img" alt="" hidden>
</fieldset>
<div id="gone">phnt's panel server is not answering (closed?): restart it with phnt panel --web.</div>
<script>
const KEY = "__KEY__";
let request = null, haveImg = "";
const $ = id => document.getElementById(id);
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;"}[c])); }
let note = "", noteAt = 0;            // a refused answer, shown for a few seconds
async function post(path, body) {
  try { const r = await fetch(path + "?k=" + KEY, {method: "POST", headers: {"Content-Type": "application/json",
                                                   "X-Phnt": "1"}, body: JSON.stringify(body)});
        const a = await r.json().catch(() => ({}));
        if (a && a.ok === false) { note = a.error || "not answered"; noteAt = Date.now(); } } catch (e) {}
  refresh();
}
// Yes only after the question has been on screen 2 s, and only from a real click (event.detail 0: Enter or
// Space on a focused button): two mistaken Yes clicks within ~3 s of the question (H6, K1)
const YES_DELAY_MS = 2000;
let asked = null, askedAt = 0, canAnswer = false;
// with the id of the question shown: an answer for a question that changed meanwhile is refused (2026.12.10.1)
let questionId = null;
$("no").onclick = (e) => e.detail > 0 && request && post("/answer", {request, yes: false, question_id: questionId});
$("yes").onclick = (e) => e.detail > 0 && request && Date.now() - askedAt >= YES_DELAY_MS &&
  post("/answer", {request, yes: true, question_id: questionId});
function yesButton() {
  const wait = YES_DELAY_MS - (Date.now() - askedAt);
  $("yes").disabled = !canAnswer || wait > 0;
  $("yes").textContent = canAnswer && wait > 0 ? `Yes, go ahead (${Math.ceil(wait / 1000)})` : "Yes, go ahead";
  if (canAnswer && wait > 0) setTimeout(yesButton, Math.min(wait, 250));
}
$("stop").onclick = () => post("/stop", {request});
function box(title, rows) {
  return `<fieldset><legend>${esc(title)}</legend><table>` + rows.map(([n, t, l]) =>
    `<tr><td>${esc(n)}</td><td class="${esc(l)}">${esc(t)}</td></tr>`).join("") + "</table></fieldset>";
}
async function refresh() {
  let v;
  try { const r = await fetch("/view?k=" + KEY + "&have=" + encodeURIComponent(haveImg), {cache: "no-store"});
        if (!r.ok) throw 0; v = await r.json(); }
  catch (e) { $("gone").style.display = "block"; return; }
  $("gone").style.display = "none";
  if (v.instrument) { $("iname").textContent = "phnt: " + v.instrument; document.title = "phnt: " + v.instrument; }
  $("where").textContent = (v.where || "") + (v.version ? " · phnt " + v.version : "") +
    (v.mode && v.mode !== "phenom" ? " · " + v.mode : "");
  const gs = v.groups || [{title: "The SEM now", rows: v.rows}];      // a PC before 2026.12.04.2
  $("boxes").innerHTML = gs.map(g => box(g.title, g.rows)).join("") +
    `<fieldset><legend>Window</legend><div id="when">${esc(v.when || "")}</div></fieldset>`;
  const ws = (v.warnings || []).concat(note && Date.now() - noteAt < 8000 ? [note] : []);
  $("warnings").innerHTML = ws.map(w => `<li>${esc(w)}</li>`).join("");
  const q = v.request; request = q.request; questionId = q.question_id ?? null;
  $("req").textContent = q.line; $("req").className = q.level;
  $("question").textContent = q.question || "";
  const key = q.can_answer ? `${q.request} ${q.question}` : null;
  if (key !== asked) { asked = key; askedAt = Date.now(); }
  canAnswer = q.can_answer;
  $("no").disabled = !q.can_answer;
  yesButton();
  $("stop").disabled = !q.can_stop;
  const lt = v.latest || {};
  $("latest-label").textContent = lt.label || "none yet";
  if (lt.png) { $("latest-img").src = "data:image/png;base64," + lt.png; $("latest-img").hidden = false; }
  if (!lt.key) $("latest-img").hidden = true;
  haveImg = lt.png || lt.key === haveImg ? (lt.key || "") : "";
}
refresh(); setInterval(refresh, 1000);
</script></body></html>
"""


def known_picture_left_out(v: dict, have: str | None) -> dict:
    """The view without the latest image's pixels when the page says it has that image already (have=<key>)."""
    lt = v.get("latest")
    if lt and have and lt.get("key") == have:
        v["latest"] = {k: x for k, x in lt.items() if k != "png"}
    return v


def without_known_picture(v: dict, path: str) -> dict:
    """The same from GET /view's path (?have=<key>)."""
    return known_picture_left_out(v, (parse_qs(urlparse(path).query).get("have") or [""])[0])


class _Handler(web.Handler):
    """The local panel on labt's web base (2026.12.09.9, step 6.2): a loopback Host and the key, a POST only from the
    page itself (X-Phnt and its own Origin), the bounded JSON body, the security headers."""
    tool = "Phnt"
    server_version = f"phnt-panel/{__version__}"

    def do_GET(self):
        if not self.local_ok(self.server.key):
            return
        path = urlparse(self.path).path
        if path == "/":
            return self.send_body(200, PAGE.replace("__KEY__", self.server.key).encode("utf-8"),
                                  "text/html; charset=utf-8")
        if path == "/view":
            v = dict(self.server.src.view())
            v["where"] = f"via {self.server.src.where}" if self.server.src.where != "this PC" else "this PC"
            return self.send_json(200, without_known_picture(v, self.path))
        self.send_body(404, b"not found", "text/plain")

    def do_POST(self):
        if not self.local_ok(self.server.key):
            return
        body = self.read_json(10000)
        if body is None or not self.post_ok():
            return
        path = urlparse(self.path).path
        if path == "/stop":
            self.server.src.stop(body.get("request"))
            return self.send_json(200, {"ok": True})
        if path == "/answer" and body.get("request"):
            r = self.server.src.answer(body["request"], bool(body.get("yes")), body.get("question_id"))
            return self.send_json(200, r if isinstance(r, dict) and r.get("ok") is False else {"ok": True})
        self.send_json(400, {"ok": False, "error": "POST /stop {request} or /answer {request, yes}"})


def make_server(src, port: int = 0) -> web.LocalServer:
    """The server on 127.0.0.1 (port 0: any free one), with a fresh random key; .url is the address to open."""
    httpd = web.LocalServer(("127.0.0.1", port), _Handler)
    httpd.src = src
    httpd.key = secrets.token_urlsafe(18)
    httpd.url = f"http://127.0.0.1:{httpd.server_address[1]}/?k={httpd.key}"
    return httpd


class NetPanel:
    """The operator panel for other computers, served by labt's netpanel (a session's port, or `panel --web
    --network`): the same page and view as on 127.0.0.1, STOP and Yes/No (labt: page, view, stop, answer)."""

    def __init__(self, src, where: str = "this PC, from the network"):
        self.src, self.where = src, where

    def page(self) -> str:
        return PAGE.replace("__KEY__", "")

    def view(self, query: dict | None = None) -> dict:
        """labt passes GET /view's query (labt .20): ?have=<key> keeps the latest picture from being sent again."""
        v = dict(self.src.view())
        v["where"] = self.where
        return known_picture_left_out(v, (query or {}).get("have"))

    def stop(self, request):
        self.src.stop(request)

    def answer(self, request, yes: bool, body: dict | None = None):
        """labt .24 passes the page's POST (or the window's shown request) as body: its question_id is the question
        the click was for; a refusal (another question asked by then) goes back to the page or the window."""
        r = self.src.answer(request, yes, (body or {}).get("question_id"))
        return r if isinstance(r, dict) and r.get("ok") is False else None


def main(src, port: int = 0, open_browser: bool = True, close_after_s: float | None = None,
         network: bool = False, network_port: int | None = None) -> int:
    from . import lifecycle
    lifecycle.watch_exit()
    httpd = make_server(src, port)
    print(f"phnt panel in the browser: {httpd.url}\n(this window keeps it running: close it, or Ctrl+C, to stop)",
          flush=True)
    net = None
    if network:
        from lab_translator import netpanel, tls
        from . import facility
        try:
            facility.ensure_cert()                     # phnt's own cert.pem adopted first: its fingerprint stays
            net = netpanel.make_server("phnt", facility.FAC.tls_dir(), facility.panel_dir(),
                                       network_port or facility.INSTRUMENT.port, panel=NetPanel(src),
                                       code_file=facility.panel_code_file())
        except Exception as e:  # noqa: BLE001 - the local panel goes on
            print(f"\nthe panel could not be opened to the network ({type(e).__name__}: {e})", flush=True)
        else:
            threading.Thread(target=net.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
            print(f"\nfrom other computers: {net.url}\n  certificate SHA-256 fingerprint: {net.cert['fingerprint']}"
                  f"\n  access: a one-time link from the chat (ask Claude for panel access) or phnt panel-code here"
                  f"\n  if other computers cannot reach it, allow the port once, as an administrator:"
                  f"\n    {tls.firewall_command(f'phnt panel ({net.port})', net.port)}", flush=True)
    if open_browser:
        try:
            webbrowser.open(httpd.url)
        except Exception:  # noqa: BLE001 - the address is printed above
            pass
    if close_after_s:
        threading.Timer(close_after_s, httpd.shutdown).start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if net is not None:
            net.shutdown()
            net.server_close()
            netpanel.clear_status(facility.panel_dir())
        src.close()
        time.sleep(0.1)
    return 0
