"""Phase 2c step 3 (2026.12.03.14): the client, in both forms, against a real session over HTTPS.

The Node client (mcpb/server/index.js, as Claude Desktop runs it: stdio) and the Python client
(phenom_translator/client.py) go through the same cases: the PC's tools before pairing answer "pair first"; a wrong
fingerprint sends no code; pairing; forwarding; the token kept across a restart; a changed certificate refused; a 401
drops the token; an ended session says "pair again"; plain messages for an unreachable PC, a name that does not
resolve and a silent PC; `check ADDRESS`; the network panel answering instead of a session. Then the .mcpb and the
standalone .js built from it (manifest, the shipped tool list, the version).

2026.12.09.9: the session is labt's (ADOPTING_LABT.md step 10.2: phnt's clients still pair with it until step 10
removes them for labt's client)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from lab_translator import netpanel, sessions, tls

from phenom_translator import facility, panel, webpanel
from test_session import fac, paired, sess  # noqa: F401 - fixtures

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "mcpb" / "server" / "index.js"
needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


class Ext:
    """A client as a chat app runs it: newline-delimited JSON-RPC on stdin/stdout. node: the extension; else Python."""

    def __init__(self, cdir, node=True, index=INDEX):
        env = dict(os.environ, PHNT_CLIENT_DIR=str(cdir), PYTHONPATH=str(ROOT))
        cmd = [NODE, str(index)] if node else [sys.executable, "-m", "phenom_translator.client"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
        self.mid = 0
        self.notes = []
        self.init = self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "t"}})

    def ask(self, method, params=None):
        self.mid += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.mid, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            assert line, "the client ended"
            m = json.loads(line)
            if m.get("id") == self.mid:
                return m
            self.notes.append(m)

    def tools(self):
        return [t["name"] for t in self.ask("tools/list")["result"]["tools"]]

    def call(self, name, args=None):
        r = self.ask("tools/call", {"name": name, "arguments": args or {}})["result"]
        try:
            out = json.loads(r["content"][0]["text"])
        except ValueError:
            out = {"text": r["content"][0]["text"]}
        return {**out, "_isError": r.get("isError", False)} if isinstance(out, dict) else out

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


FORMS = [pytest.param(True, id="node", marks=needs_node), pytest.param(False, id="python")]


@pytest.mark.parametrize("node", FORMS)
def test_initialize_and_the_tools_before_pairing(tmp_path, node):
    x = Ext(tmp_path / "c", node)
    try:
        info = x.init["result"]["serverInfo"]
        from phenom_translator import __version__
        assert info["name"] == "phnt-client" and info["title"] == "phnt: Phenom XL SEM" and info["version"] == __version__
        assert "never guess, reuse or invent a code" in x.init["result"]["instructions"]
        assert x.init["result"]["capabilities"]["tools"]["listChanged"] is True
        names = x.tools()
        assert names[:2] == ["pair", "check_connection"] and "study_format" in names and "get_image" in names
        assert names.count("pair") == 1
        r = x.call("jobs")
        assert r["_isError"] and r["error"].startswith("pair first: start 'phnt session'")
        assert x.ask("nope")["error"]["code"] == -32601
    finally:
        x.close()


def shipped():
    return [sessions.PAIR_TOOL] + [t for t in facility.INSTRUMENT.tools.list() if t.get("name") != "pair"]


def test_the_shipped_tool_list_is_the_sessions():
    """client_tools.json is what the clients list before pairing: keep it equal to what labt's session lists."""
    from phenom_translator import client as CL
    assert json.loads(CL.SHIPPED_TOOLS.read_text(encoding="utf-8")) == shipped(), \
        "run: python -c \"import json, sys; sys.path.insert(0, 'tests'); from test_mcpb import shipped; " \
        "json.dump(shipped(), open('phenom_translator/client_tools.json','w'), indent=1)\""


