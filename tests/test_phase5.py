"""Phase 5 on the fake XL: the holder map, surveys approved once (the stubs, their settings, the kinds allowed),
requests inside a survey (no question; each study on its stub, offsets from the stub's centre, the stub's settings),
the survey's status and time, STOP ending it, its end putting back what was found."""
import json
import math
import threading
import time

import pytest

from phenom_translator import api, fake, profile, runner, store, survey

IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=300e-6)
    started = []

    def spawn(folder):
        t = threading.Thread(target=runner.Run(folder).run, daemon=True)
        t.start()
        started.append(t)
        return "thread"
    monkeypatch.setattr(api, "_spawn", spawn)
    t = str(profile.load()["instrument"]["holder_type"])
    for code, x, y in (("A1", -15.0, 10.0), ("A2", 0.0, 10.0), ("B1", -15.0, -10.0), ("B2", 0.0, -10.0)):
        assert profile.holder_set_socket(t, code, x, y, who="test")["ok"]
    assert profile.holder_exclude(t, "A2", "B2")["ok"]
    yield started
    for th in started:
        th.join(30)


def _wait(req, states, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = api.study_status(req)
        if st.get("state") in states:
            return st
        time.sleep(0.05)
    raise AssertionError(f"{req}: {api.study_status(req)}")


def _free(timeout=10):
    """Until the runner of a final request has let the lock go (it writes its final state just before)."""
    end = time.time() + timeout
    while runner.lock_holder() and time.time() < end:
        time.sleep(0.05)


SV = {"stubs": {"A1": {"name": "particles", "setup": {"kv": 15, "spot": "Map", "detector": "All"},
                       "plan": {"regions": 2, "hfw_um": [100], "eds": "particles"}},
                "B1": {"name": "film", "sensitive": True,
                       "setup": {"kv": 5.3, "spot": "Image", "charge_reduction": "Low"},
                       "plan": {"regions": 1, "eds": "none"}}},
      "kinds": ["image", "move", "focus", "montage", "particles", "eds_point"], "unsupervised": True}


def _approved(sv=SV):
    r = api.start_survey(sv)
    assert r["ok"], r
    st = _wait(r["request"], ("awaiting_confirmation",))
    assert "2 stub(s)" in st["question"] and "A1 'particles'" in st["question"] and "charge reduction Low" in st["question"]
    assert "without asking again" in st["question"] and "nobody at the microscope" in st["question"]
    assert api.confirm(r["request"], "yes")["ok"]
    _wait(r["request"], ("done",))
    _free()               # "done" is written just before the lock goes (a flaky busy refusal on 3.13, 2026-12-10)
    return r["survey"]


# ---- the holder map and the survey's checks -------------------------------------------------------------------------

def test_the_holder_map_is_recorded_and_read():
    m = api.holder_map()
    assert m["ok"] and set(m["map"]["sockets"]) == {"A1", "A2", "B1", "B2"} and m["map"]["excludes"] == [["A2", "B2"]]
    assert m["map"]["sockets"]["A1"] == {"x_mm": -15.0, "y_mm": 10.0, "d_mm": 10.0, "measured": True}
    assert not profile.holder_set_socket(100, "bad code!", 0, 0)["ok"]
    assert not profile.holder_set_socket(100, "C1", 80, 0)["ok"]          # outside the stage


def test_the_holder_here_records_the_stage_under_the_sem():
    fake.set_state(stage={"mode": "Rest", "x_m": 0.012, "y_m": -0.004})
    r = api.holder_here("C3", 10.0, who="test")
    assert r["ok"] and r["x_mm"] == 12.0 and r["y_mm"] == -4.0
    fake.set_state(operational_mode="LiveNavCam")
    assert not api.holder_here("C4", 10.0)["ok"]


def test_a_survey_is_checked_with_each_error_saying_the_fix():
    v = api.validate_survey({"stubs": {"Z9": {}, "A2": {}, "B2": {"setup": {"kv": 30}}}, "kinds": ["navcam"]})
    e = " | ".join(v["errors"])
    assert not v["ok"] and "no socket 'Z9'" in e and "A2 and B2 cannot hold stubs at the same time" in e
    assert "setup.kv" in e and "kinds" in e
    v = api.validate_survey({"stubs": {"B1": {"sensitive": True, "setup": {"kv": 15}}}})
    assert not v["ok"] and "kv_max_sensitive" in " ".join(v["errors"])
    v = api.validate_survey(SV)
    assert v["ok"], v
    est = v["estimate"]
    assert set(est["per_stub"]) == {"A1", "B1"} and est["minutes"] > 1
    b1 = est["per_stub"]["B1"]["parts"]
    assert b1["charge_reduction"] == 2.0 and b1["kv_change"] == 0.3 and b1["move_here"] > 0
    assert est["per_stub"]["A1"]["parts"]["start"] == survey.START_MIN and "start" not in b1
    assert est["per_stub"]["A1"]["parts"]["eds"] > 0 and "eds_calibration" in est["per_stub"]["A1"]["parts"]


def test_no_holder_map_no_survey():
    p = profile.load()
    p["holders"] = {}
    profile.save(p)
    v = api.validate_survey(SV)
    assert not v["ok"] and "no holder map" in " ".join(v["errors"])


# ---- the one Yes and the requests inside ----------------------------------------------------------------------------

def test_a_survey_is_asked_once_then_its_requests_run_without_a_question(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")          # outside a survey, every request would ask
    sid = _approved()
    st = api.survey_status()
    assert st["survey"] == sid and st["state"] == "approved" and st["by"] == "the chat" and st["unsupervised"]
    r = api.run_studies({"1_img": {"kind": "image", "stub": "A1", **IMG},
                         "2_mv": {"kind": "move", "stub": "A1", "move": {"x_um": 1500, "y_um": -800}},
                         "3_img": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    assert r["ok"] and "no question" in r["next"], r
    st = _wait(r["request"], ("done", "failed", "stopped"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    assert st["state"] == "done" and res["confirmations"][0]["by"] == f"survey {sid}"
    assert not any(c.get("by") == "chat" for c in res["confirmations"])
    # on stub A1: its socket's centre is home; the move is from it
    assert res["home_m"] == pytest.approx([-0.015, 0.010])
    arr = res["arrivals"]["A1"]
    assert arr["socket_mm"] == [-15.0, 10.0] and arr["move"]["error_um"] < 2 and "wd_mm" in arr
    m3 = res["studies"]["3_img"]["meta"]["stage_m"]
    assert m3 == pytest.approx([-0.015 + 1500e-6, 0.010 - 800e-6], abs=3e-6)
    # the stub's settings went into each study; the stage stays on the stub (no going home between requests)
    assert res["studies"]["1_img"]["setup"]["kv"] == 15.0
    assert "stage_m" not in (res.get("restored") or {}) and "kv" not in (res.get("restored") or {})
    s = fake.state()["stage"]
    assert math.dist((s["x_m"], s["y_m"]), (-0.015 + 1500e-6, 0.010 - 800e-6)) < 3e-6
    st = api.survey_status()
    assert st["stubs"]["A1"]["studies"] == 3 and st["stubs"]["A1"]["ok"] == 3 and survey.active()["used_s"] > 0
    assert st["stubs"]["B1"]["studies"] == 0 and st["left_min"] > 0


def test_a_second_stub_gets_its_own_settings_and_charge_reduction():
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG},
                         "2_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    assert res["studies"]["2_b"]["setup"]["kv"] == 5.3 and res["studies"]["2_b"]["ok"]
    assert res["arrivals"]["B1"]["charge_reduction"] == "Low" and fake.state()["charge_reduction"]["target"] == "Low"
    assert res["home_m"] == pytest.approx([-0.015, -0.010])
    assert set(api.survey_status()["stubs"]) == {"A1", "B1"}


def test_requests_outside_the_survey_are_refused():
    sid = _approved()
    bad = {
        "no_stub": {"x": {"kind": "image", **IMG}},
        "other_stub": {"x": {"kind": "image", "stub": "A2", **IMG}},
        "kind": {"x": {"kind": "eds_grid", "stub": "A1", **IMG}},
        "kv": {"x": {"kind": "image", "stub": "A1", "setup": {"kv": 10}, **IMG}},
        "far": {"x": {"kind": "move", "stub": "A1", "move": {"x_um": 4800, "y_um": 0}}},
        "not_set": {"x": {"kind": "image", "stub": "A1", "setup": {"charge_reduction": "High"}, **IMG}},
    }
    for why, studies in bad.items():
        r = api.run_studies(studies, survey=sid)
        assert not r["ok"], (why, r)
    assert "outside stub A1" in " ".join(api.run_studies(bad["far"], survey=sid)["errors"])
    assert not api.run_studies({"x": {"kind": "image", "stub": "A1", **IMG}}, survey="survey_nope")["ok"]
    assert not api.run_studies({"x": {"kind": "image", "stub": "A1", **IMG}})["ok"]      # a stub, no survey


def test_a_no_leaves_no_survey():
    r = api.start_survey(SV)
    _wait(r["request"], ("awaiting_confirmation",))
    api.confirm(r["request"], "no")
    st = _wait(r["request"], ("not_confirmed", "stopped", "done", "failed"))
    assert st["state"] != "done" and api.survey_status()["survey"] is None
    assert not api.run_studies({"x": {"kind": "image", "stub": "A1", **IMG}}, survey=r["survey"])["ok"]


def test_stop_ends_the_survey_and_a_new_yes_is_needed():
    sid = _approved()
    fake.set_state(acq_time_s=0.5)
    r = api.run_studies({f"{i}_img": {"kind": "image", "stub": "A1", **IMG} for i in range(1, 6)}, survey=sid)
    _wait(r["request"], ("running",))
    api.cancel(r["request"])
    _wait(r["request"], ("stopped",))
    st = api.survey_status()
    assert st["state"] == "stopped"
    r2 = api.run_studies({"x": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    assert not r2["ok"] and "start a new one" in " ".join(r2["errors"])


def test_the_end_puts_back_what_was_found():
    s0 = fake.state()
    found = (s0["stage"]["x_m"], s0["stage"]["y_m"], s0["high_tension_v"], s0["charge_reduction"]["target"])
    sid = _approved()
    r = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
    _wait(r["request"], ("done",))
    assert fake.state()["charge_reduction"]["target"] == "Low"
    _free()
    e = api.end_survey()
    assert e["ok"], e
    _wait(e["request"], ("done",))
    s1 = fake.state()
    assert math.dist((s1["stage"]["x_m"], s1["stage"]["y_m"]), found[:2]) < 3e-6
    assert s1["high_tension_v"] == found[2] and s1["charge_reduction"]["target"] == found[3]
    assert api.survey_status()["survey"] is None
    summ = store.read_json(api._folder(sid) / "survey_summary.json")
    assert summ["state"] == "ended" and summ["stubs"]["B1"]["studies"][0]["ok"]


def test_one_survey_at_a_time():
    _approved()
    r = api.start_survey(SV)
    assert not r["ok"] and "end_survey first" in r["error"]


def test_an_overview_montage_gives_a_contact_sheet_to_choose_from():
    sid = _approved()
    r = api.run_studies({"1_ov": {"kind": "montage", "stub": "A1", "acquire": {"size_px": [256, 192], "frames": 1,
                                                                              "hfw_um": 300},
                                  "montage": {"tiles": [3, 2], "overlap": 0.15}}}, survey=sid)
    assert r["ok"], r
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    m = res["studies"]["1_ov"]
    assert m["ok"], m
    sh = m["sheet"]
    assert [t["n"] for t in sh["tiles"]] == [1, 2, 3, 4, 5, 6]
    t1 = sh["tiles"][0]
    assert t1["tile"] == [0, 0] and t1["offset_um"][0] < 0 < t1["offset_um"][1]       # top left of the stub's centre
    assert all(0 <= t["coverage"] <= 1 and t["sharpness"] >= 0 and 0 <= t["contrast"] <= 1 for t in sh["tiles"])
    png = api.image_png(r["request"], "1_ov_sheet")
    from phenom_translator import render
    w, h = render.read_png_size(png)
    assert w > 3 * 200 and h > 2 * 140


def test_previews_carry_a_scale_bar():
    from phenom_translator import render
    import numpy as np
    a = np.full((512, 512), 60, np.uint8)
    b = render.scale_bar(a, 0.2)                    # 102 µm wide: a 20 µm bar, 100 px
    row = b[512 - 16 - 3, :, 0]
    assert (row == 255).sum() == 100 and render._nice(20.48) == 20
    assert render._nice(0.37) == 0.2 and render._nice(1500) == 1000


def test_the_xl36_layout_is_generated_and_fitted_to_centred_sockets():
    t = "999"
    r = profile.holder_grid(t, "xl-36", 15.35, 12.7, references={})
    h = profile.holder(profile.load(), t)
    assert r["ok"] and r["sockets"] == 53 and h["sockets"]["i"] == {"x_mm": 0.0, "y_mm": 0.0, "d_mm": 12.7}
    assert h["sockets"]["1"]["x_mm"] == pytest.approx(-38.375) and h["sockets"]["1"]["y_mm"] == pytest.approx(38.375)
    assert h["sockets"]["a"]["x_mm"] == pytest.approx(-30.7) and h["sockets"]["36"]["y_mm"] == pytest.approx(-38.375)
    # 12.7 mm stubs: a lettered socket (10.9 mm from its four neighbours) excludes them; 10 mm stubs do not
    assert ["1", "a"] in h["excludes"] and ["8", "a"] in h["excludes"] and ["1", "2"] not in h["excludes"]
    profile.holder_grid(t, "xl-36", 15.35, 10.0, references={})
    assert not profile.holder(profile.load(), t)["excludes"]
    # three sockets centred under the SEM, the holder rotated 0.5 degrees, offset and the pitch 15.30: the fit finds
    # them and puts every other socket where it is
    th, sc, off = math.radians(0.5), 15.30, (0.21, -0.37)

    def true(code):
        u, v = profile._xl36()[code]
        return [sc * (math.cos(th) * u - math.sin(th) * v) + off[0], sc * (math.sin(th) * u + math.cos(th) * v) + off[1]]
    for code in ("1", "6", "31"):
        x, y = true(code)
        assert profile.holder_set_socket(t, code, x, y, 10.0)["ok"]
    r = profile.holder_grid(t, "xl-36", None, 10.0, None)
    h = profile.holder(profile.load(), t)
    assert r["pitch_mm"] == pytest.approx(15.30, abs=1e-3) and r["rotation_deg"] == pytest.approx(0.5, abs=1e-3)
    assert max(r["residuals_mm"].values()) < 1e-3 and h["sockets"]["1"]["reference"]
    for code in ("36", "k", "p"):
        assert [h["sockets"][code]["x_mm"], h["sockets"][code]["y_mm"]] == pytest.approx(true(code), abs=1e-3)


# ---- 2026.12.03.1: what the first survey at the XL showed (2026-12-03) ----------------------------------------------

def test_tile_metrics_discount_the_noise():
    from phenom_translator import analysis
    import numpy as np
    rng = np.random.default_rng(3)
    noise = analysis.tile_metrics(rng.normal(0.5, 0.15, (512, 512)))
    assert noise["sharpness"] < 0.05 and noise["snr"] < 10, noise
    sharp = analysis.tile_metrics(fake.sem_image(512, 512, 100e-6, 0.0, 0.0, 5e-3, 5e-3, 8))
    assert sharp["sharpness"] > 0.3 and sharp["snr"] > 20, sharp
    blur = analysis.tile_metrics(fake.sem_image(512, 512, 100e-6, 0.0, 0.0, 5e-3, 5.6e-3, 8))
    assert blur["sharpness"] < sharp["sharpness"], (blur, sharp)


def test_the_dim_threshold_finds_dim_particles_beside_bright_ones():
    from phenom_translator import analysis
    import numpy as np
    img = np.random.default_rng(1).normal(0.10, 0.01, (400, 400))
    yy, xx = np.mgrid[:400, :400]
    for i, (cx, cy) in enumerate([(60, 60), (200, 60), (340, 60), (60, 200), (200, 200), (340, 200),
                                  (60, 340), (200, 340), (340, 340)]):
        img[(xx - cx) ** 2 + (yy - cy) ** 2 < 20 ** 2] = 0.9 if i == 0 else 0.3     # one bright, eight dim
    auto = analysis.particles(img, 0.5, threshold="auto", exclude_edge=False)
    dim = analysis.particles(img, 0.5, threshold="dim", exclude_edge=False)
    assert len(dim["particles"]) == 9 and len(dim["particles"]) > len(auto["particles"]), (auto["found"], dim["found"])


def test_a_worse_eds_calibration_does_not_replace_a_better_one():
    five = {"lines": [{"used": True}] * 5, "rms_ev": 4.0}
    one = {"lines": [{"used": True}, {"used": False}], "rms_ev": 1.0}
    assert runner._cal_better(five, one)                   # 2026-12-03: a one-line Si fit replaced a 5-line one
    assert not runner._cal_better(one, five)
    assert runner._cal_better({"lines": [{"used": True}] * 3, "rms_ev": 2.0}, {"lines": [{"used": True}] * 3,
                                                                              "rms_ev": 9.0})
    assert not runner._cal_better({"lines": [{"used": True}] * 3, "rms_ev": 2.0}, {"lines": [{"used": True}] * 3,
                                                                                  "rms_ev": 3.0})


def test_arrival_checks_the_focus_and_tries_a_smaller_field(monkeypatch):
    from phenom_translator import analysis
    real, calls = analysis.tile_metrics, []

    def first_noise(img):
        calls.append(1)
        return {"sharpness": 0.0, "snr": 4.0} if len(calls) == 1 else real(img)
    monkeypatch.setattr(analysis, "tile_metrics", first_noise)
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    tries = res["arrivals"]["A1"]["autofocus"]
    assert [t["field_um"] for t in tries] == [300.0, 100.0] and tries[1]["check"]["snr"] >= 10
    assert "warning" not in res["arrivals"]["A1"] and not res.get("warnings")


def test_arrival_warns_when_the_image_stays_noise(monkeypatch):
    from phenom_translator import analysis
    monkeypatch.setattr(analysis, "tile_metrics", lambda img: {"sharpness": 0.0, "snr": 4.0})
    sid = _approved()
    r = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    assert "noise, black or blur" in res["arrivals"]["B1"]["warning"] and any("stub B1" in w for w in res["warnings"])
    # a WD found on noise is not kept for the stub: the next arrival searches again
    assert "wd_mm" not in (survey.active()["stubs"].get("B1") or {})
    st = api.study_status(r["request"])
    assert "B1" in st["arrivals"]                       # the status shows the arrivals


def test_the_status_finds_the_newest_request_inside_a_survey():
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    assert api.study_status()["request"] == r["request"]


def test_few_frames_on_a_low_signal_stub_are_warned():
    sid = _approved()
    r = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)    # 5.3 kV, 1 frame
    assert r["ok"] and any("B1" in w and "frames" in w for w in r["warnings"]), r
    _wait(r["request"], ("done", "failed"))
    _free()                                    # the runner lets the lock go just after its final state
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)    # 15 kV: no warning
    assert not r.get("warnings"), r
    _wait(r["request"], ("done", "failed"))


def test_eds_goes_to_its_offset_first_and_stays_on_the_stub():
    sid = _approved()
    r = api.run_studies({"1_pt": {"kind": "eds_point", "stub": "A1", **IMG,
                                  "eds": {"live_s": 1, "at_um": [800, -300]}}}, survey=sid)
    assert r["ok"], r
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    s = res["studies"]["1_pt"]
    assert s["ok"] and s["move"]["error_um"] < 2, s
    assert s["setup"] and res["home_m"] == pytest.approx([-0.015, 0.010])
    st = fake.state()["stage"]
    assert math.dist((st["x_m"], st["y_m"]), (-0.015 + 800e-6, 0.010 - 300e-6)) < 3e-6
    r = api.run_studies({"2_pt": {"kind": "eds_point", "stub": "A1", **IMG,
                                  "eds": {"live_s": 1, "at_um": [9000, 0]}}}, survey=sid)
    assert not r["ok"] and "2_pt" in str(r), r                # beyond the stub's disc


def test_eds_in_low_vacuum_is_warned():
    sid = _approved()
    r = api.run_studies({"1_pt": {"kind": "eds_point", "stub": "B1", "acquire": {"size_px": [256, 256],
                                  "frames": 8, "hfw_um": 100}, "eds": {"live_s": 1}}}, survey=sid)
    assert r["ok"], r
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    sp = res["studies"]["1_pt"]["spectra"][0]
    assert "charge reduction Low" in sp["warning"], sp


# ---- 2026.12.03.2: the second survey at the XL (2026-12-03, 2026.12.03.1) ------------------------------------------

def _metrics_seq(monkeypatch, seq):
    """tile_metrics answering from seq first (one dict per call), then the real scores."""
    from phenom_translator import analysis
    real, calls = analysis.tile_metrics, []

    def fake_metrics(img):
        calls.append(1)
        return dict(seq[len(calls) - 1]) if len(calls) <= len(seq) else real(img)
    monkeypatch.setattr(analysis, "tile_metrics", fake_metrics)
    return calls


def test_a_black_check_image_gets_auto_contrast_and_is_taken_again(monkeypatch):
    _metrics_seq(monkeypatch, [{"sharpness": 0.0, "snr": 1.0, "contrast": 0.0, "coverage": 0.0}])
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    t0 = res["arrivals"]["A1"]["autofocus"][0]
    assert "auto_contrast" in t0 and t0["check"]["snr"] >= 10, t0
    assert "warning" not in res["arrivals"]["A1"]


def test_the_arrival_focuses_at_the_overview_field_first_and_keeps_the_sharpest(monkeypatch):
    sv = {**SV, "stubs": {**SV["stubs"], "A1": {**SV["stubs"]["A1"],
                                                 "plan": {**SV["stubs"]["A1"]["plan"], "overview_hfw_um": 250}}}}
    _metrics_seq(monkeypatch, [{"sharpness": 0.40, "snr": 50.0, "contrast": 0.5},
                               {"sharpness": 0.36, "snr": 50.0, "contrast": 0.5},
                               {"sharpness": 0.38, "snr": 50.0, "contrast": 0.5}])
    sid = _approved(sv)
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    arr = res["arrivals"]["A1"]
    assert [t["field_um"] for t in arr["autofocus"]] == [250.0, 300.0, 100.0]
    assert arr["kept"]["field_um"] == 250.0 and arr["wd_mm"] == pytest.approx(arr["kept"]["wd_mm"], abs=1e-3)


def test_arriving_sets_the_stubs_kv_and_its_contrast_first():
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    r = api.run_studies({"2_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    arr = res["arrivals"]["B1"]
    assert arr["setup"]["kv"] == 5.3 and isinstance(arr["auto_contrast"], dict), arr
    # a first arrival always searches the WD (2026.12.03.3: a blurred image passed for 'detail' at 11 mm off)
    assert arr["wd"]["from"] == "search", arr["wd"]
    # inside a survey the contrast is not put back after the request (it was set for this stub's kV)
    assert "contrast_brightness" not in (res.get("restored") or {})


def test_a_kv_change_sets_the_contrast_again(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    from phenom_translator import api as api_
    fake.set_state(high_tension_v=-15000.0)
    r = api_.run_studies({"1_a": {**IMG, "kind": "image", "setup": {"kv": 15}},
                          "2_b": {**IMG, "kind": "image", "setup": {"kv": 5}}})
    st = _wait(r["request"], ("done", "failed"))
    res = store.read_json(api_._folder(r["request"]) / "results.json")
    assert "auto_contrast" in res["studies"]["2_b"]["setup"], res["studies"]["2_b"]


def test_particle_spectra_in_low_vacuum_are_warned():
    sid = _approved({**SV, "stubs": {**SV["stubs"], "A1": {**SV["stubs"]["A1"],
                                                            "setup": {**SV["stubs"]["A1"]["setup"],
                                                                      "charge_reduction": "Low"}}}})
    r = api.run_studies({"1_p": {"kind": "particles", "stub": "A1", "acquire": {"size_px": [512, 512], "frames": 2,
                                                                                "hfw_um": 100},
                                 "particles": {"min_diameter_um": 2}, "eds": {"live_s": 1, "max_spots": 2}}},
                        survey=sid)
    assert r["ok"], r
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    p = res["studies"]["1_p"]
    assert p["ok"] and "charge reduction Low" in p["eds"]["warning"], p.get("eds")


def test_snr_of_a_quiet_integer_image_is_bounded():
    from phenom_translator import analysis
    import numpy as np
    img = np.zeros((256, 256), np.uint8)
    img[:, 128:] = 200
    m = analysis.tile_metrics(img)
    assert m["snr"] < 1e4, m


# ---- 2026.12.03.4: the WD search on salt (2026-12-03, 2026.12.03.3) ---------------------------------------------

SALT_CURVE = [[1.1346, 2.821], [1.3846, 1.414], [1.6346, 1.243], [1.8846, 1.15], [2.1346, 1.029], [2.3846, 0.992],
              [2.6346, 0.935], [2.8846, 0.849], [3.1346, 0.8], [3.3846, 0.861], [3.6346, 0.788], [3.8846, 0.696],
              [4.1346, 0.77], [4.3846, 0.729], [4.6346, 0.726], [4.8846, 0.776], [5.1346, 0.79], [5.3846, 0.807],
              [5.6346, 0.905], [5.8846, 0.829], [6.1346, 1.001], [6.3846, 1.113], [6.6346, 1.239], [6.8846, 1.235],
              [7.1346, 1.216], [7.3846, 1.142], [7.6346, 1.072], [7.8846, 1.044]]


def test_the_focus_peak_is_found_over_the_signal_trend():
    # measured at the XL (curve focus, 850 µm, 10 kV, charge reduction Low): the raw maximum is at the short end
    w = [c[0] for c in SALT_CURVE]
    sc = [c[1] for c in SALT_CURVE]
    i, lift = runner.trend_peak(w, sc)
    assert w[i] == pytest.approx(6.6346) and math.exp(lift) > runner.Run.SEARCH_PEAK
    sub = [k for k in range(0, len(w), 2)]                          # the coarse sweep's 0.5 mm steps
    i, lift = runner.trend_peak([w[k] for k in sub], [sc[k] for k in sub])
    assert abs(w[sub[i]] - 6.63) < 0.3 and math.exp(lift) > runner.Run.SEARCH_PEAK
    import numpy as np                                               # no focus in the sweep: no clear peak
    flat = [5 * math.exp(-x / 1.2) + 0.7 for x in np.arange(2, 20.01, 0.5)]
    _, lift = runner.trend_peak(list(np.arange(2, 20.01, 0.5)), flat)
    assert math.exp(lift) < runner.Run.SEARCH_PEAK


def test_the_wd_search_is_not_pulled_to_short_wd(monkeypatch):
    real = runner.sharpness

    def biased(a):                       # the BSD's signal growing toward short WD, as on the salt
        return real(a) * (1.0 + 8.0 * math.exp(-fake.state()["wd_m"] * 1e3 / 1.2))
    monkeypatch.setattr(runner, "sharpness", biased)
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    wd = res["arrivals"]["A1"]["wd"]
    focus_mm = fake.sample_wd(fake.state(), -0.015, 0.010) * 1e3
    assert abs(wd["wd_mm"] - focus_mm) < 0.2 and wd["curve"], (wd, focus_mm)


# ---- 2026.12.04.1: a stub size per survey, resuming a stopped survey, the report material, health ------------------

def test_a_stub_size_of_this_survey():
    prof = profile.load()
    sv = {"stubs": {"A1": {"name": "small", "d_mm": 6, "setup": {"kv": 15}}}}
    assert survey.validate(sv, prof)["ok"]
    assert survey.socket_centre(prof, sv, "A1")[2] == pytest.approx(2500.0)          # 6/2 - 0.5 mm
    assert survey.socket_centre(prof, {"stubs": {"A1": {}}}, "A1")[2] == pytest.approx(4500.0)   # the map's 10 mm
    v = survey.validate({"stubs": {"A1": {"d_mm": 80}}}, prof)
    assert not v["ok"] and any("1 to 60 mm" in e for e in v["errors"])
    v = survey.validate({"stubs": {"A1": {"d_mm": 20}, "A2": {"d_mm": 12}}}, prof)    # centres 15 mm apart
    assert not v["ok"] and any("would overlap" in e for e in v["errors"]), v
    sid = _approved({**SV, "stubs": {"A1": {**SV["stubs"]["A1"], "d_mm": 6}, "B1": SV["stubs"]["B1"]}})
    r = api.run_studies({"far": {"kind": "image", "stub": "A1", "points": [[3000, 0]], **IMG}}, survey=sid)
    assert not r["ok"] and "outside stub A1 (within 2.50 mm" in json.dumps(r), r
    api.end_survey()


def test_resume_a_stopped_survey_and_its_report():
    sid = _approved()
    r = api.run_studies({"1_a": {"kind": "image", "stub": "A1", **IMG}}, survey=sid)
    assert r["ok"], r
    _wait(r["request"], ("done",))
    st = api.survey_status()
    rep = st["report"]
    assert rep["images"] == 1 and rep["report"].endswith("report.html")
    html = open(rep["report"], encoding="utf-8").read()
    assert "A1: particles" in html and "15 kV" in html and f"../{r['request']}/1_a.png" in html
    assert "data:image/png;base64," in html and "kv 15" not in html          # a small copy in the page (M10, 12-04)
    a1 = survey.active()                                                     # the stub's share of its request's time
    assert a1["stubs"]["A1"]["seconds"] >= a1["used_s"] - 0.1 >= a1["stubs"]["A1"]["studies"][0]["seconds"] - 0.25
    _free()
    e = api.end_survey()
    _wait(e["request"], ("done",))
    summ = store.read_json(api._folder(sid) / "survey_summary.json")
    assert summ["report"]["images"] == 1
    # resume: the stubs with nothing done (B1), their settings, a new Yes
    v = api.validate_survey({"resume": sid})
    assert v["ok"] and list(v["estimate"]["per_stub"]) == ["B1"], v
    r2 = api.start_survey({"resume": sid})
    assert r2["ok"], r2
    st2 = _wait(r2["request"], ("awaiting_confirmation",))
    assert "1 stub(s)" in st2["question"] and "B1 'film'" in st2["question"]
    assert f"on the Phenom XL (resumes survey {sid}" in st2["question"]
    assert api.confirm(r2["request"], "yes")["ok"]
    _wait(r2["request"], ("done",))
    act = survey.active()
    assert act["survey"]["resumed_from"] == sid and f"resumes {sid}" in act["survey"]["notes"]
    assert list(act["survey"]["stubs"]) == ["B1"]
    bad = api.start_survey({"resume": "survey_nope"})
    assert not bad["ok"]
    _free()
    r3 = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=act["id"])
    assert r3["ok"], r3
    _wait(r3["request"], ("done",))
    _free()                    # "done" is written just before the lock goes (busy on 3.12, 2026-12-17)
    e = api.end_survey()
    _wait(e["request"], ("done",))
    # the resumed survey's report: both parts, A1 from the first, B1 from this one; "ended" once
    rep2 = store.read_json(api._folder(act["id"]) / "survey_summary.json")["report"]
    assert rep2["parts"] == [sid, act["id"]] and rep2["images"] == 2, rep2
    md = open(rep2["markdown"], encoding="utf-8").read()
    assert "## A1: particles" in md and "## B1: film" in md and "ended, ended" not in md and ".0 frames" not in md


def test_a_health_flag_stops_a_request_between_studies(monkeypatch):
    calls = {"n": 0}

    def health(self):
        calls["n"] += 1
        return {"VacuumOK": False, "SourceOK": True, "DoorOpen": False}
    monkeypatch.setattr(type(runner.adapter.get()), "health", health)
    r = api.run_studies({"1_a": {"kind": "image", **IMG}, "2_b": {"kind": "image", **IMG}})
    assert r["ok"], r
    st = _wait(r["request"], ("stopped", "done", "failed"))
    assert st["state"] == "stopped" and "VacuumOK" in st["message"], st
    assert st["results"]["1_a"]["ok"] and st["results"]["2_b"]["not_started"]     # recorded, not run (2026.12.12.1)


def test_the_arrival_never_leaves_the_wd_at_the_false_autofocus_end(monkeypatch):
    # 2026-12-04, M10a at the XL: on stub h the Phenom's autofocus stopped at 3.3 mm at 300 and 100 µm, every check
    # was noise, and the arrival left the WD there: the overview came out blurred
    from phenom_translator import analysis
    monkeypatch.setattr(analysis, "tile_metrics", lambda img: {"sharpness": 0.0, "snr": 4.0})
    fake.set_state(autofocus_false_end_m=3.3e-3)
    try:
        sid = _approved()
        r = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
        _wait(r["request"], ("done", "failed"))
        res = store.read_json(api._folder(r["request"]) / "results.json")
        arr = res["arrivals"]["B1"]
        assert all(t.get("false_end") for t in arr["autofocus"] if "wd_mm" in t)
        assert abs(arr["wd_mm"] - 3.3) > 0.05 and arr["false_end_undone"]["wd_mm"] == arr["wd_mm"]
    finally:
        fake.set_state(autofocus_false_end_m=None)


def test_a_field_too_wide_for_the_stubs_wd_is_put_back_as_wide_as_allowed():
    # 2026-12-04, M10a: inside a survey the WD stays the stub's; the field found (836 µm) was then out of range
    # ("Max: 0.000770138" at WD 4.2 mm) and its restore failed
    fake.set_state(hfw_m=0.000877216182013485, wd_m=0.0063)
    sid = _approved()
    r = api.run_studies({"1_f": {"kind": "focus", "stub": "B1", "setup": {"wd_mm": 4.0},
                                 "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100},
                                 "focus": {"mode": "fixed_wd", "wd_mm": 4.0}}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    assert "hfw_m" not in (res.get("restore_errors") or {}), res.get("restore_errors")
    st = fake.state()
    assert abs(st["wd_m"] - 0.004) < 1e-6 and st["hfw_m"] < 0.000877216182013485


def test_an_arrival_with_no_focus_anywhere_warns_that_the_autofocus_may_fail(monkeypatch):
    def flat(self, wd):
        return {"from": "search", "warning": "no clear focus between 2.0 and 20.0 mm (peak over the trend 1.04)"}
    monkeypatch.setattr(runner.Run, "focus_search", flat)
    sid = _approved()
    r = api.run_studies({"1_b": {"kind": "image", "stub": "B1", **IMG}}, survey=sid)
    _wait(r["request"], ("done", "failed"))
    res = store.read_json(api._folder(r["request"]) / "results.json")
    assert "almost no detail to focus on" in res["arrivals"]["B1"]["featureless"]
    assert any(w.startswith("stub B1: almost no detail") for w in res["warnings"])
