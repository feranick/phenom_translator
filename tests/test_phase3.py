"""Phase 3 on the fake XL, against what the fake sample is: a 50 µm copper grid (3 µm bars) on carbon with round
particles of radius 2-7 µm (diameters 4-14 µm) in 20 µm cells; the stage has a small random error."""
import math
import threading

import numpy as np
import pytest

from phenom_translator import analysis, api, fake, render, runner, store

IMG = {"kind": "image", "acquire": {"size_px": [512, 512], "frames": 2, "hfw_um": 300}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(sed={"present": True, "state": "Disabled"}, stage_error_m=2e-6)


def _done(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    t.join(120)
    return store.read_json(f / "results.json"), f


def test_a_montage_is_stitched_by_its_overlaps_and_the_stage_comes_home():
    home = dict(fake.state()["stage"])
    res, f = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [3, 2], "overlap": 0.15}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert m["tiles"] == [3, 2] and len(m["tile_files"]) == 6
    assert m["stitch"]["measured_pairs"] == m["stitch"]["all_pairs"] == 7 and m["stitch"]["residual_px"] < 1.0
    # where the time went, per tile and in all (the estimate's parts, measured)
    assert set(m["seconds_in"]) == {"move", "focus", "image", "save"}
    assert all(set(p["seconds"]) == set(m["seconds_in"]) for p in m["points"])
    side = store.read_json(f / "mt.json")
    pos = side["montage"]["positions"]
    # the tiles' stitched offsets agree with the stage's read-back positions (the fake reports its true position)
    px = m["pixel_um"]
    t00 = next(t for t in m["points"] if t["tile"] == [0, 0])
    for t in m["points"]:
        i, j = t["tile"]
        want = ((t["at_um"][0] - t00["at_um"][0]) / px, -(t["at_um"][1] - t00["at_um"][1]) / px)
        got = (pos[f"{i},{j}"][0] - pos["0,0"][0], pos[f"{i},{j}"][1] - pos["0,0"][1])
        assert math.dist(want, got) < 1.0, (t["tile"], want, got)
    w, h = m["mosaic_px"]
    assert render.read_png_size((f / "mt.png").read_bytes()) == (w, h)
    # within the fake stage's error (±2 µm an axis, ~5 px, over two steps; a correcting move draws again)
    assert abs(w - (512 + 2 * 512 * 0.85)) < 16 and abs(h - (512 + 512 * 0.85)) < 16
    assert math.dist((fake.state()["stage"]["x_m"], fake.state()["stage"]["y_m"]), (home["x_m"], home["y_m"])) < 3e-6


def test_a_montage_stopped_part_way_keeps_its_tiles(monkeypatch):
    fake.set_state(acq_time_s=0.2)
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {
        "mt": {**IMG, "kind": "montage", "montage": {"tiles": [4, 4]}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    import time
    end = time.time() + 20
    while store.read_json(f / "state.json").get("point", 0) < 3 and time.time() < end:
        time.sleep(0.02)
    api.cancel(f.name)
    t.join(30)
    res = store.read_json(f / "results.json")
    m = res["studies"]["mt"]
    assert res["state"] == "stopped" and m["stopped"] and 3 <= m["points_done"] < 16 and m["of"] == 16


def test_a_series_measures_drift_and_brightness():
    res, f = _done({"s": {**IMG, "kind": "series", "series": {"count": 4, "interval_s": 0}}})
    s = res["studies"]["s"]
    assert s["ok"] and len(s["images"]) == 4 and s["images"][0]["drift_um"] == [0.0, 0.0]
    assert s["drift"]["um"] < 0.5 and abs(s["brightness_change"]) < 0.05        # the fake does not drift
    assert all(r["match"] > 12 for r in s["images"][1:])


def test_a_series_sees_a_drift():
    # a drift of the stage between images, as the sample would drift: the series sees it in µm, with its direction
    orig = fake.FakeAdapter.acquire_sem
    count = {"n": 0}

    def drifting(self, acq):
        st = fake.state()["stage"]
        fake.set_state(stage={**st, "x_m": st["x_m"] + 1e-6, "y_m": st["y_m"] - 0.5e-6})
        count["n"] += 1
        return orig(self, acq)
    fake.FakeAdapter.acquire_sem = drifting
    try:
        res, f = _done({"s": {**IMG, "kind": "series", "series": {"count": 4}}})
    finally:
        fake.FakeAdapter.acquire_sem = orig
    d = res["studies"]["s"]["images"][-1]["drift_um"]
    assert d[0] == pytest.approx(3.0, abs=0.3) and d[1] == pytest.approx(-1.5, abs=0.3)


def test_a_grid_calibration_finds_the_pixel_size_and_the_stage_axes():
    res, f = _done({"c": {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 50},
                          "acquire": {"size_px": [1024, 1024], "frames": 2, "hfw_um": 400}}})
    c = res["studies"]["c"]
    assert c["ok"], c
    assert abs(c["pixel_scale_error"]) < 0.002 and abs(c["grid"]["angle_deg"]) < 0.2
    assert c["stage_x"]["scale"] == pytest.approx(1.0, abs=0.02) and abs(c["stage_x"]["angle_deg"]) < 0.5
    assert c["stage_y"]["scale"] == pytest.approx(1.0, abs=0.02) and abs(c["stage_y"]["angle_deg"]) < 0.5
    assert store.read("calibration.json")["grid"]["pixel_um_measured"] == c["pixel_um_measured"]


def test_a_grid_calibration_given_twice_the_pitch_says_the_grid_is_finer():
    res, f = _done({"c": {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 100},
                          "acquire": {"size_px": [1024, 1024], "frames": 2, "hfw_um": 600}}})
    c = res["studies"]["c"]
    assert not c["ok"] and "looks like 50 µm" in c["error"]


def test_a_grid_calibration_with_a_wrong_pitch_says_so():
    # 30 µm: no period of the fake sample near it (the grid is 50 µm, the particles' cells 20 µm)
    res, f = _done({"c": {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 30},
                          "acquire": {"size_px": [1024, 1024], "frames": 2, "hfw_um": 400}}})
    c = res["studies"]["c"]
    assert not c["ok"] and "no 30.0 µm grid found" in c["error"]