@pytest.mark.parametrize("node", FORMS)
def test_the_client_pairs_and_forwards(sess, tmp_path, node):  # noqa: F811
    cdir = tmp_path / "c"
    host, code, fp = sess.line().split()
    me = facility.current_user()
    x = Ext(cdir, node)
    try:
        wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
        r = x.call("pair", {"address": host, "code": code, "fingerprint": wrong})
        assert not r["ok"] and "NOT sent" in r["error"] and sess.code_state()["live"]       # the code still unused
        assert not (cdir / "session.json").exists()
        r = x.call("pair", {"address": host, "code": "AAAA-AAAA", "fingerprint": fp})
        assert not r["ok"] and "not the code in the session window" in r["error"], r     # labt's sentence
        r = x.call("pair", {"address": f"https://{host}/", "code": code.lower(), "fingerprint": fp})
        assert r["ok"] and r["user"] == me and "token" not in r and r["paired_with"] == f"https://{host}/", r
        assert any(n.get("method") == "notifications/tools/list_changed" for n in x.notes)
        names = x.tools()
        assert names[0] == "pair" and "run_studies" in names and names.count("pair") == 1
        assert (cdir / "tools.json").exists()
        r = x.call("jobs")
        assert not r["_isError"] and "requests" in r, r
        st = json.loads((cdir / "session.json").read_text())
        assert st["token"] and st["user"] == me
        pins = json.loads((cdir / "pins.json").read_text())
        assert list(pins) == [host.lower()] and pins[host.lower()] == sess.fingerprint.replace(":", "").upper()
        if os.name != "nt":
            assert (cdir.stat().st_mode & 0o777) == 0o700
            assert ((cdir / "session.json").stat().st_mode & 0o777) == 0o600
    finally:
        x.close()
    # an app restart keeps the token (and the other form reads the same folder)
    x = Ext(cdir, not node if NODE else node)
    try:
        assert not x.call("jobs")["_isError"]
        r = x.call("check_connection", {"address": host})
        assert r["ok"] and r["fingerprint"] == fp and r["wrong_fingerprint_refused"] and r["pinned_here"] is True, r
        assert r["sent_with_the_wrong_fingerprint"] == "nothing"
    finally:
        x.close()
    # a changed certificate (another PC answering at that address): refused, the token not sent and kept
    real = (cdir / "pins.json").read_text()
    pins = json.loads(real)
    pins[host.lower()] = "0" * 64
    (cdir / "pins.json").write_text(json.dumps(pins))
    x = Ext(cdir, node)
    try:
        r = x.call("jobs")
        assert r["_isError"] and "changed since this computer last paired" in r["error"], r
        assert json.loads((cdir / "session.json").read_text())["token"]
    finally:
        x.close()
    (cdir / "pins.json").write_text(real)
    # a new pairing elsewhere replaces this chat's token: the PC answers 401 and the client drops it
    sess.new_code()
    paired(sess)
    x = Ext(cdir, node)
    try:
        r = x.call("jobs")
        assert r["_isError"] and "pair again" in r["error"], r
        assert json.loads((cdir / "session.json").read_text()) == {}
        assert x.call("jobs")["error"].startswith("pair first")
        assert "study_format" in x.tools()                                 # the last list, answering "pair first"
    finally:
        x.close()


@pytest.mark.parametrize("node", FORMS)
def test_an_ended_session_says_pair_again(sess, tmp_path, node):  # noqa: F811
    cdir = tmp_path / "c"
    host, code, fp = sess.line().split()
    x = Ext(cdir, node)
    try:
        assert x.call("pair", {"address": host, "code": code, "fingerprint": fp})["ok"]
        sess.end("ended at the Phenom")
        r = x.call("jobs")
        assert r["_isError"] and "ended at the Phenom" in r["error"] and "pair again" in r["error"], r
    finally:
        x.close()


@pytest.mark.parametrize("node", FORMS)
def test_the_network_panel_alone_is_named(fac, tmp_path, node):  # noqa: F811
    src = panel.Local(0.5)
    httpd = netpanel.make_server("phnt", facility.FAC.tls_dir(), facility.panel_dir(), 0, bind="127.0.0.1",
                                 panel=webpanel.NetPanel(src), code_file=facility.panel_code_file())
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        fp = tls.short_fingerprint(httpd.cert["fingerprint"])
        x = Ext(tmp_path / "c", node)
        try:
            r = x.call("pair", {"address": f"127.0.0.1:{httpd.port}", "code": "K7QM-3XRA", "fingerprint": fp})
            assert not r["ok"] and "no phnt session runs on this PC" in r["error"], r
        finally:
            x.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        netpanel.clear_status(facility.panel_dir())
        src.close()


@pytest.mark.parametrize("node", FORMS)
def test_plain_messages_when_the_pc_does_not_answer(tmp_path, node):
    cdir = tmp_path / "c"
    x = Ext(cdir, node)
    try:
        r = x.call("pair", {"address": "0.0.0.0:1", "code": "K7QM-3XRA", "fingerprint": "9591-194B-40A5-66F9"})
        assert not r["ok"] and r["error"].startswith("cannot reach the Phenom PC at 0.0.0.0:1: on campus or VPN?"), r
        r = x.call("pair", {"address": "0.0.0.0:1", "code": "K7QM-3XRA", "fingerprint": "9591"})
        assert "16 hex digits" in r["error"]
        r = x.call("check_connection", {"address": "0.0.0.0:1"})
        assert not r["ok"] and "Is 'phnt session' running there?" in r["error"]
        # this computer's own address: no campus/VPN hint (Nicola's chat, 2026-12-03)
        for a in ("127.0.0.1:1", "localhost:1"):
            r = x.call("check_connection", {"address": a})
            assert not r["ok"] and r["error"].startswith(f"nothing answers at {a}, which is this computer"), r
            assert "VPN" not in r["error"]
        r = x.call("check_connection", {"address": "sem-pc:notaport"})
        assert not r["ok"] and "not an address" in r["error"]
    finally:
        x.close()
    cdir.mkdir(exist_ok=True)
    for addr, want, not_want in (("127.0.0.1:1", "the session has probably ended (at the Phenom, or from the admin "
                                                 "page): pair again", None),
                                 ("no-such-sem.invalid:8773", "cannot find the Phenom PC's name", "probably ended")):
        (cdir / "session.json").write_text(json.dumps({"address": addr, "token": "t"}))
        x = Ext(cdir, node)
        try:
            r = x.call("jobs")
            assert r["_isError"] and want in r["error"], r
            if not_want:
                assert not_want not in r["error"], r
            assert json.loads((cdir / "session.json").read_text())["token"] == "t"     # a network blip keeps it
        finally:
            x.close()


