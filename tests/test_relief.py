"""2026.12.03.5 on the fake XL: a montage's full-resolution mosaic, its tiles' brightness matched, where an image
lies on the stage (a point picked on it gone to), and a montage's 3D relief from brightness or from the BSD's
NorthSouth and EastWest images."""
import math
import threading

import numpy as np
import pytest

from phenom_translator import analysis, api, fake, images, relief, runner, store
from helpers import run_done

IMG = {"acquire": {"size_px": [256, 256], "frames": 2, "hfw_um": 200}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(sed={"present": True, "state": "Disabled"}, stage_error_m=1e-6)


def _done(studies):
    res, f, _ = run_done(studies, timeout=120)
    return res, f


def _bump(n=128):
    y, x = np.mgrid[:n, :n]
    return np.exp(-((x - 70) ** 2 + (y - 50) ** 2) / (2 * 12.0 ** 2)) + 0.4 * np.exp(-((x - 30) ** 2 + (y - 90) ** 2) / 200.0)


def test_slopes_integrate_back_to_the_surface():
    z = _bump()
    gy, gx = np.gradient(z)
    r = relief.integrate(gx, gy)
    assert np.corrcoef(r.ravel(), z.ravel())[0, 1] > 0.99


def test_the_difference_images_give_raised_features_raised():
    z = _bump()
    gy, gx = np.gradient(z)
    ns, ew = 0.5 + gy, 0.5 - gx            # NorthSouth follows +dz/dv, EastWest -dz/du (relief.SIGN_*)
    h = relief.from_slopes(ns, ew, n=128)
    assert h[50, 70] > 0.9 and h[5, 5] < 0.3


def test_the_fake_xls_difference_images_follow_its_relief():
    args = (256, 256, 200e-6, 0.0, 0.0, 6e-3, 6e-3, 64)
    a = fake.sem_image(*args, detector="All", seed=1)
    ns = fake.sem_image(*args, detector="NorthSouth", seed=2)
    ew = fake.sem_image(*args, detector="EastWest", seed=3)
    zs, zb = relief.from_slopes(ns, ew, n=128), relief.from_brightness(a, n=128, r=2)
    assert np.corrcoef(zs.ravel(), zb.ravel())[0, 1] > 0.5


def test_tile_gains_are_matched_on_their_overlaps():
    rng = np.random.default_rng(0)
    big = 100 + 50 * rng.random((200, 300))
    big = analysis.shrink(np.kron(big, np.ones((2, 2))), 1)
    tiles = {(0, 0): big[:, :240], (1, 0): big[:, 160:400] * 1.3}
    pos = {(0, 0): (0.0, 0.0), (1, 0): (160.0, 0.0)}
    g = analysis.gain_match(tiles, pos, (400, 240))
    assert g[(0, 0)] / g[(1, 0)] == pytest.approx(1.3, rel=0.01)
    assert g[(0, 0)] * g[(1, 0)] == pytest.approx(1.0, rel=1e-6)


def test_stitch_rejects_runaway_gain_ramp_from_intratile_shading():
    """2026-12-22 polished shale bug: a systematic top-to-bottom charging drop inside every tile makes every vertical
    overlap read mb/ma > 2x; gain_match/stitch must NOT compound that into 100x gains that saturate top rows white."""
    rng = np.random.default_rng(7)
    h, w = 100, 120
    # Consistent intra-tile vertical shading (top ~1.4x, bottom ~0.4x) plus darker bottom rows
    ramp = np.linspace(1.4, 0.4, h, dtype=float)[:, None]
    tiles, nominal = {}, {}
    for r in range(8):
        for c in range(2):
            base = (70.0 if r < 5 else 20.0) + 30.0 * rng.random((h, w))
            tiles[(c, r)] = np.clip(base * ramp, 0, 255).astype(np.uint8)
            nominal[(c, r)] = (c * 96.0, r * 80.0)
    st = analysis.stitch(tiles, nominal, (h, w), flat=False)
    # Runaway ramp (>2.5x / <0.4x) must be rejected so top tiles stay unclipped (not 255 white!)
    assert st["gains"] is None
    assert float(st["mosaic"].max()) < 220.0
    # Dark-overlap outlier (>3x or <2% peak) must be ignored in gain_match and leave untouched tiles at 1.0
    t_dark = {
        (0, 0): np.full((64, 64), 100.0),
        (1, 0): np.full((64, 64), 120.0),
        (2, 0): np.full((64, 64), 0.5),   # near-black tile (< 2% of 120)
    }
    p_dark = {(0, 0): (0.0, 0.0), (1, 0): (48.0, 0.0), (2, 0): (96.0, 0.0)}
    gm = analysis.gain_match(t_dark, p_dark, (64, 64))
    assert gm[(0, 0)] / gm[(1, 0)] == pytest.approx(1.2, rel=0.01)
    assert gm[(2, 0)] == pytest.approx(1.0, rel=1e-6)


def test_the_full_resolution_blend_is_the_blend_in_bands():
    rng = np.random.default_rng(1)
    tiles = {(i, j): rng.random((64, 80)) * 200 for i in range(3) for j in range(2)}
    pos = {(i, j): (i * 68.0 + j, j * 54.0 - i) for i in range(3) for j in range(2)}
    ref = analysis.blend(tiles, pos, (64, 80))
    got = analysis.blend_to(tiles, pos, (64, 80), 0.0, 200.0, np.uint16, rows=17)
    assert got.shape == ref.shape
    assert np.abs(got / 65535.0 * 200.0 - ref).max() < 0.01


def test_a_montage_gives_its_full_resolution_mosaic_geometry_and_3d_page(monkeypatch):
    monkeypatch.setattr(runner, "MOSAIC_MAX_PX", 300)
    home = dict(fake.state()["stage"])
    res, f = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [3, 2], "overlap": 0.15}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert m["mosaic_px"][0] <= 300 and m["files"]["full_tiff"] == "mt_full.tiff"
    fw, fh = m["full_res"]["px"]
    assert fw > 600 and fh > 400
    assert (f / "mt_full.tiff").stat().st_size > fw * fh            # 8-bit, uncompressed
    g = m["geometry"]
    assert g["extent_um"][0] == pytest.approx(fw * m["pixel_um"], rel=1e-3)
    # the mosaic is centred on the start
    cx, cy = images.point_mm(g, [0.5, 0.5])
    assert math.dist((cx, cy), (home["x_m"] * 1e3, home["y_m"] * 1e3)) < 0.004
    rel = m["relief"]
    assert rel["source"] == "brightness" and (f / "mt_relief.png").exists()
    html = (f / "mt_3d.html").read_text(encoding="utf-8")
    assert "<canvas" in html and "webgl" in html and 'src="http' not in html and "data:image/png;base64," in html
    side = store.read_json(f / "mt.json")
    assert side["montage"]["geometry"] == g
    # the geometry for a chat: the same for the mosaic's relief picture
    assert "fractions" in api.image_where(f.name, "mt_relief")