def test_stage_repeatability():
    res, f = _done({"r": {"kind": "calibration", "calibration": {"target": "stage_repeatability", "repeats": 3,
                                                                  "distance_um": 800},
                          "acquire": {"size_px": [512, 512], "frames": 2, "hfw_um": 100}}})
    r = res["studies"]["r"]
    assert r["ok"] and len(r["returns"]) == 3
    # the fake's stage error is ±2 µm each way per move: the returns scatter within that, and the analysis sees it
    assert r["max_um"] < 6.0
    for b in r["returns"]:
        want = (b["read_back_um"][0] - res["studies"]["r"]["returns"][0]["read_back_um"][0], 0)
        assert b["match"] > 12


def test_particles_sizes_match_the_fake_sample():
    res, f = _done({"p": {**IMG, "kind": "particles", "acquire": {"size_px": [1024, 1024], "frames": 4,
                                                                    "hfw_um": 400},
                          "particles": {"min_diameter_um": 2.0, "max_particles": 500}}})
    p = res["studies"]["p"]
    assert p["ok"], p
    st = p["stats"]
    # the fake's diameters: uniform 4-14 µm (touching neighbours count as one: a few up to ~20 µm)
    assert st["count"] > 80 and 3.5 < st["min_um"] and st["max_um"] < 21.0 and 8.0 < st["median_um"] < 10.0
    lines = (f / "p_particles.csv").read_text().splitlines()
    assert lines[0].startswith("n,diameter_um") and len(lines) == st["count"] + 1
    assert render.read_png_size((f / "p_outlines.png").read_bytes()) == (1024, 1024)
    big = p["largest"][0]
    assert big["diameter_um"] == st["max_um"] and len(big["stage_mm"]) == 2


