"""phnt's facility session on labt (2026.12.09.9, ADOPTING_LABT.md steps 4-7): labt's Session serves phnt's own MCP
tools (no wrappers) with the account's limits over real HTTPS; a session's waits within labt's 40 s; who answered;
get_image's picture; panel_access on the session's port; the window's phnt part (Panel); phnt's certificate adopted
with its fingerprint; the usage line of a session sums its requests' beam time; `phnt panel --web --network` through
labt's netpanel. labt's own machinery (codes, tokens, the longest session, the HTTP checks) is tested in labt."""
import base64
import http.client
import json
import ssl
import time
import urllib.error
import urllib.request

import pytest

from lab_translator import sessions, sessionui
from phenom_translator import api, config, facility, facility_session, mcp_server, runner, store

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE           # the client checks the fingerprint; here: the server's behaviour


@pytest.fixture
def fac(tmp_path, monkeypatch):
    monkeypatch.setattr(facility.INSTRUMENT, "port", 0)   # any free port (labt reads port 0 as the instrument's)
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(sessions, "END_ANSWER_S", 0.05)
    facility.init()
    pol, _ = facility.load_policy()
    pol["users"][facility.current_user()] = {"allowed": True, "kinds": ["image", "navcam"], "session_hours_max": 1,
                                             "email": "me@example.edu", "name": "Me", "limits": {"frames_max": 4}}
    facility.save_policy(pol, "test")
    monkeypatch.setenv("PHNT_ACCESS", "user")
    facility.with_instructions()
    yield tmp_path / "facility"
    s = sessions.active()
    if s is not None:
        if not s.ended:
            s.end("test end")
        s.close(wait=False)


@pytest.fixture
def sess(fac):
    p = facility_session.Panel(0.2)
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", panel=p)
    s.serve_in_background()
    yield s
    if not s.ended:
        s.end("test end")
    s.close(wait=False)
    p.close()


