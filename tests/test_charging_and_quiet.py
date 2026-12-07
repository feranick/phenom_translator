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


def test_a_detector_busy_for_a_moment_is_tried_again():
    fake.set_state(eds_busy=True)
    threading.Timer(0.15, lambda: fake.set_state(eds_busy=False)).start()
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    t.join(120)
    res = store.read_json(f / "results.json")
    assert res["studies"]["pt"]["ok"], store.read_json(f / "state.json")


# ---- an image that stays white -------------------------------------------------------------------------------------

class _Shot(_FocusMixin):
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
    run = _Shot([white, white])
    _, _, redo = run._acquire_checked({"detector": "All"}, {})
    assert redo["still"] == "saturated"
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
