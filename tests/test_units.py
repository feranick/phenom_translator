"""2026.12.07.6: the 3D page's units (Nicola: counts, % of each colour range, counts per second and an approximate
weight %, with a selector): each point's values and the physics carried in the page; a redraw of maps saved before
finds the kV, the families and the live time in the run's own files."""
import json
import re
import threading

import numpy as np
import pytest

from phenom_translator import api, eds, fake, overlay, runner, store


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(operational_mode="LiveSem", sed={"present": True, "state": "Disabled"}, stage_error_m=1e-6)


def _done(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json"), f


def _cfg(html: str) -> dict:
    return json.loads(re.search(r"const C=(\{.*?\}), TEX=", html).group(1))


GRID = {"kind": "eds_grid", "acquire": {"size_px": [256, 160], "frames": 1, "hfw_um": 200}, "eds": {"live_s": 0.5},
        "eds_grid": {"grid": [6, 6]}}


def test_an_eds_grids_page_carries_every_points_values_and_the_physics():
    res, f = _done({"m": GRID})
    r = res["studies"]["m"]
    assert r["ok"], r
    mj = store.read_json(f / "m_maps.json")
    assert mj["kv"] == pytest.approx(15.0) and mj["live_s"] == 0.5 and set(mj["families"]) == set(mj["elements"])
    html = (f / r["files"]["html"]).read_text(encoding="utf-8")
    pts = _cfg(html)["layers"]["points"]
    assert pts["live_s"] == 0.5 and set(pts["elements"]) == set(mj["elements"])
    for el, d in pts["elements"].items():
        assert len(d["v"]) == 36 and d["A"] == eds.ATOMIC_WEIGHT[el]
        assert d["sens"] == pytest.approx(eds.sensitivity(el, d["family"], 15.0))
        assert d["v"] == [round(float(v), 1) for row in mj["maps"][el] for v in row]     # row by row
    for u in ("counts", "pct", "cps", "wt"):
        assert f'data-u="{u}"' in html
    assert "approximate weight %" in html and "no matrix correction" in html


def test_a_redraw_of_maps_saved_before_finds_the_physics_in_the_run():
    res, f = _done({"m": GRID})
    mj = store.read_json(f / "m_maps.json")
    for k in ("kv", "live_s", "families"):
        mj.pop(k)
    store.write_json(f / "m_maps.json", mj)                       # as before 2026.12.07.6
    q = overlay._quant_for(f, "m", res["studies"]["m"], mj)
    assert q["kv"] == pytest.approx(15.0) and q["live_s"] == 0.5 and q["families"]
    o = overlay.again(f, "m")
    pts = _cfg((f / o["files"]["html"]).read_text(encoding="utf-8"))["layers"]["points"]
    assert pts and pts["kv"] == pytest.approx(15.0)


def test_a_montages_page_has_its_point_index_and_a_redraw_reads_the_kv_from_its_sum():
    mt = {"kind": "montage", "acquire": {"size_px": [256, 160], "frames": 1, "hfw_um": 200}, "eds": {"live_s": 0.5},
          "montage": {"tiles": [2, 2], "overlap": 0.15, "eds_grid": [3, 3]}}
    res, f = _done({"mt": mt})
    r = res["studies"]["mt"]
    assert r["ok"], r
    lay = _cfg((f / r["files"]["html"]).read_text(encoding="utf-8"))["layers"]
    n = len(next(iter(lay["points"]["elements"].values()))["v"])
    assert n == 4 * 9
    ix = np.frombuffer(__import__("base64").b64decode(lay["index"]), dtype="<u2")
    assert ix.size == lay["nx"] * lay["ny"] and set(np.unique(ix)) <= set(range(n)) | {65535}
    mj = store.read_json(f / "mt_maps.json")
    for k in ("kv", "live_s", "families"):
        mj.pop(k)
    q = overlay._quant_for(f, "mt", r, mj)                         # the montage's results keep no kV: its .msa does
    assert q["kv"] == pytest.approx(15.0) and q["live_s"] == 0.5


def _page_wt(pt, p=0):
    """The page's own arithmetic (relief.py), done here as the page does it: k = net / sens; then, with the
    absorption terms, w = k / f(chi) normalised, iterated (2026.12.07.11)."""
    E = pt["elements"]
    k = {el: max(d["v"][p], 0) / d["sens"] for el, d in E.items() if d["sens"] > 0}
    w = {el: v / sum(k.values()) for el, v in k.items()}
    if pt.get("csc"):
        for _ in range(60):
            h = sum(w[j] * E[j]["ab"]["hA"] for j in w)
            nw = {}
            for el in k:
                a, f = E[el]["ab"], 0.0
                for wl, mu in a["lines"]:
                    x = pt["csc"] * sum(w[j] * mu.get(j, 0) for j in w) / a["sigma"]
                    f += wl / ((1 + x) * (1 + h / (1 + h) * x))
                nw[el] = k[el] / f
            t = sum(nw.values())
            nw = {el: v / t for el, v in nw.items()}
            d = max(abs(nw[el] - w[el]) for el in w)
            w = nw
            if d < 1e-8:
                break
    return {el: 100 * v for el, v in w.items()}


@pytest.mark.parametrize("kv, maps, fams", [
    (15.0, {"Mo": 197.59, "S": 392.75}, {"Mo": "L", "S": "K"}),
    (5.0, {"C": 2949.67, "N": 187.2, "O": 169.87}, {"C": "K", "N": "K", "O": "K"}),     # a carbon film, 2026-12-07
    (15.0, {"Si": 900.0, "O": 300.0, "Fe": 120.0}, {"Si": "K", "O": "K", "Fe": "K"})])
def test_the_page_computes_the_weight_percent_as_the_model(kv, maps, fams):
    pt = overlay.point_values({el: np.array([[v]]) for el, v in maps.items()},
                              {"kv": kv, "families": fams, "live_s": 1.0})
    assert pt["csc"] and all("ab" in d for d in pt["elements"].values())
    ref, _ = eds.approx_composition(maps, fams, kv)
    assert _page_wt(pt) == pytest.approx(ref, abs=0.02)
