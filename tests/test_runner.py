"""Phase 2a on the fake XL: requests, the operator's Yes (chat and panel), STOP, the watchdog, restoring the
settings, the lock, exclusive access, the kinds image and navcam, and the panel's logic."""
import json
import threading
import time

import pytest

from phenom_translator import api, fake, panel, render, runner, store

IMG = {"kind": "image", "setup": {"kv": 10, "spot": "Image"},
       "acquire": {"size_px": [256, 192], "frames": 1, "hfw_um": 300}}


def _request(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    return f


def _start(studies):
    """The runner in a thread (as the spawned process does), returning (folder, thread, box with the exit code)."""
    f = _request(studies)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("rc", runner.Run(f).run()), daemon=True)
    t.start()
    return f, t, box


def _wait_state(f, states, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        st = store.read_json(f / "state.json").get("state")
        if st in states:
            return st
        time.sleep(0.02)
    raise AssertionError(f"state {store.read_json(f / 'state.json').get('state')} after {timeout} s, wanted {states}")


@pytest.fixture
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")


def test_image_request_end_to_end_in_its_own_process(never):
    r = api.run_studies({"overview": IMG})
    assert r["ok"] and r["state"] == "queued" and "detached" in r["runner"], r
    end = time.time() + 60
    while time.time() < end and api.study_status(r["request"]).get("state") not in runner.FINAL:
        time.sleep(0.1)
    st = api.study_status(r["request"])
    assert st["state"] == "done", st
    res = st["results"]["overview"]
    # the kV changed (15 -> 10): the contrast set again for it (2026.12.03.2)
    assert res["ok"] and res["setup"].pop("auto_contrast") and res["setup"] == {"kv": 10.0, "spot": 3.3, "hfw_um": 300.0}
    assert set(res["files"]) == {"tiff", "png", "json"}
    png = api.image_png(r["request"], "overview")
    assert render.read_png_size(png) == (256, 192)
    # put back as found, exclusive access and the lock released
    s = fake.state()
    assert abs(s["high_tension_v"]) == 15000.0 and s["spot"] == 5.1 and abs(s["hfw_m"] - 877.216e-6) < 1e-9
    assert not s["exclusive"]["held"] and runner.lock_holder() is None
    assert st["exclusive"] is True and set(st["restored"]) == {"kv", "spot", "hfw_m", "contrast_brightness"}


def test_the_yes_comes_from_the_chat(monkeypatch):
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("awaiting_confirmation",))
    st = api.study_status(f.name)
    assert "Go ahead?" in st["question"] and "does not move" in st["question"] and st["answer_where"] == "in the chat"
    assert not fake.state()["exclusive"]["held"]                    # nothing taken before the Yes
    assert api.confirm(f.name, "maybe")["ok"] is False
    assert api.confirm(f.name, "yes")["ok"]
    t.join(20)
    res = store.read_json(f / "results.json")
    assert box["rc"] == 0 and res["state"] == "done" and res["confirmations"] == [
        {"studies": ["a"], "answer": "yes", "by": "the chat", "question": res["confirmations"][0]["question"]}]


def test_a_no_ends_the_request_before_anything_is_touched():
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("awaiting_confirmation",))
    panel.touch_alive()
    assert api.confirm(f.name, "no", by="panel")["ok"]
    t.join(20)
    res = store.read_json(f / "results.json")
    assert res["state"] == "not_confirmed" and res["studies"] == {} and res["exclusive"] is False
    assert abs(fake.state()["high_tension_v"]) == 15000.0


def test_the_panel_is_offered_when_it_runs():
    panel.touch_alive()
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("awaiting_confirmation",))
    assert store.read_json(f / "state.json")["answer_where"] == "in the chat or in the panel on the PC"
    view = panel.request_view(panel.current_request())
    assert view["can_answer"] and view["can_stop"] and "Go ahead?" in view["question"]
    panel.answer(f.name, True)
    t.join(20)
    assert store.read_json(f / "results.json")["confirmations"][0]["by"] == "the panel"
    assert panel.request_view(panel.current_request())["can_stop"] is False