def test_particle_positions_are_the_sample_positions():
    # the same particle imaged with the stage moved by 30 µm in x: its stage position stays put
    res1, _ = _done({"p": {**IMG, "kind": "particles", "points": None, "acquire": {"size_px": [1024, 1024],
                                                                                    "frames": 4, "hfw_um": 400}}})
    st = fake.state()["stage"]
    fake.set_state(stage={**st, "x_m": st["x_m"] + 30e-6})
    res2, _ = _done({"p": {**IMG, "kind": "particles", "acquire": {"size_px": [1024, 1024], "frames": 4,
                                                                    "hfw_um": 400}}})
    a = {tuple(q["stage_mm"]): q["diameter_um"] for q in res1["studies"]["p"]["largest"]}
    b = res2["studies"]["p"]["largest"]
    hits = 0
    for q in b:
        near = [k for k in a if math.dist(k, q["stage_mm"]) < 0.002]
        hits += bool(near)
    assert hits >= 5


def test_analysis_label_and_phase_corr_basics():
    m = np.zeros((40, 40), bool)
    m[2:6, 2:6] = True
    m[10:30, 10:12] = True
    m[10:12, 10:30] = True
    lab, n = analysis.label(m)
    assert n == 2 and lab[3, 3] != lab[20, 11]
    a = fake.sem_image(256, 256, 200e-6, 0.0, 0.0, 0.0063, 0.0063, 4)
    b = fake.sem_image(256, 256, 200e-6, 10e-6, 0.0, 0.0063, 0.0063, 4)
    pc = analysis.phase_corr(a, b)
    assert pc["dx"] == pytest.approx(-10 / (200 / 256), abs=0.3) and abs(pc["dy"]) < 0.3 and pc["strength"] > 20


def test_the_question_names_the_montage_and_its_reach(monkeypatch):
    import time
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {
        "mt": {**IMG, "kind": "montage", "montage": {"tiles": [3, 3], "overlap": 0.1}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    # 3 x 3 tiles of 300 µm with 10 % overlap: steps of 270 µm, corners at (±270, ±270): 0.38 mm from the start
    assert "a montage of 3 x 3 tiles over 0.84 x 0.84 mm centred on the start" in q and "up to 382 µm" in q
    api.confirm(f.name, "no")
    t.join(10)


def test_too_many_tiles_are_refused_before_anything_runs():
    v = api.validate({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [200, 200]}}})
    assert not v["mt"]["ok"]


def test_a_series_with_long_intervals_lets_go_of_exclusive_access_between_images(monkeypatch):
    import time
    seen = []
    orig = fake.FakeAdapter.acquire_sem

    def spy(self, acq):
        seen.append(bool(fake.state()["exclusive"]["held"]))
        return orig(self, acq)
    monkeypatch.setattr(fake.FakeAdapter, "acquire_sem", spy)
    held_between = []
    orig_wait = runner.Run._wait_until

    def wait(self, t_end):
        # sample the exclusive state in the middle of the wait
        import threading as th
        th.Timer(max(0.0, (t_end - time.time()) / 2), lambda: held_between.append(
            bool(fake.state()["exclusive"]["held"]))).start()
        return orig_wait(self, t_end)
    monkeypatch.setattr(runner.Run, "_wait_until", wait)
    res, f = _done({"s": {**IMG, "kind": "series", "series": {"count": 2, "interval_s": 11}}})
    assert res["studies"]["s"]["ok"] and len(res["studies"]["s"]["images"]) == 2
    assert held_between == [False] and seen[-1] is True      # let go while waiting, held again for the image


