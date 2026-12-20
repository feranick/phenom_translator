"""ADOPTING_LABT.md step 12.4 (2026.12.09.13): `phnt session` driven whole, as dsxt did, on a virtual display:
labt's window with phnt's part opens, labt-client pairs from "another computer" and starts a request, the admin
page's End session ends the session (the window closes, the process stops), and the request, in its own runner,
finishes and puts the Phenom back. Needs tkinter and a display: `xvfb-run -a python -m pytest tests/test_session*.py`
(skipped otherwise)."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytest.importorskip("tkinter")
if os.name != "nt" and not os.environ.get("DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)

from lab_translator import client as labt_client  # noqa: E402
from lab_translator import sessions  # noqa: E402

from phenom_translator import api, facility, fake, store  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SERIES = {"kind": "series", "acquire": {"size_px": [128, 128], "frames": 1}, "series": {"count": 4, "interval_s": 1.0}}

SCRIPT = textwrap.dedent(f"""
    import sys
    sys.path.insert(0, {str(ROOT)!r})
    from lab_translator import sessions
    from phenom_translator import facility, facility_session
    orig = sessions.Session.__init__
    def init(self, *a, **k):                      # the line the window shows, for the test (a person reads it)
        orig(self, *a, **k)
        print("LINE", self.line(), flush=True)
    sessions.Session.__init__ = init
    facility.INSTRUMENT.port = 0
    sys.exit(facility_session.main(network_host="127.0.0.1"))
""")


def _screen_not_blank():
    if sys.platform == "darwin":        # macOS Tk renders native Aqua, not XQuartz's X11 DISPLAY
        return True
    try:
        from PIL import ImageGrab
        im = ImageGrab.grab(xdisplay=os.environ.get("DISPLAY")) if os.name != "nt" else ImageGrab.grab()
    except Exception:  # noqa: BLE001 - a screenshot is a bonus where it can be taken
        return True
    if os.environ.get("PHNT_TEST_SCREENSHOT"):              # to look at the window
        im.save(os.environ["PHNT_TEST_SCREENSHOT"])
    lo, hi = im.convert("L").getextrema()
    return hi - lo > 50


def test_a_whole_session_in_its_window(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setenv("LABT_CLIENT_DIR", str(tmp_path / "labt-client"))
    facility.init()
    fake.set_state(acq_time_s=0.3)
    p = subprocess.Popen([sys.executable, "-c", SCRIPT], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=dict(os.environ))
    try:
        line = ""
        for _ in range(200):
            out = p.stdout.readline()
            if out.startswith("LINE "):
                line = out.split(" ", 1)[1].strip()
                break
            if p.poll() is not None:
                break
        assert line, p.stderr.read()
        addr, code, fp = line.split()
        for _ in range(80):                                   # the window drawn (CI's runner: over a second)
            if _screen_not_blank():
                break
            time.sleep(0.25)
        assert _screen_not_blank(), ("the session window was not drawn within 20 s", p.poll(),
                                     p.stderr.read() if p.poll() is not None else "")
        monkeypatch.setattr(labt_client, "NAME", "phnt")
        c = labt_client.Client()
        r = c.pair(addr, code, fp)
        assert r["ok"] and r["tool"] == "phnt", r
        r = json.loads(c.call("run_studies", {"studies": {"s": SERIES}})["content"][0]["text"])
        assert r["ok"], r
        req = r["request"]
        for _ in range(100):                                  # running in its own runner process
            if api.study_status(req)["state"] == "running":
                break
            time.sleep(0.1)
        files = sessions.Files(facility.FAC)
        assert files.current()["request"] == req
        assert files.request_end(facility.current_user())["ok"]          # the admin page's End this session
        assert p.wait(30) == 0                                # the window closed, the process stopped
        rec = store.read_json(files.session_path())
        assert rec["ended"] and rec["requests"] == 1
        st = {}
        for _ in range(300):
            st = api.study_status(req)
            if st["state"] in ("done", "failed", "stopped"):
                break
            time.sleep(0.1)
        assert st["state"] == "done", st                      # the session's end does not stop a request
        assert not fake.state()["exclusive"]["held"]          # the Phenom put back, its access given up
        r = json.loads(c.call("jobs", {})["content"][0]["text"])
        assert not r.get("ok", True) and "pair" in json.dumps(r)        # the chat lost access at once
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(10)