def test_no_relief_and_no_full_resolution_when_asked(monkeypatch):
    monkeypatch.setattr(runner, "MOSAIC_MAX_PX", 300)
    res, f = _done({"mt": {**IMG, "kind": "montage",
                           "montage": {"tiles": [2, 2], "relief": "none", "full_res": False}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert "relief" not in m and "full_tiff" not in m["files"] and not (f / "mt_3d.html").exists()


def test_a_topography_montage_takes_the_difference_images_in_passes_of_their_own():
    fake.set_state(acq_time_s=0.1)       # images long enough for their times to be measured
    res, f = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [2, 2], "relief": "topography"}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    rel = m["relief"]
    assert rel["source"] == "topography" and "relative" in rel["note"]
    import zipfile
    zpath = f / m["files"]["tiles_zip"]
    assert zpath.exists()
    with zipfile.ZipFile(zpath) as zf:
        znames = set(zf.namelist())
    assert "mt_t01_01_northsouth.tiff" in znames and "mt_t02_02_eastwest.tiff" in znames
    assert not (f / "mt_t01_01_northsouth.tiff").exists() and not (f / "mt_t02_02_eastwest.tiff").exists()
    # the slope mosaics and the heights to look at
    for k in ("northsouth_png", "eastwest_png", "height_png"):
        assert (f / m["files"][k]).exists(), k
    # each difference mode its own contrast, set once
    assert set(rel["contrast"]) == {"NorthSouth", "EastWest"}
    # both follow the slopes on the fake: neither is the normal image over again
    assert all(v < relief.DEAD_PAIR_LIKENESS for v in rel["likeness_to_normal"].values()), rel
    assert "one_direction" not in rel and not m.get("warnings")
    # their time counted as imaging (3 images a tile), not as saving
    # (with 0.1 s images: 4 normal, 8 difference; at 0.02 s the ratio flickered on the Mac)
    assert m["seconds_in"]["image"] >= 2.0 * sum(p["seconds"]["image"] for p in m["points"])


def test_a_dead_segment_pair_is_found_and_left_out_of_the_heights():
    fake.set_state(bsd_dead_pair="CD")
    res, f = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [2, 2], "relief": "topography"}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    rel = m["relief"]
    assert rel["likeness_to_normal"]["NorthSouth"] > relief.DEAD_PAIR_LIKENESS
    assert 0.5 < relief.DEAD_PAIR_LIKENESS <= 0.75        # XL: dead NorthSouth 0.90-0.99, EastWest under 0.1
    assert rel["likeness_to_normal"]["EastWest"] < relief.DEAD_PAIR_LIKENESS
    assert "EastWest slope only" in rel["one_direction"]
    assert any("NorthSouth is the normal image over again" in w for w in m["warnings"])
    assert (f / "mt_3d.html").exists()


def test_one_slope_alone_still_gives_heights_across_it():
    z = _bump()
    gy, gx = np.gradient(z)
    h = relief.from_slopes(None, 0.5 - gx, n=128)
    assert h.shape == z.shape and h[50, 70] > h[50, 20]


def test_likeness_tells_a_difference_image_from_the_normal_one():
    args = (256, 256, 200e-6, 0.0, 0.0, 6e-3, 6e-3, 64)
    a = fake.sem_image(*args, detector="All", seed=1)
    a2 = fake.sem_image(*args, detector="All", seed=5)
    ew = fake.sem_image(*args, detector="EastWest", seed=3)
    assert relief.likeness(a, a2) > 0.9 and relief.likeness(ew, a) < 0.5


def test_the_question_counts_a_move_to_a_picked_point(monkeypatch):
    import time
    res, f0 = _done({"im": {**IMG, "kind": "image"}})
    g = res["studies"]["im"]["geometry"]
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {
        "go": {"kind": "move", "move": {"image": f"{f0.name}/im", "at": [1.0, 0.5]}},
        "im2": {**IMG, "kind": "image", "setup": {"auto_contrast": False}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "does not move" not in q and "The stage moves up to 100 µm" in q, q
    assert "set automatically" not in q
    api.confirm(f.name, "no")
    t.join(10)
    assert g["extent_um"][0] == pytest.approx(200.0, rel=1e-3)


def test_a_point_picked_on_an_image_is_gone_to():
    home = dict(fake.state()["stage"])
    res, f = _done({"im": {**IMG, "kind": "image"}})
    g = res["studies"]["im"]["geometry"]
    assert g["extent_um"] == pytest.approx([200.0, 200.0], rel=1e-3)
    res2, f2 = _done({"go": {"kind": "move", "move": {"image": f"{f.name}/im", "at": [0.75, 0.25]}}})
    mv = res2["studies"]["go"]
    assert mv["ok"], mv
    # a quarter of the field right of the centre and a quarter up (image y down is stage -y)
    assert mv["target_um"] == pytest.approx([50.0 + (g["top_left_mm"][0] + 0.1 - home["x_m"] * 1e3) * 1e3,
                                             50.0 + (g["top_left_mm"][1] - 0.1 - home["y_m"] * 1e3) * 1e3], abs=0.5)
    assert mv["from_image"]["at"] == [0.75, 0.25]


def test_a_picked_point_is_checked_before_the_request():
    res, f = _done({"im": {**IMG, "kind": "image"}})
    ok = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/im", "at": [0.5, 0.5]}}})
    assert ok["go"]["ok"], ok
    bad = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/nothing", "at": [0.5, 0.5]}}})
    assert not bad["go"]["ok"] and "no image 'nothing'" in " ".join(bad["go"]["errors"])
    half = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/im"}}})
    assert not half["go"]["ok"] and "go together" in " ".join(half["go"]["errors"])
    out = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/im", "at": [1.5, 0.5]}}})
    assert not out["go"]["ok"]
    assert "top-left" in api.image_where(f.name, "im")


def test_mix_is_set_by_phnt_and_put_back(monkeypatch):
    # 2026-12-03: Mix took the stored mix (the software's BSD Topo had left the four segments, no SED)
    fake.set_state(mix={"bsdA": 0.125, "bsdB": 0.125, "bsdC": 0.125, "bsdD": 0.125, "sed": 0.0, "stem": 0.0},
                   sed={"present": True, "state": "Disabled"})
    res, f = _done({"mx": {**IMG, "kind": "image", "setup": {"detector": "Mix", "sed_fraction": 0.3}}})
    m = res["studies"]["mx"]
    assert m["ok"], m
    assert m["setup"]["mix"]["sed"] == pytest.approx(0.3) and m["setup"]["mix"]["bsdA"] == pytest.approx(0.175)
    # the mix found and the SED put back
    assert fake.state()["mix"]["sed"] == 0.0 and res["restored"]["mix"]["sed"] == 0.0
    assert fake.state()["sed"]["state"] in ("Disabled", "Disabling")


def test_mix_without_the_sed_leaves_it_off():
    fake.set_state(sed={"present": True, "state": "Disabled"})
    res, f = _done({"mx": {**IMG, "kind": "image", "setup": {"detector": "Mix", "sed_fraction": 0.0}}})
    assert res["studies"]["mx"]["ok"], res
    assert "sed" not in res.get("restored", {})          # never switched on


def test_the_question_says_what_mix_is(monkeypatch):
    import time
    fake.set_state(sed={"present": True, "state": "Disabled"})
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {
        "a": {**IMG, "kind": "image", "setup": {"detector": "Mix"}},
        "b": {**IMG, "kind": "image", "setup": {"detector": "Mix", "sed_fraction": 0.0}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "BSD 50 %, SED 50 %" in q and "BSD 100 %, SED 0 %" in q, q
    assert "the SED is switched on for a and off" in q and "for a, b" not in q.split("SED is switched on")[1][:10]
    api.confirm(f.name, "no")
    t.join(10)


def test_sed_fraction_needs_mix():
    v = api.validate({"x": {**IMG, "kind": "image", "setup": {"detector": "All", "sed_fraction": 0.5}}})
    assert not v["x"]["ok"] and "goes with detector Mix" in " ".join(v["x"]["errors"])


def test_a_white_first_image_after_the_sed_comes_on_is_taken_again(capsys):
    # J7 (2026-12-03): the first Mix image after the SED came on was white; the next was right
    fake.set_state(sed={"present": True, "state": "Disabled"}, white_after_sed_on=True)
    res, f = _done({"mx": {**IMG, "kind": "image", "setup": {"detector": "Mix"}}})
    m = res["studies"]["mx"]
    assert m["ok"], m
    r = m["retaken"]
    assert r["first"]["saturated"] == 1.0 and r["after"]["saturated"] < 0.5 and r["auto_contrast"]
    out = capsys.readouterr().out
    assert "the SED is on" in out and out.index("the SED is on") < out.index("image saturated")


def test_no_retake_when_auto_contrast_is_off():
    fake.set_state(sed={"present": True, "state": "Disabled"}, white_after_sed_on=True)
    res, f = _done({"mx": {**IMG, "kind": "image", "setup": {"detector": "Sed", "auto_contrast": False}}})
    m = res["studies"]["mx"]
    assert m["ok"] and "retaken" not in m


def test_exposure_of_an_image():
    from phenom_translator import analysis
    a = np.zeros((10, 10), np.uint8)
    a[:6] = 255
    assert analysis.exposure(a) == {"saturated": 0.6, "black": 0.4}
    assert analysis.exposure(np.zeros((4, 4))) is None


def test_a_false_autofocus_end_is_undone():
    # 2026-12-03: from 11.97 mm on a sample the Phenom's autofocus stopped at 3.3 mm, blurred
    wd0 = fake.state()["wd_m"]
    fake.set_state(autofocus_false_end_m=3.3e-3, sample_wd_m=wd0)
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto", "fallback": "none"}},
                    "im": {**IMG, "kind": "image"}})
    fo = res["studies"]["fo"]
    assert fo["ok"], fo
    assert fo["rejected"]["wd_mm"] == pytest.approx(3.3) and fo["wd_mm"] == pytest.approx(wd0 * 1e3, abs=1e-3)
    assert fo["check"]["before"]["sharpness"] > fo["rejected"]["sharpness"] and "fallback" not in fo
    assert any("autofocus went to WD 3.30 mm" in w for w in res["warnings"])


def test_a_rejected_autofocus_is_followed_by_the_wd_sweep():
    # 2026-12-04: the open item since .10 (focus.fallback, default curve)
    wd0 = fake.state()["wd_m"]
    fake.set_state(autofocus_false_end_m=3.3e-3, sample_wd_m=wd0 + 0.1e-3)      # the sample a little off
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto"}}})
    fo = res["studies"]["fo"]
    assert fo["ok"] and fo["rejected"]["wd_mm"] == pytest.approx(3.3), fo
    assert fo["fallback"]["mode"] == "curve" and fo["wd_mm"] == fo["fallback"]["wd_mm"]
    assert fo["wd_mm"] == pytest.approx((wd0 + 0.1e-3) * 1e3, abs=0.05)               # the sweep found the sample
    assert any("phnt's WD sweep then focused" in w for w in res["warnings"])


def test_a_black_focus_check_gets_the_automatic_contrast_first(monkeypatch):
    # M11 at the XL (2026-12-04): the check images black (contrast set for bright crystals, then on carbon): sharpness
    # 0 before and after, the autofocus not judged. Now the automatic contrast first, then the check again.
    wd0 = fake.state()["wd_m"]
    fake.set_state(autofocus_false_end_m=3.3e-3, sample_wd_m=wd0 + 0.1e-3)
    real, calls = runner.Run._focus_check, {"cb": 0}
    flat = {"sharpness": 0.0, "snr": 0.0, "contrast": 0.0, "coverage": 0.0}

    def check(self, det="All", tag=""):
        return flat if calls["cb"] == 0 else real(self, det, tag)
    monkeypatch.setattr(runner.Run, "_focus_check", check)
    monkeypatch.setattr(fake.FakeAdapter, "auto_contrast",
                        lambda self: calls.__setitem__("cb", calls["cb"] + 1) or {"contrast": 2.0, "brightness": 0.5})
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto"}}})
    fo = res["studies"]["fo"]
    assert calls["cb"] >= 1 and fo["check_auto_contrast"] == {"contrast": 2.0, "brightness": 0.5}
    assert fo["rejected"]["wd_mm"] == pytest.approx(3.3) and fo["fallback"]["mode"] == "curve", fo
    # flat even after it: said, not judged (away from the false end: there it is undone whatever the check says)
    fake.set_state(autofocus_false_end_m=None)
    monkeypatch.setattr(runner.Run, "_focus_check", lambda self, det="All", tag="": flat)
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto"}}})
    assert "could not be checked" in res["studies"]["fo"]["warning"]


def test_a_good_autofocus_stands():
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto"}}})
    fo = res["studies"]["fo"]
    assert fo["ok"] and "rejected" not in fo and "check" in fo


def test_the_wd_is_put_back_before_the_field():
    import inspect
    src = inspect.getsource(runner.Run.restore)
    assert src.index('("wd_m", self.a.set_wd)') < src.index('("hfw_m", self.hfw_safe)')


def test_a_point_on_the_navcam_overview_after_its_calibration():
    # 2026.12.04.1: the overview mapped to the stage by sockets picked on it (navcam_offset), then a point on it gone to
    from phenom_translator import profile
    t = str(profile.load()["instrument"]["holder_type"])
    for code, x, y in (("A1", -15.0, 10.0), ("A2", 0.0, 10.0), ("B1", -15.0, -10.0), ("B2", 0.0, -10.0)):
        assert profile.holder_set_socket(t, code, x, y, who="test")["ok"]
    res, f = _done({"ov": {"kind": "navcam", "navcam": {"overview": True}}})
    assert res["studies"]["ov"]["ok"], res
    # before the calibration: the move is refused, with the fix
    bad = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/ov", "at": [0.5, 0.5]}}})
    assert not bad["go"]["ok"] and "navcam_offset" in " ".join(bad["go"]["errors"]), bad
    # 100 mm across the overview, image y down is stage -y, the centre at the stage's origin
    pick = lambda x, y: [0.5 + x / 100.0, 0.5 - y / 100.0]
    cal = {"kind": "calibration", "calibration": {"target": "navcam_offset", "overview": f"{f.name}/ov",
                                                  "sockets": {k: pick(x, y) for k, x, y in (
                                                      ("A1", -15.0, 10.0), ("A2", 0.0, 10.0), ("B1", -15.0, -10.0))}}}
    assert api.validate({"c": cal})["c"]["ok"]
    two = api.validate({"c": {**cal, "calibration": {**cal["calibration"], "sockets": {"A1": [0.3, 0.4], "Z9": [.1, .1]}}}})
    errs = " ".join(two["c"]["errors"])
    assert "three or more" in errs and "Z9" in errs, errs
    rc, _ = _done({"c": cal})
    c = rc["studies"]["c"]
    assert c["ok"] and c["residual_mm"] < 0.01 and c["scale_mm"] == pytest.approx(100.0, rel=1e-3), c
    assert "NavCam overview" in api.image_where(f.name, "ov")
    assert "0.6 mm inside" in c["note"] and "0.6 mm inside" in api.image_where(f.name, "ov")
    home = dict(fake.state()["stage"])
    res2, _ = _done({"go": {"kind": "move", "move": {"image": f"{f.name}/ov", "at": pick(5.0, -3.0)}}})
    mv = res2["studies"]["go"]
    assert mv["ok"], mv
    assert mv["from_image"]["stage_mm"] == pytest.approx([5.0, -3.0], abs=1e-3)
    assert mv["target_um"] == pytest.approx([(5.0 - home["x_m"] * 1e3) * 1e3, (-3.0 - home["y_m"] * 1e3) * 1e3],
                                            abs=1.0)


def test_a_move_beyond_the_limit_is_refused_before_the_question_and_a_failed_move_stops(monkeypatch):
    # M9 at the XL (2026-12-04): a move to a point of the overview 30.8 mm away was asked about, then refused by the
    # move itself, and the image after it was taken where the stage still was
    res, f = _done({"a": {"kind": "image", "acquire": {"size_px": [64, 64], "frames": 1, "hfw_um": 100}}})
    st = fake.state()["stage"]
    fake.set_state(stage={**st, "x_m": st["x_m"] + 0.012})               # 12 mm away from that image
    res2, g = _done({"go": {"kind": "move", "move": {"image": f"{f.name}/a", "at": [0.5, 0.5]}},
                     "im": {"kind": "image", "acquire": {"size_px": [64, 64], "frames": 1}}})
    s2 = store.read_json(g / "state.json")
    assert s2["state"] == "refused" and "beyond the profile's limits.max_move_mm" in str(res2), (s2, res2)
    assert not res2.get("studies")
    # a move that fails at run time: the studies after it are not run
    monkeypatch.setattr(runner.Run, "run_move", lambda self, n, s: {"ok": False, "kind": "move", "error": "boom"})
    res3, h = _done({"1_go": {"kind": "move", "move": {"x_um": 10, "y_um": 0}},
                     "2_im": {"kind": "image", "acquire": {"size_px": [64, 64], "frames": 1}}})
    assert store.read_json(h / "state.json")["state"] == "stopped"
    assert res3["studies"]["2_im"]["not_done"] and "the move 1_go failed" in res3["stopped"]
    fake.set_state(stage=st)


def test_the_topo_dial_mix():
    # the Phenom UI's Topological imaging dial, read off the XL (2026-12-04) at its centre, 0°, 90°, 45° and 45° half-way
    m = runner.topo_mix
    assert m(0, 1)["bsdA"] == 0.25 and m(0, 1)["bsdB"] == -0.25 and m(0, 1)["bsdC"] == 0.25 and m(0, 1)["bsdD"] == -0.25
    assert [m(90, 1)[k] for k in ("bsdA", "bsdB", "bsdC", "bsdD")] == [0.25, 0.25, -0.25, -0.25]
    assert m(45, 1)["bsdA"] == pytest.approx(0.4978, abs=0.005) and m(45, 1)["bsdD"] == pytest.approx(-0.4978, abs=0.005)
    h = m(45, 0.924)
    assert h["bsdA"] == pytest.approx(0.4657, abs=1e-3) and h["bsdB"] == pytest.approx(0.0038, abs=1e-3)
    assert all(m(0, 0)[k] == 0.05 for k in ("bsdA", "bsdB", "bsdC", "bsdD")) and m(0, 0)["sed"] == 0.0
    bad = api.validate({"t": {"kind": "image", "setup": {"detector": "All", "topo": [0, 1]}}})
    assert "setup.topo goes with detector Mix" in " ".join(bad["t"]["errors"])
    assert "strength" in " ".join(api.validate({"t": {"kind": "image", "setup": {"detector": "Mix", "topo": [0, 2]}}})[
        "t"]["errors"])
    res, f = _done({"t": {"kind": "image", "setup": {"detector": "Mix", "topo": [90, 1]},
                          "acquire": {"size_px": [64, 64], "frames": 1}}})
    assert res["studies"]["t"]["ok"], res
    assert res["studies"]["t"]["setup"]["mix"]["bsdC"] == -0.25, res["studies"]["t"]["setup"]


def test_noise_correlated_along_the_scan_line_is_not_sharp():
    # M11 at the XL (2026-12-04): pure noise at the Phenom's false WD 3.3 mm (correlated 0.27 along the line) scored
    # sharpness 1.7, above the carbon it left, so the autofocus was kept
    from phenom_translator import analysis
    rng = np.random.default_rng(1)
    w = rng.normal(0, 1, (512, 520))
    n = w[:, :512] + 0.6 * w[:, 1:513] + 0.3 * w[:, 2:514]                       # smeared along each line
    img = np.clip(128 + 30 * n, 0, 255).astype(np.uint8)
    assert analysis.tile_metrics(img)["sharpness"] < 0.2
    y, x = np.mgrid[:512, :512]
    edges = np.clip(128 + 60 * np.sign(np.sin(x / 9.0) * np.sin(y / 13.0)) + 30 * n, 0, 255).astype(np.uint8)
    assert analysis.tile_metrics(edges)["sharpness"] > 1.0


def test_a_far_autofocus_that_ends_blurred_is_not_kept(monkeypatch):
    # M11 at the XL with .10 (2026-12-04): bare carbon from WD 7.5 mm, the Phenom went to 3.3 mm; 0.25 after against
    # 0.03 before ("sharper", both blur): kept, and remembered as the holder's last focus
    from phenom_translator import store
    fake.set_state(wd_m=7.5e-3, autofocus_false_end_m=3.3e-3, sample_wd_m=7.6e-3)
    scores = iter([{"sharpness": 0.03, "snr": 9.0, "contrast": 0.2}, {"sharpness": 0.25, "snr": 9.3, "contrast": 0.2}])
    real = runner.Run._focus_check
    monkeypatch.setattr(runner.Run, "_focus_check", lambda self, det="All", tag="": next(scores, None) or real(self, det, tag))
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 20}, "focus": {"mode": "auto"}}})
    fo = res["studies"]["fo"]
    assert fo["rejected"]["wd_mm"] == pytest.approx(3.3) and fo["fallback"]["mode"] == "curve", fo
    assert "the WD put back" in " ".join(res.get("warnings", []))
    assert abs(fo["wd_mm"] - 3.3) > 1.0
    # blurred and not far, with no fallback: kept, warned, and not remembered
    scores2 = iter([{"sharpness": 0.03, "snr": 9.0, "contrast": 0.2}, {"sharpness": 0.1, "snr": 9.0, "contrast": 0.2}])
    monkeypatch.setattr(runner.Run, "_focus_check", lambda self, det="All", tag="": next(scores2, None) or real(self, det, tag))
    fake.set_state(wd_m=7.5e-3, autofocus_false_end_m=None, sample_wd_m=7.6e-3)
    res2, _ = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 20}, "focus": {"mode": "auto"}}})
    # both checks without detail (bare carbon): since .18 said as such, with what to do (Nicola, 2026-12-04)
    assert "still without detail" in res2["studies"]["fo"]["warning"] and res2["studies"]["fo"]["featureless"]
    assert all(v.get("how") != "focus auto" for v in store.read(runner.Run.MEMORY).values())
    # some detail before, blurred after: still "blurred or noisy"
    scores3 = iter([{"sharpness": 0.3, "snr": 9.0, "contrast": 0.2}, {"sharpness": 0.28, "snr": 9.0, "contrast": 0.2}])
    monkeypatch.setattr(runner.Run, "_focus_check", lambda self, det="All", tag="": next(scores3, None) or real(self, det, tag))
    res3, _ = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 20}, "focus": {"mode": "auto"}}})
    assert "still blurred or noisy" in res3["studies"]["fo"]["warning"]


