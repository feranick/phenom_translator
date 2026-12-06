"""Phase 7, step 5 on the fake XL: a montage with an EDS grid on each tile, the maps placed where the tiles were
stitched, drawn on the mosaic and on its 3D page."""
import json
import re
import threading

import numpy as np
import pytest

from phenom_translator import api, fake, overlay, plan, profile, runner, store

IMG = {"acquire": {"size_px": [256, 160], "frames": 1, "hfw_um": 200}}
MT = {**IMG, "kind": "montage", "eds": {"live_s": 0.5}, "montage": {"tiles": [2, 2], "overlap": 0.15, "eds_grid": [4, 4]}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, stage_error_m=1e-6)


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    return f, t


def _done(studies):
    f, t = _run(studies)
    t.join(180)
    return store.read_json(f / "results.json"), f


def test_a_montage_with_eds_grids_maps_every_tile_and_draws_them_on_the_mosaic():
    res, f = _done({"mt": MT})
    m = res["studies"]["mt"]
    assert m["ok"], m
    e = m["eds"]
    assert e["grid"] == [4, 4] and e["points"] == 2 * 2 * 16 and e["area"][0] == pytest.approx(0.85)
    assert e["elements"] and set(e["range_per_point"]) == set(e["elements"])
    stack = np.load(f / m["files"]["maps_npy"])
    assert stack.shape == (len(e["elements"]), 4, 4, 4)
    mj = store.read_json(f / m["files"]["maps_json"])
    assert mj["tile_order"] == [[0, 0], [1, 0], [1, 1], [0, 1]]          # snake
    for k in ("overlay", "overlay_dominant", "overlay_json", "html", "sum_msa"):
        assert (f / m["files"][k]).exists(), k
    assert m["overlay"]["elements"] and m["overlay"]["cells"] == "blocks"
    html = (f / m["files"]["html"]).read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const C=(\{.*?\}), TEX=", html).group(1))
    assert cfg["layers"]["names"] == m["overlay"]["elements"] and cfg["layers"]["rect"] == [0.0, 0.0, 1.0, 1.0]
    assert "a grid on each tile" in html and 'id="lmix"' in html
    # the live view's 16:10 frame holds the tiles' 16:10 share: no band without points
    assert not any("band between tile rows" in w for w in m.get("warnings", []))
    # each tile's time with its spectra
    assert all(p["seconds"]["eds"] > 0 for p in m["points"]) and m["seconds_in"]["eds"] > 0
    # the grid's points learned for the estimate
    assert store.read("point_times.json")["last"]["points"] == 64


