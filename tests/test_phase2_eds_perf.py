"""Phase 2 audit tests: eds.lines_for caching, precomputed-basis fit_batch equivalence, SNIP background accuracy,
and two-stage _locate calibration accuracy."""
from __future__ import annotations

import numpy as np

from phenom_translator import eds


def _synth_spectrum(elements_counts: dict[str, float], *, kv: float = 15.0, offset_ev: float = -12.0,
                    ev_per_ch: float = 10.0, n_ch: int = 2048, mn_fwhm_ev: float = 130.0,
                    bg_level: float = 20.0, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    e = offset_ev + ev_per_ch * np.arange(n_ch)
    # Smooth continuum background (Bremsstrahlung-like)
    bg = np.where((e > 150.0) & (e < kv * 1000.0), bg_level * np.maximum(0.0, 1.0 - e / (kv * 1000.0)) ** 1.3, 0.0)
    y = bg.copy()
    for el, amp in elements_counts.items():
        for fam, d in eds.lines_for(el).items():
            if kv * 1000.0 / d["edge_ev"] < 1.05:
                continue
            ls = [(n, le, w) for n, le, w in d["lines"] if 200.0 <= le <= kv * 1000.0]
            if not ls:
                continue
            tot = sum(w for _, _, w in ls)
            for _, le, w in ls:
                s = float(eds.fwhm(le, mn_fwhm_ev)) / 2.3548
                y += amp * (w / tot) * np.exp(-0.5 * ((e - le) / s) ** 2) * ev_per_ch / (s * np.sqrt(2 * np.pi))
    counts = rng.poisson(np.maximum(y, 0.0)).astype(float)
    return {"counts": counts, "offset_ev": offset_ev, "ev_per_ch": ev_per_ch, "kv": kv,
            "live_s": 1.0, "real_s": 1.1, "mn_fwhm_ev": mn_fwhm_ev, "meta": {}}


def test_lines_for_is_cached():
    eds.lines_for.cache_clear()
    first = eds.lines_for("W")
    info1 = eds.lines_for.cache_info()
    assert info1.misses == 1 and info1.hits == 0
    second = eds.lines_for("W")
    info2 = eds.lines_for.cache_info()
    assert second is first and info2.hits == 1


def test_fit_batch_matches_per_point_fit_exactly():
    names = ["C", "O", "Fe", "W"]
    corr = {"offset_ev": 12.0, "gain": 1.0}
    cube = {
        (0, 0): _synth_spectrum({"W": 4000, "O": 600, "C": 300}, seed=1)["counts"],
        (1, 0): _synth_spectrum({"Fe": 3000, "O": 500}, seed=2)["counts"],
        (0, 1): _synth_spectrum({"C": 1500, "O": 400}, seed=3)["counts"],
        (1, 1): np.zeros(2048, dtype=float),
    }
    total_counts = sum(cube.values())
    total = {"counts": total_counts, "offset_ev": -12.0, "ev_per_ch": 10.0, "kv": 15.0,
             "live_s": 4.0, "real_s": 4.4, "mn_fwhm_ev": 130.0, "meta": {}}
    bg_sum = eds.background(total_counts, eds.energies(total), 130.0)

    got = eds.fit_batch(cube, total, names, bg_sum, corr=corr)

    # Compare against the original per-point eds.fit() loop
    n = len(cube)
    tot_sum = max(float(total_counts.sum()), 1.0)
    for key, c in cube.items():
        sp = dict(total, counts=c, live_s=total["live_s"] / n, real_s=total["real_s"] / n)
        scale = float(c.sum()) / tot_sum
        fr = eds.fit(sp, names, bg=bg_sum * scale, corr=corr)
        best = {}
        for fa in fr["families"]:
            best[fa["element"]] = max(best.get(fa["element"], 0.0), fa["net"])
        for el in names:
            assert got[el][key] == best.get(el, 0.0), (el, key, got[el][key], best.get(el, 0.0))


def test_background_snip_quantitative_accuracy():
    e = np.arange(2048, dtype=float) * 10.0
    true_bg = np.where((e > 200.0) & (e < 14000.0), 40.0 * np.maximum(0.0, 1.0 - e / 15000.0) ** 1.2, 0.0)
    # Add two clear Gaussian peaks at 1.74 keV (Si) and 6.40 keV (Fe)
    peaks = (3000.0 * np.exp(-0.5 * ((e - 1740.0) / 45.0) ** 2)
             + 2000.0 * np.exp(-0.5 * ((e - 6404.0) / 60.0) ** 2))
    y = true_bg + peaks
    bg = eds.background(y, e, mn_fwhm_ev=130.0)
    assert np.all(np.isfinite(bg)) and np.all(bg >= 0.0)
    # Away from peaks and edges, SNIP background should closely track the true continuum
    quiet = (e >= 2500.0) & (e <= 5500.0)
    assert float(np.max(np.abs(bg[quiet] - true_bg[quiet]))) < 2.0


def test_locate_two_stage_recovers_shifts_accurately():
    for shift in (-18.4, -12.0, 0.0, 23.7):
        spec = _synth_spectrum({"Cu": 15000, "Al": 12000}, kv=15.0, offset_ev=shift, bg_level=15.0, seed=42)
        cal = eds.calibrate(spec, ["Cu", "Al"])
        assert cal["ok"], cal
        # true = offset + gain * axis; since axis = true - shift (offset_ev = shift shifts e up by shift),
        # wait: energies(spec) = shift + 10*i, and peaks were placed at e == le, so true == axis -> offset ~ 0.
        # Shift the spectrum's reported offset_ev to simulate a miscalibrated axis:
        spec_mis = dict(spec, offset_ev=0.0)
        cal_mis = eds.calibrate(spec_mis, ["Cu", "Al"])
        assert cal_mis["ok"], cal_mis
        assert abs(cal_mis["offset_ev"] - shift) < 1.5, (shift, cal_mis["offset_ev"])
        assert abs(cal_mis["gain"] - 1.0) < 5e-4, cal_mis["gain"]