def test_the_phenoms_false_end_is_undone_and_the_check_images_kept(monkeypatch):
    # M11 at the XL with .11 (2026-12-04): bare carbon from 7.5 mm, the Phenom at 3.3 mm a third time, its check scored
    # 0.95 (sharp!) and it was kept. Its false end is now a fact of the profile: a jump there is undone
    fake.set_state(wd_m=7.5e-3, autofocus_false_end_m=3.3e-3, sample_wd_m=7.6e-3)
    scores = iter([{"sharpness": 0.03, "snr": 9.0, "contrast": 0.2}, {"sharpness": 0.95, "snr": 30.0, "contrast": 0.3}])
    real = runner.Run._focus_check
    monkeypatch.setattr(runner.Run, "_focus_check",
                        lambda self, det="All", tag="": next(scores, None) or real(self, det, tag))
    res, f = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 20}, "focus": {"mode": "auto"}}})
    fo = res["studies"]["fo"]
    assert fo["rejected"]["wd_mm"] == pytest.approx(3.3) and fo["fallback"]["mode"] == "curve", fo
    assert "where it stops when it fails" in " ".join(res.get("warnings", []))
    monkeypatch.setattr(runner.Run, "_focus_check", real)
    fake.set_state(wd_m=7.5e-3, autofocus_false_end_m=None, sample_wd_m=7.6e-3)
    res2, g = _done({"fo": {"kind": "focus", "acquire": {"hfw_um": 100}, "focus": {"mode": "auto"}}})
    assert sorted(p.name for p in g.glob("focus_check_*.png")) == ["focus_check_01_before.png",
                                                                  "focus_check_02_after.png"]


