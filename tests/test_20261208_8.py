"""2026.12.08.8: libraries in place of phnt's own utilities (Pillow, tifffile, scipy, scikit-image, matplotlib,
psutil, filelock). The behaviour each replaced piece must keep."""
import io
import os

import numpy as np
import pytest
import tifffile

from phenom_translator import analysis, eds, fake, relief, render, runner


def test_png_and_tiff_round_trip_and_other_tiffs_read():
    rng = np.random.default_rng(1)
    g8 = rng.integers(0, 256, (37, 53), dtype=np.uint8)
    g16 = rng.integers(0, 65536, (20, 30), dtype=np.uint16)
    rgb = rng.integers(0, 256, (16, 24, 3), dtype=np.uint8)
    for a in (g8, rgb):
        assert np.array_equal(render.read_png(render.png_bytes(a)), a)
    assert render.read_png_size(render.png_bytes(g8)) == (53, 37)
    p = runner.config.out_dir() / "t.tiff"
    p.parent.mkdir(parents=True, exist_ok=True)
    for a in (g8, g16, rgb):
        render.tiff(p, a)
        assert np.array_equal(render.read_tiff(p.read_bytes()), a)
    buf = io.BytesIO()                       # compressed and tiled: refused by the old reader, read now
    tifffile.imwrite(buf, g16, compression="zlib", tile=(16, 16))
    assert np.array_equal(render.read_tiff(buf.getvalue()), g16)
    with pytest.raises(ValueError):
        render.read_tiff(b"not a tiff at all")
    with pytest.raises(ValueError):
        render.read_png(b"not a png")


def test_text_and_lines_draw():
    img = np.zeros((40, 200, 3), np.uint8)
    render.text(img, 2, 2, "10 µm [-0.3]", (255, 255, 255), 2)
    render.line(img, 0, 35, 199, 35, (255, 0, 0), 2)
    assert img[..., 0].sum() > img[..., 1].sum() > 0
    w, h = render.text_size("10 µm", 2)
    assert 30 < w < 80 and 10 < h < 30


def test_labels_and_regions_as_before():
    m = np.zeros((10, 12), bool)
    m[1:3, 1:4] = True          # component 1
    m[5:9, 6] = True            # component 2
    m[2, 10] = True             # component 3 (raster order of first pixels)
    lab, n = analysis.label(m)
    assert n == 3 and lab[1, 1] == 1 and lab[2, 10] == 2 and lab[5, 6] == 3
    r = {x["label"]: x for x in analysis.regions(lab, n)}
    assert r[1]["area_px"] == 6 and r[1]["bbox"] == [1, 1, 3, 2] and r[1]["cx"] == pytest.approx(2.0)
    assert r[2]["major_px"] == pytest.approx(4 * (1 / 12) ** 0.5)          # one pixel: a unit square's axes


def test_phase_correlation_finds_a_known_shift():
    from scipy import ndimage
    rng = np.random.default_rng(3)
    a = ndimage.gaussian_filter(rng.normal(0, 1, (128, 160)), 2)
    b = ndimage.shift(a, (3.3, -5.6), order=3, mode="wrap")
    pc = analysis.phase_corr(a, b)
    assert pc["dy"] == pytest.approx(3.3, abs=0.15) and pc["dx"] == pytest.approx(-5.6, abs=0.15)
    assert pc["strength"] > 10


def test_smoothing_and_resampling_keep_their_shapes():
    z = np.random.default_rng(4).normal(0, 1, (50, 70))
    assert relief.smooth(z, 3).shape == z.shape
    assert relief._resample(z, (101, 141)).shape == (101, 141)
    assert relief._resample(z, (101, 141))[0, 0] == pytest.approx(z[0, 0])


def test_the_fit_is_non_negative_and_finds_the_elements():
    sp = fake.eds_spectrum({"Mo": 0.6, "S": 0.4}, 15.0, 30, seed=3)
    r = eds.analyse(sp)
    n = eds.element_counts(r)
    assert {"Mo", "S"} <= set(n) and all(v >= 0 for v in n.values())
    img = eds.plot(sp, r, title="MoS2")
    assert img.shape == (520, 1200, 3) and img.dtype == np.uint8
    assert eds.map_panel({"C": np.ones((8, 8)), "O": np.eye(8)}, "maps").shape[2] == 3


def test_the_instrument_lock_is_exclusive_and_freed():
    assert runner.take_lock("run_a") is None
    held = runner.take_lock("run_b")
    assert held and held["request"] == "run_a" and held["pid"] == os.getpid()
    runner.release_lock("run_a")
    assert runner.lock_holder() is None
    assert runner.take_lock("run_b") is None
    runner.release_lock("run_b")


def test_process_liveness():
    assert runner.pid_alive(os.getpid())
    assert not runner.pid_alive(0) and not runner.pid_alive(-3)
    assert not runner.pid_alive(2 ** 22 + 12345)
