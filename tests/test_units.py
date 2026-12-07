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


def test_the_page_computes_the_weight_percent_as_the_model():
    # the page's own arithmetic, done here as the page does it: k = net / sens, weight % = 100 k / sum k
    pts = {"Mo": {"sens": eds.sensitivity("Mo", "L", 15.0), "A": eds.ATOMIC_WEIGHT["Mo"], "v": [197.59]},
           "S": {"sens": eds.sensitivity("S", "K", 15.0), "A": eds.ATOMIC_WEIGHT["S"], "v": [392.75]}}
    k = {el: d["v"][0] / d["sens"] for el, d in pts.items()}
    wt = {el: 100 * v / sum(k.values()) for el, v in k.items()}
    ref, _ = eds.approx_composition({"Mo": 197.59, "S": 392.75}, {"Mo": "L", "S": "K"}, 15.0)
    assert wt == pytest.approx(ref)