@pytest.mark.parametrize("how", ["cancel", "panel", "phnt stop"])
def test_stop_during_an_acquisition(never, how):
    fake.set_state(acq_time_s=5.0)
    f, t, box = _start({"a": IMG, "b": IMG})
    _wait_state(f, ("running",))
    time.sleep(0.3)
    t0 = time.time()
    if how == "cancel":
        api.cancel(f.name)
    elif how == "panel":
        panel.stop(f.name)
    else:
        runner.write_stop(runner.lock_holder()["request"])
    t.join(20)
    assert time.time() - t0 < 2.0                                    # the fake XL's acquisition aborts at once
    res = store.read_json(f / "results.json")
    assert res["state"] == "stopped" and "STOP" in res["stopped"]
    assert res["studies"]["b"]["not_started"] and not res["studies"]["b"]["ok"]       # recorded, not run (2026.12.12.1)
    s = fake.state()
    assert abs(s["high_tension_v"]) == 15000.0 and not s["exclusive"]["held"] and runner.lock_holder() is None
    assert not (runner.panel_dir() / "stop").exists()                # a STOP does not outlive its request


@pytest.mark.parametrize("change,why", [({"door": "Open"}, "door opened"),
                                        ({"instrument_mode": "Standby"}, "left Operational"),
                                        ({"operational_mode": "LiveNavCam"}, "operating mode changed")])
def test_the_watchdog_stops_on_instrument_changes(never, change, why):
    fake.set_state(acq_time_s=5.0)
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("running",))
    time.sleep(0.3)
    fake.set_state(**change)
    t.join(20)
    res = store.read_json(f / "results.json")
    assert res["state"] == "stopped" and why in res["stopped"], res
    assert not fake.state()["exclusive"]["held"]


def test_refused_in_standby_and_with_the_door_open(never):
    fake.set_state(instrument_mode="Standby")
    f, t, box = _start({"a": IMG})
    t.join(20)
    st = store.read_json(f / "state.json")
    assert st["state"] == "refused" and "Standby" in st["message"]


def test_one_request_at_a_time(never):
    assert runner.take_lock("someone_else") is None
    try:
        r = api.run_studies({"a": IMG})
        assert not r["ok"] and "busy with request someone_else" in r["error"]
        f = _request({"a": IMG})
        assert runner.Run(f).run() == 2 and store.read_json(f / "state.json")["state"] == "refused"
    finally:
        runner.release_lock("someone_else")
    assert runner.lock_holder() is None


def test_a_dead_holder_is_cleared():
    """A record whose process holds no operating-system lock is no holder (labt's InstrumentLock, 2026.12.10.4: the
    record stays until the next take replaces it; phnt deleted it before)."""
    store.write_json(runner.lock_path(), {"request": "gone", "pid": 999999999})
    assert runner.lock_holder() is None
    assert runner.take_lock("next") is None and store.read_json(runner.lock_path())["took_over_from"]["request"] == "gone"
    runner.release_lock("next")


def test_a_failed_study_does_not_stop_the_request_and_settings_come_back(never):
    fake.set_state(fail_acquire="ImageEngine error 42")
    f, t, box = _start({"a": IMG, "b": {"kind": "navcam", "navcam": {"overview": True}}})
    t.join(20)
    res = store.read_json(f / "results.json")
    assert res["state"] == "done" and not res["studies"]["a"]["ok"] and "ImageEngine error 42" in res["studies"]["a"][
        "error"]
    assert res["studies"]["b"]["ok"] and abs(fake.state()["high_tension_v"]) == 15000.0


def test_navcam_moves_the_sample_under_the_navcam_and_back(never):
    # 2b: the sample is moved under the NavCam for a live NavCam image and back under the SEM at the end
    f, t, box = _start({"live": {"kind": "navcam"}, "ov": {"kind": "navcam", "navcam": {"overview": True}}})
    t.join(20)
    res = store.read_json(f / "results.json")
    assert res["studies"]["live"]["ok"] and res["studies"]["ov"]["ok"]
    assert res["restored"]["device"] == "LiveSem" and fake.state()["operational_mode"] == "LiveSem"
    fake.set_state(operational_mode="LiveNavCam")
    f, t, box = _start({"live": {"kind": "navcam", "navcam": {"size_px": [456, 456]}}})
    t.join(20)
    r = store.read_json(f / "results.json")["studies"]["live"]
    assert r["ok"] and render.read_png_size((f / "live.png").read_bytes()) == (456, 456)


