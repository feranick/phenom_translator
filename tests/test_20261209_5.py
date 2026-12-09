"""2026.12.09.5: from the baking soda and Kapton on the XL (2026-12-09, .4).
- after the holder was reloaded, phnt's record of the stage under the SEM was 18 mm off; a move by an offset from it
  went into an empty socket, 25 mm from the stub the question named. Now: once under the SEM the start is checked
  against the record, and a request with positions from the start stops before anything moves;
- in that empty socket the image was pure noise, and 100 'particles' were counted with 8 spectra of nothing: a
  particle count on a noise-only image is refused;
- particle spectra parked the beam on an insulator although eds.beam raster was asked: they honour it now;
- particles outside the 16:9 live frame (6 of the 14 largest) got no spectrum: the stage brings those at least
  10 µm wide to the frame's centre, and goes back before the next;
- packed grains touched and were counted as few 'particles': touching blobs are split (watershed), lines (a grid,
  a scratch) are not."""
import math
import threading
import time

import numpy as np
import pytest

from phenom_translator import adapter, analysis, api, fake, runner, store
from phenom_translator.runner_lock import STAGE_MEMORY

IMG = {"acquire": {"size_px": [512, 512], "frames": 2, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, stage_error_m=1e-6, bad_images=[])


def _done(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json")


def _record(x_m, y_m):
    hid = str((adapter.get().holder() or {}).get("id") or "unknown")
    store.write_json(store.path(STAGE_MEMORY), {hid: {"x_m": x_m, "y_m": y_m, "time": time.time()}})


def test_a_move_from_a_stale_start_stops_before_moving():
    # the record says (-7.6, 2.2) mm; under the SEM the stage is at (0, 0): the holder was reloaded
    _record(-0.0076, 0.0022)
    fake.set_state(operational_mode="LiveNavCam", stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0})
    res = _done({"1_go": {"kind": "move", "move": {"x_um": 3000, "y_um": -2000, "stay": True}},
                 "2_im": {**IMG, "kind": "image"}})
    assert "nothing was moved" in res["stopped"] and "7.9 mm from the start" in res["stopped"], res["stopped"]
    assert res["start_check"]["off_mm"] == pytest.approx(7.91, abs=0.02)
    st = fake.state()["stage"]
    assert math.hypot(st["x_m"], st["y_m"]) < 1e-4                       # not moved
    assert "2_im" not in res.get("studies", {}) or not res["studies"]["2_im"].get("ok")


def test_an_image_from_a_stale_start_goes_ahead_and_says_so():
    _record(-0.0076, 0.0022)
    fake.set_state(operational_mode="LiveNavCam", stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0})
    res = _done({"im": {**IMG, "kind": "image"}})
    assert res["studies"]["im"]["ok"]
    assert any("from the start the question gave" in w for w in res["studies"]["im"].get("warnings", []))


def test_a_start_that_matches_the_record_says_nothing():
    _record(0.0001, -0.0001)
    fake.set_state(operational_mode="LiveNavCam", stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0})
    res = _done({"1_go": {"kind": "move", "move": {"x_um": 200, "y_um": 0}}, "2_im": {**IMG, "kind": "image"}})
    assert "stopped" not in res and res["studies"]["2_im"]["ok"] and "start_check" not in res


def test_no_particles_are_counted_in_noise():
    fake.set_state(bad_images=["noise"])
    res = _done({"pa": {**IMG, "kind": "particles", "eds": {"live_s": 0.5, "max_spots": 4}}})
    p = res["studies"]["pa"]
    assert not p["ok"] and "no particles counted" in p["error"] and "empty socket" in p["error"], p


def test_particle_spectra_on_an_insulator_are_rastered_within_the_particle():
    res = _done({"pa": {**IMG, "kind": "particles", "sample": {"insulating": True},
                        "eds": {"live_s": 0.5, "max_spots": 3, "raster_um": 20}}})
    p = res["studies"]["pa"]
    assert p["ok"] and p["eds"]["beam"] == "raster", p["eds"]
    for q in p["largest"]:
        b = (q.get("eds") or {}).get("beam")
        if b:
            assert b["mode"] == "raster" and b["raster_um"] <= 0.5 * q["minor_um"] + 0.01, (b, q["minor_um"])


def test_particles_outside_the_frame_are_reached_by_the_stage_and_it_comes_back():
    fake.set_state(stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0})
    res = _done({"pa": {**IMG, "kind": "particles", "eds": {"live_s": 0.5, "max_spots": 8}}})
    p = res["studies"]["pa"]
    assert p["ok"], p
    for q in p["largest"]:
        e = q.get("eds") or {}
        if e.get("skipped"):
            assert q["minor_um"] < 10.0 and "too small to reach by the stage" in e["skipped"], (q["minor_um"], e)
        if e.get("elements"):
            assert e["elements"][0] in ("Fe", "Ni"), e         # every spectrum on its particle (not the substrate)
        if (e.get("beam") or {}).get("stage"):
            assert q["minor_um"] >= 10.0


def _discs(centres, r, shape=(200, 300)):
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]]
    m = np.zeros(shape, bool)
    for cx, cy in centres:
        m |= (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r
    return m


def test_touching_grains_are_split_and_a_bar_is_not():
    two = _discs([(100, 100), (140, 100)], 25)                 # overlapping by 10 px
    lab, n = analysis.separate(two, 10)
    assert n == 2
    bar = np.zeros((200, 300), bool)
    bar[95:105, 20:280] = True
    bar[20:180, 145:155] = True                               # a cross of 10 px bars
    lab, n = analysis.separate(bar, 4)
    assert n == 1
    img = np.where(two, 200, 30).astype(np.uint8)
    assert analysis.particles(img, 1.0, "auto", 5.0, True, 50)["stats"]["count"] == 2
    assert analysis.particles(img, 1.0, "auto", 5.0, True, 50, split=False)["stats"]["count"] == 1
