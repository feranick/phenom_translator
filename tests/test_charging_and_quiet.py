"""2026.12.07.7, from the 7 Dec session at the XL (carbon films on glass slides, 5 kV, high vacuum):
- the panel and `instrument` status leave the EDS detector alone while a request runs (the runner's open of the
  Spectrometer device failed with 'Access denied ... another application' while the panel polled it), and the
  runner tries the open again for a few seconds before it says the detector is busy;
- a spectrum with the signs of a charging sample says so (the continuum ending far below the kV, the count rate
  falling between repeats), in the spectrum and in the study's warnings;
- an image still saturated or black after the automatic contrast says so in the study's warnings."""
import os
import threading
import time

import numpy as np
import pytest

from phenom_translator import adapter, api, eds, fake, runner, store
from phenom_translator.runner_focus import _FocusMixin

FILM = {"C": 0.9, "N": 0.05, "O": 0.05}
IMG = {"acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    monkeypatch.setattr(runner.Run, "EDS_OPEN_WAIT_S", 0.05)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   spectrometer={"temperature_k": 234.7, "acquiring": False})


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    return f, t


# ---- charging in a spectrum ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("kv", [5.0, 10.0, 15.0, 20.0])
@pytest.mark.parametrize("live", [1.0, 4.0])
def test_a_sound_spectrum_shows_no_charging(kv, live):
    for seed in (1, 2, 3):
        sp = fake.eds_spectrum(FILM, kv, live, seed=seed)
        assert eds.charging_signs(sp, kv) is None
        assert eds.continuum_end_kev(sp, kv) >= 0.9 * kv


def test_a_spectrum_ending_far_below_the_kv_is_charging():
    # at the XL: 5 kV asked, the background ended near 1.2 keV
    sp = fake.eds_spectrum(FILM, 1.2, 4.0, seed=1)
    ch = eds.charging_signs(sp, 5.0)
    assert ch and ch["continuum_end_kev"] <= 1.4
    assert "probably charging" in ch["warning"] and "ground the sample" in ch["warning"]


def test_a_falling_count_rate_is_charging_and_counting_noise_is_not():
    sp = fake.eds_spectrum(FILM, 5.0, 4.0, seed=1)
    # the XL's spot 1 (2026-12-07): four repeats of 5 s
    bad = {"cps": [51515.6, 13524.2, 8350.3, 8974.0], "spread_cps": 17965.7, "poisson_cps": 74.0}
    ch = eds.charging_signs(sp, 5.0, bad)
    assert ch and any("count rate changed" in s for s in ch["signs"])
    good = {"cps": [24010.0, 23950.0, 24070.0], "spread_cps": 49.0, "poisson_cps": 77.0}
    assert eds.charging_signs(sp, 5.0, good) is None


def test_too_few_counts_are_not_judged():
    sp = fake.eds_spectrum(FILM, 1.2, 0.2, seed=1)
    assert sp["counts"].sum() < eds.CHARGING_MIN_COUNTS
    assert eds.continuum_end_kev(sp, 5.0) is None and eds.charging_signs(sp, 5.0) is None


def test_a_charged_spot_says_so_in_the_spectrum_and_the_study(monkeypatch):
    real = fake.eds_spectrum

    def landing_low(comp, kv, live_s, *a, **k):          # the charge slows the beam to 1.2 kV
        return real(comp, min(kv, 1.2), live_s, *a, **k)
    monkeypatch.setattr(fake, "eds_spectrum", landing_low)
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5},
                        "eds": {"live_s": 1, "spots": [[0.0, 0.0]]}}})
    t.join(120)
    r = store.read_json(f / "results.json")["studies"]["pt"]
    assert r["ok"]
    sp = r["spectra"][0]
    assert sp["charging"]["continuum_end_kev"] <= 1.4 and "probably charging" in sp["warnings"][0]
    assert any("probably charging" in w for w in r["warnings"])


# ---- the EDS detector while a request runs -------------------------------------------------------------------------