def test_a_false_match_is_rejected_and_a_tilted_shading_flattened():
    # K0 (2026-12-02): on brushed metal one overlap matched falsely (residual 14.6 px); the tiles' shading showed
    hfw, W = 300e-6, 512
    px, step = hfw / W, hfw * 0.85
    yy, xx = np.mgrid[:W, :W]
    shade = 1.0 + 0.25 * (xx / W - 0.5) - 0.1 * (yy / W - 0.5)
    rng = np.random.default_rng(3)
    tiles, nominal, truth = {}, {}, {}
    for j in range(3):
        for i in range(3):
            ex, ey = rng.normal(0, 0.7e-6, 2)         # a stage error well under the 3 µm tolerance
            sx, sy = i * step + ex, -j * step + ey
            tiles[(i, j)] = fake.sem_image(W, W, hfw, sx + hfw / 2, sy - hfw / 2, 0.0063, 0.0063, 4).astype(float) * shade
            nominal[(i, j)] = (i * step / px, j * step / px)
            truth[(i, j)] = (sx / px, -sy / px)
    orig = analysis.phase_corr
    calls = {"n": 0}

    def bad(a, b):
        r = orig(a, b)
        calls["n"] += 1
        return {**r, "dx": r["dx"] + 25.0} if calls["n"] == 2 else r
    analysis.phase_corr = bad
    try:
        res = analysis.stitch(tiles, nominal, (W, W), tolerance_px=3.0 / (px * 1e6))
    finally:
        analysis.phase_corr = orig
    bad = [p for p in res["pairs"] if p.get("rejected")]
    assert res["rejected_pairs"] == 1 and len(bad) == 1 and bad[0]["rejected"] > 20
    assert res["residual_px"] < 1.0 and res["flat_field"]
    p0, t0 = res["positions"]["0,0"], truth[(0, 0)]
    for (i, j), t in truth.items():
        p = res["positions"][f"{i},{j}"]
        assert math.dist((p[0] - p0[0], p[1] - p0[1]), (t[0] - t0[0], t[1] - t0[1])) < 4.0


def _soft_scene(n, shift, rng):
    """K2's frames (2026-12-02): soft blobs and a dark groove under heavy noise, the content moved by shift px."""
    yy, xx = np.mgrid[:n, :n].astype(float)
    xx, yy = xx - shift[0], yy - shift[1]
    img = np.full((n, n), 0.75)
    r2 = np.random.default_rng(7)
    for _ in range(14):
        cx, cy, sg, a = r2.uniform(0, n), r2.uniform(0, n * 0.7), r2.uniform(15, 40), r2.uniform(-0.12, 0.08)
        img += a * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sg * sg))
    img -= 0.6 * np.exp(-((yy - 0.79 * n) ** 2) / (2 * (0.04 * n) ** 2))
    return np.clip(img + rng.normal(0, 0.12, img.shape), 0, 1) * 255


def test_drift_is_measured_on_noisy_soft_frames():
    # phase_corr is lost there (K2: tens of px off, strength ~7); drift_shift finds the shift to a few pixels (the
    # frames hold little but soft blobs: 0.1-0.2 µm at a 50 µm field)
    rng = np.random.default_rng(10)
    a = _soft_scene(1024, (0, 0), rng)
    errs = []
    for d in [(0, 0), (3.4, -1.7), (-12.2, 6.6), (25.5, 30.25), (5, 0)]:
        q = analysis.drift_shift(a, _soft_scene(1024, d, rng))
        errs.append(math.hypot(q["dx"] - d[0], q["dy"] - d[1]))
    assert np.median(errs) < 3.5 and max(errs) < 6.0, errs
    bad = analysis.phase_corr(a, _soft_scene(1024, (25.5, 30.25), rng))
    assert math.hypot(bad["dx"] - 25.5, bad["dy"] - 30.25) > 10          # why drift_shift exists


