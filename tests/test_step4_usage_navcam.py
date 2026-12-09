"""2026.12.07.12, step 4 of the 7 Dec next steps: usage and navigation (planning.md).
- beam-on time: the time the sample is under the SEM during a request (the watchdog reads the mode), in the results,
  the usage line (requests and sessions), the CSV and the admin page;
- a plain NavCam image mapped to the stage by the holder's socket holes found on it, so move.image takes a point on
  it (fitted when it is taken, or on the first move for older images). Checked on the 7 Dec NavCam image."""
import json
import math
import threading
from pathlib import Path

import numpy as np
import pytest

from phenom_translator import api, facility, fake, images, profile, render, runner, store

DATA = Path(__file__).parent / "data"
IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem")


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(120)
    return f, store.read_json(f / "results.json")


def _xl36():
    """The 36-stub holder's map for the fake's holder type: (type, {code: (X, Y) mm})."""
    t = str(profile.load()["instrument"]["holder_type"])
    assert profile.holder_grid(t, "xl-36", 15.35, 12.7, references={})["ok"]
    return t, images._sockets()


def _holder_picture(sockets, w=912, mm_per_px=99.6 / 912, centre_mm=(0.0, 0.0), rot_deg=0.0, covered=(), seed=0):
    """A NavCam-like picture: a bright grooved plate, the open sockets' holes dark, two dark films."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:w, 0:w].astype(float)
    img = 165 + 25 * np.sin(xx / 9.0) + rng.normal(0, 6, (w, w))
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    for code, (X, Y) in sockets.items():
        if code in covered:
            continue
        u, v = (X - centre_mm[0]) / mm_per_px, -(Y - centre_mm[1]) / mm_per_px
        px, py = w / 2 - 0.5 + c * u - s * v, w / 2 - 0.5 + s * u + c * v
        img[(xx - px) ** 2 + (yy - py) ** 2 <= (1.5 / mm_per_px) ** 2] = 25
    img[int(0.15 * w):int(0.35 * w), int(0.42 * w):int(0.85 * w)] = 30          # a dark film
    img[int(0.62 * w):int(0.82 * w), int(0.20 * w):int(0.83 * w)] = 35          # another
    return np.clip(img, 0, 255).astype(np.uint8)


# ---- beam-on time ------------------------------------------------------------------------------------------------

def test_the_beam_clock_counts_only_time_under_the_sem(tmp_path):
    f = tmp_path / "r"
    f.mkdir()
    store.write_json(f / "request.json", {"request": "r", "studies": {}})
    r = runner.Run(f)
    for t, om in ((0.0, "LiveSem"), (0.5, "LiveSem"), (1.0, "AcquireSemImage"), (1.5, "SelectingNavCam"),
                  (2.0, "LiveNavCam"), (2.5, "LiveSem"), (3.5, "LiveSem"), (4.0, None), (4.5, "LiveSem")):
        r._beam_tick(om, now=t)
    assert r.beam_on_s == pytest.approx(1.0 + 1.0 + 1.0)        # 0-1, 2.5-3.5, and 3.5-4.5 (an unread mode keeps it)


def test_a_request_reports_its_beam_on_time_and_the_usage_line_carries_it(monkeypatch):
    real = runner.Run._watch
    monkeypatch.setattr(runner.Run, "_watch", lambda self, every_s=0.5: real(self, 0.02))   # the fake is quick
    f, res = _run({"im": {**IMG, "kind": "series", "series": {"count": 3, "interval_s": 0.3}}})
    assert res["state"] == "done" and res["beam_on_s"] is not None
    assert 0.4 < res["beam_on_s"] <= res["seconds"] + 0.1
    line = facility.request_usage(f, store.read_json(f / "request.json"), res, "done")
    assert line["beam_on_s"] == res["beam_on_s"]
    csv = facility.usage_csv([line, {**line, "beam_on_s": None}]).splitlines()
    head = csv[0].split(",")
    assert "beam_on_s" in head
    i = head.index("beam_on_s")
    assert csv[1].split(",")[i] == str(res["beam_on_s"]) and csv[2].split(",")[i] == ""


def test_a_session_line_adds_up_its_requests_beam_time(monkeypatch):
    """labt sums phnt's usage column (beam_on_s) over the session's requests (2026.12.09.9: labt's Files.usage)."""
    import datetime
    from lab_translator import sessions
    rows = [{"type": "request", "user": "u", "start": "2026-12-07 10:05:00", "beam_on_s": 30.5},
            {"type": "request", "user": "u", "start": "2026-12-07 10:20:00", "beam_on_s": 12.0},
            {"type": "request", "user": "u", "start": "2026-12-07 11:30:00", "beam_on_s": 99.0},     # after it
            {"type": "request", "user": "u", "start": "2026-12-07 10:40:00"}]                        # not measured
    t0 = datetime.datetime(2026, 12, 7, 10, 0).timestamp()
    t1 = datetime.datetime(2026, 12, 7, 11, 0).timestamp()
    got = []
    monkeypatch.setattr(facility.FAC, "record_usage", got.append)
    monkeypatch.setattr(facility.FAC, "read_usage", lambda *a, **k: rows)
    sessions.Files(facility.FAC).usage({"user": "u", "started_at": t0, "requests": 3}, "ended", t1)
    assert got[-1]["type"] == "session" and got[-1]["beam_on_s"] == 42.5
    monkeypatch.setattr(facility.FAC, "read_usage", lambda *a, **k: [])
    sessions.Files(facility.FAC).usage({"user": "u", "started_at": t0}, "ended", t1)
    assert got[-1]["beam_on_s"] is None


# ---- a plain NavCam image's sockets ------------------------------------------------------------------------------

def test_the_7_dec_navcam_image_fits_its_sockets():
    # the two carbon films on the 36-stub holder, 2026-12-07 (run_20261207_163057_cd2e27), kept half size in grey
    _, sock = _xl36()
    img = render.read_png((DATA / "navcam_20261207.png").read_bytes())
    g = images.socket_geometry(img, {}, sock, size_px=[912, 912])
    assert g["sockets_used"] >= 25 and g["rms_mm"] < 0.35 and g["residual_mm"] < 0.8
    # socket 1's hole, and the fit made by hand that day (31 sockets, rms 0.3 mm) at the image's centre
    X, Y = images.point_mm(g, g["matched"]["1"])
    assert math.hypot(X + 38.375, Y - 38.375) < 0.6
    X, Y = images.point_mm(g, [0.5, 0.5])
    assert math.hypot(X - 0.409, Y + 0.092) < 0.5


def test_a_rotated_shifted_picture_with_covered_sockets_is_fitted():
    _, sock = _xl36()
    covered = {"2", "9", "10", "11", "26", "27", "28", "29", "a", "b", "c", "e", "f", "l", "m", "n"}
    img = _holder_picture(sock, centre_mm=(1.2, -0.8), rot_deg=1.5, covered=covered)
    g = images.socket_geometry(img, {"stage_m": [0.0, 0.0]}, sock)
    assert g["rms_mm"] < 0.2 and not covered & set(g["matched"])        # the grooves shift a centre a little
    for code in ("1", "i", "36"):
        X, Y = images.point_mm(g, g["matched"][code])
        assert math.hypot(X - sock[code][0], Y - sock[code][1]) < 0.3


def test_too_few_holes_is_said():
    _, sock = _xl36()
    img = _holder_picture(sock, covered=set(sock) - {"1", "2", "3"})
    with pytest.raises(ValueError, match="needed"):
        images.socket_geometry(img, {}, sock)


def test_a_navcam_study_maps_itself_and_a_move_goes_to_a_point_on_it(monkeypatch):
    _, sock = _xl36()
    monkeypatch.setattr(fake, "navcam_image", lambda w, h, overview=False: _holder_picture(sock, w=w))
    f, res = _run({"1_nc": {"kind": "navcam", "navcam": {"size_px": [912, 912]}}})
    nc = res["studies"]["1_nc"]
    assert nc["ok"] and nc["socket_fit"]["sockets_used"] >= 30 and nc["socket_fit"]["rms_mm"] < 0.2
    g = store.read_json(f / "1_nc.json")["geometry"]
    at = g["matched"]["i"]                                   # socket i: the holder's centre, (0, 0) mm
    v = api.validate({"go": {"kind": "move", "move": {"image": f"{f.name}/1_nc", "at": at}}})
    assert v["go"]["ok"], v
    f2, res2 = _run({"go": {"kind": "move", "move": {"image": f"{f.name}/1_nc", "at": at}}})
    mv = res2["studies"]["go"]
    assert mv["ok"] and math.hypot(*mv["from_image"]["stage_mm"]) < 0.3


def test_an_older_navcam_image_is_fitted_on_its_first_move_and_kept(monkeypatch):
    _, sock = _xl36()
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {}})
    render.png(f / "nc.png", _holder_picture(sock))
    store.write_json(f / "nc.json", {"study": "nc", "navcam": {"size_px": [912, 912]}, "meta": {"stage_m": [0, 0]}})
    g = images.geometry(f.name, "nc")
    assert g["fitted"] == "sockets" and g["sockets_used"] >= 30
    assert store.read_json(f / "nc.json")["geometry"]["affine"] == g["affine"]
    assert "socket holes found on it" in images.describe(g)
    render.png(f / "bare.png", np.full((300, 300, 3), 120, np.uint8))
    store.write_json(f / "bare.json", {"study": "bare", "navcam": {}, "meta": {}})
    with pytest.raises(ValueError, match="could not be fitted"):
        images.geometry(f.name, "bare")