def test_status_can_leave_the_detector_alone():
    s = fake.FakeAdapter().status(adapter.QUIET_WHILE_RUNNING)
    assert s["spectrometer"] is None and "spectrometer" in s["not_read"]
    assert s["summary"]["eds"].startswith("not read") and not s["summary"]["eds_ready"]
    q = fake.FakeAdapter().quick(adapter.QUIET_WHILE_RUNNING)
    assert q["spectrometer"] is None and "spectrometer" in q["not_read"]
    full = fake.FakeAdapter().status()
    assert full["spectrometer"] and "not_read" not in full


def test_request_active_follows_the_runner():
    p = runner.panel_dir() / "status.json"
    store.write_json(p, {"request": "run_x", "state": "running", "pid": os.getpid()})
    assert runner.request_active()
    store.write_json(p, {"request": "run_x", "state": "done", "pid": os.getpid()})
    assert not runner.request_active()
    store.write_json(p, {"request": "run_x", "state": "running", "pid": 0})   # no runner: not active
    assert not runner.request_active()


def test_instrument_status_leaves_the_detector_alone_while_a_request_runs(monkeypatch):
    monkeypatch.setattr(runner, "request_active", lambda: True)
    s = api.instrument("status")
    assert s["ok"] and s["spectrometer"] is None and s["summary"]["eds"].startswith("not read")
    monkeypatch.setattr(runner, "request_active", lambda: False)
    assert api.instrument("status")["spectrometer"]


def test_watchdog_leaves_the_detector_alone(monkeypatch):
    seen = []
    real_quick = fake.FakeAdapter.quick

    def spy_quick(self, skip=None):
        if threading.current_thread().name == "watchdog":
            seen.append(skip)
        return real_quick(self, skip)

    monkeypatch.setattr(fake.FakeAdapter, "quick", spy_quick)
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    t.join(120)
    assert seen and all(s == adapter.QUIET_WHILE_RUNNING for s in seen), seen


def test_a_detector_busy_for_a_moment_is_tried_again():
    fake.set_state(eds_busy=True)
    threading.Timer(0.15, lambda: fake.set_state(eds_busy=False)).start()
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    t.join(120)
    res = store.read_json(f / "results.json")
    assert res["studies"]["pt"]["ok"], store.read_json(f / "state.json")


# ---- an image that stays white -------------------------------------------------------------------------------------

class _Shot(_FocusMixin):
    BEAM_SETTLE_S = 0.0          # 2026.12.09.4: still blank, the contrast once more after the beam settles

    def check(self):
        pass

    def __init__(self, arrays):
        self.arrays, self.notes, self._notes = list(arrays), [], []

    def _acquire(self, acq):
        return {"array": self.arrays.pop(0)}, 0.1

    def cb_for(self, detector, s):
        return {"contrast": 1.0, "brightness": 0.5}

    def log(self, msg):
        pass

    def note(self, w):
        self.notes.append(w)


def test_an_image_still_white_after_auto_contrast_is_said():
    white = np.full((64, 64), 255, np.uint8)
    run = _Shot([white, white, white])
    _, _, redo = run._acquire_checked({"detector": "All"}, {})
    assert redo["still"] == "saturated" and redo["after_wait"]["saturated"] == 1.0
    assert run.notes and "100 % saturated even after the automatic contrast" in run.notes[0]


def test_an_image_fixed_by_auto_contrast_says_nothing():
    white = np.full((64, 64), 255, np.uint8)
    fine = (np.arange(64 * 64) % 200).astype(np.uint8).reshape(64, 64)
    run = _Shot([white, fine])
    _, _, redo = run._acquire_checked({"detector": "All"}, {})
    assert "still" not in redo and not run.notes


def test_a_white_image_with_auto_contrast_off_is_said_too():
    run = _Shot([np.full((64, 64), 255, np.uint8)])
    _, _, redo = run._acquire_checked({"detector": "All"}, {"setup": {"auto_contrast": False}})
    assert redo is None and run.notes and "saturated" in run.notes[0]


