"""2026.12.09.6: from V9 at the XL (2026-12-09, .5): the particles question still said "the beam parked on each" for
an insulating sample, whose spectra are rastered; the stale-start message said "2_offset give"."""
import threading
import time

import pytest

from phenom_translator import api, fake, runner, store

IMG = {"acquire": {"size_px": [512, 512], "frames": 2, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(sed={"present": True, "state": "Disabled"}, bad_images=[])


def _question(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    api.confirm(f.name, "no")
    t.join(10)
    return q


def test_the_particles_question_says_how_the_beam_is_placed():
    q = _question({"pa": {**IMG, "kind": "particles", "sample": {"insulating": True}, "eds": {"raster_um": 8}}})
    assert "a square of up to 8 µm, no wider than half the particle, scanned on each" in q and "parked" not in q, q
    assert "brought to it by the stage and back" in q
    q = _question({"pa": {**IMG, "kind": "particles", "eds": {}}})
    assert "the beam parked on each" in q, q


def _done(studies):
    import os
    os.environ["PHNT_CONFIRM"] = "never"
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json")


def test_a_particle_the_beam_cannot_be_put_on_is_skipped_and_the_rest_go_on(monkeypatch):
    # V9 at the XL (2026-12-09): one raster that ran outside the frame ended the whole particle study
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    orig, calls = runner.Run._raster, []

    def once(self, x, y, side, hfw):
        calls.append((x, y))
        if len(calls) == 1:
            raise RuntimeError("the raster runs outside the scanned frame")
        return orig(self, x, y, side, hfw)

    monkeypatch.setattr(runner.Run, "_raster", once)
    res = _done({"pa": {**IMG, "kind": "particles", "sample": {"insulating": True},
                        "eds": {"live_s": 0.5, "max_spots": 3}}})
    p = res["studies"]["pa"]
    assert p["ok"], p
    sk = [q for q in p["largest"] if "runs outside the scanned frame" in (q.get("eds") or {}).get("skipped", "")]
    assert len(sk) == 1 and p["eds"]["spectra"] >= 1


def test_rastered_particles_near_the_frame_edge_are_brought_in_by_the_stage(monkeypatch):
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    # the XL's live view reads 960 x 600 while the raster's frame is 960 x 540 (the profile's live_view_px)
    vm = fake.state()["viewing_mode"]
    fake.set_state(viewing_mode={**vm, "size_px": [960, 600]})
    from phenom_translator import analysis
    orig = analysis.particles

    def edge(*a, **k):                     # the largest particle 30 µm wide at y -0.29 of the 100 µm field, as V9's
        r = orig(*a, **k)
        if r["particles"]:
            r["particles"][0].update(spot_dx_um=0.0, spot_dy_um=-29.0, dx_um=0.0, dy_um=-29.0, minor_um=30.0)
        return r

    monkeypatch.setattr(analysis, "particles", edge)
    res = _done({"pa": {**IMG, "kind": "particles", "sample": {"insulating": True},
                        "eds": {"live_s": 0.5, "max_spots": 8, "raster_um": 20}}})
    p = res["studies"]["pa"]
    assert p["ok"], p
    first = p["largest"][0]["eds"]
    assert first["beam"]["mode"] == "raster" and first["beam"].get("stage"), first     # brought in by the stage
    for q in p["largest"]:
        e = q.get("eds") or {}
        b = e.get("beam") or {}
        if b.get("mode") == "raster" and not b.get("stage"):
            half = 0.5 * b["raster_um"] / 100.0                    # the field is 100 µm
            assert abs(e["at"][1]) + half <= 0.5 * 540 / 960 + 1e-6 and abs(e["at"][0]) + half <= 0.5 + 1e-6
    fake.set_state(viewing_mode={**vm, "size_px": [960, 540]})
