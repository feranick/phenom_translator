"""2026.12.09.3: from V4 at the XL (2026-12-09, .2, the empty holder).
- the 2 x 2 montage at 700 µm fields still had 0 of 4 pairs measured: the overlaps matched (strength 14-16) but lay
  ~14 µm from the stage's read-back (the image ~2 % smaller than the stage's move, turned ~0.7°), past a flat 10 µm
  cap; the cap now grows with the step (10 µm + 4 %). On the XL's own tiles: 3 of 4 measured, 0.64 px residual;
- Ni L-l at 0.74 keV was left out of the fit (no L-l below Z 40); it is in the L family of Z 21-39 now."""
import math

import numpy as np

from phenom_translator import analysis, eds, runner_imaging


def test_the_shift_limit_grows_with_the_step():
    assert runner_imaging.shift_limit_um(560.0) == 10.0 + 0.04 * 560.0
    assert runner_imaging.shift_limit_um(50.0) == 12.0


def _xl_like_tiles(px):
    """2 x 2 tiles of 256 px cut from one texture where the stage said 204.8 px apart, but the image moved 2 %
    less and turned 0.7° (the XL's 700 µm fields, at a quarter of the pixels)."""
    from scipy import ndimage
    rng = np.random.default_rng(7)
    big = ndimage.gaussian_filter(rng.normal(0, 1, (700, 700)), 2.5)
    h = w = 256
    step = 204.8
    th = math.radians(-0.7)
    tiles, nominal = {}, {}
    for i in range(2):
        for j in range(2):
            x, y = 0.98 * step * i, 0.98 * step * j
            ax, ay = x * math.cos(th) - y * math.sin(th), x * math.sin(th) + y * math.cos(th)
            x0, y0 = 60 + int(round(ax)), 60 + int(round(ay))
            tiles[(i, j)] = big[y0:y0 + h, x0:x0 + w]
            nominal[(i, j)] = (i * step, j * step)
    return tiles, nominal, step * px


def test_overlaps_off_the_stage_by_the_xls_scale_and_turn_are_measured():
    px = 700.0 / 256
    tiles, nominal, step_um = _xl_like_tiles(px)
    old = analysis.stitch(tiles, nominal, (256, 256), max_shift_px=10.0 / px, tolerance_px=3.0)
    assert old["measured_pairs"] == 0                        # 2026.12.09.2: every pair set aside
    st = analysis.stitch(tiles, nominal, (256, 256), max_shift_px=runner_imaging.shift_limit_um(step_um) / px,
                         tolerance_px=3.0)
    assert st["measured_pairs"] == 4 and st["residual_px"] < 1.0, st["pairs"]


def test_ni_l_l_is_in_the_fit():
    ev = 10.0
    e = np.arange(1536) * ev
    fw = lambda x: float(eds.fwhm(x))                                    # noqa: E731
    g = lambda x0, a: a * ev / (fw(x0) / 2.355 * math.sqrt(2 * math.pi)) * np.exp(  # noqa: E731
        -0.5 * ((e - x0) / (fw(x0) / 2.355)) ** 2)
    y = 300.0 * np.exp(-e / 4000.0) + 20.0 + g(852, 60000) + g(869, 0.55 * 60000) + g(743, 0.22 * 60000) + \
        g(7478, 30000) + g(7478 - 17, 15000)
    spec = {"counts": np.random.default_rng(1).poisson(y).astype(float), "offset_ev": 0.0, "ev_per_ch": ev,
            "kv": 15.0, "live_s": 10.0, "mn_fwhm_ev": 130.0}
    f = eds.fit(spec, ["Ni"])
    near = (e > 700) & (e < 790)
    resid = (spec["counts"] - f["model"])[near]
    assert abs(resid.sum()) < 0.2 * 0.22 * 60000, resid.sum()