def test_a_clipped_image_says_nothing_about_focus():
    # M11 at the XL with .12 (2026-12-04): the check at the false end was 62 % white and scored 0.91
    from phenom_translator import analysis
    rng = np.random.default_rng(2)
    img = np.clip(300 + 120 * rng.normal(0, 1, (512, 512)), 0, 255).astype(np.uint8)       # mostly at 255
    m = analysis.tile_metrics(img)
    assert m["sharpness"] == 0.0 and m["clipped"] > 0.5


def test_align_slope_corrects_interpass_shift():
    """align_slope registers a shifted EastWest/NorthSouth slope tile back onto its normal tile (< 0.5 px)."""
    from scipy import ndimage
    from phenom_translator import relief

    yy, xx = np.mgrid[0:240, 0:320]
    norm = np.full((240, 320), 30.0)
    for cx, cy, r in ((80, 70, 22), (190, 95, 28), (130, 165, 20), (245, 175, 24), (65, 180, 18)):
        d2 = (xx - cx) ** 2 + (yy - cy) ** 2
        m = d2 <= r ** 2
        norm[m] = 200.0 * np.sqrt(1.0 - d2[m] / (r ** 2)) + 30.0
    gy, gx = np.gradient(ndimage.gaussian_filter(norm, 1.5))
    ew_true = -gx
    ns_true = gy
    ew_shifted = ndimage.shift(ew_true, (-7.4, 12.6), order=1, mode="constant", cval=0.0)
    ns_shifted = ndimage.shift(ns_true, (9.2, -10.5), order=1, mode="constant", cval=0.0)

    ew_fix, d_ew = relief.align_slope(ew_shifted, norm, "EastWest")
    ns_fix, d_ns = relief.align_slope(ns_shifted, norm, "NorthSouth")
    assert d_ew is not None and abs(d_ew[0] - 12.6) < 0.6 and abs(d_ew[1] - (-7.4)) < 0.6
    assert d_ns is not None and abs(d_ns[0] - (-10.5)) < 0.6 and abs(d_ns[1] - 9.2) < 0.6
    # Correlation on interior recovers > 0.97 after alignment
    sl = (slice(25, -25), slice(25, -25))
    assert np.corrcoef(ew_true[sl].ravel(), ew_fix[sl].ravel())[0, 1] > 0.97
    assert np.corrcoef(ns_true[sl].ravel(), ns_fix[sl].ravel())[0, 1] > 0.97
    # Flat normal tile leaves slope untouched
    flat = np.full_like(norm, 100.0)
    unchanged, d_flat = relief.align_slope(ew_shifted, flat, "EastWest")
    assert d_flat is None and np.array_equal(unchanged, ew_shifted)


