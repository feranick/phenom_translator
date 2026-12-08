"""2026.12.08.5: from samples 3 and 4 (2026-12-08, .4).
- every image at spot Image was noise, and the focus curves were flat: 'featureless' named the surface, the cause was
  the signal: a noise-only image is now said, and a flat curve of noise images says to raise the spot first;
- the first spectrum of both runs counted 5-8 % low for its first 10 s after the spot change: the beam now settles
  (BEAM_SETTLE_S) before counting, and a first repeat still low is said;
- 4 cps at 1.72 keV on glass was named Rb La: an uncommon element's unconfirmed L or M line gives way to a common
  element's K line about as close (Si Ka)."""
import threading
import time

import numpy as np
import pytest

from phenom_translator import api, eds, fake, runner, store

FILM_ON_GLASS = {"C": 0.88, "N": 0.07, "O": 0.025, "Cu": 0.024, "Si": 0.001}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem",
                   spectrometer={"temperature_k": 234.7, "acquiring": False})


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json")["studies"], r


# ---- Si, not Rb ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(8))
def test_a_small_peak_at_1_7_kev_on_glass_is_si_not_rb(seed):
    sp = fake.eds_spectrum(FILM_ON_GLASS, 5.0, 57, seed=seed, rate_cps=3300)
    els = {e["element"]: e for e in eds.identify(sp)["elements"]}
    assert "Si" in els and els["Si"]["line"] == "Ka"
    assert "Rb" not in els and "Ta" not in els


def test_fe_l_at_5_kv_stays_fe():
    sp = fake.eds_spectrum({"Fe": 0.7, "O": 0.3}, 5.0, 20, seed=1)
    els = [e["element"] for e in eds.identify(sp)["elements"]]
    assert "Fe" in els and "F" not in els


# ---- noise-only images -----------------------------------------------------------------------------------------------

def test_a_noise_only_image_is_said():
    fake.set_state(signal_at=time.time() + 1e6)
    st, _ = _run({"im": {"kind": "image", "setup": {"kv": 5, "spot": 3.3},
                         "acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 100}}})
    w = " ".join(st["im"].get("warnings", []))
    assert "noise only" in w and "at spot 3.3" in w and "larger spot" in w


def test_an_image_with_detail_says_nothing_of_noise():
    fake.set_state(signal_at=0.0, sem_mode="Imaging")
    st, _ = _run({"im": {"kind": "image", "setup": {"kv": 15},
                         "acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 100}}})
    assert not any("noise only" in w for w in st["im"].get("warnings", []))


def test_a_flat_focus_curve_of_noise_says_to_raise_the_spot():
    fake.set_state(signal_at=time.time() + 1e6)
    st, _ = _run({"f": {"kind": "focus", "setup": {"kv": 5, "spot": 3.3, "wd_mm": 6.9},
                        "focus": {"mode": "curve", "range_mm": 0.8}, "acquire": {"hfw_um": 100}}})
    r = st["f"]
    focus = r.get("focus") or r
    text = (focus.get("warning") or "") + " ".join(r.get("warnings", []))
    assert "noise only" in text and "larger spot" in text


# ---- the beam settles before a spectrum ------------------------------------------------------------------------------

def test_the_beam_settles_after_a_spot_change(monkeypatch):
    monkeypatch.setattr(runner.Run, "BEAM_SETTLE_S", 1.0)
    fake.set_state(spot=5.1)
    t0 = time.time()
    st, r = _run({"pt": {"kind": "eds_point", "setup": {"kv": 5, "spot": 3.3},
                         "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}, "eds": {"live_s": 0.2}}})
    assert st["pt"]["ok"]
    assert time.time() - t0 >= 1.0


def test_a_first_repeat_counted_low_is_said(monkeypatch):
    rates = iter([3200.0, 3400.0, 3400.0, 3400.0])
    real = fake.eds_spectrum

    def low_first(comp, kv, live_s, seed=None, rate_cps=24000.0, axis=None):
        return real(comp, kv, live_s, seed=seed, rate_cps=next(rates, 3400.0) * 100, axis=axis)

    monkeypatch.setattr(fake, "eds_spectrum", low_first)
    st, _ = _run({"pt": {"kind": "eds_point", "setup": {"kv": 15},
                         "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100},
                         "eds": {"live_s": 0.5, "repeats": 4}}})
    w = " ".join(st["pt"].get("warnings", []))
    assert "below the rest: the beam was still settling" in w
