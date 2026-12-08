"""2026.12.07.13: what step 5 at the XL found (2026-12-07 evening, the bare 36-stub holder, .12).
- study_status left out beam_on_s;
- a move to a point of an image, asked under the NavCam: the question's distance from the NavCam's fixed reading
  ("up to 55.73 mm" for moves up to ~62 mm from the start), and no stage position, only the fractions;
- at 5 kV on NiP, O Ka named V La (V K not excited: nothing to rule V out)."""
import math
import os
import threading
import time

import numpy as np
import pytest

from phenom_translator import api, eds, fake, images, profile, render, runner, store
from phenom_translator.runner_lock import STAGE_MEMORY


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem")


# ---- identification ----------------------------------------------------------------------------------------------

def _spec(kv):
    return {"kv": kv, "mn_fwhm_ev": 128.0, "counts": np.zeros(2048), "offset_ev": -56.2, "ev_per_ch": 9.86}


def test_o_ka_is_not_named_v_la_at_5kv():
    # run_20261207_214041_6028fe, 2_field5: NiP at 5 kV, O Ka read 8 eV low (0.513 keV); .12 named it V La
    found = [{"energy_ev": 843.0, "area": 80000.0, "z": 200.0}, {"energy_ev": 2005.0, "area": 5000.0, "z": 50.0},
             {"energy_ev": 270.0, "area": 9000.0, "z": 40.0}, {"energy_ev": 513.0, "area": 2500.0, "z": 20.0}]
    got = {(e["element"], e["family"]): e for e in eds.identify(_spec(5.0), found)["elements"]}
    assert ("O", "K") in got and not any(el == "V" for el, _ in got)
    assert "V La" in got[("O", "K")]["alternatives"]


@pytest.mark.parametrize("comp, want, never_", [({"Fe": 0.7, "O": 0.3}, {"Fe", "O"}, {"F"}),
                                                ({"Ni": 0.8, "P": 0.1, "C": 0.08, "O": 0.02}, {"Ni", "P", "C", "O"}, {"V"})])
def test_other_l_lines_at_5kv_are_kept(comp, want, never_):
    # the rule is for C, N, O only: Fe L at 5 kV (Fe K not excited) is not F K
    r = eds.analyse(fake.eds_spectrum(comp, 5.0, 20, seed=3))
    names = {e["element"] for e in r["elements"]}
    assert want <= names and not (names & never_)


# ---- status ------------------------------------------------------------------------------------------------------

def test_study_status_shows_beam_on_time():
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {}})
    store.write_json(f / "state.json", {"request": f.name, "state": "done"})
    store.write_json(f / "results.json", {"request": f.name, "studies": {}, "state": "done", "beam_on_s": 123.4})
    assert api.study_status(f.name)["beam_on_s"] == 123.4


# ---- the question for a move picked on an image, under the NavCam -----------------------------------------------

def _xl36_picture(sock, w=912, mm_per_px=99.6 / 912):
    yy, xx = np.mgrid[0:w, 0:w].astype(float)
    img = 165 + 25 * np.sin(xx / 9.0)
    for X, Y in sock.values():
        px, py = w / 2 - 0.5 + X / mm_per_px, w / 2 - 0.5 - Y / mm_per_px
        img[(xx - px) ** 2 + (yy - py) ** 2 <= (1.5 / mm_per_px) ** 2] = 25
    return np.clip(img, 0, 255).astype(np.uint8)


def test_the_question_measures_from_the_start_and_names_the_stage_position():
    t = str(profile.load()["instrument"]["holder_type"])
    assert profile.holder_grid(t, "xl-36", 15.35, 12.7, references={})["ok"]
    sock = images._sockets()
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {}})
    render.png(f / "nc.png", _xl36_picture(sock))
    store.write_json(f / "nc.json", {"study": "nc", "navcam": {"size_px": [912, 912]}, "meta": {"stage_m": [0, 0]}})
    geo = images.geometry(f.name, "nc")
    at = geo["matched"]["i"]                                            # socket i: ~(0, 0) mm
    X, Y = images.point_mm(geo, at)
    # under the NavCam (the stage reads its fixed (0, 0)); the start, phnt's record: (-7.6, 2.2) mm
    from phenom_translator import adapter
    hid = str((adapter.get().holder() or {}).get("id") or "unknown")
    store.write_json(store.path(STAGE_MEMORY), {hid: {"x_m": -0.0076, "y_m": 0.0022, "time": time.time()}})
    fake.set_state(operational_mode="LiveNavCam", stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0})
    os.environ["PHNT_CONFIRM"] = "request"
    g = api._new_folder()
    store.write_json(g / "request.json", {"request": g.name,
                                          "studies": {"go": {"kind": "move", "move": {"image": f"{f.name}/nc", "at": at}}}})
    store.write_json(g / "state.json", {"request": g.name, "state": "queued"})
    th = threading.Thread(target=runner.Run(g).run, daemon=True)
    th.start()
    end = time.time() + 10
    while store.read_json(g / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(g / "state.json").get("question")
    api.confirm(g.name, "no")
    th.join(10)
    os.environ["PHNT_CONFIRM"] = "never"
    assert f", stage ({X:.3f}, {Y:.3f}) mm" in q, q                    # the target in stage mm
    d = math.hypot(X + 7.6, Y - 2.2)                                    # from the start, not the NavCam's (0, 0)
    assert d > 7.0 and f"up to {d:.2f} mm" in q, q