def test_a_steady_fall_of_the_count_rate_is_charging():
    # E3 at the XL (2026-12-07, spot 1 on the ungrounded film): -19 % over four repeats, spread only 8 %
    sp = fake.eds_spectrum(FILM, 5.0, 4.0, seed=1)
    fall = {"cps": [71019.6, 69270.9, 64317.4, 57252.5], "spread_cps": 5340.9, "poisson_cps": 116.3}
    ch = eds.charging_signs(sp, 5.0, fall)
    assert ch and any("71020 -> 69271 -> 64317 -> 57252" in s for s in ch["signs"])


def test_every_spectrum_says_where_its_continuum_ends():
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5},
                        "eds": {"live_s": 1, "spots": [[0.0, 0.0]]}}})
    t.join(120)
    sp = store.read_json(f / "results.json")["studies"]["pt"]["spectra"][0]
    assert sp["continuum_end_kev"] >= 4.5 and "charging" not in sp


# ---- the stage under the NavCam -------------------------------------------------------------------------------------

NAV_READS = [0.000007, -0.000014]          # the XL's fixed reading under the NavCam (J5)


def _question(studies):
    import time as _t
    os.environ["PHNT_CONFIRM"] = "request"
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = _t.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and _t.time() < end:
        _t.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    api.confirm(f.name, "no")
    t.join(10)
    os.environ["PHNT_CONFIRM"] = "never"
    return q


def test_the_question_names_the_start_and_the_new_start_under_the_sem():
    fake.set_state(stage={"mode": "Rest", "x_m": -0.002367, "y_m": 0.027914}, operational_mode="LiveSem")
    q = _question({"1_mv": {"kind": "move", "move": {"x_um": 1806, "y_um": -2288, "stay": True}}, "2_img": {**IMG, "kind": "image"}})
    assert "the start is where the stage is: (-2.367, 27.914) mm" in q
    assert "the new start (-0.561, 25.626) mm" in q


def test_a_request_records_the_sems_position_and_the_navcam_question_uses_it():
    # 2026-12-07: under the NavCam the stage read (0, 0); a move planned from it went 28 mm off the slide
    fake.set_state(stage={"mode": "Rest", "x_m": -0.002797, "y_m": 0.027955}, operational_mode="LiveNavCam",
                   navcam_stage_reads=NAV_READS)
    assert "phnt has no record" in _question({"1_mv": {"kind": "move", "move": {"x_um": 100, "y_um": 0}}})
    f, t = _run({"1_img": {**IMG, "kind": "image"}})
    t.join(60)
    assert store.read_json(f / "results.json")["state"] == "done"
    mem = runner.sem_stage(fake.FakeAdapter().holder()["id"])
    assert mem and mem["x_m"] == pytest.approx(-0.002797, abs=2e-6) and mem["y_m"] == pytest.approx(0.027955, abs=2e-6)
    assert fake.state()["operational_mode"] == "LiveNavCam"
    q = _question({"1_mv": {"kind": "move", "move": {"x_um": 2236, "y_um": -1345, "stay": True}}})
    assert "the stage's last position under the SEM" in q and "(-2.797, 27.955) mm" in q
    assert "the new start (-0.561, 26.610) mm" in q


def test_status_under_the_navcam_says_its_reading_is_not_the_samples():
    fake.set_state(stage={"mode": "Rest", "x_m": -0.002797, "y_m": 0.027955}, operational_mode="LiveSem")
    f, t = _run({"1_img": {**IMG, "kind": "image"}})                  # records the position under the SEM
    t.join(60)
    fake.set_state(operational_mode="LiveNavCam", navcam_stage_reads=NAV_READS)
    s = api.instrument("status")
    nav = s["summary"]["stage_under_navcam"]
    assert nav["sem_stage_mm"] == pytest.approx([-2.797, 27.955], abs=0.002)
    assert any("an SEM study starts at the stage's last position under the SEM" in w for w in s["warnings"])
    from phenom_translator import panel
    row = dict((k, v) for k, v, _ in panel.rows(s))["Stage"]
    assert row.startswith("under the SEM last at x -2.797 mm, y 27.955 mm")
    fake.set_state(operational_mode="LiveSem")
    s = api.instrument("status")
    assert "stage_under_navcam" not in s["summary"]
