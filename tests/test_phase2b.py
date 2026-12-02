"""Phase 2b on the fake XL: moves from the home spot and back, points, focus (auto, fine, fixed WD, curve), the
sample moved under the SEM or the NavCam and back, the SED, STOP during a move, the limits."""
import json
import math
import threading
import time

import pytest

from phenom_translator import api, fake, runner, store

IMG = {"kind": "image", "acquire": {"size_px": [128, 96], "frames": 1}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")


def _run(studies, wait=30.0):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    return f, t, r


def _done(studies):
    f, t, r = _run(studies)
    t.join(30)
    return store.read_json(f / "results.json"), r


def _stage():
    s = fake.state()["stage"]
    return s["x_m"], s["y_m"]


def test_a_move_goes_to_the_offset_and_the_stage_comes_back_home():
    home = _stage()
    res, r = _done({"1_mv": {"kind": "move", "move": {"x_um": 500, "y_um": -300}},
                    "2_img": dict(IMG)})
    assert res["state"] == "done", res
    mv = res["studies"]["1_mv"]
    assert mv["ok"] and mv["target_um"] == [500.0, -300.0] and mv["error_um"] < 2
    assert res["studies"]["2_img"]["meta"]["stage_m"][0] == pytest.approx(home[0] + 500e-6, abs=2e-6)
    back = _stage()
    assert math.dist(back, home) < 2e-6 and "stage_m" in res["restored"]


def test_stay_makes_a_new_home_and_the_request_ends_there():
    home = _stage()
    res, _ = _done({"1_mv": {"kind": "move", "move": {"x_um": 1000, "y_um": 0, "stay": True}},
                    "2_mv": {"kind": "move", "move": {"x_um": 200, "y_um": 0}}})
    assert res["state"] == "done"
    assert res["studies"]["2_mv"]["error_um"] < 2
    # the second move is from the new home: 1.2 mm from the old one; the end is the new home
    assert _stage()[0] == pytest.approx(home[0] + 1000e-6, abs=2e-6)


def test_images_at_points_each_saved_with_its_position():
    home = _stage()
    pts = [[0, 0], [100, 0], [100, 100]]
    res, _ = _done({"img": {**IMG, "points": pts}})
    r = res["studies"]["img"]
    assert r["ok"] and [p["point"] for p in r["points"]] == [1, 2, 3]
    assert all(p["error_um"] < 2 for p in r["points"])
    assert r["files"]["png"] == ["img_p01.png", "img_p02.png", "img_p03.png"]
    side = store.read_json(res and (api._folder(res["request"]) / "img_p03.json"))
    assert side["point"]["target_um"] == [100.0, 100.0]
    assert math.dist(_stage(), home) < 2e-6


def test_autofocus_every_point_follows_a_tilted_sample_and_the_wd_is_put_back():
    wd0 = fake.state()["wd_m"]
    fake.set_state(sample_tilt=[0.5, 0.0])               # 0.5 mm of height per mm of x
    x0 = _stage()[0]
    res, _ = _done({"img": {**IMG, "points": [[0, 0], [1000, 0]], "focus": {"mode": "auto", "every_n": 1}}})
    pts = res["studies"]["img"]["points"]
    s = fake.state()
    for p, dx in zip(pts, (0.0, 1e-3)):
        assert p["focus"]["wd_mm"] == pytest.approx((fake.sample_wd(s, x0 + dx, 0.0)) * 1e3, abs=0.01)
    assert pts[1]["focus"]["wd_mm"] - pts[0]["focus"]["wd_mm"] == pytest.approx(0.5, abs=0.01)
    assert fake.state()["wd_m"] == pytest.approx(wd0)                       # put back


def test_focus_kinds_auto_fine_fixed():
    res, _ = _done({"1_a": {"kind": "focus"}, "2_f": {"kind": "focus", "focus": {"mode": "fine"}},
                    "3_w": {"kind": "focus", "focus": {"mode": "fixed_wd", "wd_mm": 7.5}}})
    st = res["studies"]
    assert st["1_a"]["ok"] and st["1_a"]["mode"] == "auto"
    assert st["2_f"]["mode"] == "fine" and st["3_w"]["wd_mm"] == 7.5


def test_focus_curve_finds_the_sharp_wd():
    s = fake.state()
    fake.set_state(wd_m=s["sample_wd_m"] + 0.15e-3)
    res, _ = _done({"fc": {"kind": "focus", "acquire": {"hfw_um": 60},
                           "focus": {"mode": "curve", "range_mm": 0.3, "steps": 21}}})
    r = res["studies"]["fc"]
    assert r["ok"], r
    assert r["wd_mm"] == pytest.approx(s["sample_wd_m"] * 1e3, abs=0.05)
    assert len(r["curve"]) == 21 and "warning" not in r


def test_the_sample_goes_under_the_sem_for_an_image_and_back_under_the_navcam():
    fake.set_state(operational_mode="LiveNavCam")
    f, t, r = _run({"img": dict(IMG)})
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["studies"]["img"]["ok"] and res["restored"]["device"] == "LiveNavCam"
    assert fake.state()["operational_mode"] == "LiveNavCam"


def test_the_question_names_moves_and_the_switch(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(operational_mode="LiveNavCam")
    f, t, r = _run({"1_mv": {"kind": "move", "move": {"x_um": 300, "y_um": 400}}, "2_img": dict(IMG)})
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "up to 0.50 mm" in q and "comes back at the end" in q
    assert "moved under the SEM and back at the end" in q
    api.confirm(f.name, "no")
    t.join(10)


def test_the_sed_is_switched_on_for_its_study_and_off_again():
    fake.set_state(sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": {**IMG, "setup": {"detector": "Sed"}}})
    assert res["studies"]["img"]["ok"] and res["restored"]["sed"] == "Disabled"
    fake.set_state(sed={"present": True, "state": "NotAllowed"})
    res, _ = _done({"img": {**IMG, "setup": {"detector": "Sed"}}})
    assert not res["studies"]["img"]["ok"] and "not allowed" in res["studies"]["img"]["error"]


def test_stop_during_a_move_stops_the_stage_and_it_goes_back_home():
    home = _stage()
    fake.set_state(stage_s_per_mm=2.0)
    f, t, r = _run({"mv": {"kind": "move", "move": {"x_um": 3000, "y_um": 0}}})
    end = time.time() + 10
    while not r._moving and time.time() < end:
        time.sleep(0.01)
    time.sleep(0.3)
    t0 = time.time()
    api.cancel(f.name)
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["state"] == "stopped" and "STOP" in res["stopped"]
    assert time.time() - t0 < 6                                   # the move stopped, then home again
    assert math.dist(_stage(), home) < 2e-6


def test_a_point_outside_the_stroke_fails_that_study_and_the_rest_runs():
    fake.set_state(stage={"mode": "Rest", "x_m": 0.0499, "y_m": 0.0})
    res, _ = _done({"1_far": {**IMG, "points": [[500, 0]]}, "2_here": dict(IMG)})
    assert not res["studies"]["1_far"]["ok"] and "stroke" in res["studies"]["1_far"]["error"]
    assert res["studies"]["2_here"]["ok"] and res["state"] == "done"


def test_beyond_max_move_is_refused_before_anything_runs():
    v = api.validate({"far": {"kind": "move", "move": {"x_um": 20000}}})
    assert not v["far"]["ok"] and any("max_move_mm" in e for e in v["far"]["errors"])


def test_a_stage_that_is_not_homed_refuses_a_request_that_moves():
    fake.set_state(stage={"mode": "NotHomed", "x_m": 0.0, "y_m": 0.0})
    res, _ = _done({"mv": {"kind": "move", "move": {"x_um": 100}}})
    assert res["state"] == "refused" and "not homed" in res["stopped"]


# ---- after the XL tests of 2026-12-01 (J4, J5, J6) -----------------------------------------------------------------

def test_after_the_switch_to_the_sem_contrast_is_set_and_put_back():
    # J5: the first image after NavCam -> SEM came out white
    fake.set_state(operational_mode="LiveNavCam", contrast=0.3, brightness=0.9,
                   sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    r = res["studies"]["img"]
    assert r["ok"] and r["setup"]["auto_contrast"] == {"contrast": 0.55, "brightness": 0.48}
    s = fake.state()
    assert s["auto_contrast_runs"] == 1 and (s["contrast"], s["brightness"]) == (0.3, 0.9)   # put back


def test_the_sed_gets_its_own_contrast_and_the_question_says_so(monkeypatch):
    # J6: the SED image with the BSD's contrast came out nearly black
    fake.set_state(sed={"present": True, "state": "Disabled"})
    res, _ = _done({"1_bsd": dict(IMG), "2_sed": {**IMG, "setup": {"detector": "Sed"}}})
    assert "auto_contrast" not in res["studies"]["1_bsd"]["setup"]           # nothing changed for the BSD
    assert res["studies"]["2_sed"]["setup"]["auto_contrast"]["contrast"] == 0.62
    assert fake.state()["auto_contrast_runs"] == 1
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f, t, r = _run({"sed": {**IMG, "setup": {"detector": "Sed"}}})
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "the SED is switched on for sed and off again at the end" in q and "contrast and brightness" in q
    api.confirm(f.name, "no")
    t.join(10)


def test_auto_contrast_on_request_and_never_when_false():
    res, _ = _done({"1": {**IMG, "setup": {"auto_contrast": True}}, "2": dict(IMG)})
    assert "auto_contrast" in res["studies"]["1"]["setup"] and "auto_contrast" not in res["studies"]["2"]["setup"]
    fake.set_state(operational_mode="LiveNavCam", auto_contrast_runs=0)
    res, _ = _done({"img": {**IMG, "setup": {"auto_contrast": False}}})
    assert res["studies"]["img"]["ok"] and fake.state()["auto_contrast_runs"] == 0


def test_a_points_study_stopped_part_way_keeps_its_points_and_what_the_stop_met():
    # J4: the request stopped at point 5 of 12 and the results showed none of them
    fake.set_state(stage_s_per_mm=0.5)
    f, t, r = _run({"pts": {**IMG, "points": [[2000, 0], [-2000, 0]] * 4}})
    end = time.time() + 15
    while not (store.read_json(f / "state.json").get("point", 0) >= 2 and r._moving) and time.time() < end:
        time.sleep(0.005)
    api.cancel(f.name)
    t.join(30)
    res = store.read_json(f / "results.json")
    p = res["studies"]["pts"]
    assert res["state"] == "stopped" and p["stopped"] and 2 <= p["points_done"] < 8 and p["of"] == 8
    assert len(p["files"]["png"]) == p["points_done"]
    assert res["stopped_during"] == "a stage move" and res["stop_calls"]["stage stop"] == "returned"


def test_after_the_switch_it_waits_for_the_image_signal_before_the_contrast():
    # J5 again (.20, 2026-12-01): no signal right after the switch; the automatic contrast on noise gave noise
    fake.set_state(operational_mode="LiveNavCam", signal_after_switch_s=1.5, hfw_m=2e-5)
    f, t, r = _run({"img": {**IMG, "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 300}}})
    t.join(30)
    res = store.read_json(f / "results.json")
    w = res["signal_wait"][0]
    assert res["studies"]["img"]["ok"] and w["corr"] > 0.3
    assert res["sem_focus"][0]["seconds"] + w["s"] >= 1.3        # the delay passed in the search and the wait
    assert fake.state()["hfw_m"] == pytest.approx(2e-5)                  # the field put back


def test_no_detail_after_the_switch_is_a_warning_not_a_failure(monkeypatch):
    import functools
    monkeypatch.setattr(runner.Run, "wait_signal", functools.partialmethod(runner.Run.wait_signal, timeout_s=1.0))
    fake.set_state(operational_mode="LiveNavCam", signal_after_switch_s=1000.0)
    res, _ = _done({"img": dict(IMG)})
    assert res["studies"]["img"]["ok"] and "warning" in res["signal_wait"][0]


def test_exclusive_access_is_let_go_for_the_switch_and_taken_again(capsys):
    # J5 (.20, 2026-12-01): "SetSEMViewingMode: Access denied, system in use by phnt": the UI could not start the
    # live scan after the switch while phnt held exclusive access, so the SEM had no signal
    fake.set_state(operational_mode="LiveNavCam", sed={"present": True, "state": "Disabled"})
    f, t, r = _run({"img": dict(IMG)})
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["studies"]["img"]["ok"] and "warning" not in res["signal_wait"][0]
    assert res["exclusive"] and not fake.state()["exclusive"]["held"]          # released at the end
    log = capsys.readouterr().out
    assert "exclusive access let go for the switch to the Sem" in log and "exclusive access taken again" in log


def test_after_the_switch_the_wd_is_found_by_a_search_then_remembered_for_the_holder():
    # J5 (.21, 2026-12-01): the image was taken at the NavCam view's WD 3 mm (the sample in focus at ~10 mm)
    s = fake.state()
    fake.set_state(operational_mode="LiveNavCam", wd_m=0.003, sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    sf = res["sem_focus"][0]
    assert sf["from"] == "search" and sf["wd_mm"] == pytest.approx(s["sample_wd_m"] * 1e3, abs=0.06)
    assert res["signal_wait"][0]["corr"] > 0.3 and "warning" not in res["signal_wait"][0]
    assert fake.state()["wd_m"] == pytest.approx(0.003)                   # the NavCam view's WD put back
    # next time: from memory, no search
    fake.set_state(operational_mode="LiveNavCam", wd_m=0.003)
    res, _ = _done({"img": dict(IMG)})
    assert res["sem_focus"][0]["from"] == "memory"
    assert res["sem_focus"][0]["wd_mm"] == pytest.approx(sf["wd_mm"], abs=1e-3)


def test_a_request_that_starts_under_the_sem_remembers_the_operators_focus():
    fake.set_state(wd_m=0.0101)
    _done({"img": dict(IMG)})
    from phenom_translator import runner as rn
    mem = store.read(rn.Run.MEMORY)
    assert list(mem.values())[0]["wd_m"] == pytest.approx(0.0101) and "as found" in list(mem.values())[0]["how"]


def test_a_wrong_remembered_wd_falls_back_to_the_search():
    from phenom_translator import runner as rn
    hid = str(fake.state()["holder"].get("id") or "unknown")
    store.write_json(store.path(rn.Run.MEMORY), {hid: {"wd_m": 0.015, "how": "an older sample"}})
    s = fake.state()
    fake.set_state(operational_mode="LiveNavCam", wd_m=0.003, sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    assert "sem_focus" in res, json.dumps({k: res.get(k) for k in ("state", "stopped", "error", "studies")})[:900]
    sf = res["sem_focus"][0]
    assert sf["from"] == "search" and sf["memory_mm"] == 15.0
    assert sf["wd_mm"] == pytest.approx(s["sample_wd_m"] * 1e3, abs=0.06)


def test_the_search_keeps_every_field_inside_the_range_at_its_wd():
    # J5 (.22, 2026-12-01): "SetSEMHFW: 0.000711612 out of range, Max 0.000664973": the field put back after the
    # search was too wide for the WD then
    s = fake.state()
    fake.set_state(operational_mode="LiveNavCam", wd_m=0.003, hfw_m=0.00071,
                   sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    assert res["studies"]["img"]["ok"], res["studies"]["img"]
    assert res["sem_focus"][0]["wd_mm"] == pytest.approx(s["sample_wd_m"] * 1e3, abs=0.06)


def test_after_a_switch_the_live_scan_is_started():
    # J5 (.23, 2026-12-01): still noise after the switch: the SEM stays Blank (no scan) until the viewing mode is
    # set to Imaging, which the UI does and a switch through PyPhenom does not
    fake.set_state(operational_mode="LiveNavCam", sem_mode="Blank", wd_m=0.003,
                   sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    ls = res["live_scan"][0]
    assert ls["sem_mode_before"] == "Blank" and ls["sem_mode"] == "Imaging"
    assert res["studies"]["img"]["ok"] and "warning" not in res["sem_focus"][0]
    assert fake.state()["live_scan_starts"] == 1


def test_a_request_from_the_navcam_takes_its_start_under_the_sem_and_returns_there_first():
    # J5 (2026-12-01): under the NavCam the stage read (0.007, -0.014) mm, under the SEM (-0.107, 7.661) mm for the
    # same spot: a start taken under the NavCam would have put every move ~7.7 mm off
    fake.set_state(stage={"mode": "Rest", "x_m": -0.000107, "y_m": 0.007661}, operational_mode="LiveNavCam",
                   sed={"present": True, "state": "Disabled"})
    res, _ = _done({"1_mv": {"kind": "move", "move": {"x_um": 300, "y_um": 0}}, "2_img": dict(IMG)})
    assert res["state"] == "done" and res["home_m"] == pytest.approx([-0.000107, 0.007661], abs=1e-9)
    assert res["studies"]["1_mv"]["error_um"] < 2
    assert res["studies"]["2_img"]["meta"]["stage_m"][0] == pytest.approx(-0.000107 + 300e-6, abs=2e-6)
    s = fake.state()
    assert s["operational_mode"] == "LiveNavCam"
    assert s["stage"]["x_m"] == pytest.approx(-0.000107, abs=2e-6)     # home again before the switch back


def test_the_sed_study_puts_the_live_view_on_the_sed_for_the_contrast_and_back():
    # J6 (.24, 2026-12-01): the SED image came out black: the automatic contrast had worked on the live view's
    # detector, the BSD
    import numpy as np
    fake.set_state(sed={"present": True, "state": "Disabled"})
    f, t, r = _run({"sed": {**IMG, "setup": {"detector": "Sed"}}})
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["studies"]["sed"]["ok"] and res["restored"]["view_detector"] == "All"
    assert fake.state()["viewing_mode"]["detector"] == "All"
    Image = pytest.importorskip("PIL.Image")
    a = np.asarray(Image.open(f / "sed.png"), dtype=float)
    assert a.max() > 0                                                       # not black


def test_after_the_switch_it_waits_for_the_vacuum():
    fake.set_state(operational_mode="LiveNavCam", sed={"present": True, "state": "Disabled"})
    res, _ = _done({"img": dict(IMG)})
    assert res["vacuum_wait"][0]["s"] >= 0 and "warning" not in res["vacuum_wait"][0]
