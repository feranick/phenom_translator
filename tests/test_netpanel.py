"""The panel on the network: HTTPS with phnt's certificate, a one-time link from the chat, the session it gives, and
everything refused without them."""
import http.client
import json
import ssl
import threading
import time

import pytest

pytest.importorskip("cryptography")

from phenom_translator import api, netpanel, panel, runner, store  # noqa: E402

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


@pytest.fixture
def net():
    src = panel.Local(0.1)
    httpd = netpanel.make_server(src, port=0, bind="127.0.0.1")
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    netpanel.clear_status()
    src.close()


def _req(httpd, method, path, body=None, headers=None, host="127.0.0.1"):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    c = http.client.HTTPSConnection("127.0.0.1", httpd.port, context=ctx, timeout=10)
    h = {"Host": f"{host}:{httpd.port}", **(headers or {})}
    c.request(method, path, body=body, headers=h)
    der = c.sock.getpeercert(binary_form=True)
    r = c.getresponse()
    out = (r.status, dict(r.getheaders()), r.read().decode("utf-8", "replace"))
    c.close()
    return out, der


def _pair(httpd, code):
    """Opening the link from the chat: /?code=..."""
    (st, hd, body), _ = _req(httpd, "GET", f"/?code={code}")
    cookie = (hd.get("Set-Cookie") or "").split(";")[0]
    return st, cookie


def test_certificate_made_once_and_its_fingerprint(net):
    import hashlib
    tls = netpanel.ensure_cert()
    assert not tls["made"] and tls["fingerprint"] == net.tls["fingerprint"]       # kept: a person may put a real one
    (_, _, _), der = _req(net, "GET", "/")
    fp = ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())
    assert fp == tls["fingerprint"]                                                  # what the browser will show
    st = netpanel.status()
    assert st["url"].startswith("https://") and st["fingerprint"] == fp


def test_nothing_without_a_session_and_the_code_gives_one(net):
    (st, _, body), _ = _req(net, "GET", "/")
    assert st == 401 and "link from the chat" in body and "STOP" not in body and "<form" not in body
    assert _req(net, "GET", "/view")[0][0] == 401
    assert _req(net, "POST", "/stop", body="{}", headers={"X-Phnt": "1"})[0][0] == 401
    acc = api_access()
    assert acc["ok"] and len(acc["code"]) == netpanel.CODE_LEN and acc["fingerprint"] == net.tls["fingerprint"]
    assert acc["link"] == f"{acc['url']}?code={acc['code']}"
    assert _pair(net, "WRONGXX1")[0] == 403
    st, cookie = _pair(net, acc["code"].lower())                                    # any case
    assert st == 303 and cookie.startswith("phnt_session=")
    (st, _, body), _ = _req(net, "GET", f"/?code={acc['code']}")
    assert st == 403 and "used already or has expired" in body                       # one use
    (st, _, body), _ = _req(net, "GET", "/", headers={"Cookie": cookie})
    assert st == 200 and "STOP" in body
    v = json.loads(_req(net, "GET", "/view", headers={"Cookie": cookie})[0][2])
    assert v["where"] == "this PC, from the network" and v["rows"]
    # a POST without the X-Phnt header (a form on another site) is refused even with the cookie
    assert _req(net, "POST", "/stop", body="{}", headers={"Cookie": cookie})[0][0] == 403


def api_access():
    return netpanel.access()


def test_codes_expire_and_run_out_of_tries(monkeypatch):
    c = netpanel.new_code()
    d = store.read_json(netpanel._pairing_path())
    assert c not in json.dumps(d) and len(d["hash"]) == 64                          # only the hash is kept
    for _ in range(netpanel.CODE_TRIES):
        assert not netpanel.check_code("AAAAAAAA")
    assert not netpanel.check_code(c)                                                # out of tries
    c = netpanel.new_code()
    monkeypatch.setattr(netpanel.time, "time", lambda: 1e12)
    assert not netpanel.check_code(c)                                                # expired


def test_another_host_name_is_refused(net):
    assert _req(net, "GET", "/", host="evil.example")[0][0] == 403


def test_yes_from_the_network_page(net):
    code = netpanel.new_code()
    _, cookie = _pair(net, code)
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": IMG}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=lambda: runner.Run(f).run(), daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.05)
    (st, _, _), _ = _req(net, "POST", "/answer", body=json.dumps({"request": f.name, "yes": True}),
                         headers={"Cookie": cookie, "X-Phnt": "1", "Content-Type": "application/json"})
    assert st == 200
    t.join(20)
    assert store.read_json(f / "results.json")["confirmations"][0]["by"] == "panel"


def test_access_when_the_network_panel_is_not_running():
    r = netpanel.access()
    assert not r["ok"] and "phnt panel --web --network" in r["error"]


def test_firewall_command():
    cmd = netpanel.firewall_command(8773)
    assert cmd.startswith("netsh advfirewall firewall add rule") and "localport=8773" in cmd and "program=" in cmd


def test_the_certificate_is_kept_with_the_pc_in_every_mode(tmp_path, monkeypatch):
    """The installer's check runs on the simulated XL and looks in PHNT_HOME/panel/tls."""
    monkeypatch.setenv("PHNT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PHNT_OUT", str(tmp_path / "out"))
    for mode in ("fake", "phenom"):
        monkeypatch.setenv("PHNT_MODE", mode)
        assert netpanel.tls_dir() == tmp_path / "home" / "panel" / "tls"
    monkeypatch.setenv("PHNT_MODE", "fake")
    netpanel.ensure_cert()
    assert (tmp_path / "home" / "panel" / "tls" / "cert.pem").exists()
    assert not (tmp_path / "out" / "sim_panel" / "tls").exists()