def post(s, msg, token=None, headers=None, raw=None):
    h = {"Content-Type": "application/json", "Host": f"127.0.0.1:{s.port}"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    req = urllib.request.Request(f"https://127.0.0.1:{s.port}/mcp", method="POST", headers=h,
                                 data=raw if raw is not None else json.dumps(msg).encode())
    try:
        r = urllib.request.urlopen(req, context=CTX, timeout=30)
        body = r.read()
        return r.status, dict(r.headers), (json.loads(body) if body else None)
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, dict(e.headers), json.loads(body)
        except ValueError:
            return e.code, dict(e.headers), body


def call(s, name, args=None, token=None, mid=1):
    st, _, b = post(s, {"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                        "params": {"name": name, "arguments": args or {}}}, token)
    assert st == 200, (st, b)
    res = b["result"]
    text = res["content"][-1].get("text", "")
    return res, text


def paired(s):
    code = s.line().split()[1]
    res, text = call(s, "pair", {"code": code})
    assert not res.get("isError"), text
    return json.loads(text)["token"]


def test_a_session_serves_phnts_own_tools_with_the_accounts_limits(sess):
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18"}})
    init = b["result"]
    assert init["serverInfo"]["name"] == "phnt-session" and init["instructions"] == mcp_server.SESSION_INSTRUCTIONS
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in b["result"]["tools"]]
    # a user's session (PHNT_ACCESS=user): every tool but the admins' sample exchange (2026.12.17.1)
    assert names[0] == "pair" and set(names[1:]) == set(mcp_server.USER_TOOLS) - {"sample_exchange"}
    tok = paired(sess)
    res, text = call(sess, "run_studies", {"studies": {"a": {**IMG, "acquire": {"size_px": [128, 128],
                                                                                 "frames": 16}}}}, token=tok)
    assert "the facility's cap for" in text and "limits." not in text
    res, text = call(sess, "run_studies", {"studies": {"m": {"kind": "montage", "montage": {"tiles": [2, 2]}}}},
                     token=tok)
    assert "kind 'montage' is not allowed" in text
    res, text = call(sess, "run_studies", {"studies": {"a": IMG}}, token=tok)
    r = json.loads(text)
    assert r["ok"], r
    f = config.out_dir() / r["request"]
    req = store.read_json(f / "request.json")
    assert req["session"]["id"] == sess.id and req["access"] == "user" and req["policy"]["limits"]["frames_max"] == 4
    assert sess.requests == 1 and sess.request == r["request"]
    runner.Run(f).run()
    res, text = call(sess, "study_status", {"request": r["request"], "wait_s": 99}, token=tok)
    assert json.loads(text)["state"] == "done"
    res, _ = call(sess, "get_image", {"request": r["request"], "name": "a"}, token=tok)
    kinds = [c["type"] for c in res["content"]]
    assert kinds[0] == "image" and base64.b64decode(res["content"][0]["data"])[:4] == b"\x89PNG"
    assert "text" in kinds                                       # where it lies on the stage, too


def test_a_sessions_waits_stay_within_labts_budget_and_say_who_answered(sess, monkeypatch):
    seen = {}
    monkeypatch.setattr(api, "study_status", lambda request=None, wait_s=0: seen.update(wait=wait_s) or {"ok": True})
    monkeypatch.setattr(api, "confirm", lambda request, answer, by="", **kw: seen.update(by=by) or {"ok": True})
    tok = paired(sess)
    call(sess, "study_status", {"wait_s": 50}, token=tok)
    assert seen["wait"] == sessions.TOOL_WAIT_S == 40.0
    call(sess, "confirm", {"request": "run_x", "answer": "yes"}, token=tok)
    assert seen["by"] == "chat (session)"
    sess.end("over")
    assert mcp_server.study_status(wait_s=50) and seen["wait"] == 50        # no session: phnt's own limit
    mcp_server.confirm("run_x", "yes")
    assert seen["by"] == "chat"


def test_panel_access_in_a_session_opens_the_panel_on_its_port(sess):
    tok = paired(sess)
    res, text = call(sess, "panel_access", {}, token=tok)
    out = json.loads(text)
    assert out["ok"] and f":{sess.port}/?code=" in out["link"] and out["fingerprint"] == sess.fingerprint
    code = out["link"].split("code=")[1]
    c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=CTX, timeout=10)
    c.request("GET", f"/?code={code}", headers={"Host": f"127.0.0.1:{sess.port}"})
    r = c.getresponse()
    r.read()
    assert r.status == 303
    cookie = r.getheader("Set-Cookie").split(";")[0]
    c.request("GET", "/view", headers={"Host": f"127.0.0.1:{sess.port}", "Cookie": cookie})
    r = c.getresponse()
    v = json.loads(r.read())
    assert r.status == 200 and v["rows"] and "request" in v
    c.request("GET", "/", headers={"Host": f"127.0.0.1:{sess.port}", "Cookie": cookie})
    r = c.getresponse()
    assert b"phnt" in r.read() and r.status == 200
    c.close()


def test_panel_access_over_ssh_reaches_the_sessions_panel(sess, monkeypatch):
    """The MCP server over SSH is another process than the session's: labt .19 keeps the session's panel codes in
    live\\panel_codes.json, so its link opens the session's panel (phnt made them in the session's process before)."""
    monkeypatch.setattr(sessions, "active", lambda: None)          # as in another process
    out = api.panel_access()
    assert out["ok"] and f":{sess.port}/?code=" in out["link"] and out["fingerprint"] == sess.fingerprint
    c = http.client.HTTPSConnection("127.0.0.1", sess.port, context=CTX, timeout=10)
    c.request("GET", "/?code=" + out["link"].split("code=")[1], headers={"Host": f"127.0.0.1:{sess.port}"})
    r = c.getresponse()
    r.read()
    assert r.status == 303
    cookie = r.getheader("Set-Cookie").split(";")[0]
    v = {}
    for _ in range(100):                                           # the reader reads every 0.2 s
        c.request("GET", "/view", headers={"Host": f"127.0.0.1:{sess.port}", "Cookie": cookie})
        v = json.loads(c.getresponse().read())
        if v.get("rows"):
            break
        time.sleep(0.05)
    assert v["rows"]
    c.close()


def test_the_page_says_which_picture_it_has(sess):
    """labt .20 passes GET /view's query to the panel: ?have=<key> leaves the latest picture's pixels out."""
    p = facility_session.Panel(0.2)
    try:
        p.src.view = lambda: {"rows": [], "latest": {"key": "k1", "label": "a", "png": "AAAA"}}
        assert p.view()["latest"]["png"] == "AAAA" and p.view({"have": "k0"})["latest"]["png"] == "AAAA"
        assert "png" not in p.view({"have": "k1"})["latest"]
    finally:
        p.close()


def test_the_windows_question_and_its_answer(sess, monkeypatch):
    """Step 12.2: the panel's view with a request and its question; Yes in the session window runs it."""
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    p = facility_session.Panel(0.2)
    try:
        r = api.run_studies({"a": IMG})
        assert r["ok"], r
        rv = {}
        for _ in range(200):
            rv = p.view()["request"]
            if rv.get("can_answer"):
                break
            time.sleep(0.05)
        assert rv["request"] == r["request"] and rv["can_answer"] and "phnt request" in rv["question"], rv
        p.answer(r["request"], True)
        st = {}
        for _ in range(300):
            st = api.study_status(r["request"])
            if st["state"] in ("done", "failed", "stopped", "not_confirmed"):
                break
            time.sleep(0.1)
        assert st["state"] == "done", st
        res = store.read_json(config.out_dir() / r["request"] / "results.json")
        assert res["confirmations"][-1]["by"] == facility_session.WHERE           # who said Yes, recorded
    finally:
        p.close()


def test_the_session_windows_phnt_part(sess):
    p = facility_session.Panel(0.2)
    try:
        for _ in range(100):
            v = p.view()
            if v["rows"]:
                break
            time.sleep(0.05)
        assert all(len(r) == 2 for r in v["rows"]) and v["request"].get("can_stop") is False
        t = sessionui.texts(sess, v)
        assert "Phenom" in t["rows"] or "Mode" in t["rows"] or t["rows"]
        r = api.run_studies({"a": IMG})                       # PHNT_CONFIRM never in the fixture: asks nobody
        assert r["ok"], r
        for _ in range(100):                                  # the reader reads every 0.2 s
            rv = p.view()["request"]
            if rv.get("request") == r["request"]:
                break
            time.sleep(0.05)
        assert rv.get("request") == r["request"] and rv.get("can_stop")
        p.stop(r["request"])
        stop = store.read_json(config.out_dir() / r["request"] / "stop") or store.read_json(runner.panel_dir() / "stop")
        assert stop and "session window" in json.dumps(stop)
    finally:
        p.close()


def test_phnts_own_certificate_is_adopted_and_keeps_its_fingerprint(tmp_path, monkeypatch):
    """Before labt phnt kept its self-made certificate as cert.pem / key.pem (the names labt keeps for a person's own,
    never renewed): adopted as phnt-cert.pem, the fingerprint users pinned stays (step 9)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import datetime
    monkeypatch.setenv("PHNT_HOME", str(tmp_path / "home"))
    d = tmp_path / "home" / "panel" / "tls"
    d.mkdir(parents=True)
    import ipaddress
    from lab_translator import tls
    nm = tls.names()                                   # as phnt made it: this PC's names and addresses
    k = ec.generate_private_key(ec.SECP256R1())
    cn = f"phnt panel {nm['fqdn']}"[:64]               # a common name is at most 64 characters (CI's long names)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    alt = [x509.DNSName(h) for h in nm["dns"]] + [x509.IPAddress(ipaddress.ip_address(i)) for i in nm["ips"]]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .sign(k, hashes.SHA256()))
    (d / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (d / "key.pem").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption()))
    fp = ":".join(f"{b:02X}" for b in cert.fingerprint(hashes.SHA256()))
    out = facility.ensure_cert()
    assert (d / "phnt-cert.pem").exists() and not (d / "cert.pem").exists()
    assert out["fingerprint"] == fp and not out["made"] and not out["own"]
    # the PC's name changed since (a new address): labt makes it again (phnt's own never did); the clients pair anew
    monkeypatch.setattr(tls, "names", lambda fresh=False: {**nm, "dns": nm["dns"] + ["newname.example.edu"]})
    out = facility.ensure_cert()
    assert out["made"] and "newname.example.edu" in out["made_because"] and out["fingerprint"] != fp


def test_a_sessions_usage_line_sums_its_requests_beam_time(fac):
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    t = time.strftime("%Y-%m-%d %H:%M:%S")
    for b in (30.0, 12.5, None):
        facility.record_usage({"type": "request", "request": "r", "start": t, "beam_on_s": b,
                               "session": s.id, "outcome": "done"})
    s.requests = 3
    s.end("test")
    s.close(wait=False)
    rows = [r for r in facility.read_usage() if r.get("type") == "session"]
    assert rows and rows[0]["beam_on_s"] == 42.5


def test_the_network_panel_through_labt_and_its_link_from_the_chat(tmp_path, monkeypatch):
    """`phnt panel --web --network` (no session): labt's netpanel with phnt's page; panel_access over SSH gives a link
    whose code the panel's process takes (the code file they share)."""
    import threading
    from lab_translator import netpanel
    from phenom_translator import panel, webpanel
    monkeypatch.setenv("PHNT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PHNT_OUT", str(tmp_path / "out"))
    assert not api.panel_access()["ok"] and "phnt panel --web --network" in api.panel_access()["error"]
    facility.ensure_cert()
    src = panel.Local(0.2)
    net = netpanel.make_server("phnt", facility.FAC.tls_dir(), facility.panel_dir(), 0, bind="127.0.0.1",
                               panel=webpanel.NetPanel(src), code_file=facility.panel_code_file())
    threading.Thread(target=net.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        out = api.panel_access()
        assert out["ok"], out
        code = out["link"].split("code=")[1]
        c = http.client.HTTPSConnection("127.0.0.1", net.port, context=CTX, timeout=10)
        c.request("GET", f"/?code={code}", headers={"Host": f"127.0.0.1:{net.port}"})
        r = c.getresponse()
        r.read()
        assert r.status == 303
        c.request("POST", "/mcp", body=b"{}", headers={"Host": f"127.0.0.1:{net.port}",
                                                       "Content-Type": "application/json"})
        r = c.getresponse()
        assert b"no phnt session runs" in r.read()               # the panel alone answers: named
        c.close()
    finally:
        net.shutdown()
        net.server_close()
        netpanel.clear_status(facility.panel_dir())
        src.close()


def test_console_session_prints_the_line(fac, monkeypatch, capsys):
    import io
    import sys
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))           # stdin closes at once: the session ends
    monkeypatch.setattr(facility.INSTRUMENT, "port", 0)
    rc = facility_session.main(console=True)
    out = capsys.readouterr().out
    assert rc == 0 and "phnt session for" in out and "Type this line in the chat" in out