def test_what_phase_4_does_not_run_yet():
    # 2026.12.04.1: navcam_offset runs; without its overview and sockets it does not validate
    r = api.run_studies({"nav": {"kind": "calibration", "calibration": {"target": "navcam_offset"}}})
    assert not r["ok"] and "calibration.overview" in " | ".join(r["validation"]["nav"]["errors"])
    assert "calibration.elements" in api.runnable("cal", {"kind": "calibration",
                                                         "calibration": {"target": "eds_energy"}})[0]
    for ok in ({**IMG, "points": [[0, 0], [10, 0]]}, {**IMG, "kind": "montage", "montage": {"tiles": [2, 2]}},
               {**IMG, "kind": "series", "series": {"count": 3}},
               {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 50}},
               {**IMG, "kind": "particles"}, {**IMG, "kind": "particles", "eds": {"live_s": 1}},
               {"kind": "eds_point", "eds": {"live_s": 1}},
               {"kind": "calibration", "calibration": {"target": "eds_energy", "elements": ["Cu", "Al"]}}):
        assert api.runnable("ok", ok) == [], ok


def test_an_image_too_long_for_a_stop_is_refused():
    v = api.validate({"slow": {"kind": "image", "acquire": {"size_px": [2048, 2048], "frames": 64, "dwell_us": 10}}})
    assert not v["slow"]["ok"] and any("limits.image_s_max" in e for e in v["slow"]["errors"])


def test_kv_presets_and_read_back(never):
    f, t, box = _start({"a": {**IMG, "setup": {"kv": "HighResolution", "spot": 2.1, "wd_mm": 5.0}}})
    t.join(20)
    r = store.read_json(f / "results.json")["studies"]["a"]
    assert r["setup"]["kv"] == 10.0 and r["setup"]["spot"] == 2.1 and r["setup"]["wd_mm"] == 5.0
    assert fake.state()["wd_m"] == 0.0063


def test_jobs_and_status(never):
    f, t, box = _start({"a": IMG})
    t.join(20)
    j = api.jobs()
    assert j["requests"][0]["request"] == f.name and j["requests"][0]["state"] == "done" and j["holder"] is None
    assert api.study_status()["request"] == f.name                     # the newest when none is given
    assert not api.cancel(f.name).get("error") and api.cancel(f.name)["note"] == "already finished"
    assert not api.confirm(f.name, "yes")["ok"]


def test_panel_rows_and_merge():
    s = fake.FakeAdapter().status()
    rows = {n: (t, lv) for n, t, lv in panel.rows(s)}
    assert rows["Instrument"] == ("Operational / LiveSem", "ok") and rows["Door"] == ("Closed", "ok")
    assert rows["Beam"][0] == "15 kV, spot 5.1" and rows["Can image"] == ("yes", "ok")
    q = fake.FakeAdapter().quick()
    q["door"] = "Open"
    m = panel.merge(s, q)
    rows = {n: (t, lv) for n, t, lv in panel.rows(m)}
    assert rows["Door"] == ("Open", "bad") and rows["Can image"] == ("no", "warn") and rows["Beam"][0].startswith("15")
    assert any("door is open" in w for w in m["warnings"])
    assert panel.rows({})[0] == ("Instrument", "not read yet", "none")
    assert panel.request_view({})["line"] == "No request"


def test_runner_log_and_state_are_json(never):
    f, t, box = _start({"a": IMG})
    t.join(20)
    for name in ("state.json", "results.json", "a.json"):
        json.loads((f / name).read_text(encoding="utf-8"))


def _wait(fn, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_the_panel_on_another_computer_through_the_feed(monkeypatch):
    # the feed runs as on the PC (a process of its own); here without SSH: the command runs it locally
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PYTHONPATH", str(root))
    src = panel.Remote([sys.executable, "-m", "phenom_translator.cli", "panel-feed", "--every", "0.2"], "test")
    try:
        assert "connecting" in src.view()["when"]
        v = _wait(lambda: src.latest if src.latest and src.latest["rows"][0][1] != "not read yet" else None)
        rows = {n: (t, lv) for n, t, lv in v["rows"]}
        assert rows["Instrument"] == ("Operational / LiveSem", "ok") and rows["Door"] == ("Closed", "ok")
        assert v["request"]["line"] == "No request" and v["mode"] == "fake"
        f, t, box = _start({"a": IMG})
        _wait(lambda: src.view()["request"].get("can_answer"))
        assert store.read_json(f / "state.json")["answer_where"] == "in the chat or in the panel on the PC"
        src.answer(f.name, True)                                     # Yes, from the Mac's window
        t.join(20)
        res = store.read_json(f / "results.json")
        assert res["state"] == "done" and res["confirmations"][0]["by"] == "the panel"
    finally:
        src.close()


def test_the_feed_stops_a_request_from_the_other_computer(monkeypatch, never):
    import io
    fake.set_state(acq_time_s=5.0)
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("running",))
    inp = io.StringIO(json.dumps({"cmd": "stop", "request": f.name}) + "\n" + "not json\n")
    out = io.StringIO()
    assert panel.feed(every_s=0.05, out=out, inp=inp) == 0         # ends when its input ends (SSH closed)
    t.join(20)
    assert store.read_json(f / "results.json")["state"] == "stopped"
    lines = [json.loads(x) for x in out.getvalue().splitlines() if x]
    assert any("error" in x for x in lines)                           # the bad line is said, the feed goes on


