"""Regenerate phenom_translator/mac_table.json from xraylib (not needed on the instrument PC; run where xraylib is).

Per absorber (every element of eds.ATOMIC_WEIGHT, and H for references such as Kapton): mu/rho (cm2/g, CS_Photo,
the photoionisation cross section) between 0.1 and 30 keV, split into segments at its absorption edges (where
CS_Photo actually jumps by more than 5 %: xraylib's EdgeEnergy can sit a little off the jump), each segment
[energies keV, mu/rho] with points added until log-log interpolation is within 1 % of CS_Photo.

    python tools/make_mac_table.py            (2026-12-07: xraylib 4.3.0, 72 kB, worst 1.4 %)
"""
import json
import math
from pathlib import Path

import numpy as np
import xraylib as xl

E0, E1 = 0.1, 30.0
OUT = Path(__file__).resolve().parents[1] / "phenom_translator" / "mac_table.json"


def _jumps(z):
    es = np.geomspace(E0, E1, 12000)
    mu = np.array([xl.CS_Photo(z, float(e)) for e in es])
    out = []
    for i in np.nonzero(mu[1:] > mu[:-1] * 1.05)[0]:
        a, b = es[i], es[i + 1]
        for _ in range(50):
            m = math.sqrt(a * b)
            if xl.CS_Photo(z, m) > xl.CS_Photo(z, a) * 1.025:
                b = m
            else:
                a = m
        out.append((a, b))
    return out


def _adaptive(z, lo, hi, tol=0.01, per_dec=8):
    f = lambda e: xl.CS_Photo(z, float(e))
    pts = list(np.geomspace(lo, hi, max(2, int(math.ceil(math.log10(hi / lo) * per_dec)) + 1)))
    out = [pts[0]]

    def rec(a, b, depth):
        bad = any(abs(math.exp(math.log(f(a)) + t * (math.log(f(b)) - math.log(f(a))))
                      / f(math.exp(math.log(a) + t * (math.log(b) - math.log(a)))) - 1) > tol for t in (0.25, 0.5, 0.75))
        if bad and depth < 18 and b / a > 1 + 1e-5:
            m = math.sqrt(a * b)
            rec(a, m, depth + 1)
            rec(m, b, depth + 1)
        else:
            out.append(b)
    for a, b in zip(pts[:-1], pts[1:]):
        rec(a, b, 0)
    return out


def main():
    import sys
    sys.path.insert(0, str(OUT.parents[1]))
    from phenom_translator import eds
    tab = {}
    for el in ["H"] + list(eds.ATOMIC_WEIGHT):
        z = xl.SymbolToAtomicNumber(el)
        bounds = [(E0, E0)] + _jumps(z) + [(E1, E1)]
        segs = []
        for k in range(len(bounds) - 1):
            lo, hi = bounds[k][1], bounds[k + 1][0]
            g = [float(f"{e:.6g}") for e in _adaptive(z, lo, hi)]
            g[0], g[-1] = max(g[0], lo), min(g[-1], hi)
            segs.append([g, [float(f"{xl.CS_Photo(z, e):.4g}") for e in g]])
        tab[el] = segs
    src = (f"xraylib {xl.__version__}, CS_Photo (photoionisation cross section, cm2/g). Per absorber: segments between "
           "its absorption edges, each [energies keV, mu/rho]; log-log interpolation within 1 % (points added where "
           f"the cross section bends); {E0}-{E1} keV; tools/make_mac_table.py")
    OUT.write_text(json.dumps({"source": src, "segments": tab}, separators=(",", ":")), encoding="utf-8")
    print(OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