@pytest.mark.parametrize("node", FORMS)
def test_the_cli_check(sess, tmp_path, node):  # noqa: F811
    host, code, fp = sess.line().split()
    env = dict(os.environ, PHNT_CLIENT_DIR=str(tmp_path / "c"), PYTHONPATH=str(ROOT))
    cmd = [NODE, str(INDEX)] if node else [sys.executable, "-m", "phenom_translator.client"]
    p = subprocess.run(cmd + ["check", host], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert json.loads(p.stdout)["fingerprint"] == fp
    assert sess.code_state()["live"]


@needs_node
def test_the_mcpb(tmp_path):
    """The built extension: a zip with manifest.json (MCPB 0.3, Node, nothing asked at install), the server with this
    version filled in, and the session's tool list; the standalone .js runs alone."""
    sys.path.insert(0, str(ROOT / "installer"))
    import build_mcpb as B
    from phenom_translator import __version__
    from phenom_translator import client as CL
    p = B.build(tmp_path)
    assert p.name == "phnt-client.mcpb"
    assert (B.LINK, B.SCRIPT_LINK) == (CL.MCPB_LINK, CL.SCRIPT_LINK)
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        m = json.loads(z.read("manifest.json"))
        assert {"manifest.json", "server/index.js", "icon.png"} <= names and m["icon"] == "icon.png"
        z.extractall(tmp_path / "x")
    js = (tmp_path / "phnt-client.js").read_text(encoding="utf-8")
    assert js == (tmp_path / "x" / "server" / "index.js").read_text(encoding="utf-8")      # one client, two forms
    assert json.dumps(json.loads(CL.SHIPPED_TOOLS.read_text(encoding="utf-8"))) in js
    assert m["manifest_version"] == "0.3" and m["name"] == "phnt-client" and m["display_name"] == "phnt: Phenom XL SEM"
    assert m["server"]["type"] == "node" and m["server"]["entry_point"] in names
    assert m["server"]["mcp_config"] == {"command": "node", "args": ["${__dirname}/server/index.js"], "env": {}}
    assert "user_config" not in m and m["tools_generated"] is True
    assert [t["name"] for t in m["tools"]][:2] == ["pair", "check_connection"]
    assert [t["name"] for t in m["tools"]].count("pair") == 1
    y, md, n = (int(v) for v in m["version"].split("."))
    yy, mm, dd, nn = (int(v) for v in __version__.split("."))
    assert (y, md, n) == (yy, mm * 100 + dd, nn)
    assert B.semver("2026.12.03.14") == "2026.1203.14" and B.semver("2027.01.15.1") == "2027.115.1"
    alone = tmp_path / "alone"
    alone.mkdir()
    shutil.copy(tmp_path / "phnt-client.js", alone / "phnt-client.js")
    for index in (tmp_path / "x" / "server" / "index.js", alone / "phnt-client.js"):
        x = Ext(tmp_path / "c", True, index=index)
        try:
            assert x.init["result"]["serverInfo"]["version"] == __version__
            assert "get_image" in x.tools() and x.call("jobs")["error"].startswith("pair first")
        finally:
            x.close()


@needs_node
def test_the_extension_starts_under_a_wrapper(tmp_path):
    """Claude desktop's built-in Node runs an extension through a wrapper of its own (an Electron UtilityProcess):
    require.main is the wrapper, argv[1] the extension. The client must start and answer then too; with only a
    require.main test it loaded and never answered initialize ("Unable to connect to extension server", 2026-12-03)."""
    wrap = tmp_path / "wrapper.js"
    wrap.write_text("process.argv.splice(1, 1); require(process.argv[1]);\n", encoding="utf-8")
    env = dict(os.environ, PHNT_CLIENT_DIR=str(tmp_path / "c"))
    msg = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
    p = subprocess.run([NODE, str(wrap), str(INDEX)], input=msg + "\n", capture_output=True, text=True, env=env,
                       timeout=30)
    out = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    assert out and out[0]["id"] == 0 and out[0]["result"]["serverInfo"]["name"] == "phnt-client", p.stdout + p.stderr
    # required as a library (not the program): it does not start a server
    lib = tmp_path / "lib.js"
    lib.write_text(f"const c = require({json.dumps(str(INDEX))}); console.log(typeof c.Client);\n", encoding="utf-8")
    p = subprocess.run([NODE, str(lib)], input="", capture_output=True, text=True, env=env, timeout=30)
    assert p.stdout.strip() == "function", p.stdout + p.stderr
