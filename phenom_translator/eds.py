"""eds.py — phnt's own EDS analysis, on numpy and scipy (case 1 of planning.md: raw spectra work on this XL without the
Spectroscopy license; Thermo's identify and quantify are refused, so phnt identifies the elements itself and gives an
approximate standardless composition, approx_composition below: not Thermo's calibrated quantification).

  LINES, lines_for(el)     the line table: K, L, M families with their main lines (eV) and relative weights
  fwhm(e, mn)              the detector's resolution at energy e (eV), from the Mn Ka FWHM
  background(y, ...)       SNIP background (iterative clipping, window following the resolution)
  peaks(spec, ...)         significant peaks: energy, area, significance
  identify(spec, ...)      elements from the peaks: each peak by the closest main line of an element whose other
                           lines agree (a heavier family that should be there must be), artefacts (sum, escape)
  fit(spec, elements)      net counts per element and family by a linear least-squares fit of Gaussian lines over
                           the background (non-negative), with their standard errors: overlaps (S K / Mo L / Pb M)
                           shared out by the other lines
  calibrate(spec, elems)   the energy axis' offset (and gain) from known lines: applied to phnt's peak positions,
                           never to the raw spectrum
  approx_composition(...)  an approximate weight and atomic % (standardless): family sensitivities, the absorption in
                           the sample (Philibert-Duncumb-Heinrich, mac_table.json), a light_elements calibration's
                           detector efficiency where one is kept; spectrum_composition(...) from a fit, pile-up off
  write_msa / read_msa     EMSA/MAS 1.0 files (what Spectroscopy.WriteMsaFile writes; phnt writes its own so that
                           summed repeats are files too)
  plot(spec, result)       a picture of the spectrum with its background, fit and labels (Pillow)
  plot_series / plot_meta  the same data for labt's plot page and the view window (2026.12.17.4): counts, background
                           and fit in keV, to the same energy as the picture; the peaks and elements as the page's meta

A spectrum is {"counts": array, "offset_ev": float, "ev_per_ch": float, "live_s", "real_s", "kv", "mn_fwhm_ev",
"meta": {...}}. Energies are in eV throughout.
"""
from __future__ import annotations

from functools import lru_cache
import math
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.optimize import nnls

# ---- the line table ---------------------------------------------------------------------------------------------
# symbol: (Z, Ka1, Kb1, La1, Lb1, Ma1) in eV (Bearden's values, rounded); None where the line is out of an SEM's
# reach or not of use. On the XL, PyPhenom's LineEnergy gives the same values (checked by L1 in TESTING.md).
_T = {
    "B": (5, 183, None, None, None, None), "C": (6, 277, None, None, None, None),
    "N": (7, 392, None, None, None, None), "O": (8, 525, None, None, None, None),
    "F": (9, 677, None, None, None, None), "Na": (11, 1041, 1071, None, None, None),
    "Mg": (12, 1254, 1302, None, None, None), "Al": (13, 1487, 1557, None, None, None),
    "Si": (14, 1740, 1836, None, None, None), "P": (15, 2014, 2139, None, None, None),
    "S": (16, 2308, 2464, None, None, None), "Cl": (17, 2622, 2816, None, None, None),
    "Ar": (18, 2957, 3190, None, None, None), "K": (19, 3314, 3590, None, None, None),
    "Ca": (20, 3692, 4013, 341, 345, None), "Sc": (21, 4091, 4461, 395, 400, None),
    "Ti": (22, 4511, 4932, 452, 458, None), "V": (23, 4952, 5427, 511, 519, None),
    "Cr": (24, 5415, 5947, 573, 583, None), "Mn": (25, 5899, 6490, 637, 649, None),
    "Fe": (26, 6404, 7058, 705, 719, None), "Co": (27, 6930, 7649, 776, 791, None),
    "Ni": (28, 7478, 8265, 852, 869, None), "Cu": (29, 8048, 8905, 930, 950, None),
    "Zn": (30, 8639, 9572, 1012, 1035, None), "Ga": (31, 9252, 10264, 1098, 1125, None),
    "Ge": (32, 9886, 10982, 1188, 1219, None), "As": (33, 10544, 11726, 1282, 1317, None),
    "Se": (34, 11222, 12496, 1379, 1419, None), "Br": (35, 11924, 13291, 1480, 1526, None),
    "Rb": (37, 13395, 14961, 1694, 1752, None), "Sr": (38, 14165, 15835, 1806, 1872, None),
    "Y": (39, 14958, 16738, 1922, 1996, None), "Zr": (40, 15775, 17668, 2042, 2124, None),
    "Nb": (41, 16615, 18623, 2166, 2257, None), "Mo": (42, 17479, 19608, 2293, 2395, None),
    "Ru": (44, 19279, 21657, 2558, 2683, None), "Rh": (45, 20216, 22724, 2696, 2834, None),
    "Pd": (46, 21177, 23819, 2838, 2990, None), "Ag": (47, 22163, 24942, 2984, 3151, None),
    "Cd": (48, 23174, 26096, 3133, 3316, None), "In": (49, 24210, 27276, 3287, 3487, None),
    "Sn": (50, 25271, 28486, 3444, 3663, None), "Sb": (51, 26359, 29726, 3605, 3843, None),
    "Te": (52, 27472, 30996, 3769, 4029, None), "I": (53, 28612, 32295, 3938, 4221, None),
    "Cs": (55, 30973, 34987, 4286, 4620, None), "Ba": (56, 32194, 36378, 4466, 4828, None),
    "La": (57, 33442, 37801, 4651, 5042, None), "Ce": (58, 34720, 39258, 4840, 5262, None),
    "Nd": (60, 37361, 42271, 5230, 5722, None), "Sm": (62, 40118, 45414, 5636, 6205, None),
    "Gd": (64, 42996, 48697, 6057, 6713, None), "Hf": (72, 55790, None, 7899, 9023, 1645),
    "Ta": (73, 57532, None, 8146, 9343, 1710), "W": (74, 59318, None, 8398, 9672, 1775),
    "Re": (75, 61140, None, 8652, 10010, 1842), "Os": (76, 63001, None, 8911, 10355, 1910),
    "Ir": (77, 64896, None, 9175, 10708, 1980), "Pt": (78, 66832, None, 9442, 11071, 2048),
    "Au": (79, 68804, None, 9713, 11443, 2123), "Hg": (80, 70819, None, 9989, 11823, 2195),
    "Tl": (81, 72872, None, 10268, 12213, 2271), "Pb": (82, 74969, None, 10551, 12614, 2346),
    "Bi": (83, 77108, None, 10839, 13024, 2423), "Th": (90, 93351, None, 12968, 16202, 2996),
    "U": (92, 98439, None, 13615, 17220, 3171),
}
SYMBOLS = tuple(_T)

# the heavier elements' weaker L and M lines (eV; Bearden): L-l, L-beta2, L-gamma1; M-zeta, M-gamma. At the XL
# (L0, tungsten, 2026-12-02) W M-zeta (1.38 keV) was taken for Se L and W L-beta2 (9.96 keV) for Ge K without them.
# Elements not listed get them from their La by ratios interpolated in Z.
_EXTRA = {
    "Mo": {"Ll": 2016, "Lb2": 2518, "Lg1": 2623}, "Pd": {"Ll": 2503, "Lb2": 3172, "Lg1": 3328},
    "Ag": {"Ll": 2634, "Lb2": 3348, "Lg1": 3520}, "Cd": {"Ll": 2767, "Lb2": 3528, "Lg1": 3717},
    "Sn": {"Ll": 3045, "Lb2": 3905, "Lg1": 4131}, "Ba": {"Ll": 3954, "Lb2": 5157, "Lg1": 5531},
    "Hf": {"Ll": 6960, "Lb2": 9347, "Lg1": 10515, "Mz": 1280}, "Ta": {"Ll": 7173, "Lb2": 9652, "Lg1": 10895,
                                                                      "Mz": 1330},
    # W M2-N4 (2.28 keV) sits under S Ka: the W crystal of L2 (2026-12-02) was given 'S' without it
    "W": {"Ll": 7387, "Lb2": 9962, "Lg1": 11286, "Mz": 1384, "Mg": 2035, "M2N4": 2281},
    "Pt": {"Ll": 8268, "Lb2": 11250, "Lg1": 12942, "Mz": 1602, "Mg": 2304},
    "Au": {"Ll": 8494, "Lb2": 11585, "Lg1": 13382, "Mz": 1660, "Mg": 2410},
    "Pb": {"Ll": 9185, "Lb2": 12623, "Lg1": 14765, "Mz": 1840, "Mg": 2654},
    "Bi": {"Ll": 9420, "Lb2": 12980, "Lg1": 15248, "Mz": 1900, "Mg": 2735},
}
_WEIGHT = {"Ll": 0.04, "Lb2": 0.2, "Lg1": 0.08, "Mz": 0.05, "Mg": 0.05, "M2N4": 0.01}
Z = {s: v[0] for s, v in _T.items()}

# elements an SEM sample usually holds: a small preference when two fit a peak equally
COMMON = {"C", "N", "O", "F", "Na", "Mg", "Al", "Si", "P", "S", "Cl", "K", "Ca", "Ti", "Cr", "Mn", "Fe", "Co",
          "Ni", "Cu", "Zn", "Zr", "Mo", "Ag", "Sn", "Ba", "W", "Pt", "Au", "Pb"}
# not proposed by the identification (a person may still name them): noble gases, rare in an SEM's samples
NOT_PROPOSED = {"Ar"}


def _interp_ratio(z, pts):
    zs, rs = zip(*pts)
    return float(np.interp(z, zs, rs))


@lru_cache(maxsize=None)
def lines_for(el: str) -> dict:
    """{family: {"lines": [(name, energy_eV, weight)], "edge_ev": ionisation energy}} for K, L, M."""
    z, ka, kb, la, lb, ma = _T[el]
    out = {}
    if ka:
        w = 0.0 if z < 13 else 0.01 * (z - 12) + 0.01 if z <= 20 else 0.12 + 0.0015 * (z - 21)
        # Ka2 below Ka1 by ~2.83e-5 Z^4 eV (Fe 13, Ni 17, Cu 20 eV), half as strong: the peak is their blend
        ls = [("Ka", float(ka), 1.0)] + ([("Ka2", float(ka) - 2.83e-5 * z ** 4, 0.5)] if z >= 13 else []) + \
            ([("Kb", float(kb), w * 1.5)] if kb and w > 0 else [])
        out["K"] = {"lines": ls, "edge_ev": float(kb) * 1.008 if kb else float(ka) * 1.03}
    if la:
        r = _interp_ratio(z, [(20, 1.0), (29, 1.003), (42, 1.099), (47, 1.123), (74, 1.215), (79, 1.227),
                              (82, 1.235), (92, 1.26)])
        ls = [("La", float(la), 1.0)] + ([("Lb", float(lb), 0.45 if z >= 40 else 0.55)] if lb and lb - la > 15
                                         else [])
        if 21 <= z < 40:
            # L-l (with L-eta beside it) of the first transition series, 0.872 x La (Bearden: Fe 615, Ni 743, Cu 811
            # eV): at the XL's NiP (2026-12-09) the fit left Ni L-l at 0.74 keV out (Ni is weighed by its L family).
            # 0.14 of La (2026.12.09.3) drew it at two thirds of its height: La and Lb make one peak, so L-l stands
            # ~0.15 of that peak, 0.22 of La (read off the XL's plots; refine with its .msa)
            ls.append(("Ll", float(la) * 0.872, 0.22))
        if z >= 40:
            # L-alpha2 below L-alpha1 (Bearden: Mo 3.4, Ag 6.1, Sn 8.6, Ba 15.4, Gd 32, Ta 58, W 62.8, Pt 80.6,
            # Au 85.3, Pb 102 eV), a tenth as strong: in the heavier elements it pulls the La peak's centre down
            # (L1 at the XL, 2026-12-02: W La read 5 eV low against W Lb and Lg1)
            d2 = _interp_ratio(z, [(42, 3.4), (47, 6.1), (50, 8.6), (56, 15.4), (64, 32.0), (73, 58.2), (74, 62.8),
                                   (78, 80.6), (79, 85.3), (82, 102.0), (92, 140.0)])
            ls.insert(1, ("La2", float(la) - d2, 0.11))
            ex = _EXTRA.get(el) or {
                "Ll": la * _interp_ratio(z, [(42, 0.879), (50, 0.884), (74, 0.880), (82, 0.871)]),
                "Lb2": la * _interp_ratio(z, [(42, 1.098), (50, 1.134), (74, 1.186), (82, 1.196)]),
                "Lg1": la * _interp_ratio(z, [(42, 1.144), (50, 1.199), (74, 1.344), (82, 1.399)])}
            ls += [(n, float(ex[n]), _WEIGHT[n]) for n in ("Ll", "Lb2", "Lg1") if n in ex]
        out["L"] = {"lines": ls, "edge_ev": float(la) * max(r, 1.005)}
    if ma:
        r = _interp_ratio(z, [(72, 1.02), (79, 1.04), (82, 1.06), (92, 1.12)])
        ex = _EXTRA.get(el) or {"Mz": ma * 0.78, "Mg": ma * 1.146}
        out["M"] = {"lines": [("Ma", float(ma), 1.0), ("Mb", float(ma) * 1.037, 0.6)] +
                    [(n, float(ex[n]), _WEIGHT[n]) for n in ("Mz", "Mg", "M2N4") if n in ex],
                    "edge_ev": float(ma) * r}
    return out


