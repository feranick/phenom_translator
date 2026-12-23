"""2026.12.10.18, from the XL (10 Dec, run_20261210_225206_62f1bd): an image, then a NavCam study, stopped with "the
operating mode changed to SelectingNavCam (the Phenom UI?)" while phnt itself moved the sample. The watchdog reads
on a second connection: a read begun during the switch came back after need_device had set the NavCam's modes. Its
verdict now counts only a read whose accepted modes did not change meanwhile, and only on the second in a row.
And a stopped study's files_saved no longer lists the study before's image."""
import threading
import time

from helpers import run_done

from phenom_translator import adapter, fake, runner

IMG = {"acquire": {"size_px": [128, 128], "frames": 1, "hfw_um": 100}, "focus": {"mode": "none"}}


def _run_obj():
    r = runner.Run.__new__(runner.Run)
    r._allowed_gen, r._mode_strike = 0, None
    r.allowed_modes = ()
    return r


def test_the_verdict_needs_an_unchanged_set_and_two_reads():
    r = _run_obj()
    r.allowed_modes = runner.SEM_MODES
    g = r._allowed_gen
    assert r._judge_mode("LiveSem", g, r.allowed_modes) is None
    assert r._judge_mode("SelectingNavCam", g, r.allowed_modes) is None          # one read: not yet
    assert "SelectingNavCam" in r._judge_mode("SelectingNavCam", g, r.allowed_modes)   # the second: someone did
    r._mode_strike = None
    g_before, before = r._allowed_gen, r.allowed_modes
    r.allowed_modes = ()                                     # phnt's switch begins ...
    r.allowed_modes = runner.NAVCAM_MODES                    # ... and ends while the read was out
    for _ in range(3):
        assert r._judge_mode("SelectingNavCam", g_before, before) is None        # never judged by the new set
    g = r._allowed_gen
    assert r._judge_mode("SelectingNavCam", g, r.allowed_modes) is None
    assert r._judge_mode("LiveNavCam", g, r.allowed_modes) is None               # one stray read: forgotten
    assert r._judge_mode("SelectingNavCam", g, r.allowed_modes) is None
    assert r._judge_mode(None, g, r.allowed_modes) is None and r._judge_mode("X", g, ()) is None


class _Lagging:
    """The watchdog's second connection, as at the XL: a read begun while the sample travels comes back only after
    it has arrived (and phnt has set the device's modes), still saying the mode it read when it began."""
    def __init__(self, lag_s):
        self.a, self.lag = fake.FakeAdapter(), lag_s
        self.stale = 0

    def quick(self, *a, **k):
        q = self.a.quick(*a, **k)
        if str(q.get("operational_mode", "")).startswith("Selecting"):
            end = time.time() + 10
            while str(fake.state().get("operational_mode", "")).startswith("Selecting") and time.time() < end:
                time.sleep(0.02)
            time.sleep(self.lag)
            self.stale += 1
        return q

    def __getattr__(self, n):
        return getattr(self.a, n)


def test_an_image_then_the_navcam_is_not_stopped_by_phnts_own_switch(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(switch_s=0.35, acq_time_s=0.35)   # the sample travels, the NavCam picture takes a while (as at the XL)
    real_get = adapter.get
    seen = []

    def get(mode=None):
        if threading.current_thread().name == "watchdog":
            w = _Lagging(0.15)
            seen.append(w)
            return w
        return real_get(mode)
    monkeypatch.setattr(adapter, "get", get)
    res, f, r = run_done({"1_wide": {"kind": "image", **IMG}, "2_nav": {"kind": "navcam"},
                          "3_back": {"kind": "image", **IMG}})
    st = res.get("stopped")
    assert seen and seen[0].stale >= 1, r._watch_info                      # a read came back stale
    assert not st, st
    assert all(res["studies"][n]["ok"] for n in ("1_wide", "2_nav", "3_back")), res["studies"]


def test_someone_switching_in_the_ui_still_stops_the_request(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(acq_time_s=0.05)
    t = threading.Timer(0.4, lambda: fake.set_state(operational_mode="SelectingNavCam"))
    t.start()                       # between two frames 2 s apart: the watchdog, not the next frame, finds it
    res, f, r = run_done({"1_s": {"kind": "series", **IMG, "series": {"count": 4, "interval_s": 2.0}}})
    t.cancel()
    assert "SelectingNavCam" in (res.get("stopped") or ""), res.get("stopped")
    s = res["studies"]["1_s"]
    assert s["stopped"] and s["points_done"] < 4


def test_files_saved_leaves_out_the_study_before(tmp_path):
    r = _run_obj()
    r.folder = tmp_path
    r.results = {"studies": {"1_wide": {"ok": True, "files": {"tiff": "1_wide.tiff", "png": "1_wide.png"}}}}
    for n in ("1_wide.tiff", "1_wide.png"):
        (tmp_path / n).write_bytes(b"x")
    t0 = time.time()
    (tmp_path / "2_nav_focus.png").write_bytes(b"x")
    assert r._saved_since(t0) == ["2_nav_focus.png"]