def test_drift_on_sharp_frames_to_a_pixel():
    hfw, W = 50e-6, 1024
    px = hfw / W
    a = fake.sem_image(W, W, hfw, 1e-4, 2e-4, 0.0063, 0.0063, 2)
    for d in [(3.4, -1.7), (-12.2, 6.6)]:
        b = fake.sem_image(W, W, hfw, 1e-4 - d[0] * px, 2e-4 + d[1] * px, 0.0063, 0.0063, 2)
        q = analysis.drift_shift(a, b)
        assert math.hypot(q["dx"] - d[0], q["dy"] - d[1]) < 1.0 and q["strength"] > 20


def test_a_narrow_field_after_a_switch_gets_one_autofocus(monkeypatch):
    # K2: the WD from memory is good to ~0.1 mm; at 50 µm the images came out soft
    import time
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(operational_mode="LiveNavCam")
    narrow = {"kind": "series", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 50},
              "series": {"count": 2}}
    wide = {"kind": "series", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 300},
            "series": {"count": 2}}
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"1_n": narrow, "2_w": wide}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "then the Phenom's autofocus for 1_n (a field under 200 µm)" in q and "2_w" not in q.split("autofocus")[1]
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    assert res["studies"]["1_n"]["setup"]["focus"]["mode"] == "auto"
    assert "focus" not in res["studies"]["2_w"]["setup"]           # once: the WD is now right for the rest


def test_a_narrow_field_without_a_switch_is_left_as_the_operator_focused():
    res, f = _done({"s": {"kind": "series", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 50},
                          "series": {"count": 2}}})
    assert "focus" not in res["studies"]["s"]["setup"]


def test_drift_spread_near_zero_shift_is_small():
    # K2 at the XL (2026-12-02): a shift of ~0 px gave a spread of 49.9 µm (the fine peak at the far end)
    hfw, W = 50e-6, 1024
    px = hfw / W
    a = fake.sem_image(W, W, hfw, 1e-4, 2e-4, 0.0063, 0.0063, 2)
    for d in [(0.0, -0.3), (0.2, 0.0), (-0.4, -0.4)]:
        b = fake.sem_image(W, W, hfw, 1e-4 - d[0] * px, 2e-4 + d[1] * px, 0.0063, 0.0063, 2)
        q = analysis.drift_shift(a, b)
        assert q["spread_px"] < 4 and math.hypot(q["dx"] - d[0], q["dy"] - d[1]) < 1.0, q


def test_particles_with_shaded_sides_and_scan_bands():
    # K5 at the XL (2026-12-02): rough particles lit on one side, on carbon with bright scan bands across it;
    # Otsu's threshold alone cut the particles in pieces
    rng = np.random.default_rng(2)
    n, px = 1024, 0.4
    yy, xx = np.mgrid[:n, :n].astype(float)
    img = np.full((n, n), 40.0)
    for y0 in (200, 520, 610, 830):                      # the bands
        img[y0:y0 + 25] += 45.0
    truth = []
    for cx, cy, r in [(300, 300, 90), (700, 280, 70), (500, 650, 120), (820, 720, 60), (180, 760, 75)]:
        d = (xx - cx) ** 2 + (yy - cy) ** 2
        inside = d < r * r
        shade = 60.0 + 80.0 * np.clip(0.5 + 0.5 * ((xx - cx) + (cy - yy)) / r, 0, 1)   # 60 (shaded) to 140 (lit)
        img[inside] = shade[inside] + rng.normal(0, 18, inside.sum())                    # rough surfaces
        truth.append(2 * r * px)
    img += rng.normal(0, 6, img.shape)
    r = analysis.particles(img, px, threshold="low", min_diameter_um=10)
    got = sorted(p["diameter_um"] for p in r["particles"])
    assert len(got) == 5, got
    for g, t in zip(got, sorted(truth)):
        assert abs(g - t) < 0.08 * t, (got, sorted(truth))