def test_center_anchored_contrast_on_dark_corner_topography_montage(monkeypatch):
    """A 3x3 topography montage whose top-left corner sits off a circular sample keeps centre contrast in Pass 1
    and calibrates EastWest/NorthSouth contrast at the montage centre instead of the dark corner."""
    cb_spots: list[tuple[str, float, float]] = []
    orig_acq = fake.FakeAdapter.acquire_sem
    orig_cb = fake.FakeAdapter.auto_contrast
    home = dict(fake.state()["stage"])

    def circular_acq(self, acq):
        st = self.stage()
        dx = (st["x_m"] - home["x_m"]) * 1e6
        dy = (st["y_m"] - home["y_m"]) * 1e6
        out = orig_acq(self, acq)
        # Corners outside r = 210 µm sit off the circular sample (pure black carbon background)
        if math.hypot(dx, dy) > 210.0 and out.get("array") is not None:
            out["array"] = np.zeros_like(out["array"])
        return out

    def track_cb(self):
        st = self.stage()
        det = (self.viewing_mode() or {}).get("detector") or "All"
        cb_spots.append((det, round((st["x_m"] - home["x_m"]) * 1e6, 1), round((st["y_m"] - home["y_m"]) * 1e6, 1)))
        return orig_cb(self)

    monkeypatch.setattr(fake.FakeAdapter, "acquire_sem", circular_acq)
    monkeypatch.setattr(fake.FakeAdapter, "auto_contrast", track_cb)

    # Case 1: setup.auto_contrast omitted -> Pass 1 verifies centre and does NOT auto-contrast on the dark corner;
    # EastWest and NorthSouth both calibrate at the montage centre (0, 0) rather than the dark corner (-170, +170).
    res, _ = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [3, 3], "overlap": 0.15, "relief": "topography"}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert "retaken_first_tile" not in m
    ew_cb = [p for p in cb_spots if p[0] == "EastWest"]
    ns_cb = [p for p in cb_spots if p[0] == "NorthSouth"]
    assert ew_cb and math.hypot(ew_cb[0][1], ew_cb[0][2]) < 15.0, cb_spots
    assert ns_cb and math.hypot(ns_cb[0][1], ns_cb[0][2]) < 15.0, cb_spots
    # No auto_contrast call ever occurred on the dark corner
    assert all(math.hypot(x, y) < 15.0 for _, x, y in cb_spots), cb_spots

    # Case 2: setup.auto_contrast: false -> Pass 1 skips auto_contrast, EastWest/NorthSouth still anchor at centre
    cb_spots.clear()
    res2, _ = _done({"mt": {**IMG, "kind": "montage", "setup": {"auto_contrast": False},
                            "montage": {"tiles": [3, 3], "overlap": 0.15, "relief": "topography"}}})
    m2 = res2["studies"]["mt"]
    assert m2["ok"], m2
    assert [d for d, _, _ in cb_spots] == ["EastWest", "NorthSouth"]
    assert all(math.hypot(x, y) < 15.0 for _, x, y in cb_spots), cb_spots


