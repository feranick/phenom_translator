"""phnt 2026.12.20.4: Audit Tier 2 speed & disk-churn fixes — single-pass rfft2 phase_corr & bincount separate,
panel disk-churn/refresh throttling, viewer legacy .msa cache, and monotonic in-process timers."""
from __future__ import annotations

import time
import warnings

import numpy as np
import pytest
from PIL import Image
from scipy import ndimage

from phenom_translator import analysis, api, config, eds, fake, panel, runner, store, viewer
from helpers import start_run


# ---- analysis.py: single-pass rfft2 phase_corr and bincount separate ------------------------------------------------
@pytest.mark.parametrize("shape,shift", [
    ((128, 160), (3.3, -5.6)),
    ((129, 161), (-4.75, 8.2)),
    ((128, 128), (0.0, 0.0)),
])
def test_phase_corr_single_pass_rfft_matches_subpixel_shift_without_warnings(shape, shift):
    rng = np.random.default_rng(17)
    a = ndimage.gaussian_filter(rng.normal(0.0, 1.0, shape), 2.0)
    b = ndimage.shift(a, shift, order=3, mode="wrap")
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        pc = analysis.phase_corr(a, b)
    assert pc["dy"] == pytest.approx(shift[0], abs=0.15)
    assert pc["dx"] == pytest.approx(shift[1], abs=0.15)
    assert pc["strength"] > 10.0


def test_phase_corr_handles_flat_images_cleanly():
    flat = np.full((64, 64), 42.0)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        pc = analysis.phase_corr(flat, flat)
    assert pc == {"dx": 0.0, "dy": 0.0, "strength": 0.0}


def test_separate_counts_areas_via_bincount_without_ndimage_sum(monkeypatch):
    def forbid_sum(*a, **k):
        raise AssertionError("separate() should count areas via np.bincount, not ndimage.sum(np.ones_like(...))")

    monkeypatch.setattr(ndimage, "sum", forbid_sum)
    yy, xx = np.mgrid[0:200, 0:300]
    two = ((xx - 100) ** 2 + (yy - 100) ** 2 <= 25 ** 2) | ((xx - 140) ** 2 + (yy - 100) ** 2 <= 25 ** 2)
    lab, n = analysis.separate(two, 10)
    assert n == 2
    counts = np.bincount(lab.ravel())
    assert counts[1] > 1500 and counts[2] > 1500


# ---- panel.py: rate-limited touch_alive and single-stat scandir latest_image ----------------------------------------
def test_local_view_rate_limits_touch_alive(monkeypatch):
    writes = []
    now = [0.5]                                  # low uptime (< ALIVE_EVERY_S) tests the None sentinel too
    monkeypatch.setattr(panel, "touch_alive", lambda: writes.append(now[0]))
    monkeypatch.setattr(panel.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(panel, "view", lambda reader: {"rows": [], "request": panel.request_view({})})

    loc = object.__new__(panel.Local)
    loc.reader = None
    loc.where = "this PC"
    loc._alive_at = None

    loc.view()                                   # first call always writes, even on freshly booted PC
    assert len(writes) == 1
    now[0] += 0.5
    loc.view()                                   # within ALIVE_EVERY_S: skipped
    assert len(writes) == 1
    now[0] += panel.ALIVE_EVERY_S
    loc.view()                                   # past ALIVE_EVERY_S: writes again
    assert len(writes) == 2


def test_latest_image_uses_scandir_and_picks_newest_png(tmp_path):
    cache = {}
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.PNG"
    Image.fromarray(np.full((32, 32), 64, np.uint8)).save(p1)
    Image.fromarray(np.full((32, 32), 192, np.uint8)).save(p2)
    (tmp_path / "ignore.txt").write_text("hi", encoding="utf-8")
    import os
    os.utime(p1, (1_700_000_000, 1_700_000_000))
    os.utime(p2, (1_700_000_010, 1_700_000_010))

    got = panel.latest_image({"folder": str(tmp_path)}, cache=cache)
    assert got and got["key"].startswith(f"{tmp_path.name}/b.PNG@") and got["png"]
    # Second call hits cache without error
    got2 = panel.latest_image({"folder": str(tmp_path)}, cache=cache)
    assert got2 == got


# ---- viewer.py: cached legacy .msa fallback -------------------------------------------------------------------------
def test_viewer_caches_legacy_msa_fallback_until_file_changes(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6)
    f, t, _ = start_run({"a": {"kind": "eds_point", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100},
                               "eds": {"live_s": 1}}})
    t.join(120)
    res = store.read_json(f / "results.json")
    s = res["studies"]["a"]["spectra"][0]
    (f / s["plot_file"]).unlink()                # force legacy .msa fallback

    viewer._msas.clear()
    viewer._pages.clear()
    reads = []
    orig_read = eds.read_msa

    def spy_read(path):
        reads.append(path)
        return orig_read(path)

    monkeypatch.setattr(eds, "read_msa", spy_read)
    d1 = viewer.collect()
    d2 = viewer.collect()
    assert len(reads) == 1
    assert d1["series"] == d2["series"] and d1["file"].endswith(s["files"]["msa"])

    # Touch the .msa with a new mtime -> cache invalidates and re-reads once
    msa = f / s["files"]["msa"]
    st = msa.stat()
    import os
    os.utime(msa, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    d3 = viewer.collect()
    assert len(reads) == 2 and d3["series"] == d1["series"]


# ---- monotonic in-process timers & _beam_changed_at None sentinel ---------------------------------------------------
def test_study_status_wait_uses_monotonic_not_wall_clock(monkeypatch):
    f = config.out_dir() / "run_20991231_000000_0002"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image"}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "running"})

    # Jump wall clock backwards every call; wait_s=0.3 must still exit promptly via monotonic()
    wall = [1_700_000_000.0]

    def backwards_wall():
        wall[0] -= 3600.0
        return wall[0]

    monkeypatch.setattr(api.time, "time", backwards_wall)
    t0 = time.monotonic()
    st = api.study_status(f.name, wait_s=0.3)
    elapsed = time.monotonic() - t0
    assert st["ok"] and st["final"] is False
    assert elapsed < 1.5 and 0.2 <= st["waited_s"] <= 0.6


def test_eds_count_unset_beam_changed_at_does_not_settle_on_low_monotonic(monkeypatch):
    """On a freshly booted Windows PC (time.monotonic() < 30 s), an unset _beam_changed_at must not trigger a 30 s sleep."""
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    f = config.out_dir() / "run_20991231_000000_0003"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "eds_point"}}})
    r = runner.Run(f)
    r.a = fake.FakeAdapter()
    r.BEAM_SETTLE_S = 30.0
    assert not hasattr(r, "_beam_changed_at")

    sleeps = []
    mono = [5.0]                                 # simulates 5 s uptime (< BEAM_SETTLE_S)
    monkeypatch.setattr(time, "monotonic", lambda: mono[0])
    real_sleep = time.sleep

    def fake_sleep(dt):
        sleeps.append(dt)
        mono[0] += dt
        if dt > 0.2:
            raise AssertionError(f"unexpected beam-settle sleep ({dt} s) when beam never changed")
        real_sleep(0.001)

    monkeypatch.setattr(time, "sleep", fake_sleep)
    sp = r.eds_count(live_s=0.1, repeats=1, method="phenom")
    assert sp["counts"].sum() > 0