def test_a_series_that_turns_white_says_so_and_measures_no_drift_there():
    # 2026-12-04, M10a on stub h: the field charged under the live scan between images, white from the 7th on; the
    # white images matched each other and the series said "0 µm drift"
    orig = fake.FakeAdapter.acquire_sem
    count = {"n": 0}

    def whitening(self, acq):
        res = orig(self, acq)
        count["n"] += 1
        if count["n"] >= 3 and res.get("array") is not None:
            a = np.asarray(res["array"])
            res = {**res, "array": np.full_like(a, np.iinfo(a.dtype).max if np.issubdtype(a.dtype, np.integer)
                                                 else 1.0)}
        return res
    fake.FakeAdapter.acquire_sem = whitening
    try:
        res, f = _done({"s": {**IMG, "kind": "series", "series": {"count": 4}}})
    finally:
        fake.FakeAdapter.acquire_sem = orig
    s = res["studies"]["s"]
    n0 = count["n"] - 4                                  # images before the series' own (a first check)
    white = [r["index"] for r in s["images"] if r.get("clipped")]
    assert white and white == s["clipped_images"] and all("drift_um" not in s["images"][i - 1] for i in white)
    assert any("mostly white or black" in w for w in s["warnings"]) and n0 >= 0
    if "drift" in s:
        assert s["drift"]["to_image"] < white[0]


def test_a_surface_with_nothing_to_focus_on_is_named_as_such(monkeypatch):
    # Nicola, 2026-12-04: warn when the surface is flat or featureless that the autofocus may not work (stub h, flat
    # silicon: the Phenom's autofocus went to 3.3 mm; phnt's sweeps were flat)
    monkeypatch.setattr(analysis, "tile_metrics", lambda img: {"sharpness": 0.02, "snr": 30.0, "contrast": 0.3})
    res, f = _done({"1_f": {"kind": "focus", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 300},
                            "focus": {"mode": "auto", "fallback": "none"}}})
    r = res["studies"]["1_f"]
    assert r.get("featureless") and "almost no detail to focus on at 300 µm" in r["warning"]
    assert "focus at a smaller field on an edge or a feature" in r["warning"]


def test_an_out_of_focus_start_is_not_called_featureless(monkeypatch):
    # the trench, 2026-12-04: 0.14 before (3.3 mm out of focus), 0.68 after: the autofocus worked, no warning
    vals = iter([{"sharpness": 0.14, "snr": 30.0, "contrast": 0.3}, {"sharpness": 0.68, "snr": 30.0, "contrast": 0.3}])
    monkeypatch.setattr(analysis, "tile_metrics", lambda img: next(vals))
    res, f = _done({"1_f": {"kind": "focus", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 300},
                            "focus": {"mode": "auto", "fallback": "none"}}})
    r = res["studies"]["1_f"]
    assert not r.get("featureless") and "warning" not in r


def test_a_saturated_focus_check_gets_the_automatic_contrast_first(monkeypatch):
    # the trench, 2026-12-04: the check before the autofocus was 89 % white (the UI's contrast), scored 0, and the
    # sharp focus was called "still blurred"
    vals = iter([{"sharpness": 0.0, "snr": 3.0, "contrast": 0.9, "coverage": 0.0, "clipped": 0.89},
                 {"sharpness": 0.6, "snr": 30.0, "contrast": 0.4}, {"sharpness": 0.7, "snr": 30.0, "contrast": 0.4}])
    monkeypatch.setattr(analysis, "tile_metrics", lambda img: next(vals))
    res, f = _done({"1_f": {"kind": "focus", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 300},
                            "focus": {"mode": "auto", "fallback": "none"}}})
    r = res["studies"]["1_f"]
    assert r.get("check_auto_contrast") and r["check"]["before"]["sharpness"] == 0.6 and "warning" not in r


def test_a_flat_focus_curve_says_there_is_nothing_to_focus_on(monkeypatch):
    monkeypatch.setattr(runner, "sharpness", lambda a: 100.0)
    res, f = _done({"1_c": {"kind": "focus", "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 500},
                            "focus": {"mode": "curve", "range_mm": 0.5, "steps": 11}}})
    r = res["studies"]["1_c"]
    assert r.get("featureless") and r["warning"].startswith("the focus curve is flat (0 %")