def test_tile_metrics_detects_clipped_black_float_gray_tile():
    """94%-black montage tiles passed through analysis.gray() (float64 whole counts) must flag clipped and finite SNR."""
    from phenom_translator import analysis

    raw = np.zeros((256, 256), dtype=np.uint8)
    raw[::8, ::8] = 12  # ~1.5% faint bright specks, >98% zero
    g = analysis.gray(raw)
    assert g.dtype == np.float64
    for arr in (raw, g):
        m = analysis.tile_metrics(arr)
        assert m["sharpness"] == 0.0, m
        assert m.get("clipped", 0.0) > 0.9, m
        assert m["snr"] < 1000.0, m


def test_montage_auto_contrasts_and_warns_after_consecutive_clipped_tiles(monkeypatch):
    """Mid-montage charging blackout triggers automatic auto-contrast + retake + warning (unless auto_contrast=False)."""
    orig_acq = fake.FakeAdapter.acquire_sem
    orig_cb = fake.FakeAdapter.auto_contrast

    # Case 1: default auto_contrast -> tiles 4 and 5 drift black; tile 5 auto-contrasts, retakes, and rescues 5..9
    state = {"n": 0, "rescued": False, "cb_all": 0}

    def drifting_acq(self, acq):
        out = orig_acq(self, acq)
        if (acq.get("detector") or "All") == "All":
            state["n"] += 1
            if state["n"] >= 4 and not state["rescued"] and out.get("array") is not None:
                # >90% pure black clipped tile with faint specks
                arr = np.zeros_like(out["array"])
                arr[::10, ::10] = 15
                out["array"] = arr
        return out

    def rescue_cb(self):
        if ((self.viewing_mode() or {}).get("detector") or "All") == "All":
            state["cb_all"] += 1
            if state["n"] >= 4:
                state["rescued"] = True
        return orig_cb(self)

    monkeypatch.setattr(fake.FakeAdapter, "acquire_sem", drifting_acq)
    monkeypatch.setattr(fake.FakeAdapter, "auto_contrast", rescue_cb)

    res, _ = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [3, 3], "overlap": 0.15, "relief": "topography"}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    assert state["rescued"] and len(m.get("re_contrasted_tiles") or []) == 1, m
    rc = m["re_contrasted_tiles"][0]
    assert rc["point"] == 5 and rc["before"]["black"] >= 0.5 and rc["after"]["black"] < 0.25, rc
    assert any("auto contrast was run mid-montage" in w for w in m.get("warnings", [])), m
    assert any("auto contrast was run mid-montage" in w for w in res.get("warnings", [])), res
    # Only tile 4 stayed clipped; tiles 5..9 were recovered
    assert len(m.get("clipped_tiles") or []) == 1, m

    # Case 2: setup.auto_contrast=False -> never auto-contrasts All mid-montage, warns about clipped tiles & relief
    state.update(n=0, rescued=False, cb_all=0)
    res2, _ = _done({"mt": {**IMG, "kind": "montage", "setup": {"auto_contrast": False},
                            "montage": {"tiles": [3, 3], "overlap": 0.15, "relief": "topography"}}})
    m2 = res2["studies"]["mt"]
    assert m2["ok"], m2
    assert state["cb_all"] == 0 and "re_contrasted_tiles" not in m2
    assert len(m2.get("clipped_tiles") or []) == 6, m2
    assert any("clipped >= 25 % black" in w and "setup.auto_contrast was false" in w for w in m2.get("warnings", [])), m2
    assert any("Clay view" in w for w in m2.get("warnings", [])), m2
    # Clipped tiles must not trigger a bogus "mostly noise or blur" focus warning or billion-SNR contact sheet entries
    assert not any("mostly noise or blur" in w for w in m2.get("warnings", [])), m2
    for t_info in m2["sheet"]["tiles"]:
        assert t_info["snr"] < 1000.0, t_info