def test_square_tiles_leave_a_band_said_in_a_warning():
    res, f = _done({"mt": {**MT, "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 200}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert any("band between tile rows" in w for w in m["warnings"]), m.get("warnings")
    assert m["eds"]["area"][1] < 0.85


def test_montage_index_places_each_tiles_cells_where_it_was_stitched():
    pos = {(0, 0): (0.0, 0.0), (1, 0): (85.0, 0.0)}
    xs = [-0.85 / 2 + (i + 0.5) * 0.85 / 2 for i in range(2)]
    idx = overlay.montage_index((100, 185), pos, [(0, 0), (1, 0)], (100, 100), 1.0, xs, xs, 0.85, 0.85)
    # tile 0's cells from x 7.5 to 92.5, tile 1's from 92.5 to 177.5: they meet, no gap and no overlap
    row = idx[50]
    assert row[5] == -1 and row[10] in (2, 3) and row[100] in (4 + 2, 4 + 3) and row[180] == -1
    assert set(np.unique(idx)) == {-1, *range(8)}


def test_the_question_and_estimate_count_every_tiles_points(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f, t = _run({"mt": MT})
    import time
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "a 4 x 4 grid of EDS spot spectra on each tile after its image (0.5 s live each, 64 in all" in q
    api.confirm(f.name, "no")
    t.join(20)
    e = plan.estimate("montage", MT, profile.load())
    assert e["parts_s"]["spectra"] == pytest.approx(64 * (plan.spectrum_s(MT["eds"], profile.load())
                                                          + profile.load()["timing"]["spot_move_s"]), rel=0.01)


def test_montage_eds_validation():
    v = api.validate({"a": {**IMG, "kind": "montage", "eds": {"live_s": 0.5}, "montage": {"tiles": [2, 2]}},
                      "b": {**MT, "eds": {"live_s": 0.5, "spots": [[0, 0]]}},
                      "c": {**MT, "montage": {"tiles": [20, 20], "eds_grid": [64, 64]}}})
    assert any("goes with montage.eds_grid" in x for x in v["a"]["errors"])
    assert any("eds.spots do not go with a montage" in x for x in v["b"]["errors"])
    assert any("exceed limits.eds_points_max" in x or "montage_tiles_max" in x for x in v["c"]["errors"])
    assert api.validate({"m": MT})["m"]["ok"]


def test_a_montages_grids_drawn_again_and_its_counts(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "PIL", None)          # the PC's phnt has no Pillow
    res, f = _done({"mt": MT})
    m = res["studies"]["mt"]
    assert (f / m["files"]["counts_png"]).exists() and (f / m["files"]["heights_npy"]).exists()
    assert m["eds"]["counts_per_point"]["median"] > 0
    assert len(store.read_json(f / m["files"]["maps_json"])["counts"]) == 64
    el = m["overlay"]["elements"][0]
    o = api.overlay(f"{f.name}/mt", el, {el: "red"}, 0.8)
    assert o["ok"], o
    assert o["as"] == "mt_r1" and o["overlay"]["elements"] == [el] and o["overlay"]["colors"][el] == [228, 26, 28]
    for k in ("overlay", "overlay_dominant", "overlay_json", "html"):
        assert (f / o["files"][k]).exists(), k
    html = (f / o["files"]["html"]).read_text(encoding="utf-8")
    assert "a grid on each tile" in html and json.loads(re.search(r"const C=(\{.*?\}), TEX=", html).group(1))["layers"]["names"] == [el]
    assert "blocks" in api.overlay(f"{f.name}/mt", cells="smooth")["error"]
    assert "no topography" in api.overlay(f"{f.name}/mt", relief="topography")["error"]


def test_on_a_stage_grid_the_rest_is_made_by_image_shift_and_put_back_at_the_end():
    # O7/O8 at the XL (2026-12-05): the stage lands on a 10 µm grid; the Phenom UI makes the rest by image shift (the
    # shift read (4.21, 2.51) µm, O8's offset); the stage position read back includes it
    fake.set_state(stage_grid_m=10e-6, stage={"mode": "Rest", "x_m": 1e-3 + 4.21e-6, "y_m": 2.51e-6},
                   image_shift_m=[4.21e-6, 2.51e-6])
    res, f = _done({"mv": {"kind": "move", "move": {"x_um": 85, "y_um": 53.125}},
                    "mt": {**IMG, "kind": "montage", "acquire": {"size_px": [256, 160], "frames": 1, "hfw_um": 100},
                           "montage": {"tiles": [2, 2], "overlap": 0.15}}})
    mv = res["studies"]["mv"]
    assert mv["ok"] and mv["error_um"] < 0.05 and mv["image_shift_um"] is not None, mv
    m = res["studies"]["mt"]
    assert m["ok"] and m["step_um"] == [85.0, 53.125]                       # any step: no snapping
    assert all(p["error_um"] < 0.05 for p in m["points"]), [p["error_um"] for p in m["points"]]
    # home again with its own shift: the view where it was left
    st = api.instrument()
    assert st["stage"]["x_m"] == pytest.approx(1e-3 + 4.21e-6, abs=2e-8)
    assert st["image_shift"]["xy_m"] == pytest.approx([4.21e-6, 2.51e-6], abs=2e-8)
    assert res["restored"]["image_shift_um"] == pytest.approx([4.21, 2.51], abs=0.02)


def test_without_image_shift_a_montages_steps_are_whole_multiples_of_the_grid(monkeypatch):
    # 2026.12.05.8's way, kept for ranges.fine_by_image_shift false
    p = profile.load()
    p["ranges"]["fine_by_image_shift"] = False
    assert plan.montage_step(100, 62.5, 0.15, p) == (80.0, 50.0)
    assert plan.montage_step(100, 62.5, 0.15, profile.load()) == (85.0, 53.125)
    monkeypatch.setattr(profile, "load", lambda *a, **k: p)
    v = api.validate({"a": {"kind": "montage", "acquire": {"hfw_um": 12, "size_px": [1920, 1200]},
                            "montage": {"tiles": [2, 2]}}})
    assert any("10 µm grid" in e and "hfw_um 18.8 or more" in e for e in v["a"]["errors"])
    fake.set_state(stage_grid_m=10e-6)
    res, f = _done({"mv": {"kind": "move", "move": {"x_um": 85, "y_um": 0}}})
    assert 4.0 < res["studies"]["mv"]["error_um"] < 6.0                 # the stage's grid alone
    assert "image_shift_um" not in res["studies"]["mv"]


def test_a_move_in_another_mode_and_the_image_shift_read(monkeypatch):
    # O9 (2026-12-05): whether the XL's stage lands off its 10 µm grid in the Phenom's other move modes
    res, f = _done({"1_mv": {"kind": "move", "move": {"x_um": 3, "y_um": 0, "mode": "raw"}},
                    "2_img": {**IMG, "kind": "image"}})
    mv = res["studies"]["1_mv"]
    assert mv["ok"] and mv["mode"] == "raw" and mv["target_um"] == [3.0, 0.0]
    assert "xy_m" in api.instrument()["image_shift"]
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    g, t = _run({"1_mv": {"kind": "move", "move": {"x_um": 3, "mode": "auto"}}})
    import time
    end = time.time() + 10
    while store.read_json(g / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    assert "(auto: not backlash-corrected, so less accurate" in store.read_json(g / "state.json")["question"]
    api.confirm(g.name, "no")
    t.join(20)
    assert not api.validate({"m": {"kind": "move", "move": {"x_um": 3, "mode": "jog"}}})["m"]["ok"]


def test_an_eds_grids_image_takes_the_live_views_shape():
    # R1 at the XL (2026-12-06): a square image, the spots kept to the live view's 16:9 frame: a band of cells
    fake.set_state(viewing_mode={**fake.state().get("viewing_mode", {}), "size_px": [1920, 1080]})
    res, f = _done({"gr": {"kind": "eds_grid", "acquire": {"hfw_um": 100, "frames": 1}, "eds": {"live_s": 0.5},
                           "eds_grid": {"grid": [4, 4]}},
                    "gs": {"kind": "eds_grid", "acquire": {"hfw_um": 100, "frames": 1, "size_px": [512, 512]},
                           "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}})
    gr, gs = res["studies"]["gr"], res["studies"]["gs"]
    assert gr["ok"] and gr["area"] == [1.0, 0.5625]
    from phenom_translator import render
    assert render.read_tiff((f / gr["files"]["tiff"]).read_bytes()).shape[:2] == (576, 1024)    # 16:9, fills
    assert render.read_tiff((f / gs["files"]["tiff"]).read_bytes()).shape[:2] == (512, 512)     # as asked