def test_ssh_command_for_the_panel():
    cmd = panel.ssh_command("operator@sem-pc.example.edu")
    assert cmd[:7] == ["ssh", "-T", "-x", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30"]
    assert cmd[7] == "operator@sem-pc.example.edu"
    assert cmd[8] == "phnt panel-feed"                     # on every account's PATH (the per-machine installer)
    assert panel.ssh_command("u@h", python=r"C:\Program Files\Python312\python.exe")[8].startswith(
        '"C:\\Program Files\\Python312\\python.exe" -m')


def test_status_waits_for_a_panel_answer_and_the_run():
    # 2026-12-01: an answer in the panel started the run, but the chat learned of it only when told
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("awaiting_confirmation",))
    st = api.study_status(f.name, wait_s=0.3)                      # nobody answered yet: back after the wait
    assert st["state"] == "awaiting_confirmation" and st["waited_s"] >= 0.25
    threading.Timer(0.5, lambda: panel.answer(f.name, True)).start()
    t0 = time.time()
    st = api.study_status(f.name, wait_s=50)
    assert st["state"] == "done" and time.time() - t0 < 10 and st["results"]["a"]["ok"]
    assert st["confirmations"][0]["by"] == "the panel"
    t.join(20)
    assert api.study_status(f.name, wait_s=99)["waited_s"] == 0.0    # final at once; at most 50 s anyway


def test_the_wait_goes_on_when_the_answered_question_is_cleared():
    # 2026-12-01: the wait returned at the moment the runner cleared the question it had just been answered
    f, t, box = _start({"a": IMG})
    _wait_state(f, ("awaiting_confirmation",))
    threading.Timer(0.3, lambda: api.confirm(f.name, "yes")).start()
    st = api.study_status(f.name, wait_s=50)
    assert st["state"] == "done", st
    t.join(20)


def test_studies_run_in_the_order_of_their_names():
    # 2026-12-01: the app's call reached phnt with its studies sorted by name; the order is now a rule
    assert runner.study_order({"b": 1, "10_x": 1, "2_y": 1, "1_z": 1, "A": 1}) == ["1_z", "2_y", "10_x", "A", "b"]


def test_a_colour_image_as_records_becomes_channels(monkeypatch):
    # 2026-12-01 on the XL: the NavCam overview's pixels came as records ('f0','f1','f2') of uint8, and the preview
    # failed ("Cannot cast array data from dtype([('f0','u1'),...]) to float64")
    import numpy as np
    from phenom_translator import adapter
    rgb = np.zeros((4, 6), dtype=[("f0", "u1"), ("f1", "u1"), ("f2", "u1")])
    rgb["f0"], rgb["f1"], rgb["f2"] = 10, 20, 30

    class Img:
        encoding = "PyPhenom.PixelType.BGR"

        def __array__(self, dtype=None, copy=None):
            return rgb

    class Acq:
        image = Img()
        metadata = None
    out = adapter._acquisition(Acq(), "overview")
    a = out["array"]
    assert a.shape == (4, 6, 3) and a.dtype == np.uint8 and list(a[0, 0]) == [30, 20, 10]   # BGR -> RGB
    assert out["encoding"] == "BGR"
    assert render.read_png_size(render.png_bytes(render.preview(a))) == (6, 4)


def test_a_failed_preview_is_a_warning_not_a_failed_study(never, monkeypatch):
    monkeypatch.setattr(render, "preview", lambda a, n=1024: (_ for _ in ()).throw(TypeError("odd pixels")))
    f, t, box = _start({"ov": {"kind": "navcam", "navcam": {"overview": True}}})
    t.join(20)
    r = store.read_json(f / "results.json")["studies"]["ov"]
    side = store.read_json(f / "ov.json")
    assert r["ok"] and "tiff" in r["files"] and "png" not in r["files"]
    assert any("no preview" in w and "odd pixels" in w for w in side["warnings"])
