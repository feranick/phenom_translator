"""2026.12.08.1: what the Kapton morning at the XL found (2026-12-08, .13).
- a wide focus sweep falling all the way to its end: the trend's pick (15.4 mm) was noise; now "focus not found",
  the images sharper toward that end (the focus was at 7.8 mm);
- the continuum-end charging test at 0.6 x kV passed Kapton landing at 3.2 keV of 5: now 0.85;
- a light_elements calibration kept factors from that spectrum: now refused unless the beam landed within 10 %;
- the beam-on time missed the time under the SEM while the runner put things back."""
import math
import threading
import time

import numpy as np
import pytest

from phenom_translator import adapter, api, eds, fake, runner, store

IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem",
                   spectrometer={"temperature_k": 234.7, "acquiring": False})


def _run_obj(tmp_path):
    f = tmp_path / "r"
    f.mkdir()
    store.write_json(f / "request.json", {"request": "r", "studies": {}})
    r = runner.Run(f)
    r.a = adapter.get()
    return r


# ---- the focus curve ---------------------------------------------------------------------------------------------

def _curve(monkeypatch, tmp_path, score_of_wd, wd0_mm, range_mm, steps):
    monkeypatch.setattr(runner, "sharpness", lambda a: score_of_wd(fake.state()["wd_m"] * 1e3))
    r = _run_obj(tmp_path)
    r.a.set_wd(wd0_mm * 1e-3)
    got, out = r.focus_curve({"range_mm": range_mm, "steps": steps}, {})
    return got * 1e3 if got < 1 else got, out


def test_a_sweep_falling_to_its_end_says_focus_not_found(monkeypatch, tmp_path):
    # 2026-12-08, Kapton at 9-16 mm (spot 5.1, 5 kV): falling all the way, one noisy point at 15.5 mm
    def s(wd):
        return 180.0 * math.exp(-(wd - 9.0) / 4.0) * (1.25 if abs(wd - 15.5) < 0.05 else 1.0)
    _, out = _curve(monkeypatch, tmp_path, s, 12.5, 3.5, 29)
    assert out.get("not_found") and "sharper toward the end of the sweep at 9.00 mm" in out["warning"], out
    assert fake.state()["wd_m"] * 1e3 == pytest.approx(9.0, abs=0.3)              # left at the sharpest seen


def test_the_salt_kind_of_sweep_still_finds_its_focus(monkeypatch, tmp_path):
    # 2026-12-03: the BSD's signal rising toward short WD, the focus a broad bump at 6.6 mm
    def s(wd):
        return 5.0 * math.exp(-(wd - 1.0) / 1.2) + 0.7 + 0.5 * math.exp(-((wd - 6.6) / 0.5) ** 2)
    _, out = _curve(monkeypatch, tmp_path, s, 4.5, 3.4, 28)
    assert not out.get("not_found"), out
    assert fake.state()["wd_m"] * 1e3 == pytest.approx(6.6, abs=0.3)


def test_an_inside_peak_is_taken_as_it_is(monkeypatch, tmp_path):
    # 2026-12-08, Kapton at 4-10 mm: the peak at 7.77 mm, inside the sweep
    def s(wd):
        return 77.0 - 6.0 * (wd - 7.77) ** 2
    _, out = _curve(monkeypatch, tmp_path, s, 7.0, 3.0, 25)
    assert not out.get("not_found") and fake.state()["wd_m"] * 1e3 == pytest.approx(7.77, abs=0.05)


# ---- charging: the continuum's end -------------------------------------------------------------------------------

def test_a_beam_landing_at_64_percent_is_charging():
    sp = fake.eds_spectrum({"C": 0.71, "N": 0.075, "O": 0.215}, 3.2, 30, seed=2)    # Kapton: 3.2 keV of 5
    end = eds.continuum_end_kev(sp, 5.0)
    assert end == pytest.approx(3.2, abs=0.3)
    c = eds.charging_signs(sp, 5.0)
    assert c and "continuum" in str(c).lower()
    sound = fake.eds_spectrum({"Ni": 0.85, "P": 0.1, "C": 0.05}, 5.0, 30, seed=2)
    assert not eds.charging_signs(sound, 5.0)


def test_a_light_elements_calibration_on_a_charged_reference_is_not_kept(monkeypatch):
    real = fake.eds_spectrum

    def kapton_charged(comp, kv, live_s, *a, **k):
        return real({"C": 0.71, "N": 0.075, "O": 0.215}, min(kv, 3.2), live_s, *a, **k)
    monkeypatch.setattr(fake, "eds_spectrum", kapton_charged)
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {
        "cal": {**IMG, "kind": "calibration", "setup": {"kv": 5, "spot": "Image"},
                "calibration": {"target": "light_elements", "reference": "kapton"}, "eds": {"live_s": 4, "repeats": 2}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(120)
    c = store.read_json(f / "results.json")["studies"]["cal"]
    assert not c["ok"] and c["kept"] is None and "charged" in c["error"] and "coat it thinly" in c["error"]
    assert "5.0" not in (store.read("eds_light.json") or {})


# ---- the beam clock while things are put back --------------------------------------------------------------------

def test_the_beam_clock_runs_while_the_runner_puts_things_back(tmp_path):
    r = _run_obj(tmp_path)
    r.allowed_modes = ("LiveNavCam",)               # a mode change would trip the watchdog ...
    r._restoring = True                             # ... but not while things are put back
    r._watch_done = threading.Event()
    th = threading.Thread(target=r._watch, args=(0.01,), daemon=True)
    th.start()
    time.sleep(0.3)
    r._watch_done.set()
    th.join(2)
    assert not r.stop.is_set() and r.beam_on_s > 0.15
