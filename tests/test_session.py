"""Phase 2c step 2 (2026.12.03.12): the session server over real HTTPS: refusals, the line, pairing, the token, /mcp,
the user toolset, the admin's end, the longest session, requests and the session's end."""
import base64
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request

import pytest

from phenom_translator import api, config, facility, fake, netpanel, runner, sessions, store

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE           # the client checks the fingerprint (step 3); here: the server's behaviour


@pytest.fixture
def fac(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(sessions, "END_ANSWER_S", 0.05)
    facility.init()
    pol, _ = facility.load_policy()
    pol["users"][facility.current_user()] = {"allowed": True, "kinds": ["image", "navcam"], "session_hours_max": 1,
                                             "email": "me@example.edu", "name": "Me"}
    facility.save_policy(pol, "test")
    monkeypatch.setenv("PHNT_ACCESS", "user")
    yield tmp_path / "facility"
    s = sessions.ACTIVE
    if s is not None:
        s.close(wait=False)


@pytest.fixture
def sess(fac):
    s = sessions.Session(port=0, network_host="127.0.0.1")
    threading.Thread(target=s.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield s
    if not s.ended:
        s.end("test end")
    s.close(wait=False)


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


def test_a_session_needs_the_facility_and_an_allowed_account(tmp_path, monkeypatch):
    with pytest.raises(sessions.Refused, match="admin init"):
        sessions.Session(port=0, serve=False)
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "f"))
    facility.init()
    monkeypatch.setenv("PHNT_ACCESS", "user")
    with pytest.raises(sessions.Refused, match="not allowed"):
        sessions.Session(port=0, serve=False)


def test_one_session_at_a_time_and_not_beside_another_accounts_request(fac):
    store.write_json(runner.lock_path(), {"request": "run_x", "pid": os.getpid(), "since": "10:00",
                                          "user": "WIN\\someone"})
    with pytest.raises(sessions.Refused, match="someone's request is running"):
        sessions.Session(port=0, serve=False)
    runner.lock_path().unlink()
    store.write_json(sessions.session_path(), {"user": "WIN\\other", "pid": os.getpid(), "started_at": time.time(),
                                               "until": "18:00", "contact": "o@x.edu"})
    with pytest.raises(sessions.Refused, match="WIN.other has the Phenom.*o@x.edu"):
        sessions.Session(port=0, serve=False)
    # a session whose process is gone is cleared, with its usage line
    store.write_json(sessions.session_path(), {"user": "WIN\\other", "pid": 999999, "started_at": time.time() - 60})
    assert sessions.current() is None
    assert any("log-off" in r["outcome"] for r in facility.read_usage() if r["type"] == "session")


def test_the_line_and_pairing(sess):
    addr, code, fp = sess.line().split()
    assert addr == f"127.0.0.1:{sess.port}" and len(code) == 9 and code[4] == "-"
    assert fp == sessions.fingerprint16(sess.fingerprint) and len(fp) == 19
    res, text = call(sess, "pair", {"code": "WRONG-CODE"})
    assert res.get("isError") and "wrong code (4 tries left" in text
    tok = paired(sess)
    res, text = call(sess, "pair", {"code": code})
    assert res.get("isError") and "used already" in text
    assert store.read_json(sessions.session_path())["paired"]
    assert tok not in json.dumps(store.read_json(sessions.session_path()))        # only its hash is kept
    sess.new_code()
    tok2 = paired(sess)
    st, hd, b = post(sess, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tok)
    assert st == 401 and "Bearer" in hd.get("WWW-Authenticate", "") and "pair again" in b["error"]["message"]
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, tok2)
    assert st == 200