def fwhm(e_ev, mn_fwhm_ev: float = 130.0):
    """The SDD's resolution at e: FWHM^2 = FWHM(Mn Ka)^2 + 2.49 (e - 5894) eV^2 (Fano and the electronic noise),
    at least 40 eV."""
    return np.sqrt(np.maximum(mn_fwhm_ev ** 2 + 2.49 * (np.asarray(e_ev, dtype=float) - 5894.0), 1600.0))


def energies(spec: dict) -> np.ndarray:
    n = len(spec["counts"])
    return spec["offset_ev"] + spec["ev_per_ch"] * np.arange(n)


def _correct(e, corr):
    """An axis energy as a true one, with the calibration {offset_ev, gain} (true = offset + gain x axis)."""
    if not corr:
        return e
    return corr.get("offset_ev", 0.0) + corr.get("gain", 1.0) * e


def _uncorrect(e, corr):
    if not corr:
        return e
    return (e - corr.get("offset_ev", 0.0)) / corr.get("gain", 1.0)


# ---- signs of a charging sample ----------------------------------------------------------------------------------

CHARGING_MIN_COUNTS = 20000     # fewer: the continuum's end is not judged (too few counts near the beam energy)
CHARGING_END_FRACTION = 0.85    # the continuum ending below this share of the kV: the beam lands slower (sound
                                # samples 0.97-1.0, TESTING E4 d; charging films 0.24-0.56, Kapton 0.64, 2026-12-07/08)
CHARGING_RATE_SPREAD = 0.15     # the count rate between repeats varying more than this (and well beyond counting)
CHARGING_RATE_DRIFT = 0.10      # or its last repeat this far from its first (a steady fall), well beyond counting


def continuum_end_kev(spec: dict, kv: float) -> float | None:
    """The beam's landing energy from the continuum (the Duane-Hunt limit): Kramers' bremsstrahlung, counts x E, falls
    linearly to zero at the landing energy; fitted (weighted, the lines left out by clipping) over 0.45-1.0 of it and
    extrapolated to zero, iterated from the threshold estimate below. Unbiased whatever the counts (simulated: within
    0.1 keV from 28 000 to 360 000 counts, C or NiP, 5 and 15 kV). 2026-12-08: the threshold estimate alone read 4.0-4.4
    keV on sound carbon films with 27 000-100 000 counts (4.6-5.0 with 360 000): their continuum near the beam energy is
    a few counts a bin. None with too few counts; the threshold estimate when the fit cannot be made."""
    rough = _continuum_end_threshold(spec, kv)
    if rough is None:
        return None
    if rough < 1.5:     # below ~1.5 keV the fit range holds C/N/O/Cu L and the window's edge: the fit reads high
        return rough
    fit = _duane_hunt_fit(spec, kv, rough)
    return fit if fit is not None else rough


def _duane_hunt_fit(spec: dict, kv: float, rough: float, bin_kev: float = 0.1) -> float | None:
    c = np.asarray(spec["counts"], dtype=float)
    e = energies(spec) / 1000.0
    edges = np.arange(0.2, kv + 1.5 + bin_kev, bin_kev)
    y, _ = np.histogram(e, bins=edges, weights=c)
    m = (edges[:-1] + edges[1:]) / 2
    e0 = min(kv, rough + 0.3)
    for _ in range(8):
        sel = (m >= 0.45 * e0) & (m <= e0 + 0.2)
        if sel.sum() < 5 or y[sel].sum() < 200:
            return None
        Y, X = y[sel] * m[sel], m[sel]
        w = 1.0 / (y[sel] * m[sel] ** 2 + m[sel] ** 2)
        keep = np.ones(sel.sum(), bool)
        a = b = 0.0
        for _ in range(3):
            W = np.sqrt(w[keep])
            (a, b), *_ = np.linalg.lstsq(np.c_[X[keep], np.ones(keep.sum())] * W[:, None], Y[keep] * W, rcond=None)
            keep = (Y - (a * X + b)) * np.sqrt(w) < 3.0         # a characteristic line stands above: left out
            if keep.sum() < 5:
                return None
        if a >= 0:
            return None
        new = min(kv + 0.5, -b / a)
        if abs(new - e0) < 0.01:
            e0 = new
            break
        e0 = new
    return round(float(e0), 2)


def _continuum_end_threshold(spec: dict, kv: float, bin_kev: float = 0.2) -> float | None:
    """Where the spectrum's counts end, roughly: the highest 0.2 keV bin below the beam energy whose counts stand clear
    of what lies above the beam energy (pile-up and noise only). Reads low with few counts on a light matrix."""
    c = np.asarray(spec["counts"], dtype=float)
    if c.sum() < CHARGING_MIN_COUNTS:
        return None
    e = energies(spec) / 1000.0
    edges = np.arange(0.2, kv + 1.5 + bin_kev, bin_kev)
    sums, _ = np.histogram(e, bins=edges, weights=c)
    mid = (edges[:-1] + edges[1:]) / 2
    above = sums[(mid > kv + 0.3) & (mid < kv + 1.5)]
    # above the beam energy: nothing but pile-up; channels beyond the spectrum's own end count as none
    nb = float(above.mean()) if above.size and e.max() > kv + 0.5 else 0.0
    thr = nb + 3.0 * np.sqrt(nb + 1.0) + 3.0
    ok = np.nonzero((mid < kv) & (sums > thr))[0]
    return round(float(mid[ok[-1]] + bin_kev / 2), 2) if ok.size else None


_UNSET = object()


def charging_signs(spec: dict, kv: float, stability: dict | None = None, end_kev=_UNSET) -> dict | None:
    """The two signs of a charging sample seen at the XL (2026-12-07, carbon films on glass, 5 kV, high vacuum: the
    images white or streaked): the continuum ending far below the beam energy (there ~1.2 keV at 5 kV: the charge
    slows the beam, so lines above that energy are not excited and light-element ratios are wrong), and the count
    rate falling between repeats far beyond counting statistics (there 51 500 -> 9 000 cps). None when neither."""
    signs, out = [], {}
    end = continuum_end_kev(spec, kv) if end_kev is _UNSET else end_kev
    if end is not None:
        out["continuum_end_kev"] = end
        if end < CHARGING_END_FRACTION * kv:
            signs.append(f"the spectrum ends near {end:g} keV at {kv:g} kV (the beam lands at ~{end:g} kV)")
    st = stability or {}
    cps = st.get("cps") or []
    if len(cps) > 1:
        mean = float(np.mean(cps))
        spread = float(st.get("spread_cps") or np.std(cps))
        noise = 5.0 * float(st.get("poisson_cps") or 0.0)
        drift = abs(cps[-1] - cps[0])
        # spread, or a steady fall (E3 at the XL, 2026-12-07: 71 000 -> 57 000 cps, -19 %, spread only 8 %)
        if mean > 0 and ((spread > CHARGING_RATE_SPREAD * mean and spread > noise)
                         or (drift > CHARGING_RATE_DRIFT * cps[0] and drift > noise)):
            signs.append(f"the count rate changed between repeats ({' -> '.join(f'{c:.0f}' for c in cps)} cps; "
                         f"counting allows ±{float(st.get('poisson_cps') or 0):.0f})")
    if not signs:
        return None
    out["signs"] = signs
    out["warning"] = ("probably charging: " + "; ".join(signs) + ". Lines above the landing energy are not excited "
                      "and the ratios between elements are not reliable: ground the sample (carbon or copper tape to "
                      "the holder), coat it, or use charge reduction")
    return out


# ---- pile-up ------------------------------------------------------------------------------------------------------

# Two photons within the pulse processor's resolving time count as one at the sum of their energies. On this XL,
# from the 7 Dec pilot (carbon film, 5 kV, field spectra): O/C 0.0417 at 1 334 cps of C Ka, 0.1170 at 30 269 cps,
# N/C unchanged; O_seen/C = x + tau x C  ->  tau = 2.6 us, x = 0.038. The C+C sum (0.554 keV) lands on O Ka (0.525).
PILEUP_TAU_S = 2.6e-6
PILEUP_SHARE_WARN = 0.10        # a sum peak this big a share of another element's line: said in the result


def main_line_ev(el: str, fam: str) -> float | None:
    d = lines_for(el).get(fam)
    if not d or not d["lines"]:
        return None
    return float(max(d["lines"], key=lambda l: l[2])[1])


def pileup(families, total_cps=None, tau_s=PILEUP_TAU_S):
    """The sum peaks of the two strongest lines (A+A, A+B, B+B): the rate each is expected at (tau x rA x rB, twice
    for A+B) and, where it falls within a FWHM of another detected line, the share of that line's net rate it may
    be. A sum peak on no line shows as an unidentified peak. With total_cps: the total rate under which the largest
    share would be 5 % (shares go with the beam current, as every rate does)."""
    det = sorted((f for f in families if f.get("detected") and (f.get("cps") or 0) > 0 and
                  main_line_ev(f["element"], f["family"])), key=lambda f: -f["cps"])
    top, out = det[:2], []
    for i, a in enumerate(top):
        for b in top[i:]:
            ea, eb = main_line_ev(a["element"], a["family"]), main_line_ev(b["element"], b["family"])
            es = ea + eb
            rate = tau_s * a["cps"] * b["cps"] * (1.0 if a is b else 2.0)
            row = {"sum": f"{a['element']} {a['family']} + {b['element']} {b['family']}", "at_kev": round(es / 1000, 3),
                   "est_cps": round(rate, 1)}
            on = [f for f in det if f is not a and f is not b and
                  abs(main_line_ev(f["element"], f["family"]) - es) <= float(fwhm(es))]
            if on:
                f = min(on, key=lambda f: abs(main_line_ev(f["element"], f["family"]) - es))
                row.update(on=f"{f['element']} {f['family']}", share=round(rate / f["cps"], 3))
            out.append(row)
    shares = [r["share"] for r in out if r.get("share")]
    res = {"tau_us": round(tau_s * 1e6, 2), "sums": out}
    if shares and total_cps:
        res["total_cps_for_5pct"] = round(float(total_cps) * 0.05 / max(shares))
    return res


# ---- background and peaks ---------------------------------------------------------------------------------------

def _smooth(y, k=3):
    if k <= 1:
        return y
    return ndimage.uniform_filter1d(np.asarray(y, dtype=float), k, mode="nearest")


