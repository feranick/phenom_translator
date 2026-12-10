"""CI on the Windows runner (2026.12.03.17), with the INSTALLED phnt (C:\\Program Files\\phnt\\python\\python.exe) on the
fake XL: a facility session (labt's, from 2026.12.09.9) on a test port; labt-client (its Python form, as the Phenom's
entry, `--name phnt`; phnt's own client until 2026.12.09.12) pairs over HTTPS (a wrong fingerprint refused first, the
code not sent), runs one image through the session, waits for it, ends the session; the usage log has the
session's line. As ls6t's tools/ci_session_check.py.

    python tools\\ci_session_check.py [PORT]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time

os.environ.setdefault("PHNT_MODE", "fake")
os.environ.setdefault("PHNT_CONFIRM", "never")
os.environ.setdefault("LABT_CLIENT_DIR", tempfile.mkdtemp(prefix="labt-client-"))

from lab_translator import client, sessions  # noqa: E402
from phenom_translator import config, facility  # noqa: E402

IMG = {"kind": "image", "acquire": {"size_px": [256, 256], "frames": 1}}


def text_of(res: dict):
    t = res["content"][0].get("text", "")
    try:
        return json.loads(t)
    except ValueError:
        return {"text": t}


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18774
    if not config.facility_active():
        print("FAIL: no facility folder")
        return 1
    facility.with_instructions()
    s = sessions.Session(facility.FAC, port=port, network_host="127.0.0.1")     # labt's session (2026.12.09.9)
    s.serve_in_background()
    stop = threading.Event()

    def tick():
        while not stop.is_set():
            s.tick()
            stop.wait(0.5)
    threading.Thread(target=tick, daemon=True).start()
    addr, code, fp = s.line().split()
    print(f"session for {s.user} ({s.mode}) on {addr}")
    client.NAME = "phnt"                       # the Phenom's own entry: it checks the session is phnt's
    c = client.Client()
    wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
    r = c.pair(addr, code, wrong)
    assert not r.get("ok") and "NOT sent" in r.get("error", ""), r
    assert s.code_state()["live"], "the code was used by a pairing with a wrong fingerprint"
    r = c.pair(addr, code, fp)
    assert r.get("ok"), r
    print(f"paired as {r.get('user')}")
    f = text_of(c.call("study_format", {}))
    assert "kinds" in json.dumps(f), f
    r = text_of(c.call("run_studies", {"studies": {"a": IMG}}))
    assert r.get("ok"), r
    req = r["request"]
    st = {}
    for _ in range(40):
        st = text_of(c.call("study_status", {"request": req, "wait_s": 10}))
        if st.get("state") in ("done", "failed", "stopped", "refused"):
            break
    assert st.get("state") == "done", st
    print(f"request {req}: done")
    s.end("ended by CI")
    stop.set()
    st = text_of(c.call("jobs", {}))
    assert not st.get("ok", True) and "pair" in json.dumps(st), st                    # the token was revoked
    s.close(wait=False)
    rows = [x for x in facility.read_usage() if x.get("type") == "session"
            and facility.norm(x.get("user")) == facility.norm(s.user)]
    assert rows and rows[-1]["outcome"] == "ended by CI" and rows[-1]["requests"] == 1, rows[-3:]
    print("the usage log has the session's line: OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(f"FAIL: {e}")
        sys.exit(1)