def test_relief_page_includes_clay_neutral_surface_mode():
    from phenom_translator import relief

    tex = np.full((64, 64), 120, dtype=np.uint8)
    z = np.linspace(0.0, 1.0, 64 * 64).reshape(64, 64)
    html = relief.page(tex, z, [1000.0, 1000.0], "test", "topography")
    assert 'data-c="3"' in html and ">Clay<" in html
    assert "mode==3?vec3(.78)" in html


def test_topo_passes_reverse_snake_single_tile_metrics_and_16bit_global_max(monkeypatch):
    """Wave 1B: EastWest reverses snake from Pass 1's end (eliminating cross-montage jumps),
    tile_metrics runs once per raw tile, and 16-bit mosaic downcast uses global max (not tile 0 only)."""
    from phenom_translator import analysis, render, survey

    visit_order: list[tuple[str, float, float]] = []
    orig_acq = fake.FakeAdapter.acquire_sem
    home = dict(fake.state()["stage"])
    tile_metric_calls = {"n": 0}
    orig_tm = analysis.tile_metrics

    def spy_tm(arr):
        tile_metric_calls["n"] += 1
        return orig_tm(arr)

    def track_acq(self, acq):
        st = self.stage()
        det = acq.get("detector") or "All"
        visit_order.append((det, round((st["x_m"] - home["x_m"]) * 1e6, 1), round((st["y_m"] - home["y_m"]) * 1e6, 1)))
        out = orig_acq(self, acq)
        # Make tile 0 dark uint16 (<= 200) and remaining All tiles bright 16-bit (> 255) to verify hi <= 255 check
        if det == "All" and out.get("array") is not None:
            all_n = sum(1 for d, _, _ in visit_order if d == "All")
            arr16 = out["array"].astype(np.uint16)
            out["array"] = np.clip(arr16, 10, 200) if all_n == 1 else (arr16 * 10)
        return out

    monkeypatch.setattr(fake.FakeAdapter, "acquire_sem", track_acq)
    monkeypatch.setattr(analysis, "tile_metrics", spy_tm)

    res, f = _done({"mt": {**IMG, "kind": "montage", "montage": {"tiles": [2, 2], "overlap": 0.15, "relief": "topography"}}})
    m = res["studies"]["mt"]
    assert m["ok"], m
    # 1. Reversed snake: EastWest starts right where All ended; NorthSouth starts right where EastWest ended
    all_pts = [(x, y) for d, x, y in visit_order if d == "All"]
    ew_pts = [(x, y) for d, x, y in visit_order if d == "EastWest"]
    ns_pts = [(x, y) for d, x, y in visit_order if d == "NorthSouth"]
    assert ew_pts[0] == all_pts[-1], (all_pts, ew_pts)
    assert ns_pts[0] == ew_pts[-1], (ew_pts, ns_pts)
    # 2. tile_metrics ran exactly once per raw tile (4 tiles -> 4 calls, not 8-12)
    assert tile_metric_calls["n"] == 4
    # 3. 16-bit mosaic preserved as uint16 even though tile 0 had max <= 200
    mos = render.read_tiff((f / m["files"]["tiff"]).read_bytes())
    assert mos.dtype == np.uint16

    # 4. end_survey skips set_wd when direct_wd capability is False (Phenom Pure)
    req_f = f.parent / "run_end_sv_test"
    req_f.mkdir()
    store.write_json(req_f / "request.json", {"request": req_f.name, "survey_end": "sv_1", "studies": {}})
    store.write_json(survey.active_path(), {
        "id": "sv_1", "state": "approved", "folder": str(req_f),
        "as_found": {"kv": 10.0, "spot": 4.3, "wd_m": 0.007},
    })
    r = runner.Run(req_f)
    r.prof = {**r.prof, "capabilities": {**(r.prof.get("capabilities") or {}), "direct_wd": False}}
    r.a = fake.FakeAdapter()
    monkeypatch.setattr(r.a, "set_wd", lambda *_a: (_ for _ in ()).throw(AssertionError("set_wd must not be called")))
    assert r.end_survey() == "done"
    assert "wd_m" not in r.results.get("restored", {})

