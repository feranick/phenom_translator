"""The panel in a web browser: the page, its JSON, STOP and Yes/No, and the key and host checks that keep other web
pages in the same browser from answering a request."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from phenom_translator import api, fake, panel, runner, store, webpanel

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


@pytest.fixture
def web():
    src = panel.Local(0.1)
    httpd = webpanel.make_server(src)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    src.close()


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode("utf-8")


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "X-Phnt": "1"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, json.loads(r.read())


def _code(fn, *a, **k):
    try:
        return fn(*a, **k)[0]
    except urllib.error.HTTPError as e:
        return e.code


def test_page_and_view_with_the_key(web):
    base = web.url.split("/?")[0]
    st, html = _get(web.url)
    assert st == 200 and web.key in html and "STOP" in html and "No, do not run" in html
    end = time.time() + 10
    while time.time() < end:
        v = json.loads(_get(f"{base}/view?k={web.key}")[1])
        if v["rows"][0][1] != "not read yet":
            break
        time.sleep(0.1)
    assert v["rows"][0] == ["Instrument", "Operational / LiveSem", "ok"] and v["where"] == "this PC"
    assert v["request"]["line"] == "No request"
    assert runner.panel_alive()                                     # the runner offers the panel


def test_without_the_key_or_from_another_host_nothing_answers(web):
    base = web.url.split("/?")[0]
    assert _code(_get, base + "/") == 403
    assert _code(_get, base + "/view?k=wrong") == 403
    assert _code(_post, base + "/answer?k=wrong", {"request": "x", "yes": True}) == 403
    port = web.server_address[1]
    # a page served from another name that resolves here (DNS rebinding) is refused even with the key
    assert _code(_get, f"{base}/view?k={web.key}", {"Host": f"evil.example:{port}"}) == 403


def test_yes_and_stop_from_the_browser(web, monkeypatch):
    base = web.url.split("/?")[0]
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": IMG}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=lambda: runner.Run(f).run(), daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.05)
    v = json.loads(_get(f"{base}/view?k={web.key}")[1])
    assert v["request"]["can_answer"] and v["request"]["request"] == f.name
    assert _post(f"{base}/answer?k={web.key}", {"request": f.name, "yes": True}) == (200, {"ok": True})
    t.join(20)
    assert store.read_json(f / "results.json")["confirmations"][0]["by"] == "panel"
    # STOP during a long acquisition
    fake.set_state(acq_time_s=5.0)
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    g = api._new_folder()
    store.write_json(g / "request.json", {"request": g.name, "studies": {"a": IMG}})
    store.write_json(g / "state.json", {"request": g.name, "state": "queued"})
    t = threading.Thread(target=lambda: runner.Run(g).run(), daemon=True)
    t.start()
    while store.read_json(g / "state.json").get("state") != "running" and time.time() < end + 10:
        time.sleep(0.05)
    assert _post(f"{base}/stop?k={web.key}", {"request": g.name})[0] == 200
    t.join(20)
    assert store.read_json(g / "results.json")["state"] == "stopped"


def test_the_web_panel_on_another_computer_through_the_feed(monkeypatch):
    import sys
    from pathlib import Path
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    src = panel.Remote([sys.executable, "-m", "phenom_translator.cli", "panel-feed", "--every", "0.2"], "op@sem-pc")
    httpd = webpanel.make_server(src)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        base = httpd.url.split("/?")[0]
        end = time.time() + 20
        v = None
        while time.time() < end:
            v = json.loads(_get(f"{base}/view?k={httpd.key}")[1])
            if v["rows"][0][1] != "not read yet":
                break
            time.sleep(0.1)
        assert v["rows"][0][1] == "Operational / LiveSem" and v["where"] == "via op@sem-pc"
    finally:
        httpd.shutdown()
        httpd.server_close()
        src.close()


def test_cli_web_panel_opens_and_closes(capsys):
    from phenom_translator import cli
    assert cli.main(["panel", "--web", "--no-browser", "--close-after", "1"]) == 0
    assert "http://127.0.0.1:" in capsys.readouterr().out


def test_the_yes_button_waits_and_takes_only_a_click():
    # two mistaken Yes clicks within ~3 s of a question (H6 2026-12-01, K1 2026-12-02): Yes only after 2 s on
    # screen, and not from the keyboard, in both panels
    from phenom_translator import panel
    page = webpanel.PAGE
    assert "YES_DELAY_MS = 2000" in page and "e.detail > 0" in page and 'id="yes" disabled tabindex="-1"' in page
    src = open(panel.__file__, encoding="utf-8").read()
    assert panel.YES_DELAY_S == 2.0 and "takefocus=0" in src and '"<KeyPress-space>", lambda e: "break"' in src


def test_a_post_without_the_page_header_or_from_another_site_is_refused(web):
    # 2026.12.03.11: the shared base (http_util), as ls6t's audit found its panels needed
    httpd = web
    if True:
        base = httpd.url.split("/?")[0]
        for headers, want in (({"Content-Type": "application/json"}, 403),
                              ({"X-Phnt": "1", "Origin": "http://evil.example"}, 403),
                              ({"X-Phnt": "1", "Content-Length": "-5"}, 400)):
            req = urllib.request.Request(f"{base}/stop?k={httpd.key}", data=b"{}", headers=headers, method="POST")
            try:
                urllib.request.urlopen(req, timeout=5)
                code = 200
            except urllib.error.HTTPError as e:
                code = e.code
            assert code == want, (headers, code)
        r = urllib.request.urlopen(f"{base}/?k={httpd.key}", timeout=5)
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
