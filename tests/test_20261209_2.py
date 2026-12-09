"""2026.12.09.2: from the empty holder at the XL (2026-12-09, .1).
- the 2 x 2 montage stitched with 0 of 4 pairs measured: scikit-image measured exactly 0.0 px on an accurate stage,
  and 'measured' was taken as 'differs from the stage';
- µ in the scale bars drew as Pillow's empty box: DejaVu Sans (matplotlib's) now;
- peak labels sat inside sharp peaks: above the highest channel within a FWHM now;
- one grid point's spectrum added to an uncleared one (4.40 s real for 1.0 s live) and the study failed: counted
  once more now, refused only the second time;
- the question named 17.70 mm 'last in focus' on a holder whose face focuses at 9.23 mm: a WD found at a request's
  start (kept since J5) is now said as what it is;
- fixed_wd with setup.wd_mm (no focus.wd_mm) asked 'WD None mm': it uses setup.wd_mm, and neither is refused."""
import threading

import matplotlib.axes
import numpy as np
import pytest

from phenom_translator import analysis, api, eds, fake, render, runner, store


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


def test_tiles_where_the_stage_was_exact_count_as_measured():
    from scipy import ndimage
    rng = np.random.default_rng(5)
    big = ndimage.gaussian_filter(rng.normal(0, 1, (420, 420)), 2)
    h = w = 256
    step = 160                                   # overlap 96 px
    tiles, nominal = {}, {}
    for i in range(2):
        for j in range(2):
            tiles[(i, j)] = big[j * step:j * step + h, i * step:i * step + w]
            nominal[(i, j)] = (i * step, j * step)
    st = analysis.stitch(tiles, nominal, (h, w))
    assert st["measured_pairs"] == st["all_pairs"] == 4
    assert st["residual_px"] < 0.5


def test_micro_sign_draws_a_glyph_not_the_missing_glyph_box():
    f = render.font(2)
    notdef = f.getmask("")                       # a private-use code point: the font's missing-glyph box
    for ch in "µÅ±°":
        m = f.getmask(ch)
        assert m.getbbox() and (m.size != notdef.size or bytes(m) != bytes(notdef)), ch


def test_peak_labels_sit_above_the_peak_top(monkeypatch):
    # a sharp peak whose fitted centre is off its top by half a FWHM: the count there is well below the top
    e = np.arange(2048) * 10.0
    fw = float(eds.fwhm(7478.0))
    y = 50.0 + 20000.0 * np.exp(-4 * np.log(2) * ((e - 7478.0) / fw) ** 2)
    sp = {"counts": y, "offset_ev": 0.0, "ev_per_ch": 10.0, "kv": 15.0, "mn_fwhm_ev": 130.0}
    r = {"peaks": [{"energy_ev": 7478.0 + 0.5 * fw, "is": "Ni"}]}
    seen = []
    orig = matplotlib.axes.Axes.text

    def spy(self, x, yy, s, *a, **k):
        seen.append((x, yy, s))
        return orig(self, x, yy, s, *a, **k)

    monkeypatch.setattr(matplotlib.axes.Axes, "text", spy)
    eds.plot(sp, r, title="Ni")
    (x, yy), = [(x, yy) for x, yy, s in seen if s == "Ni"]
    assert yy > y.max()


def test_a_spectrum_not_cleared_once_is_counted_again():
    fake.set_state(eds_no_clear_once=3.4)
    st, _ = _run({"pt": {"kind": "eds_point", "setup": {"kv": 15},
                         "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100},
                         "eds": {"live_s": 0.5, "repeats": 2}}})
    s = st["pt"]
    assert s["ok"], s
    assert s["spectra"][0]["counted_again"] == 1
    assert s["spectra"][0]["real_s"] < 2 * 1.0 + 1.0


def test_a_wd_found_at_the_start_is_not_called_last_in_focus():
    hid = str(fake.state()["holder"].get("id") or "unknown")
    st, r = _run({"im": {"kind": "image", "setup": {"kv": 15}, "focus": {"mode": "none"},
                         "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}})
    store.write_json(store.path(runner.Run.MEMORY), {hid: {"wd_m": 0.0177, "how": "as found under the SEM"}})
    fake.set_state(operational_mode="LiveNavCam")
    q = r.question(["im"])
    assert "17.70 mm" in q and "last in focus" not in q and "a focus search if it is blurred" in q, q
    store.write_json(store.path(runner.Run.MEMORY), {hid: {"wd_m": 0.00923, "how": "focus auto"}})
    assert "9.23 mm (last in focus on this holder)" in r.question(["im"])


def test_fixed_wd_takes_the_setup_wd_and_needs_one():
    acq = {"size_px": [256, 256], "frames": 1, "hfw_um": 100}
    ok = api.validate({"im": {"kind": "image", "setup": {"kv": 15, "wd_mm": 9.23},
                              "focus": {"mode": "fixed_wd"}, "acquire": acq}})["im"]
    assert ok["ok"], ok
    bad = api.validate({"im": {"kind": "image", "setup": {"kv": 15}, "focus": {"mode": "fixed_wd"},
                               "acquire": acq}})["im"]
    assert not bad["ok"] and any("fixed_wd needs the WD" in e for e in bad["errors"]), bad
    st, r = _run({"im": {"kind": "image", "setup": {"kv": 15, "wd_mm": 9.23}, "focus": {"mode": "fixed_wd"},
                         "acquire": acq}})
    assert st["im"]["ok"] and st["im"]["focus"]["wd_mm"] == pytest.approx(9.23, abs=1e-3), st["im"]
    assert "WD 9.23 mm" in r._describe("im", {"kind": "image", "setup": {"wd_mm": 9.23},
                                               "focus": {"mode": "fixed_wd"}})
