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
    assert store.read_json(f / "results.json")["confirmations"][0]["by"] == "the panel"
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
    import os
    import sys
    from pathlib import Path
    cur_pp = os.environ.get("PYTHONPATH", "")
    root = str(Path(__file__).resolve().parents[1])
    monkeypatch.setenv("PYTHONPATH", f"{root}{os.pathsep}{cur_pp}" if cur_pp else root)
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
    # 2026.12.03.11: the shared base (labt's lab_translator.web from 2026.12.09.10), as ls6t's audit found its panels needed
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


def test_the_panel_in_boxes_with_the_latest_image():
    # 2026.12.04.2: the panel in boxes as ls6t's status window, the latest image of the latest request below
    import base64
    import io
    import numpy as np
    from phenom_translator import panel, render
    a = (np.arange(64 * 48) % 251).astype(np.uint8).reshape(48, 64)
    assert (render.read_png(render.png_bytes(a)) == a).all()
    rgb = np.stack([a, a[::-1], a.T[:48, :48].repeat(2, axis=1)[:, :64]], axis=-1)
    assert (render.read_png(render.png_bytes(rgb)) == rgb).all()
    assert render.thumbnail(np.zeros((1024, 1024))).shape == (256, 256)
    s = panel.merge(fake.FakeAdapter().status(), None)
    g = {x["title"]: {n: (t, lv) for n, t, lv in x["rows"]} for x in panel.groups(s, panel.context(), "read now")}
    assert list(g) == ["Phenom", "Instrument held by", "Beam and detectors", "Stage", "Last checks"]
    assert g["Phenom"]["Instrument"][0] == "Operational / LiveSem" and g["Phenom"]["Read"][0] == "read now"
    assert g["Instrument held by"]["Holder"] == ("nobody: the instrument is free", "ok")
    assert g["Stage"]["Under"][0] == "SEM" and g["Last checks"]["Health"] == ("all OK", "ok")
    assert "navcam_offset" in g["Last checks"]["NavCam overview"][0]
    # a request done: its image is the latest, sent over the feed once
    from phenom_translator import api
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image", "acquire": {
        "size_px": [128, 128], "frames": 1}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    import os
    os.environ["PHNT_CONFIRM"] = "never"
    try:
        runner.Run(f).run()
    finally:
        os.environ.pop("PHNT_CONFIRM", None)
    lt = panel.latest_image(panel.current_request())
    assert lt["label"].startswith(f"{f.name}/a.png") and render.read_png(base64.b64decode(lt["png"])).shape[:2] == (128, 128)
    r_fd, w_fd = os.pipe()
    out = io.StringIO()
    with os.fdopen(r_fd, encoding="utf-8") as inp:
        t = threading.Thread(target=panel.feed, kwargs={"every_s": 0.05, "out": out, "inp": inp})
        t.start()
        time.sleep(0.6)
        os.close(w_fd)                                                  # the SSH connection ends
        t.join(10)
    lines = [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]
    assert len(lines) >= 3 and lines[0]["latest"]["png"] and all("png" not in x["latest"] for x in lines[1:])
    assert [x["title"] for x in lines[0]["groups"]][0] == "Phenom"
    v = webpanel.without_known_picture({"latest": dict(lt)}, f"/view?k=x&have={lt['key']}")
    assert "png" not in v["latest"] and v["latest"]["key"] == lt["key"]
    assert "png" in webpanel.without_known_picture({"latest": dict(lt)}, "/view?k=x&have=")["latest"]


def test_the_time_counts_on_while_the_request_waits_for_its_answer():
    # H0c at the XL (2026-12-04): the question showed "(0 s)" for a minute (the runner writes only on changes)
    then = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 40))
    st = {"request": "run_x", "state": "awaiting_confirmation", "elapsed_s": 0.5, "updated": then}
    assert 39 <= panel.elapsed(st) <= 45 and "(4" in panel.request_view(st)["line"]
    assert panel.elapsed({**st, "state": "done"}) == 0.5