def background(y, e, mn_fwhm_ev: float = 130.0, width: float = 1.5) -> np.ndarray:
    """SNIP: the spectrum, in a log-log-sqrt scale, clipped again and again to the mean of its neighbours p channels
    away, p growing to `width` x the resolution at each channel; back to counts."""
    y = np.asarray(y, dtype=float)
    disp = float(e[1] - e[0]) if len(e) > 1 else 10.0
    v = np.log(np.log(np.sqrt(_smooth(y, 7) + 1.0) + 1.0) + 1.0)
    m = np.maximum(1, np.round(width * fwhm(e, mn_fwhm_ev) / disp)).astype(int)
    n = len(v)
    for p in range(1, int(m.max()) + 1):
        mid = v[p:n - p]
        mask = m[p:n - p] >= p
        if not mask.any():
            continue
        avg = 0.5 * (v[:n - 2 * p] + v[2 * p:])
        v[p:n - p] = np.where(mask, np.minimum(mid, avg), mid)
    bg = np.maximum((np.exp(np.exp(v) - 1.0) - 1.0) ** 2 - 1.0, 0.0)
    # SNIP clips to the noise's valleys: lifted by the running median of what is left (over +-2 FWHM, where peaks
    # take less than half the window)
    r = y - bg
    # only channels outside peaks count (a large peak's own counts lifted the background under it: W M, L0)
    quiet = r < 3.0 * np.sqrt(bg + 1.0)
    half = np.maximum(2, np.round(2.0 * fwhm(e, mn_fwhm_ev) / disp)).astype(int)
    grid = np.arange(0, n, 4)
    if grid.size:
        H = int(half[grid].max())
        r_quiet = np.where(quiet, r, np.nan)
        pad = np.pad(r_quiet, H, mode="constant", constant_values=np.nan)
        W = np.lib.stride_tricks.sliding_window_view(pad, 2 * H + 1)[grid]
        offs = np.abs(np.arange(-H, H + 1))
        win = np.where(offs[None, :] <= half[grid][:, None], W, np.nan)
        s = np.sort(win, axis=1)
        cnt = np.isfinite(s).sum(axis=1)
        med = np.zeros(grid.size, dtype=float)
        ok = cnt >= 3
        if np.any(ok):
            rows = np.flatnonzero(ok)
            c = cnt[ok]
            med[ok] = 0.5 * (s[rows, (c - 1) // 2] + s[rows, c // 2])
    else:
        med = np.zeros(0, dtype=float)
    # the lift is the noise's bias, a fraction of its spread: capped there so that crowded peaks (L lines of the
    # transition metals) do not lift the background into themselves
    return bg + np.clip(np.interp(np.arange(n), grid, med), 0.0, 1.5 * np.sqrt(bg + 1.0)) if grid.size else bg


def peaks(spec: dict, bg=None, z_min: float = 6.0, e_min: float = 200.0, corr=None) -> list:
    """Significant peaks: [{energy_ev (corrected), area (net counts), z (net over the counts' noise), fwhm_ev}],
    the largest first. A peak is a local maximum of the net counts summed over +-0.6 FWHM."""
    y = np.asarray(spec["counts"], dtype=float)
    e = energies(spec)
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    if bg is None:
        bg = background(y, e, mn)
    net = y - bg
    disp = float(spec["ev_per_ch"])
    # not in the last 1.5 keV under the beam's energy, where the background falls to nothing and its fit leaves
    # bumps (L4 at the XL, 2026-12-02: 'unidentified 14.0 keV' at 15 kV); no line is excited usefully there
    e_max = min(float(e[-1]), float(spec.get("kv") or 30.0) * 1000.0 - 1500.0)
    half = np.maximum(1, np.round(0.6 * fwhm(e, mn) / disp)).astype(int)
    cn, cy = np.concatenate([[0.0], np.cumsum(net)]), np.concatenate([[0.0], np.cumsum(y)])
    n = len(y)
    if n < 3:
        return []
    lo, hi = np.clip(np.arange(n) - half, 0, n), np.clip(np.arange(n) + half + 1, 0, n)
    S = cn[hi] - cn[lo]
    N = cy[hi] - cy[lo]
    zz = S / np.sqrt(N + 1.0)
    cand = (e >= e_min) & (e <= e_max) & (zz >= z_min)
    cand[0] = False
    cand[-1] = False
    cand[1:-1] &= (S[1:-1] >= S[:-2]) & (S[1:-1] >= S[2:])
    out = []
    for i in np.flatnonzero(cand):
        i = int(i)
        h = int(half[i])
        a, b = max(0, i - h), min(n, i + h + 1)
        if S[i] < S[a:b].max():
            continue
        # the centre: the net counts' centroid over +-0.5 FWHM, twice
        c = float(e[i])
        for _ in range(2):
            w = 0.5 * float(fwhm(c, mn))
            if disp > 0:
                lo_i = int(np.searchsorted(e, c - w, side="left"))
                hi_i = int(np.searchsorted(e, c + w, side="right"))
                e_sl, net_sl = e[lo_i:hi_i], net[lo_i:hi_i]
            else:
                sel = (e >= c - w) & (e <= c + w)
                e_sl, net_sl = e[sel], net[sel]
            wt = np.clip(net_sl, 0.0, None)
            ws = float(wt.sum())
            if ws > 0:
                c = float(np.dot(e_sl, wt) / ws)
        f = float(fwhm(c, mn))
        if disp > 0:
            lo_a = int(np.searchsorted(e, c - 1.2 * f, side="left"))
            hi_a = int(np.searchsorted(e, c + 1.2 * f, side="right"))
            area = float(net[lo_a:hi_a].sum())
        else:
            area = float(net[(e >= c - 1.2 * f) & (e <= c + 1.2 * f)].sum())
        if area <= 0:
            continue
        out.append({"energy_ev": round(float(_correct(c, corr)), 1), "area": round(area, 1),
                    "z": round(float(zz[i]), 1), "fwhm_ev": round(f, 1)})
    # one peak per resolution element
    out.sort(key=lambda p: -p["area"])
    kept = []
    for p in out:
        if all(abs(p["energy_ev"] - q["energy_ev"]) > 0.5 * q["fwhm_ev"] for q in kept):
            kept.append(p)
    return kept


# ---- identification -------------------------------------------------------------------------------------------------

def _tol(e, mn):
    return max(30.0, 0.3 * float(fwhm(e, mn)))


def _excited(edge_ev, kv):
    return kv * 1000.0 / edge_ev if edge_ev else 0.0


def _heavier_missing(el: str, fam: str, kv: float, e_top: float, mn: float, near) -> str | None:
    """Why el cannot be identified by its family fam: a heavier family (K before L before M) excited (overvoltage
    >= 1.5) inside the spectrum whose main line has no peak (near(energy, tol) -> the peaks there); or None."""
    fams = lines_for(el)
    order = ["K", "L", "M"]
    for hf in order[:order.index(fam)]:
        if hf in fams:
            hd = fams[hf]
            le = hd["lines"][0][1]
            if le < e_top * 0.98 and _excited(hd["edge_ev"], kv) >= 1.5 and not near(le, _tol(le, mn)):
                return f"{el} {hf} ({le / 1000:.2f} keV) missing"
    return None


def _confirmable(el: str, fam: str, kv: float, e_top: float) -> bool:
    """A heavier family of el (K before L before M) excited (overvoltage >= 1.5) with its main line inside the
    spectrum: there to confirm (or rule out) el's fam line."""
    fams = lines_for(el)
    order = ["K", "L", "M"]
    for hf in order[:order.index(fam)]:
        hd = fams.get(hf)
        if hd and hd["lines"][0][1] < e_top * 0.98 and _excited(hd["edge_ev"], kv) >= 1.5:
            return True
    return False


def _is_sum(p, big, mn, share):
    """p at the energy of two of the large peaks big added (a pile-up), and under share of the smaller one's area.
    A sum peak is broader than a line there, and a large peak's centroid may blend two lines (W Ma and Mb)."""
    e = p["energy_ev"]
    tol = max(_tol(e, mn), 0.5 * float(fwhm(e, mn)))
    return any(abs(a["energy_ev"] + b["energy_ev"] - e) <= tol and p["area"] < share * min(a["area"], b["area"])
               for a in big for b in big if a is not p and b is not p)


def identify(spec: dict, found: list | None = None, corr=None, z_min: float = 6.0) -> dict:
    """Elements from the peaks. The largest peak not yet explained is matched to the main line (Ka, La, Ma) of each
    element within the tolerance (30 eV or 0.3 FWHM); an element is kept only if its other families agree: when a
    peak is an element's L (or M) line and its K (or L) family is excited (overvoltage >= 1.5) inside the spectrum,
    that family's main line must be there too. The best by closeness (and a small preference for common elements)
    is taken, the others listed as alternatives; every peak near any line of the element is then explained. Peaks
    left: a sum peak (two large peaks' energies added) or a Si escape peak (a large peak's energy less 1.74 keV), or
    unidentified."""
    kv = float(spec.get("kv") or 15.0)
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    e_top = min(float(energies(spec)[-1]), kv * 1000.0)
    pk = found if found is not None else peaks(spec, corr=corr, z_min=z_min)
    # below 0.5 keV the background bends with the detector window's absorption: only clear peaks there
    pk = [p for p in pk if p["energy_ev"] >= 500.0 or p["z"] >= 2 * z_min]
    explained = [None] * len(pk)
    big = pk[:4]

    def near(e, tol):
        return [i for i, p in enumerate(pk) if abs(p["energy_ev"] - e) <= tol]

    def sum_of_big(p, share):
        return _is_sum(p, big, mn, share)

    chosen, notes = [], []
    for i, p in enumerate(pk):
        if explained[i] is not None:
            continue
        e = p["energy_ev"]
        tol = _tol(e, mn)
        options = []
        for el in SYMBOLS:
            if el in NOT_PROPOSED or el in [c["element"] for c in chosen]:
                continue
            fams = lines_for(el)
            for fam, d in fams.items():
                main = d["lines"][0]
                # where the main line's peak sits: blended with the family's lines within 1 FWHM, by weight (W Ma
                # with Mb reads ~1.80 keV, nearer Sr La than W Ma: L6 at the XL, 2026-12-02, weak W M named Sr)
                fm = float(fwhm(main[1], mn))
                bl = [(x, w) for _, x, w in d["lines"] if abs(x - main[1]) <= fm]
                ref = sum(x * w for x, w in bl) / sum(w for _, w in bl)
                if min(abs(main[1] - e), abs(ref - e)) > tol or _excited(d["edge_ev"], kv) < 1.05:
                    continue
                # a heavier family excited inside the spectrum must show its main line
                why = _heavier_missing(el, fam, kv, e_top, mn, near)
                ok = why is None
                if not ok:
                    notes.append(f"{e / 1000:.3f} keV is not {el} {main[0]}: {why}")
                    continue
                # another line of the family, resolved from the main one (Ka2 and Mb are not: they blend), seen
                # (another peak than this one, outside the blend: Rb Lb 'confirmed' Rb on the Si peak itself)
                confirm = sum(1 for nm, le, w in d["lines"][1:] if w >= 0.3 and le < e_top and
                              abs(le - main[1]) > fm and [j for j in near(le, _tol(le, mn)) if j != i])
                score = -min(abs(main[1] - e), abs(ref - e)) / tol + (0.3 if el in COMMON else 0.0) + 0.3 * confirm
                unconf = fam != "K" and not confirm and not _confirmable(el, fam, kv, e_top)
                options.append((score, el, fam, main, confirm, unconf))
        if not options:
            continue
        # a small peak where two large ones add up, with no other line of its element to confirm it, is their sum
        # (L2, 2026-12-02: W Ma + W Mb at 3.61 keV on a W crystal, 28 % dead time, was named Sb La)
        if sum_of_big(p, 0.02) and not any(o[4] for o in options):
            explained[i] = "sum peak"
            continue
        options.sort(key=lambda o: -o[0])
        # an L or M line that nothing can confirm (its heavier family not excited inside the spectrum, no other line
        # of it seen) gives way to C, N or O K about as close: they are in nearly every sample (at the XL, 2026-12-07,
        # 5 kV on NiP: O Ka named V La, 14 eV apart; at 15 kV, V K excited and missing, it was O). Not to any K line:
        # Fe L at 5 kV is not F K
        if options[0][5]:
            light = [o for o in options if o[1] in ("C", "N", "O") and o[2] == "K" and o[0] > options[0][0] - 0.35]
            # ... and an uncommon element's unconfirmed L or M line to a common element's K line within the
            # alternatives' reach (2026-12-08, samples 3 and 4 at 5 kV: 4 cps at 1.72 keV named Rb La, 46 eV from Si
            # Ka; the film lay on glass). Fe L (Fe is common) still stays Fe L
            if not light and options[0][1] not in COMMON:
                light = [o for o in options if o[1] in COMMON and o[2] == "K" and o[0] > options[0][0] - 0.6]
            if light:
                options.remove(light[0])
                options.insert(0, light[0])
        score, el, fam, main = options[0][:4]
        alts = [f"{o[1]} {o[3][0]}" for o in options[1:] if o[0] > score - 0.6]
        chosen.append({"element": el, "family": fam, "line": main[0], "line_ev": main[1], "peak_ev": e,
                       "alternatives": alts})
        for fam2, d in lines_for(el).items():
            for nm, le, w in d["lines"]:
                # a weak line (weight <= 0.1) out by up to half a FWHM is still that line: its weight and place are
                # the least sure (L6: W Mz read as Se L)
                tl = max(_tol(le, mn), 0.5 * float(fwhm(le, mn))) if w <= 0.1 else _tol(le, mn)
                for j in near(le, tl):
                    if explained[j] is None:
                        explained[j] = f"{el} {nm}"
    # artefacts: sums of the large peaks, Si escape peaks
    for i, p in enumerate(pk):
        if explained[i] is not None:
            continue
        e, tol = p["energy_ev"], _tol(p["energy_ev"], mn)
        if sum_of_big(p, 0.05):
            explained[i] = "sum peak"
        for a in big:
            if a["energy_ev"] > 1900 and abs(a["energy_ev"] - 1740 - e) <= tol and p["area"] < 0.03 * a["area"]:
                explained[i] = "Si escape"
    for i, p in enumerate(pk):
        p["is"] = explained[i] or "unidentified"
    return {"elements": chosen, "peaks": pk, "notes": notes[:20]}


# ---- fit ------------------------------------------------------------------------------------------------------------

def _families(elements, kv, e_lo, e_hi):
    """[(element, family, [(name, energy, weight)])] of the families excited and inside [e_lo, e_hi]."""
    out = []
    for el in elements:
        for fam, d in lines_for(el).items():
            ls = [(n, e, w) for n, e, w in d["lines"] if e_lo <= e <= e_hi]
            if ls and _excited(d["edge_ev"], kv) >= 1.05 and ls[0][0] == d["lines"][0][0]:
                out.append((el, fam, ls))
    return out


def _basis(e: np.ndarray, ev_per_ch: float, kv: float, mn: float, elements, corr, e_min: float,
           col_cache: dict | None = None):
    """Precompute (families, channel_mask, basis_matrix) for Gaussian family least squares."""
    e_hi = min(float(e[-1]), kv * 1000.0)
    sel = (e >= e_min) & (e <= e_hi)
    fams = _families(elements, kv, float(_correct(e_min, corr)), float(_correct(e_hi, corr)))
    cols = []
    inv_sqrt2pi = 1.0 / math.sqrt(2.0 * math.pi)
    for el, fam, ls in fams:
        ckey = (el, fam)
        g = col_cache.get(ckey) if col_cache is not None else None
        if g is None:
            g = np.zeros_like(e)
            tot = sum(w for _, _, w in ls)
            for _, le, w in ls:
                ea = _uncorrect(le, corr)
                s = float(fwhm(le, mn)) / 2.3548
                m = np.abs(e - ea) <= 10.0 * s          # skip far tails (exp(-50) ~ 2e-22, avoids subnormals)
                if np.any(m):
                    g[m] += (w / tot) * np.exp(-0.5 * ((e[m] - ea) / s) ** 2) * (ev_per_ch * inv_sqrt2pi / s)
            if col_cache is not None:
                col_cache[ckey] = g
        cols.append(g)
    cols_T = np.column_stack(cols) if cols else None
    return fams, sel, cols_T


def _nnls_from_gram(H: np.ndarray, g: np.ndarray, A_b) -> np.ndarray:
    """Solve min_{x>=0} ||Ax - b||^2 via K x K normal equations H = A^T A, g = A^T b.
    Uses Cholesky H = L L^T for both the KKT-exact unconstrained fast path (when x >= 0) and K x K nnls(L^T, L^-1 g),
    falling back to full nnls(A, b) whenever H is singular or poorly conditioned."""
    k = H.shape[0]
    if k == 0:
        return np.zeros(0, dtype=float)
    try:
        L = np.linalg.cholesky(H)
        diag = np.diag(L)
        dmax = float(diag.max())
        if dmax > 0.0 and float(diag.min()) > 1e-6 * dmax:
            c = np.linalg.solve(L, g)
            x = np.linalg.solve(L.T, c)
            if np.all(x >= 0.0) and np.all(np.isfinite(x)):
                return x
            coef, _ = nnls(L.T, c, maxiter=50 * max(k, 1))
            return coef
    except np.linalg.LinAlgError:
        pass
    A, b = A_b() if callable(A_b) else A_b
    coef, _ = nnls(A, b, maxiter=50 * max(k, 1))
    return coef


def _nnls_active(G: np.ndarray, t: np.ndarray, wts: np.ndarray, *, need_cov: bool = True):
    """Weighted non-negative linear least squares (scipy.optimize.nnls, Lawson-Hanson: the exact solution; until
    2026.12.08.7 negative families were dropped and the rest refitted). The covariance is the unconstrained one of
    the families left above zero."""
    ncols = G.shape[1]
    A = G * wts[:, None]
    b = t * wts
    H = np.dot(A.T, A)                                  # np.dot avoids Apple Silicon Accelerate matmul FPU flags
    g = np.dot(A.T, b)
    coef = _nnls_from_gram(H, g, (A, b))
    active = [k for k in range(ncols) if coef[k] > 0]
    cov = None
    if need_cov and active:
        try:
            cov = np.linalg.inv(H[np.ix_(active, active)])
        except np.linalg.LinAlgError:
            cov = None
    return coef, active, cov


def fit(spec: dict, elements, bg=None, corr=None, e_min: float = 200.0, _col_cache: dict | None = None) -> dict:
    """Net counts per element family (the area of its lines together) by least squares on the spectrum less its
    background, weighted by 1/counts, with each family's lines Gaussian at their energies (the axis read through the
    calibration) and the detector's widths; families going negative are dropped and the fit made again. Returns
    {"families": [{element, family, line, net, sigma, cps, detected}], "model": array, "chi2_per_ch": float}."""
    y = np.asarray(spec["counts"], dtype=float)
    e = energies(spec)
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    kv = float(spec.get("kv") or 15.0)
    if bg is None:
        bg = background(y, e, mn)
    fams, sel, cols_T = _basis(e, float(spec["ev_per_ch"]), kv, mn, elements, corr, e_min, col_cache=_col_cache)
    live = float(spec.get("live_s") or 1.0)
    res = {"families": [], "model": bg.copy(), "chi2_per_ch": None}
    if cols_T is None:
        return res
    G = cols_T[sel]
    t = (y - bg)[sel]
    wts = 1.0 / np.sqrt(np.maximum(y[sel], 1.0))
    active_ch = G.max(axis=1) > 1e-12
    if np.any(active_ch):
        coef, active, cov = _nnls_active(G[active_ch], t[active_ch], wts[active_ch], need_cov=True)
    else:
        coef, active, cov = np.zeros(G.shape[1], dtype=float), [], None
    model = bg + np.dot(cols_T, coef)                   # np.dot avoids Apple Silicon Accelerate matmul FPU flags
    r = ((y - model)[sel] * wts) ** 2
    res["model"] = model
    res["chi2_per_ch"] = round(float(r.mean()), 3)
    for k, (el, fam, ls) in enumerate(fams):
        sig = math.sqrt(cov[active.index(k), active.index(k)]) if cov is not None and k in active else None
        net = float(coef[k])
        res["families"].append({"element": el, "family": fam, "line": ls[0][0], "line_ev": ls[0][1],
                                "net": round(net, 1), "sigma": round(sig, 1) if sig is not None else None,
                                "cps": round(net / live, 2),
                                "detected": bool(sig is not None and net > 3.0 * sig)})
    return res


def fit_batch(cube: dict, total: dict, elements, bg_sum, corr=None, e_min: float = 200.0) -> dict:
    """Fit many grid/montage point spectra sharing the same energy axis, kV, and element list: builds the Gaussian
    basis once, forms K x K normal equations in batched BLAS calls, takes the KKT-exact unconstrained fast path
    whenever all coefficients are >= 0, and solves K x K Cholesky-reduced NNLS otherwise. Returns
    {element: {key: max_family_net}}."""
    names = list(elements)
    out = {el: {} for el in names}
    if not cube or not names:
        return out
    e = energies(total)
    mn = float(total.get("mn_fwhm_ev") or 130.0)
    kv = float(total.get("kv") or 15.0)
    fams, sel, cols_T = _basis(e, float(total["ev_per_ch"]), kv, mn, names, corr, e_min)
    if cols_T is None:
        for key in cube:
            for el in names:
                out[el][key] = 0.0
        return out
    G = cols_T[sel]
    active_ch = G.max(axis=1) > 1e-12
    sel_idx = np.flatnonzero(sel)[active_ch]
    if sel_idx.size == 0:
        for key in cube:
            for el in names:
                out[el][key] = 0.0
        return out
    G = np.ascontiguousarray(G[active_ch], dtype=float)
    m_ch, n_fam = G.shape
    G_pairs = np.ascontiguousarray((G[:, :, None] * G[:, None, :]).reshape(m_ch, n_fam * n_fam))
    bg_sel = np.asarray(bg_sum, dtype=float)[sel_idx]
    tot_counts = max(float(np.asarray(total["counts"], dtype=float).sum()), 1.0)
    fam_els = [el for el, _, _ in fams]
    keys = list(cube.keys())
    chunk = 256
    for start in range(0, len(keys), chunk):
        ckeys = keys[start:start + chunk]
        B = len(ckeys)
        Y = np.empty((B, m_ch), dtype=float)
        scales = np.empty(B, dtype=float)
        for r, key in enumerate(ckeys):
            y = np.asarray(cube[key], dtype=float)
            Y[r] = y[sel_idx]
            scales[r] = float(y.sum()) / tot_counts
        W2 = 1.0 / np.maximum(Y, 1.0)
        T = Y - scales[:, None] * bg_sel[None, :]
        # np.dot avoids Apple Silicon Accelerate matmul FPU flags
        H_all = np.dot(W2, G_pairs).reshape(B, n_fam, n_fam)
        g_all = np.dot(T * W2, G)
        try:
            L_all = np.linalg.cholesky(H_all)
            diag_all = np.diagonal(L_all, axis1=1, axis2=2)
            dmax_all = diag_all.max(axis=1)
            well_cond = (dmax_all > 0.0) & (diag_all.min(axis=1) > 1e-6 * dmax_all)
            c_all = np.linalg.solve(L_all, g_all[..., None])[..., 0]
            x_all = np.linalg.solve(np.swapaxes(L_all, 1, 2), c_all[..., None])[..., 0]
        except np.linalg.LinAlgError:
            L_all = c_all = x_all = None
            well_cond = np.zeros(B, dtype=bool)
        for r, key in enumerate(ckeys):
            if well_cond[r]:
                xr = x_all[r]
                if np.all(xr >= 0.0) and np.all(np.isfinite(xr)):
                    coef = xr
                else:
                    coef, _ = nnls(L_all[r].T, c_all[r], maxiter=50 * max(n_fam, 1))
            else:
                w = np.sqrt(W2[r])
                coef = _nnls_from_gram(H_all[r], g_all[r], (G * w[:, None], T[r] * w))
            best: dict[str, float] = {}
            for el, val in zip(fam_els, coef):
                v = round(float(val), 1)
                if v > best.get(el, 0.0):
                    best[el] = v
            for el in names:
                out[el][key] = best.get(el, 0.0)
    return out


def axis_offset_seen(idn: dict, z_min: float = 20.0) -> float | None:
    """How far the identified main lines sit from the table (eV, the median, strong peaks only): the axis' own
    offset when no calibration is kept (the XL's reads ~12 eV low, 2026-11-23); None with fewer than two."""
    d = [c["peak_ev"] - c["line_ev"] for c in idn["elements"] if "peak_ev" in c and
         next((p["z"] for p in idn["peaks"] if p["energy_ev"] == c["peak_ev"]), 0) >= z_min]
    return float(np.median(d)) if len(d) >= 2 else None


def analyse(spec: dict, elements=None, corr=None, z_min: float = 6.0) -> dict:
    """Peaks, the elements (identified, or those given), their fit; then the fit's residual searched again for
    peaks an element hidden under another's explains (Mo L under S K: its Lb shows). Without a calibration, the
    axis offset the strong lines show is used for the fit (and reported). Returns what a study reports."""
    y = np.asarray(spec["counts"], dtype=float)
    e = energies(spec)
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    bg = background(y, e, mn)
    pk = peaks(spec, bg, z_min=z_min, corr=corr)
    seen = None
    if elements:
        idn = {"elements": [{"element": el, "given": True} for el in elements], "peaks": pk, "notes": []}
        names = list(elements)
        kv0 = float(spec.get("kv") or 15.0)
        for p in pk:
            p["is"] = next((f"{el} {nm}" for el in names for d in lines_for(el).values() for nm, le, w in d["lines"]
                            if abs(le - p["energy_ev"]) <= _tol(le, mn)), "unexplained")
            if p["is"] == "unexplained" and p["energy_ev"] >= 500.0:
                # what it may be, said (2026-12-07: the films' 0.93 keV peak, Cu La, only "unexplained")
                maybe = suggest_line(p["energy_ev"], kv0, mn, exclude=names)
                if maybe:
                    p["maybe"] = maybe
    else:
        idn = identify(spec, pk, corr=corr, z_min=z_min)
        names = [c["element"] for c in idn["elements"]]
        if corr is None:
            seen = axis_offset_seen(idn)
    use = corr if corr is not None else ({"offset_ev": -seen, "gain": 1.0} if seen and abs(seen) < 40 else None)
    col_cache: dict = {}
    f = fit(spec, names, bg=bg, corr=use, _col_cache=col_cache)
    if not elements:
        kv = float(spec.get("kv") or 15.0)
        e_top = min(float(e[-1]), kv * 1000.0)
        all_pk = idn["peaks"]

        def near_any(en, tol):
            return [p for p in all_pk if abs(p["energy_ev"] - en) <= tol]
        for _ in range(3):
            extra = peaks(spec, bg=f["model"], z_min=z_min, corr=use)
            add = None
            for p in extra:
                e_p, tol = p["energy_ev"], _tol(p["energy_ev"], mn)
                # on the shoulder of a much larger peak a residual is the fit's own error (the line shape), not an
                # element (a W spectrum gave 'Si' beside W M)
                # (within 1.5 FWHM: L6 at the XL, .23: Rb La 81 eV below a W M peak 100 x larger, 1.0 FWHM away)
                if any(abs(q["energy_ev"] - e_p) < 1.5 * float(fwhm(e_p, mn)) and q["area"] > 10 * p["area"]
                       for q in all_pk):
                    continue
                # on a line of an element already there, a residual is that line's strength misjudged by the
                # table's weights, not another element (L0 at the XL: W M-zeta stronger than its weight, named Se)
                if any(abs(le - e_p) <= max(tol, 0.5 * float(fwhm(le, mn))) for el in names
                       for d in lines_for(el).values() for _, le, _ in d["lines"]):
                    continue
                # an artefact already recognised (a sum or escape peak) is not left in the fit's residual as an element
                if any(q.get("is") in ("sum peak", "Si escape") and abs(q["energy_ev"] - e_p) <= tol for q in all_pk):
                    continue
                # nor one where two large peaks add up (L2: W Ma + W Mb, 3.61 keV, left in the residual, named Sb La)
                if _is_sum(p, all_pk[:4], mn, 0.05):
                    p["is"] = "sum peak"
                    continue
                best = None
                for el in SYMBOLS:
                    if el in names or el in NOT_PROPOSED:
                        continue
                    for fam, d in lines_for(el).items():
                        if _excited(d["edge_ev"], kv) < 1.05 or _heavier_missing(el, fam, kv, e_top, mn, near_any):
                            continue
                        for nm, le, w in d["lines"]:
                            if nm in ("Ka", "Kb", "La", "Lb", "Ma") and w >= 0.3 and abs(le - e_p) <= tol:
                                sc = -abs(le - e_p) / tol + (0.3 if el in COMMON else 0.0)
                                if best is None or sc > best[0]:
                                    best = (sc, el, fam, nm, le)
                if best:
                    add = best
                    p["is"] = f"{best[1]} {best[3]}"
                    break
            if not add:
                break
            names.append(add[1])
            idn["elements"].append({"element": add[1], "family": add[2], "line": add[3], "line_ev": add[4],
                                    "peak_ev": None, "alternatives": [], "from": "the fit's residual"})
            f = fit(spec, names, bg=bg, corr=use, _col_cache=col_cache)
            # a family the fit leaves at nothing is not evidence: the element goes again
            if not any(fa["element"] == add[1] and fa["detected"] for fa in f["families"]):
                names.remove(add[1])
                idn["elements"].pop()
                f = fit(spec, names, bg=bg, corr=use, _col_cache=col_cache)
                break
        f = _overlaps(spec, names, idn, bg, use, f, kv, e_top, mn, near_any, col_cache=col_cache)
    live = float(spec.get("live_s") or 0.0)
    real = float(spec.get("real_s") or 0.0)
    total = float(y.sum())
    return {"elements": idn["elements"], "peaks": idn["peaks"], "notes": idn["notes"], "families": f["families"],
            "chi2_per_ch": f["chi2_per_ch"], "counts": int(total), "live_s": round(live, 3), "real_s": round(real, 3),
            "cps": round(total / live, 1) if live else None,
            "dead_time": round(1.0 - live / real, 4) if real else None,
            "axis": ({"calibration": corr} if corr else {"offset_seen_ev": round(seen, 1)} if seen is not None
                     else None), "_bg": bg, "_model": f["model"]}


# ---- approximate composition (2026.12.07.6; the absorption in the sample since 2026.12.07.11) ---------------------------------------------

# standard atomic weights (IUPAC, abridged), for every element of the line table
ATOMIC_WEIGHT = {
    "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Na": 22.990, "Mg": 24.305, "Al": 26.982,
    "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45, "Ar": 39.948, "K": 39.098, "Ca": 40.078, "Sc": 44.956,
    "Ti": 47.867, "V": 50.942, "Cr": 51.996, "Mn": 54.938, "Fe": 55.845, "Co": 58.933, "Ni": 58.693, "Cu": 63.546,
    "Zn": 65.38, "Ga": 69.723, "Ge": 72.630, "As": 74.922, "Se": 78.971, "Br": 79.904, "Rb": 85.468, "Sr": 87.62,
    "Y": 88.906, "Zr": 91.224, "Nb": 92.906, "Mo": 95.95, "Ru": 101.07, "Rh": 102.91, "Pd": 106.42, "Ag": 107.87,
    "Cd": 112.41, "In": 114.82, "Sn": 118.71, "Sb": 121.76, "Te": 127.60, "I": 126.90, "Cs": 132.91, "Ba": 137.33,
    "La": 138.91, "Ce": 140.12, "Nd": 144.24, "Sm": 150.36, "Gd": 157.25, "Hf": 178.49, "Ta": 180.95, "W": 183.84,
    "Re": 186.21, "Os": 190.23, "Ir": 192.22, "Pt": 195.08, "Au": 196.97, "Hg": 200.59, "Tl": 204.38, "Pb": 207.2,
    "Bi": 208.98, "Th": 232.04, "U": 238.03}
SHELL_ELECTRONS = {"K": 2, "L": 4, "M": 6}       # the subshell the main lines come from: K, L3, M5


def fluorescence_yield(z: int, fam: str) -> float:
    """The family's fluorescence yield, roughly (the usual Z^4 / (Z^4 + a) form)."""
    return z ** 4 / (z ** 4 + {"K": 1.12e6, "L": 1.0e8, "M": 1.2e9}[fam])


def detector_eff(e_kev):
    """The SDD's efficiency through its window, roughly (low energies absorbed)."""
    return 1.0 - np.exp(-(np.asarray(e_kev, dtype=float) / 0.45) ** 2.2)


def sensitivity(el: str, fam: str, kv: float) -> float:
    """The counts a family gives per unit weight fraction, relative: atoms per gram (1/A) x the subshell's electrons x
    its fluorescence yield x the ionisation (Bethe: ln U / (U Ec^2)) x the detector's efficiency over its lines. No
    absorption or fluorescence in the sample (no ZAF). Checked at the XL (2026-12-07, MoS2 on Si, 15 kV): Mo L / S K
    per unit weight 0.357 by this, 0.336 measured. 0 when the family is not excited."""
    d = lines_for(el).get(fam)
    if not d or el not in ATOMIC_WEIGHT:
        return 0.0
    u = kv * 1000.0 / d["edge_ev"]
    if u <= 1.0:
        return 0.0
    tot = sum(w for _, _, w in d["lines"]) or 1.0
    eff = sum(w / tot * float(detector_eff(le / 1000.0)) for _, le, w in d["lines"])
    q = math.log(u) / (u * (d["edge_ev"] / 1000.0) ** 2)
    return SHELL_ELECTRONS[fam] / 2.0 * fluorescence_yield(Z[el], fam) * q * eff / ATOMIC_WEIGHT[el]


TAKEOFF_DEG = 28.5      # the XL's EDS take-off angle (PyPhenom EDX.TakeOffAngle; the profile's edx.takeoff_deg)
MATRIX_ONLY = {"H": (1, 1.008)}     # (Z, A) of what a reference holds and EDS does not see: its matrix only
MAC_FILE = Path(__file__).with_name("mac_table.json")


@lru_cache(maxsize=1)
def _mac_table() -> dict:
    import json
    d = json.loads(MAC_FILE.read_text(encoding="utf-8"))
    return {el: [(np.log(np.asarray(e, float)), np.log(np.asarray(m, float)), e[0], e[-1]) for e, m in segs]
            for el, segs in d["segments"].items()}


def mac(absorber: str, e_kev: float) -> float | None:
    """Mass absorption coefficient mu/rho (cm2/g) of absorber at e_kev: xraylib 4.3.0's photoionisation cross
    section, tabulated (mac_table.json, log-log within 1.4 %; tools/make_mac_table.py makes it). None outside the
    table (0.1-30 keV, H and the elements of ATOMIC_WEIGHT). On an edge's jump (a few eV) the nearer side is taken.
    Checked: N Ka 24 040, O Ka 11 930, C Ka 2 630 cm2/g in carbon (xraylib: 24 041, 11 931, 2 631)."""
    segs = _mac_table().get(absorber)
    if not segs or not 0.1 <= e_kev <= 30.0:
        return None
    for lx, lm, lo, hi in segs:
        if lo <= e_kev <= hi:
            return float(np.exp(np.interp(math.log(e_kev), lx, lm)))
    lx, lm, lo, hi = min(segs, key=lambda s: min(abs(e_kev - s[2]), abs(e_kev - s[3])))
    return float(np.exp(lm[0] if abs(e_kev - lo) < abs(e_kev - hi) else lm[-1]))


def _za(el: str):
    return MATRIX_ONLY[el] if el in MATRIX_ONLY else (Z[el], ATOMIC_WEIGHT[el])


def absorption(el: str, fam: str, kv: float, comp: dict, takeoff_deg: float = TAKEOFF_DEG) -> float:
    """The share of a family's X-rays made in the sample that leave it toward the detector, f(chi), by
    Philibert-Duncumb-Heinrich: f = 1 / ((1 + chi/sigma)(1 + h/(1+h) chi/sigma)), with chi = the sample's mu/rho at
    the line / sin(take-off), sigma = 4.5e5 / (E0^1.65 - Ec^1.65) (keV), h = 1.2 A / Z^2 by weight. comp: the
    sample's weight fractions (MATRIX_ONLY elements allowed; normalised here). Over the family's lines, weighted as the
    detector sees them. 1 where nothing can be said (no such family, not excited, an absorber not in the table).
    Carbon at 5 kV: C 0.81, N 0.28, O 0.47 (2026-12-07, the carbon films)."""
    d = lines_for(el).get(fam)
    if not d:
        return 1.0
    ec = d["edge_ev"] / 1000.0
    if kv <= ec:
        return 1.0
    c = {k: float(v) for k, v in comp.items() if v and v > 0 and (k in MATRIX_ONLY or k in ATOMIC_WEIGHT)}
    tot = sum(c.values())
    if tot <= 0:
        return 1.0
    c = {k: v / tot for k, v in c.items()}
    sigma = 4.5e5 / (kv ** 1.65 - ec ** 1.65)
    h = sum(w * 1.2 * _za(k)[1] / _za(k)[0] ** 2 for k, w in c.items())
    csc = 1.0 / math.sin(math.radians(takeoff_deg))
    num = den = 0.0
    for _, le, w in d["lines"]:
        mus = [mac(k, le / 1000.0) for k in c]
        if any(m is None for m in mus):
            return 1.0
        x = sum(c[k] * m for k, m in zip(c, mus)) * csc / sigma
        wd = w * float(detector_eff(le / 1000.0))
        num += wd / ((1.0 + x) * (1.0 + h / (1.0 + h) * x))
        den += wd
    return num / den if den else 1.0


def approx_composition(net: dict, families: dict, kv: float, absorb: bool = True, efficiency: dict | None = None,
                       takeoff_deg: float = TAKEOFF_DEG) -> tuple[dict, dict]:
    """({element: weight %}, {element: atomic %}) from net counts (or rates) by family sensitivity, times the
    detector-efficiency factor a light_elements calibration keeps for the element (efficiency, relative to C; 1 for
    the rest), divided by the absorption in the sample (absorb; PDH, iterated with the composition to convergence),
    normalised to 100 over the elements given (hydrogen and anything not fitted are left out). Approximate:
    standardless, and no atomic-number or fluorescence correction. Without the absorption, N and O in carbon at 5 kV
    read about 3x and 1.7x low (2026-12-07)."""
    s = {}
    for el, v in net.items():
        sv = sensitivity(el, families.get(el, "K"), kv) * float((efficiency or {}).get(el, 1.0))
        if sv > 0:
            s[el] = sv
    k = {el: max(float(net[el]), 0.0) / s[el] for el in s}
    tot = sum(k.values())
    if tot <= 0:
        return {el: 0.0 for el in net}, {el: 0.0 for el in net}
    w = {el: v / tot for el, v in k.items()}
    if absorb:
        els = [el for el in k if el in MATRIX_ONLY or el in ATOMIC_WEIGHT]
        csc = 1.0 / math.sin(math.radians(takeoff_deg))
        h_c = {el: 1.2 * _za(el)[1] / _za(el)[0] ** 2 for el in els}
        # Precompute energy-dependent MACs and detector efficiencies once outside the PDH iteration loop
        pre: dict[str, tuple[float, list[tuple[float, dict[str, float]]]] | None] = {}
        for el in k:
            d = lines_for(el).get(families.get(el, "K"))
            ec = (d["edge_ev"] / 1000.0) if d else None
            if not d or kv <= ec or not els:
                pre[el] = None
                continue
            sigma = 4.5e5 / (kv ** 1.65 - ec ** 1.65)
            rows = []
            ok = True
            for _, le, lw in d["lines"]:
                e_kev = le / 1000.0
                mus = {}
                for ab in els:
                    m = mac(ab, e_kev)
                    if m is None:
                        ok = False
                        break
                    mus[ab] = m * csc / sigma
                if not ok:
                    break
                rows.append((lw * float(detector_eff(e_kev)), mus))
            den = sum(wd for wd, _ in rows)
            pre[el] = (den, rows) if (ok and den) else None
        for _ in range(60):
            cw = {ab: w[ab] for ab in els if w[ab] > 0}
            ctot = sum(cw.values())
            if ctot > 0:
                cw = {ab: v / ctot for ab, v in cw.items()}
                h_val = sum(v * h_c[ab] for ab, v in cw.items())
                hf = h_val / (1.0 + h_val)
            else:
                hf = 0.0
            new = {}
            for el in k:
                info = pre[el]
                if info is None or not cw:
                    ab_f = 1.0
                else:
                    den, rows = info
                    num = 0.0
                    for wd, mus in rows:
                        x = sum(v * mus[ab] for ab, v in cw.items())
                        num += wd / ((1.0 + x) * (1.0 + hf * x))
                    ab_f = num / den
                new[el] = k[el] / ab_f
            t = sum(new.values())
            new = {el: v / t for el, v in new.items()}
            done = max(abs(new[el] - w[el]) for el in w) < 1e-8
            w = new
            if done:
                break
    wt = {el: 100.0 * v for el, v in w.items()}
    n = {el: wt[el] / ATOMIC_WEIGHT[el] for el in wt}
    nt = sum(n.values()) or 1.0
    return wt, {el: 100.0 * v / nt for el, v in n.items()}


def spectrum_composition(families, kv: float, pileup_res: dict | None = None, efficiency: dict | None = None,
                         absorb: bool = True) -> dict | None:
    """An approximate composition from a fit's families (fit()["families"]): each detected element by its strongest
    family's rate, less the rate of a sum peak (pileup()) expected on that line. None with no element detected.
    {"wt": {el: %}, "at": {el: %}, "families": {el: fam}, "pileup_removed_cps"?: {el: cps}}."""
    best = {}
    for f in families or []:
        if f.get("detected") and (f.get("cps") or 0) > 0:
            if f["element"] not in best or f["cps"] > best[f["element"]]["cps"]:
                best[f["element"]] = f
    if not best:
        return None
    net = {el: float(f["cps"]) for el, f in best.items()}
    fams = {el: f["family"] for el, f in best.items()}
    removed = {}
    for row in (pileup_res or {}).get("sums", []):
        on = row.get("on")
        if on:
            el, fam = on.split()
            if fams.get(el) == fam:
                cut = min(float(row["est_cps"]), net[el])
                net[el] -= cut
                removed[el] = round(removed.get(el, 0.0) + cut, 2)
    wt, at = approx_composition(net, fams, kv, absorb=absorb, efficiency=efficiency)
    out = {"wt": {el: round(v, 2) for el, v in sorted(wt.items(), key=lambda kv_: -kv_[1])},
           "at": {el: round(v, 2) for el, v in sorted(at.items(), key=lambda kv_: -kv_[1])}, "families": fams}
    if removed:
        out["pileup_removed_cps"] = removed
    return out


# reference materials for the light_elements calibration: atoms in the formula
LIGHT_REFERENCES = {
    "kapton": ("Kapton (PMDA-ODA polyimide, C22H10N2O5)", {"C": 22, "H": 10, "N": 2, "O": 5}),
    "melamine": ("melamine (C3H6N6)", {"C": 3, "H": 6, "N": 6}),
}


def reference_wt(name: str) -> dict:
    """A reference's weight fractions (H included) from its formula."""
    atoms = LIGHT_REFERENCES[name][1]
    m = {el: n * _za(el)[1] for el, n in atoms.items()}
    t = sum(m.values())
    return {el: v / t for el, v in m.items()}


def light_efficiency(net: dict, kv: float, reference: str, live_s: float | None = None) -> dict:
    """The detector's efficiency for N and O relative to C, from a reference's rates (net: {el: cps}, pile-up already
    off): the measured ratio to C over the model's (weight fraction x sensitivity x absorption in the reference, H in
    its matrix). {el: {"factor", "rel_sigma"?}}; rel_sigma from counting (live_s: the spectrum's live time)."""
    comp = reference_wt(reference)
    pred = {el: comp[el] * sensitivity(el, "K", kv) * absorption(el, "K", kv, comp) for el in ("C", "N", "O")
            if comp.get(el)}
    out = {}
    if (net.get("C") or 0) <= 0:
        return out
    for el in pred:
        if el == "C" or (net.get(el) or 0) <= 0:
            continue
        row = {"factor": round((net[el] / net["C"]) / (pred[el] / pred["C"]), 4)}
        if live_s:
            row["rel_sigma"] = round(math.sqrt(1.0 / (net[el] * live_s) + 1.0 / (net["C"] * live_s)), 4)
        out[el] = row
    return out


def suggest_line(e_ev: float, kv: float, mn: float = 130.0, exclude=()) -> str | None:
    """The line most likely under a peak no given element explains: the main lines (Ka, Kb, La, Lb, Ma; weight >=
    0.3) the kV excites within the identification's tolerance, common elements preferred. 'Cu La', or None.
    (2026-12-07: the carbon films' peak near 0.93 keV, fitted with C, N, O, Si, Na, Mg given, was only "unexplained";
    phnt's own identification names it Cu La.)"""
    tol, best = _tol(e_ev, mn), None
    for el in SYMBOLS:
        if el in exclude or el in NOT_PROPOSED:
            continue
        for fam, d in lines_for(el).items():
            if _excited(d["edge_ev"], kv) < 1.05:
                continue
            for nm, le, w in d["lines"]:
                # main lines only: a Kb or Lb alone, its stronger Ka or La not seen, is not what a peak is (2026-12-08:
                # 1.03 keV on Kapton hinted Zn Lb, Zn La at 1.01 keV stronger; Na Ka 1.04 the likelier)
                if nm in ("Ka", "La", "Ma") and abs(le - e_ev) <= tol:
                    sc = -abs(le - e_ev) / tol + (0.3 if el in COMMON else 0.0)
                    if best is None or sc > best[0]:
                        best = (sc, el, nm)
    return f"{best[1]} {best[2]}" if best else None


def main_family(el: str, kv: float, families=None) -> str:
    """The family an element's map counts: the one its fit found strongest (families: [{element, family, net}]), else
    the highest one excited."""
    best = None
    for fa in families or []:
        if fa.get("element") == el and (best is None or fa.get("net", 0) > best.get("net", 0)):
            best = fa
    if best:
        return best["family"]
    for fam in ("K", "L", "M"):
        d = lines_for(el).get(fam)
        if d and kv * 1000.0 / d["edge_ev"] >= 1.5:
            return fam
    return "K"


OVERLAP_GAIN = 0.15     # the fit's chi2 per channel better by this share for an overlapping element to be kept
PRUNE_LOSS = 0.05       # an element from the residual that the fit hardly misses (chi2 up by less) goes
UNSUPPORTED_LOSS = 0.10  # ... or a common one stands for it, its other excited family seen at nothing


def _overlaps(spec, names, idn, bg, use, f, kv, e_top, mn, near_any, col_cache=None):
    """Elements hidden under another's peak, told apart by the shape of their whole families (2026-12-07, MoS2 on
    Si at the XL: S Ka 2.308 and Mo La 2.293 keV in one peak; the search of the residual, a line at a time, named
    Tl Ma; the Phenom's software, fitting Mo's Lb too, gave Mo and S at 1 : 1.97). For each element whose main line
    lies within a FWHM of the main line of one found, the fit with it: kept when the chi2 per channel falls by
    OVERLAP_GAIN or more and its family is detected; an element it leaves undetected goes. Then an element taken from
    the residual and not common goes if the fit hardly misses it."""
    for _ in range(3):
        base = f.get("chi2_per_ch")
        if not base:
            break
        det0 = {fa["element"] for fa in f["families"] if fa["detected"]}
        cands = set()
        for el in names:
            for d in lines_for(el).values():
                m = d["lines"][0][1]
                fm = float(fwhm(m, mn))
                # common elements only: at high counts the line shapes' own misfit lets a rare element's family
                # (Tl M) improve the fit too; a rare one must show its own lines (identify, the residual)
                for c in sorted(COMMON):
                    if c in names or c in NOT_PROPOSED:
                        continue
                    for fam, dc in lines_for(c).items():
                        if abs(dc["lines"][0][1] - m) <= fm and _excited(dc["edge_ev"], kv) >= 1.05 \
                                and not _heavier_missing(c, fam, kv, e_top, mn, near_any):
                            cands.add(c)
        # rare elements taken from the residual, which a common one with an overlapping line may stand for (the XL,
        # 2026-12-07: S, then Tl Ma from the residual; with Tl in the fit Mo improved it too little to be added)
        rare = [e["element"] for e in idn["elements"]
                if e.get("from") == "the fit's residual" and e["element"] not in COMMON]
        # ... and weak evidence for it: another of its families, excited inside the spectrum, fitted at nothing (Tl M
        # at 2.27 keV with no Tl L at 10.27, which 15 kV excites)
        weak = {r for r in rare
                if any(fa["element"] == r and not fa["detected"] for fa in f["families"])
                and any(fa["element"] == r and fa["detected"] for fa in f["families"])}
        best = None
        for c in sorted(cands):
            c_main = [d["lines"][0][1] for d in lines_for(c).values()]
            swaps = [r for r in rare if any(abs(d["lines"][0][1] - m) <= float(fwhm(m, mn))
                                            for d in lines_for(r).values() for m in c_main)]
            for trial, need in [(names + [c], OVERLAP_GAIN)] + \
                    [([x for x in names if x != r] + [c], -(UNSUPPORTED_LOSS if r in weak else PRUNE_LOSS))
                     for r in swaps]:
                ft = fit(spec, trial, bg=bg, corr=use, _col_cache=col_cache)
                det = {fa["element"] for fa in ft["families"] if fa["detected"]}
                if c not in det:
                    continue
                keep = [x for x in trial if x in det or x not in det0]  # made redundant: detected before, not now
                if keep != trial:
                    ft = fit(spec, keep, bg=bg, corr=use, _col_cache=col_cache)
                if not ft.get("chi2_per_ch"):
                    continue
                gain = (base - ft["chi2_per_ch"]) / base
                if gain >= need and (best is None or gain > best[0]):
                    best = (gain, c, keep, ft)
        if best is None:
            break
        _, c, keep, f = best
        gone = [x for x in names if x not in keep]
        under = next((x for x in names for d in lines_for(x).values() for dc in lines_for(c).values()
                      if abs(dc["lines"][0][1] - d["lines"][0][1]) <= float(fwhm(d["lines"][0][1], mn))), None)
        names[:] = keep
        idn["elements"] = [e for e in idn["elements"] if e["element"] not in gone]
        fam = next(fa for fa in f["families"] if fa["element"] == c)
        idn["elements"].append({"element": c, "family": fam["family"], "line": fam["line"], "line_ev": fam["line_ev"],
                                "peak_ev": None, "alternatives": [], "from": (f"in place of {under}" if under in gone else
                                         f"overlap with {under}") if under else "overlap",
                                **({"replaces": gone} if gone else {})})
    # a rare element from the residual the fit hardly needs goes (Tl beside Mo and S)
    for e in [e for e in idn["elements"] if e.get("from") == "the fit's residual" and e["element"] not in COMMON]:
        rest = [x for x in names if x != e["element"]]
        fr = fit(spec, rest, bg=bg, corr=use, _col_cache=col_cache)
        if f.get("chi2_per_ch") and fr.get("chi2_per_ch") is not None and \
                fr["chi2_per_ch"] <= f["chi2_per_ch"] * (1 + PRUNE_LOSS):
            names[:] = rest
            idn["elements"] = [x for x in idn["elements"] if x is not e]
            f = fr
    return f


def element_counts(result: dict) -> dict:
    """{element: net counts of its strongest detected family} (for maps and ratios)."""
    out = {}
    for f in result["families"]:
        if f["net"] > out.get(f["element"], {"net": -1})["net"]:
            out[f["element"]] = f
    return {k: v["net"] for k, v in out.items()}


# ---- energy calibration ---------------------------------------------------------------------------------------------

def _locate(y, e, ref, lines, mn, span: float = 50.0):
    """Where a family's peak sits on the axis: its lines (Gaussians of the detector's width, in their table spacing,
    by weight) over a straight background, fitted by least squares to the counts over +-1.5 FWHM, the shift scanned
    over +-span eV (coarse 2.5 eV then fine 0.5 eV) and refined by a parabola. Returns the axis energy matching ref
    (the blend's table centre)."""
    f = float(fwhm(ref, mn))
    sel = (e >= ref - 1.5 * f - span) & (e <= ref + 1.5 * f + span)
    ee, yy = e[sel], y[sel]
    if ee.size == 0:
        return ref
    wt = 1.0 / np.sqrt(np.maximum(yy, 1.0))
    ywt = yy * wt
    c1 = wt
    c2 = (ee - ref) * wt
    ls = [(x, w, float(fwhm(x, mn)) / 2.3548) for _, x, w in lines if abs(x - ref) <= 2.0 * f]
    # Orthonormalize constant linear-background subspace span(c1, c2) once so all candidate shifts evaluate via a
    # single vectorized orthogonal projection instead of calling lstsq 58 times per line.
    n1 = float(np.linalg.norm(c1))
    q1 = c1 / n1 if n1 > 0.0 else c1
    v2 = c2 - float(np.dot(q1, c2)) * q1
    n2 = float(np.linalg.norm(v2))
    Q = np.column_stack([q1, v2 / n2]) if n2 > 1e-12 else q1[:, None]
    y_perp = ywt - np.dot(Q, np.dot(Q.T, ywt))
    y_perp_norm2 = float(np.dot(y_perp, y_perp))

    def _eval(shifts):
        G_mat = np.zeros((len(shifts), ee.size), dtype=float)
        for x, w, s in ls:
            G_mat += w * np.exp(-0.5 * ((ee[None, :] - (x + shifts[:, None])) / s) ** 2)
        G_mat *= wt[None, :]
        G_perp = G_mat - np.dot(np.dot(G_mat, Q), Q.T)
        dot_gy = np.dot(G_perp, y_perp)
        norm2_g = np.sum(G_perp * G_perp, axis=1)
        proj = np.where(norm2_g > 1e-30, (dot_gy * dot_gy) / np.maximum(norm2_g, 1e-30), 0.0)
        return np.maximum(0.0, y_perp_norm2 - proj)

    coarse = np.arange(-span, span + 0.25, 2.5)
    c0 = float(coarse[int(np.argmin(_eval(coarse)))])
    lo, hi = max(-span, c0 - 4.0), min(span, c0 + 4.0)
    shifts = np.arange(lo, hi + 0.25, 0.5)
    chi = _eval(shifts)
    k = int(np.argmin(chi))
    d = float(shifts[k])
    if 0 < k < len(chi) - 1:
        den = chi[k - 1] - 2 * chi[k] + chi[k + 1]
        if den > 0:
            d += 0.5 * (chi[k - 1] - chi[k + 1]) / den * 0.5
    return ref + d


def calibrate(spec: dict, elements, min_z: float = 10.0) -> dict:
    """The axis from known elements: each main line (Ka, La, Ma), and each other line of its family resolved from it
    (weight >= 0.08: Kb, Lb, Lb2, Lg1), excited (overvoltage >= 1.2), inside the spectrum
    and clearly there (z >= min_z) is located (the net counts' centroid over +-0.5 FWHM, three times, from the
    table's energy); then true = offset + gain x axis by least squares over two or more lines spread over >= 1 keV,
    else an offset only. Returns {offset_ev, gain, lines: [{element, line, table_ev, axis_ev, residual_ev}], ...}."""
    y = np.asarray(spec["counts"], dtype=float)
    e = energies(spec)
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    kv = float(spec.get("kv") or 15.0)
    bg = background(y, e, mn)
    net = y - bg
    pts, skipped = [], []
    for el in elements:
        for fam, d in lines_for(el).items():
            main_ev = d["lines"][0][1]
            # the main line, and the family's other lines resolved from it (L1 at the XL, 2026-12-02: W La and O Ka
            # alone, while W Lb, Lb2 and Lg1 stood clear up to 11.3 keV); each still has to be uncrowded and clear
            for nm, le, w0 in d["lines"]:
                if nm != d["lines"][0][0] and (w0 < 0.08 or abs(le - main_ev) <= 0.5 * float(fwhm(main_ev, mn))):
                    continue
                if not (e[0] + 100 < le < min(e[-1], kv * 1000.0) - 100) or _excited(d["edge_ev"], kv) < 1.2:
                    continue
                # what the peak's centre should read: the lines within half a FWHM of this one, by weight (Ka1 with
                # Ka2; La with Lb in light elements)
                f = float(fwhm(le, mn))
                near_ = [(x, w) for _, x, w in d["lines"] if abs(x - le) <= 0.5 * f]
                le = sum(x * w for x, w in near_) / sum(w for _, w in near_)
                # only a line no other element's (or this one's other) line crowds: within 1.5 FWHM
                crowd = [f"{o} {n2}" for o in elements for f2, d2 in lines_for(o).items() for n2, x2, w2 in d2["lines"]
                         if w2 >= 0.1 and 0.5 * f < abs(x2 - le) <= 1.5 * f and _excited(d2["edge_ev"], kv) >= 1.05]
                if nm != d["lines"][0][0]:
                    # a weaker line within 2 FWHM of a stronger one sits on its tail (L1: W Lb2, 1.8 FWHM from
                    # W Lb, read 11.6 eV off)
                    crowd += [f"{o} {n2}" for o in elements for f2, d2 in lines_for(o).items()
                              for n2, x2, w2 in d2["lines"] if w2 > w0 and 0.5 * f < abs(x2 - le) <= 2.0 * f
                              and _excited(d2["edge_ev"], kv) >= 1.05 and f"{o} {n2}" not in crowd]
                if crowd:
                    skipped.append({"element": el, "line": nm, "overlaps": crowd[:3]})
                    continue
                c = _locate(y, e, le, d["lines"], mn)
                sel = (e >= c - 0.6 * f) & (e <= c + 0.6 * f)
                z = float(net[sel].sum() / math.sqrt(y[sel].sum() + 1.0))
                if z >= min_z:
                    pts.append({"element": el, "line": nm, "table_ev": round(le, 1), "axis_ev": round(c, 1),
                                "z": round(z, 1)})
    if not pts:
        return {"ok": False, "error": "none of the elements' main lines is clearly in the spectrum", "lines": []}
    def solve(use):
        t = np.array([p["table_ev"] for p in use])
        a = np.array([p["axis_ev"] for p in use])
        wts = np.sqrt(np.array([p["z"] for p in use]))
        if len(use) >= 2 and a.max() - a.min() >= 1000.0:
            A = np.vstack([np.ones_like(a), a]).T * wts[:, None]
            (o, g), *_ = np.linalg.lstsq(A, t * wts, rcond=None)
            return float(o), float(g)
        return float(np.average(t - a, weights=wts)), 1.0
    # lines under 0.5 keV read off by more than the axis (incomplete charge collection, the window's edges: C Ka
    # -19 eV against -12 for Ni on the XL, Q18): shown, not used, unless nothing else is there
    use = [p for p in pts if p["table_ev"] >= 500.0] or list(pts)
    off, gain = solve(use)
    # one line far from the others (a crowd the table does not know of): dropped once, beyond 15 eV and 3x the rest
    res = [abs(p["table_ev"] - (off + gain * p["axis_ev"])) for p in use]
    if len(use) >= 4:
        k = int(np.argmax(res))
        rest = sorted(res)[:-1]
        if res[k] > max(15.0, 3.0 * float(np.median(rest))):
            skipped.append({"element": use[k]["element"], "line": use[k]["line"], "off_by_ev": round(res[k], 1)})
            use.pop(k)
            off, gain = solve(use)
    for p in pts:
        p["residual_ev"] = round(float(p["table_ev"] - (off + gain * p["axis_ev"])), 1)
        p["used"] = p in use
    return {"ok": True, "offset_ev": round(float(off), 2), "gain": round(float(gain), 6), "lines": pts,
            "skipped": skipped, "kv": kv,
            "rms_ev": round(float(np.sqrt(np.mean([p["residual_ev"] ** 2 for p in use]))), 2)}


# ---- files ----------------------------------------------------------------------------------------------------------

def write_msa(path, spec: dict, title: str = "phnt EDS spectrum") -> Path:
    """EMSA/MAS 1.0, as the Phenom writes it (counts per channel, eV axis, kV, angles, live and real time)."""
    m = spec.get("meta") or {}
    t = time.localtime(spec.get("time_s") or time.time())
    head = [
        ("FORMAT", "EMSA/MAS Spectral Data File"), ("VERSION", "1.0"), ("TITLE", title[:64]),
        ("DATE", time.strftime("%d-%b-%Y", t).upper()), ("TIME", time.strftime("%H:%M", t)),
        ("OWNER", "phnt"), ("NPOINTS", f"{len(spec['counts'])}."), ("NCOLUMNS", "1."), ("XUNITS", "eV"),
        ("YUNITS", "Counts"), ("DATATYPE", "Y"), ("XPERCHAN", f"{spec['ev_per_ch']:.4f}"),
        ("OFFSET", f"{spec['offset_ev']:.3f}"), ("XLABEL", "Energy"), ("YLABEL", "Counts"), ("SIGNALTYPE", "EDS"),
        ("BEAMKV   -kV", f"{float(spec.get('kv') or 0):.3f}"),
        ("ELEVANGLE-dg", f"{float(m.get('elevation_deg', 28.5)):.1f}"),
        ("AZIMANGLE-dg", f"{float(m.get('azimuth_deg', 0.0)):.1f}"),
        ("LIVETIME  -s", f"{float(spec.get('live_s') or 0):.3f}"),
        ("REALTIME  -s", f"{float(spec.get('real_s') or 0):.3f}"),
    ]
    extra = [("#MNFWHM  -eV", f"{float(spec.get('mn_fwhm_ev') or 0):.1f}")]
    if m.get("wd_m") is not None:
        extra.append(("#WD      -mm", f"{float(m['wd_m']) * 1000:.3f}"))
    for k in ("repeats", "spot", "stage_um"):
        if spec.get(k) is not None:
            extra.append((f"#PHNT{k.upper()[:7]}", str(spec[k])))
    lines = [f"#{k:<12}: {v}" for k, v in head] + [f"#{k:<11}: {v}" for k, v in extra]
    lines.append("#SPECTRUM    : Spectral Data Starts Here")
    lines += [f"{float(c):.1f}," for c in spec["counts"]]
    lines.append("#ENDOFDATA   : ")
    p = Path(path)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def read_msa(path) -> dict:
    keys, data = {}, []
    for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            keys[k.strip().upper()] = v.strip()
        elif ln.strip():
            data.append(float(ln.split(",")[0]))

    def num(k, d=None):
        for kk, v in keys.items():
            if kk.split()[0] == k:
                try:
                    return float(v)
                except ValueError:
                    return d
        return d
    return {"counts": np.array(data), "offset_ev": num("OFFSET", 0.0), "ev_per_ch": num("XPERCHAN", 10.0),
            "kv": num("BEAMKV"), "live_s": num("LIVETIME"), "real_s": num("REALTIME"),
            "mn_fwhm_ev": num("#MNFWHM", 130.0), "meta": {}}


# ---- plots ----------------------------------------------------------------------------------------------------------

def _peak_label_positions(spec: dict, result: dict | None, e: np.ndarray, y: np.ndarray,
                          e_hi: float, top: float) -> list[tuple[float, float, str, tuple[int, int, int]]]:
    """(x_kev, y_counts, label, rgb) for up to 24 identified peaks, placed above the peak top without overlap."""
    if result is None:
        return []
    out, used = [], []
    mn = float(spec.get("mn_fwhm_ev") or 130.0)
    for p in result.get("peaks", [])[:24]:
        if p.get("is") in (None, "unidentified"):
            lab = "?"
        elif p["is"] in ("sum peak", "Si escape"):
            lab = "sum" if p["is"] == "sum peak" else "esc"
        else:
            lab = p["is"] + (f" ({p['maybe']}?)" if p.get("maybe") else "")
        x = p["energy_ev"] / 1000.0
        # above the spectrum's highest channel within a FWHM: on a sharp peak the count at the fitted centre
        # is below the top and the label sat in the peak (Ni K, 2026-12-09)
        half = float(fwhm(p["energy_ev"], mn))
        near = (e >= p["energy_ev"] - half) & (e <= p["energy_ev"] + half)
        yy = (float(y[near].max()) if near.any() else float(np.interp(p["energy_ev"], e, y))) + 0.04 * top
        width = 0.012 * len(lab) * e_hi / 1000.0
        while any(abs(x - ux) < (width + uw) / 2 and abs(yy - uy) < 0.06 * top for ux, uy, uw in used):
            yy += 0.06 * top
        yy = min(yy, 0.97 * top)
        col = (90, 90, 90) if lab in ("?", "sum", "esc") else (153, 20, 20)
        out.append((x, yy, lab, col))
        used.append((x, yy, width))
    return out


def _nice_ticks(hi: float, target: int = 6) -> list[float]:
    if hi <= 0:
        return [0.0]
    raw = hi / max(target, 1)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 5.0, 10.0):
        step = m * mag
        if step >= raw:
            break
    n = int(math.floor(hi / step)) + 1
    return [round(i * step, 10) for i in range(n) if i * step <= hi * 1.0001]


def plot(spec: dict, result: dict | None = None, title: str = "", w: int = 1200, h: int = 520) -> np.ndarray:
    """An RGB image (h x w): the spectrum (grey), its background (blue) and fit (red), the peaks labelled (Pillow)."""
    from PIL import Image, ImageDraw
    from . import render
    y = np.asarray(spec["counts"], dtype=float)
    e = energies(spec)
    kv = float(spec.get("kv") or 15.0)
    e_hi = min(float(e[-1]), kv * 1000.0 + 500.0)
    sel = (e >= 0) & (e <= e_hi)
    quiet = (e >= 150) & (e <= e_hi)
    top = float(y[quiet].max()) if quiet.any() else 1.0
    top = max(top * 1.12, 1.0)
    ek = e[sel] / 1000.0
    ek_hi = max(e_hi / 1000.0, 1e-6)

    x0, y0, x1, y1 = 80, 40, w - 20, h - 50
    pw, ph = max(x1 - x0, 1), max(y1 - y0, 1)

    def px(xv: float) -> float:
        return x0 + (xv / ek_hi) * pw

    def py(yv: float) -> float:
        return y1 - (min(max(yv, 0.0), top) / top) * ph

    im = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(im)
    f_sm = render.font(1)
    f_md = render.font(2)

    xs = [px(float(v)) for v in ek]
    ys_s = [py(float(v)) for v in y[sel]]
    if len(xs) >= 2:
        poly = [(xs[0], y1)] + list(zip(xs, ys_s)) + [(xs[-1], y1)]
        d.polygon(poly, fill=(204, 204, 204))
        d.line(list(zip(xs, ys_s)), fill=(90, 90, 90), width=1)
        if result is not None and result.get("_bg") is not None:
            bg = np.asarray(result["_bg"])[sel]
            d.line([(xs[i], py(float(bg[i]))) for i in range(len(xs))], fill=(41, 90, 199), width=1)
        if result is not None and result.get("_model") is not None:
            mod = np.asarray(result["_model"])[sel]
            d.line([(xs[i], py(float(mod[i]))) for i in range(len(xs))], fill=(199, 41, 41), width=1)

    # axes & ticks
    d.line([(x0, y0), (x0, y1), (x1, y1)], fill=(40, 40, 40), width=1)
    for tk in _nice_ticks(ek_hi, 8):
        tx = px(tk)
        d.line([(tx, y1), (tx, y1 + 5)], fill=(40, 40, 40), width=1)
        lbl = f"{tk:g}"
        tw = f_sm.getbbox(lbl)[2]
        d.text((tx - tw / 2, y1 + 8), lbl, fill=(40, 40, 40), font=f_sm)
    for tv in _nice_ticks(top, 5):
        ty = py(tv)
        d.line([(x0 - 5, ty), (x0, ty)], fill=(40, 40, 40), width=1)
        lbl = f"{tv:g}"
        bb = f_sm.getbbox(lbl)
        d.text((x0 - 8 - bb[2], ty - bb[3] / 2), lbl, fill=(40, 40, 40), font=f_sm)
    d.text((x0 + pw / 2 - 12, h - 20), "keV", fill=(30, 30, 30), font=f_sm)
    d.text((8, y0 - 16), "counts", fill=(30, 30, 30), font=f_sm)
    if title:
        d.text((x0, 12), title[:90], fill=(20, 20, 20), font=f_md)

    for xv, yv, lab, col in _peak_label_positions(spec, result, e, y, e_hi, top):
        bb = f_sm.getbbox(lab)
        tw, th = bb[2], bb[3]
        tx = min(max(px(xv) - tw / 2, x0 + 2), x1 - tw - 2)
        ty = max(py(yv) - th - 2, y0 + 2)
        d.text((tx, ty), lab, fill=col, font=f_sm)
    return np.asarray(im).copy()


def _plot_range(spec: dict):
    """The energies drawn (eV) and the channels kept: from 0 to the beam energy and half a keV above, as plot()."""
    e = energies(spec)
    kv = float(spec.get("kv") or 15.0)
    e_hi = min(float(e[-1]), kv * 1000.0 + 500.0)
    return e, (e >= 0) & (e <= e_hi)


def _num(v: float, nd: int):
    """A count as written: an integer when it is one (a spectrum, summed repeats), else rounded to nd decimals."""
    f = float(v)
    return int(f) if f.is_integer() else round(f, nd)


def plot_series(spec: dict, result: dict | None = None) -> list[dict]:
    """The spectrum as labt's series (the plot page's and the view window's): [{"name", "x" (keV), "y" (counts)}],
    "counts" and, where the analysis made them, "background" and "fit": the channels plot() draws (0 to the beam
    energy + 0.5 keV). Counts whole; the background and fit to 0.01 count, the energies to 0.01 eV."""
    e, sel = _plot_range(spec)
    x = [round(float(v) / 1000.0, 5) for v in e[sel]]
    y = np.asarray(spec["counts"], dtype=float)
    out = [{"name": "counts", "x": x, "y": [_num(v, 2) for v in y[sel]]}]
    for key, name in (("_bg", "background"), ("_model", "fit")):
        a = (result or {}).get(key)
        if a is not None and len(a) == len(y):
            out.append({"name": name, "x": list(x), "y": [_num(v, 2) for v in np.asarray(a, dtype=float)[sel]]})
    return out


def plot_meta(spec: dict, result: dict | None = None, **more) -> dict:
    """What the plot page shows under the plot: the beam, the counting, the elements found and the peaks named (as
    on the picture: "?" unidentified, sum and escape peaks), then more (file, time, ...)."""
    r = result or {}
    m = {"beam": f"{float(spec.get('kv') or 0):g} kV"}
    live, real = spec.get("live_s"), spec.get("real_s")
    if live:
        m["live time"] = f"{float(live):g} s" + (f" (real {float(real):.2f} s)" if real else "")
    if r.get("counts") is not None:
        m["counts"] = f"{int(r['counts'])}" + (f", dead time {100 * r['dead_time']:.1f} %"
                                               if r.get("dead_time") is not None else "")
    det = [f for f in r.get("families") or [] if f.get("detected")]
    if det:
        m["elements"] = ", ".join(f"{f['element']} {f['family']} {f['cps']:g} cps"
                                  for f in sorted(det, key=lambda f: -f.get("net", 0)))
    names = []
    for p in r.get("peaks") or []:
        lab = p.get("is")
        lab = "?" if lab in (None, "unidentified") else lab
        names.append(f"{lab}{' (' + p['maybe'] + '?)' if p.get('maybe') else ''} {p['energy_ev'] / 1000:.3f} keV")
    if names:
        m["peaks"] = "; ".join(names)
    m.update({k: v for k, v in more.items() if v not in (None, "")})
    return m


def map_panel(maps: dict, title: str = "", cell: int = 256) -> np.ndarray:
    """Element maps side by side (each scaled to its own range), labelled: an RGB image (Pillow)."""
    from PIL import Image
    from . import render
    names = list(maps)
    if not names:
        return np.full((40, 200, 3), 255, np.uint8)
    cols = min(4, len(names))
    rows = math.ceil(len(names) / cols)
    pad, lab = 10, 26
    H, W = rows * (cell + lab + pad) + 30, cols * (cell + pad) + pad
    out = np.full((H, W, 3), 255, np.uint8)
    labels = []
    for k, n in enumerate(names):
        m = np.asarray(maps[n], dtype=float)
        hi = float(np.nanmax(m))
        lo = float(np.nanmin(m))
        span = hi - lo if hi > lo else 1.0
        u8 = np.clip((np.nan_to_num(m, nan=lo) - lo) / span * 255.0 + 0.5, 0, 255).astype(np.uint8)
        tile = np.asarray(Image.fromarray(u8, "L").resize((cell, cell), Image.NEAREST))
        r, c = divmod(k, cols)
        y0, x0 = 30 + r * (cell + lab + pad) + lab, pad + c * (cell + pad)
        out[y0:y0 + cell, x0:x0 + cell] = tile[..., None]
        labels.append((x0, y0 - lab + 6, f"{n} (max {hi:.0f})"))
    with render.canvas(out) as cv:
        if title:
            cv.text(pad, 8, title[:80], (20, 20, 20), 1)
        for x0, ty, txt in labels:
            cv.text(x0, ty, txt, (20, 20, 20), 1)
    return out
