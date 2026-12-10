"""2026.12.10.5, from G1-G3 at the XL (10 Dec): a study ended by STOP is counted as stopped, not failed, and ok for
what it saved; a study stopped before its first image still has its record; get_image takes a series' study name
(its last frame); the usage line counts the images' and spectra's time of every kind (particles and EDS gave 0);
the session window shows no request that ended before the session began."""
import time

from lab_translator import sessions

from phenom_translator import api, config, facility, facility_session, fake, panel, runner, store
from phenom_translator.runner_lock import Stop
from test_session import fac  # noqa: F401 - fixture

IMG = {"acquire": {"size_px": [128, 128], "frames": 1, "hfw_um": 100}, "focus": {"mode": "none"}}


def _final(f, timeout=60):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        st = store.read_json(f / "state.json")
        if st.get("state") in runner.FINAL:
            return st
        time.sleep(0.1)
    raise AssertionError(st)


def test_a_stopped_series_is_counted_as_stopped_and_ok_for_its_frames(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(acq_time_s=0.05)
    r = api.run_studies({"1_series": {"kind": "series", **IMG, "series": {"count": 30, "interval_s": 0.4}}})
    f = config.out_dir() / r["request"]
    for _ in range(300):
        if (store.read_json(f / "state.json").get("point") or 0) >= 3:
            break
        time.sleep(0.05)
    api.cancel(r["request"], by="the test")
    st = _final(f)
    res = store.read_json(f / "results.json")["studies"]["1_series"]
    assert st["state"] == "stopped" and st["studies_stopped"] == 1 and st["studies_failed"] == 0, st
    assert st["studies_ok"] == 0
    assert res["stopped"] and res["ok"] and 3 <= res["points_done"] < 30 and res["of"] == 30
    # get_image with the study's name: its last frame
    last = api.image_name(r["request"], "1_series")
    assert last == f"1_series_{res['points_done']:03d}" and api.image_png(r["request"], "1_series")[:4] == b"\x89PNG"
    assert api.image_name(r["request"], "1_series_002") == "1_series_002"


def test_a_study_stopped_before_its_first_image_keeps_its_record(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    r = api.run_studies({"1_series": {"kind": "series", **IMG, "series": {"count": 30, "interval_s": 1}}})
    f = config.out_dir() / r["request"]
    _final(f)                                            # the spawned runner's run
    # the same request again, in this process, STOP during its focus (before the first frame)
    store.write_json(f / "state.json", {"state": "queued"})
    (f / "results.json").unlink()

    def stopped_in_focus(self, name, s):
        (self.folder / "focus_check_01_before.png").write_bytes(b"\x89PNG")
        raise Stop("STOP (panel)")
    monkeypatch.setattr(runner.Run, "run_series", stopped_in_focus)
    runner.Run(f).run()
    st = store.read_json(f / "state.json")
    res = store.read_json(f / "results.json")
    s = res["studies"]["1_series"]
    assert st["state"] == "stopped" and st["studies_stopped"] == 1 and st["studies_failed"] == 0
    assert s["stopped"] and not s["ok"] and s["points_done"] == 0 and s["of"] == 30
    assert "focus_check_01_before.png" in s["files_saved"]


def test_the_usage_line_counts_particles_and_eds_time(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(acq_time_s=0.05)
    r = api.run_studies({"1_p": {"kind": "particles", **IMG, "eds": {"live_s": 0.5}},
                         "2_e": {"kind": "eds_point", **IMG, "eds": {"live_s": 0.5, "spots": [[0, 0], [0.1, 0.1]]}}})
    f = config.out_dir() / r["request"]
    assert _final(f)["state"] == "done"
    res = store.read_json(f / "results.json")
    a = res["acquisition_s"]
    assert a["eds"] >= 1.0 and a["image"] > 0                  # every spectrum's real time, the studies' images
    row = facility.request_usage(f, store.read_json(f / "request.json"), res, "done")
    assert row["acquisition_s"] == round(a["image"] + a["eds"], 1) > 0


def test_the_session_window_shows_no_request_from_before_the_session(fac, monkeypatch):  # noqa: F811
    old = {"request": "run_20261209_152418_053632", "state": "done", "updated": "2026-12-09 15:31:33",
           "index": 1, "of": 1}
    monkeypatch.setattr(panel, "current_request", lambda: dict(old))
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    p = facility_session.Panel(0.2)
    try:
        for _ in range(100):
            v = p.view()
            if v.get("rows"):
                break
            time.sleep(0.05)
        assert v["request"]["request"] is None and v["request"]["line"] == "No request"
        now = dict(old, request="run_now", updated=time.strftime("%Y-%m-%d %H:%M:%S"))
        monkeypatch.setattr(panel, "current_request", lambda: dict(now))
        time.sleep(0.5)
        assert p.view()["request"]["request"] == "run_now"               # one that ended in this session: shown
    finally:
        p.close()
        s.end("test")
        s.close(wait=False)