def test_a_code_expires_and_has_five_tries(sess, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    for _ in range(5):
        res, text = call(sess, "pair", {"code": "AAAA-AAAA"})
    assert "too many wrong codes" in text
    sess.new_code()
    sess._code_exp = time.time() - 1
    res, text = call(sess, "pair", {"code": sess.line().split()[1]})
    assert "expired" in text


def test_mcp_over_http(sess):
    st, hd, b = post(sess, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-06-18"}})
    assert st == 200 and b["result"]["serverInfo"]["name"] == "phnt-session" and hd.get("Mcp-Session-Id")
    assert b["result"]["protocolVersion"] == "2025-06-18"
    st, _, b = post(sess, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert st == 202
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in b["result"]["tools"]}
    assert {"pair", "study_format", "run_studies", "confirm", "get_image"} <= names and "instrument" in names
    assert st == 200
    assert post(sess, None, raw=b"[1,2]")[0] == 400
    assert post(sess, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Content-Type": "text/plain"})[0] == 415
    assert post(sess, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Origin": "https://evil.example"})[0] \
        == 403
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []})
    assert st == 200 and b["error"]["code"] == -32602                      # an empty list is not an object
    assert post(sess, None, raw=b"{}", headers={"Content-Length": "-1"})[0] == 400
    r = urllib.request.Request(f"https://127.0.0.1:{sess.port}/mcp", headers={"Host": f"127.0.0.1:{sess.port}"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(r, context=CTX, timeout=5)
    assert e.value.code == 405


def test_only_pair_and_study_format_before_pairing(sess):
    res, text = call(sess, "study_format")
    assert not res.get("isError") and json.loads(text)["status"]["facility"]["mode"] == "user"
    res, text = call(sess, "jobs")
    assert res.get("isError") and text.startswith("pair first")
    tok = paired(sess)
    res, text = call(sess, "jobs", token=tok)
    assert not res.get("isError")
    res, text = call(sess, "jobs", {"n": 5}, token=tok)
    assert res.get("isError") and "unknown arguments n" in text


def test_a_request_through_the_session_and_its_image(sess):
    tok = paired(sess)
    res, text = call(sess, "run_studies", {"studies": {"a": IMG}}, token=tok)
    r = json.loads(text)
    assert r["ok"], r
    f = config.out_dir() / r["request"]
    assert store.read_json(f / "request.json")["session"]["started_at"] == sess.started
    assert store.read_json(f / "request.json")["session"]["id"] == sess.id
    runner.Run(f).run()
    res, text = call(sess, "study_status", {"request": r["request"], "wait_s": 99}, token=tok)
    assert json.loads(text)["state"] == "done"
    res, _ = call(sess, "get_image", {"request": r["request"], "name": "a"}, token=tok)
    assert res["content"][0]["type"] == "image" and base64.b64decode(res["content"][0]["data"])[:4] == b"\x89PNG"
    assert sess.requests == 1 and store.read_json(sessions.session_path())["requests"] == 1
    res, text = call(sess, "run_studies", {"studies": {"m": {"kind": "montage", "montage": {"tiles": [2, 2]}}}},
                     token=tok)
    assert "kind 'montage' is not allowed" in text


def test_without_unsupervised_a_request_must_end_within_the_session(sess):
    tok = paired(sess)
    sess.expires = time.time() + 1.0
    res, text = call(sess, "run_studies", {"studies": {"a": {**IMG, "acquire": {"size_px": [2048, 2048],
                                                                               "frames": 64}}}}, token=tok)
    assert "the session ends in" in text and "not allowed unsupervised runs" in text


def test_the_admins_end_and_a_request_that_outlives_the_session(sess):
    tok = paired(sess)
    res, text = call(sess, "run_studies", {"studies": {"a": IMG}}, token=tok)
    f = config.out_dir() / json.loads(text)["request"]
    store.write_json(sessions.end_path(), {"by": "WIN\\admin", "time": time.time(), "stop_request": False,
                                           "pid": os.getpid()})
    assert sess.tick() == "ended by the admin WIN\\admin"
    d = store.read_json(sessions.session_path())                   # kept (nothing is deleted), saying how it ended
    assert d["ended"] == "ended by the admin WIN\\admin" and sessions.current() is None
    assert sessions.session_path().parent.name == "live" and sessions.end_path().parent == config.facility_dir()
    st, _, b = post(sess, {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}, tok)
    assert st == 401 and "ended by the admin" in b["error"]["message"]          # the reason, not a timeout
    runner.Run(f).run()                                                          # it ran on
    res = store.read_json(f / "results.json")
    assert res["state"] == "done" and "ended by the admin" in res["session_ended_during_run"]["how"]
    rows = [r for r in facility.read_usage() if r["type"] == "session"]
    assert rows and rows[0]["outcome"] == "ended by the admin WIN\\admin" and rows[0]["requests"] == 1


def test_the_longest_session_is_held_by_a_running_request_then_a_grace(sess):
    sess.expires = time.time() - 1
    store.write_json(runner.lock_path(), {"request": "run_y", "pid": os.getpid(), "since": "now",
                                          "user": facility.current_user()})
    assert sess.tick() is None                                   # held open
    runner.lock_path().unlink()
    assert sess.tick() is None and sess.grace_until > time.time() + 1700
    sess.grace_until = time.time() - 1
    assert sess.tick() == "the longest session for this account ended"


def test_the_panel_alone_answers_mcp_with_no_session(fac):
    from phenom_translator import panel
    httpd = netpanel.make_server(sessions._NoPanel(), 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"https://127.0.0.1:{httpd.port}/mcp", method="POST",
                                     data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                                     headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{httpd.port}"})
        b = json.loads(urllib.request.urlopen(req, context=CTX, timeout=5).read())
        assert "no phnt session runs on this PC" in b["error"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_port_in_use_is_refused_and_named(sess):
    with pytest.raises(RuntimeError, match=f"port {sess.port}"):
        netpanel.make_server(sessions._NoPanel(), sess.port)


def test_console_session_prints_the_line(fac, monkeypatch, capsys):
    import io
    import sys
    from phenom_translator import panel
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))           # stdin closes at once: the session ends
    monkeypatch.setattr(panel, "Local", lambda every: sessions._NoPanel())
    assert sessions.run_console(port=0, network_host="127.0.0.1") == 0
    out = capsys.readouterr().out
    assert "Type this line in the chat" in out and "session ended: ended at the Phenom" in out


def test_a_session_writes_only_live_session_json_and_keeps_the_previous_one(fac):
    before = {p for p in fac.rglob("*") if p.is_file()}
    s = sessions.Session(port=0, network_host="127.0.0.1", serve=False)
    s.end("ended at the Phenom")
    after = {p for p in fac.rglob("*") if p.is_file()}
    assert {p.relative_to(fac).as_posix() for p in after - before} <= {"live/session.json",
                                                                      f"usage/{facility.norm(s.user)}.jsonl",
                                                                      f"usage/{s.user}.jsonl"}
    s2 = sessions.Session(port=0, network_host="127.0.0.1", serve=False)
    assert store.read_json(sessions.session_path())["previous"]["ended"] == "ended at the Phenom"
    assert sessions.ended_info(s.started, s.id)["how"] == "ended at the Phenom" and sessions.ended_info(s2.started, s2.id) is None
    # two sessions started within the same millisecond (a fast CI runner): told apart by their ids
    s2.started = s.started
    s2.write()
    assert sessions.ended_info(s.started, s.id)["how"] == "ended at the Phenom" and sessions.ended_info(s2.started, s2.id) is None
    s2.end("test")


def test_live_holds_what_changes_and_the_permissions_plan(tmp_path, monkeypatch):
    f = tmp_path / "fac"
    monkeypatch.setenv("PHNT_FACILITY", str(f))
    (f / "panel" / "tls").mkdir(parents=True)
    (f / "panel" / "tls" / "cert.pem").write_text("x")
    (f / "panel" / "status.json").write_text("{}")
    (f / "sem_focus.json").write_text("{}")
    (f / "session_last.json").write_text("{}")
    store.write_json(f / "facility.json", {})
    moved = facility.migrate_live()
    assert (f / "tls" / "cert.pem").exists() and (f / "live" / "panel" / "status.json").exists()
    assert (f / "live" / "sem_focus.json").exists() and not (f / "session_last.json").exists()
    assert set(moved) == {"tls", "panel", "sem_focus.json"}
    assert runner.lock_path().parent.name == "live" and netpanel.tls_dir() == f / "tls"
    from phenom_translator import survey
    assert survey.active_path().parent.name == "live"
    plan = [" ".join(c) for c in facility.acl_plan(f)]
    assert plan[0].endswith("*S-1-5-32-545:(OI)(CI)RX")                    # users read the rest
    assert plan[2] == f"icacls {f / 'live'} /inheritance:r /grant:r *S-1-5-32-544:(OI)(CI)F *S-1-5-18:(OI)(CI)F " \
                      "*S-1-5-32-545:(OI)(CI)M"
    assert plan[-1].startswith(f"icacls {f / 'facility.json'}") and plan[-1].endswith("*S-1-5-32-545:R")
    ran = []
    out = facility.apply_acls(f, run=lambda c: ran.append(c) or 0)
    assert ran and all(o["exit"] == 0 for o in out)
