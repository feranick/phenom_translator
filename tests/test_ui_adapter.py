"""End-to-end Stages U1 + U2 tests for PHNT_MODE=ui: Pure profile gating, ui_bridge, UiAdapter, moves, montage & STOP."""
from __future__ import annotations

import copy
import math
import threading
import time

import pytest

from phenom_translator import adapter, api, config, fei_tiff, format as fmt, plan, profile, runner, store, ui_adapter, ui_bridge


@pytest.fixture()
def pure_env(tmp_path, monkeypatch):
    """Isolated PHNT_MODE=ui environment with a running FakeUiBackend desktop bridge and reviewed Pure profile."""
    home = tmp_path / "home"
    out = tmp_path / "runs"
    bdir = tmp_path / "ui_bridge"
    gdir = tmp_path / "Pictures"
    monkeypatch.setenv("PHNT_MODE", "ui")
    monkeypatch.setenv("PHNT_HOME", str(home))
    monkeypatch.setenv("PHNT_OUT", str(out))
    monkeypatch.setenv("PHNT_FACILITY", "")
    monkeypatch.setenv("PHNT_UI_BRIDGE", str(bdir))
    monkeypatch.setenv("PHNT_UI_GALLERY", str(gdir))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    profile.clear_cache()

    p = profile.pure_ui_default()
    p["reviewed"] = True
    p["ui"]["gallery_dir"] = str(gdir)
    profile.save(p)

    backend = ui_bridge.FakeUiBackend(gdir, acquire_delay_s=0.05, focus_delay_s=0.02)
    br, thr = ui_bridge.start_background(bdir, backend=backend, kind="test")
    try:
        yield {"home": home, "out": out, "bridge_dir": bdir, "gallery_dir": gdir,
               "backend": backend, "bridge": br, "thread": thr}
    finally:
        br.stop_and_wait(timeout=3.0)
        thr.join(timeout=3.0)
        profile.clear_cache()


def test_config_and_tool_status_for_ui_mode(pure_env):
    assert config.mode() == "ui"
    assert config.simulated() is False
    assert isinstance(adapter.get(), ui_adapter.UiAdapter)
    st = api.tool_status()
    assert st["ui_bridge"]["alive"] is True
    assert "PHNT_MODE=ui" in st["pyphenom"]["note"]
    assert st["settings"]["PHNT_UI_BRIDGE"] == str(pure_env["bridge_dir"])


def test_pure_profile_capability_gating():
    xl = profile.DEFAULT
    pure = profile.pure_ui_default()
    assert profile.cap(xl, "eds") is True
    assert profile.cap(xl, "stage_moves") is True
    assert profile.cap(pure, "eds") is False
    assert profile.cap(pure, "stage_moves") is True
    assert profile.cap(pure, "direct_wd") is False
    assert profile.cap(pure, "exclusive_lock") is False

    sf = fmt.study_format(pure)
    assert sf["kinds"]["image"].get("available", True) is True
    assert sf["kinds"]["focus"].get("available", True) is True
    assert sf["kinds"]["series"].get("available", True) is True
    assert sf["kinds"]["particles"].get("available", True) is True
    assert sf["kinds"]["move"].get("available", True) is True
    assert sf["kinds"]["montage"].get("available", True) is True
    assert sf["kinds"]["eds_point"]["available"] is False
    assert sf["kinds"]["navcam"].get("available", True) is True
    assert sf["kinds"]["wake"].get("available", True) is True
    assert sf["kinds"]["standby"].get("available", True) is True
    assert sf["blocks"]["setup"]["detector"]["choices"] == ["All", "Topo", "EastWest", "NorthSouth"]

    # Valid Pure studies pass validation (Stages U1 + U2 + U3 + wake/NavCam select)
    ok_studies = {
        "0_wake": {"kind": "wake"},
        "1_img": {"kind": "image", "setup": {"kv": 5.3, "spot": "Image", "detector": "Topo"},
                  "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}, "focus": {"mode": "auto"}},
        "2_parts": {"kind": "particles", "acquire": {"size_px": [1920, 1080], "frames": 4, "hfw_um": 400}},
        "3_ser": {"kind": "series", "series": {"count": 2}, "acquire": {"size_px": [960, 540], "frames": 1}},
        "4_grid": {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 20.0}},
        "5_sel": {"kind": "select", "select": {"device": "Sem"}},
        "5b_sel_nav": {"kind": "select", "select": {"device": "NavCam"}},
        "6_move": {"kind": "move", "move": {"x_um": 200, "y_um": -100}},
        "7_pts": {"kind": "image", "points": [[0, 0], [200, 0]], "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "8_mont": {"kind": "montage", "montage": {"tiles": [2, 2], "overlap": 0.15},
                   "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "8b_topo_mont": {"kind": "montage", "montage": {"tiles": [2, 2], "overlap": 0.15, "relief": "topography"},
                         "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "8c_ew": {"kind": "image", "setup": {"detector": "EastWest"},
                  "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "8d_dial": {"kind": "image", "setup": {"topo": [135, 0.8]},
                    "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "9_rep": {"kind": "calibration", "calibration": {"target": "stage_repeatability", "distance_um": 500, "repeats": 2},
                  "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}},
        "9b_nav": {"kind": "navcam"},
    }
    res_ok = fmt.validate(ok_studies, pure)
    for k, r in res_ok.items():
        assert r["ok"], f"{k} failed validation: {r['errors']}"

    # Unsupported studies & fields are cleanly refused
    bad_cases = {
        "eds": {"kind": "eds_point", "eds": {"live_s": 2}},
        "move_far": {"kind": "move", "move": {"x_um": 9000}},
        "nav_ov": {"kind": "navcam", "navcam": {"overview": True}},
        "cr": {"kind": "image", "setup": {"charge_reduction": "Low"}},
        "wd": {"kind": "image", "setup": {"wd_mm": 7.0}},
        "sed": {"kind": "image", "setup": {"detector": "Sed"}},
        "curve": {"kind": "focus", "focus": {"mode": "curve"}},
        "bad_kv": {"kind": "image", "setup": {"kv": 7.5}},
        "bad_spot": {"kind": "image", "setup": {"spot": 3.8}},
    }
    res_bad = fmt.validate(bad_cases, pure)
    for k, r in res_bad.items():
        assert not r["ok"], f"{k} should have been refused on Pure UI profile"

    # Explicit capabilities flags still gate stage moves, wake, NavCam select, and NavCam capture
    u1_only = copy.deepcopy(pure)
    u1_only["capabilities"]["stage_moves"] = False
    u1_only["capabilities"]["wake"] = False
    u1_only["capabilities"]["navcam_select"] = False
    u1_only["capabilities"]["navcam_capture"] = False
    res_u1 = fmt.validate({
        "1_w": {"kind": "wake"},
        "2_m": {"kind": "move", "move": {"x_um": 100}},
        "3_g": {"kind": "montage", "montage": {"tiles": [2, 2]}},
        "4_n": {"kind": "select", "select": {"device": "NavCam"}},
        "5_nc": {"kind": "navcam"},
    }, u1_only)
    assert all(not r["ok"] for r in res_u1.values())


def test_status_discover_and_standby_refusal(pure_env):
    st = api.instrument("status")
    assert st["ok"] is True
    assert st["backend"] == "ui"
    assert st["summary"]["can_image"] is True
    assert st["summary"]["kv"] == pytest.approx(10.0)
    assert st["summary"]["hfw_um"] == pytest.approx(844.0)

    disc = api.instrument("discover")
    assert disc["ok"] is True
    prop = store.read_json(profile.proposed_path())
    assert prop["instrument"]["door"] == "manual"
    assert prop["edx"]["enabled"] is False
    assert prop["capabilities"]["stage_moves"] is True
    assert prop["limits"]["max_move_mm"] == pytest.approx(5.0)

    # StandbyOrUnloaded is honestly reported and refused by runner precheck
    pure_env["backend"].state["instrument_mode"] = "StandbyOrUnloaded"
    pure_env["backend"].state["operational_mode"] = "Unavailable"
    st2 = api.instrument("status")
    assert st2["summary"]["can_image"] is False
    assert any("StandbyOrUnloaded" in w for w in st2["warnings"])

    req_dir = pure_env["out"] / "req_standby"
    req_dir.mkdir(parents=True)
    store.write_json(req_dir / "request.json", {
        "request": req_dir.name, "mode": "ui",
        "studies": {"1_img": {"kind": "image", "acquire": {"size_px": [960, 540], "frames": 1}}},
    })
    rc = runner.Run(req_dir).run()
    assert rc != 0
    state = store.read_json(req_dir / "state.json")
    assert state["state"] == "refused"
    assert "Standby or sample unloaded" in (state.get("message") or "")


def test_end_to_end_image_particles_series_and_restore(pure_env):
    req_dir = pure_env["out"] / "req_u1_e2e"
    req_dir.mkdir(parents=True)
    studies = {
        "1_topo": {
            "kind": "image",
            "setup": {"kv": 5.3, "spot": "Image", "detector": "Topo"},
            "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            "focus": {"mode": "auto"},
        },
        "2_particles": {
            "kind": "particles",
            "setup": {"detector": "All"},
            "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            "particles": {"min_diameter_um": 5.0},
        },
        "3_series": {
            "kind": "series",
            "series": {"count": 2, "interval_s": 0.0},
            "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 500},
        },
    }
    store.write_json(req_dir / "request.json", {"request": req_dir.name, "mode": "ui", "studies": studies})

    r = runner.Run(req_dir)
    q = r.question(list(studies))
    assert "Phenom UI is not locked during the run" in q

    rc = r.run()
    assert rc == 0
    res = store.read_json(req_dir / "results.json")
    assert res["state"] == "done"
    assert not res.get("restore_errors")

    # 1_topo verified: raw TIFF kept with FeiImage tag 34683, PNG preview written
    s1 = res["studies"]["1_topo"]
    assert s1["ok"] is True
    assert s1["meta"]["detector"] == "Topo"
    assert s1["meta"]["kv"] == pytest.approx(5.3)
    assert s1["meta"]["frames"] == 4
    tif_path = req_dir / s1["files"]["tiff"]
    assert tif_path.exists()
    assert "<FeiImage>" in (fei_tiff.extract_fei_xml(tif_path) or "")
    assert (req_dir / s1["files"]["png"]).exists()

    # 2_particles verified (synthetic bright circles detected)
    s2 = res["studies"]["2_particles"]
    assert s2["ok"] is True
    assert s2["stats"]["count"] >= 2

    # 3_series verified
    s3 = res["studies"]["3_series"]
    assert s3["ok"] is True

    # Everything restored cleanly back to initial Pure state
    st = pure_env["backend"].state
    assert st["kv"] == pytest.approx(10.0)
    assert st["spot"] == pytest.approx(4.3)
    assert st["detector"] == "All"
    assert st["hfw_m"] == pytest.approx(844e-6)
    assert st["averaging"] == "High"
    assert st["acquire_size_px"] == [1920, 1080]


def test_select_sem_from_navcam_and_mid_acquire_stop(pure_env):
    # 1) NavCam -> SEM switch via MoveToSemButton
    pure_env["backend"].state["operational_mode"] = "LiveNavCam"
    pure_env["backend"].state["sem_mode"] = "Blank"
    req_sel = pure_env["out"] / "req_sel"
    req_sel.mkdir(parents=True)
    store.write_json(req_sel / "request.json", {
        "request": req_sel.name, "mode": "ui",
        "studies": {"1_sem": {"kind": "select", "select": {"device": "Sem"}}},
    })
    assert runner.Run(req_sel).run() == 0
    assert pure_env["backend"].state["operational_mode"] == "LiveSem"

    # 2) Mid-acquire STOP triggers abort.json without waiting behind bridge._io
    pure_env["backend"].acquire_delay_s = 3.0
    req_stop = pure_env["out"] / "req_stop"
    req_stop.mkdir(parents=True)
    store.write_json(req_stop / "request.json", {
        "request": req_stop.name, "mode": "ui",
        "studies": {"1_slow": {"kind": "image", "setup": {"kv": 5.3},
                               "acquire": {"size_px": [960, 540], "frames": 16, "hfw_um": 600}}},
    })
    t0 = time.monotonic()
    rc_box: list[int] = []
    th = threading.Thread(target=lambda: rc_box.append(runner.Run(req_stop).run()))
    th.start()
    # Wait until bridge enters busy acquire_sem, then send STOP
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = store.read_json(req_stop / "state.json")
        if st.get("state") == "running":
            time.sleep(0.25)
            api.cancel(req_stop.name, by="test")
            break
        time.sleep(0.05)
    th.join(timeout=8.0)
    dt = time.monotonic() - t0
    assert not th.is_alive()
    assert dt < 2.8  # stopped well before the 3.0 s simulated acquisition finished
    res = store.read_json(req_stop / "results.json")
    assert res["state"] == "stopped"


def test_stage_u2_move_points_and_fei_anchor_promotion(pure_env):
    # Request 1: bridge starts unanchored at relative [0, 0] while physical FeiImage position is [350, -200] um.
    # Multi-point image must NOT jump mid-request, and must restore cleanly back to physical start [350, -200] um.
    bk = pure_env["backend"]
    start_phys = list(bk._phys_m)
    req1 = pure_env["out"] / "req_u2_pts"
    req1.mkdir(parents=True)
    store.write_json(req1 / "request.json", {
        "request": req1.name, "mode": "ui",
        "studies": {
            "1_pts": {
                "kind": "image",
                "points": [[0, 0], [250, 0], [250, -140.625]],
                "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            },
        },
    })
    assert runner.Run(req1).run() == 0
    res1 = store.read_json(req1 / "results.json")
    assert res1["state"] == "done"
    assert not res1.get("restore_errors")
    pts = res1["studies"]["1_pts"]["points"]
    assert len(pts) == 3
    assert pts[1]["at_um"] == pytest.approx([250.0, 0.0], abs=2.0)
    assert pts[2]["at_um"] == pytest.approx([250.0, -140.625], abs=2.0)
    # Physical stage returned right back to start_phys
    assert math.hypot(bk._phys_m[0] - start_phys[0], bk._phys_m[1] - start_phys[1]) * 1e6 < 2.0

    # Request 2: as_found() promotes stage to true FeiImage frame ([350, -200] um) so move.image lands on picked spot!
    req2 = pure_env["out"] / "req_u2_pick"
    req2.mkdir(parents=True)
    store.write_json(req2 / "request.json", {
        "request": req2.name, "mode": "ui",
        "studies": {
            "1_pick": {
                "kind": "move",
                "move": {"image": f"{req1.name}/1_pts_p01", "at": [0.75, 0.25], "stay": True},
            },
        },
    })
    assert runner.Run(req2).run() == 0
    res2 = store.read_json(req2 / "results.json")
    assert res2["state"] == "done"
    # Picked point at (0.75, 0.25) on 500 x 281.25 um image centered at (350, -200) um -> (+125, +70.31) um from start
    assert bk._has_fei_anchor is True
    expected_phys_x = start_phys[0] + 125e-6
    expected_phys_y = start_phys[1] + (281.25 * 0.25) * 1e-6
    assert abs(bk._phys_m[0] - expected_phys_x) * 1e6 < 10.0
    assert abs(bk._phys_m[1] - expected_phys_y) * 1e6 < 10.0


def test_stage_u2_montage_with_1_5_deg_rotation_and_zero_fw_changes(pure_env):
    bk = pure_env["backend"]
    start_phys = list(bk._phys_m)
    pure = profile.load()
    sx, sy = plan.montage_step(500.0, 500.0 * 540 / 960, 0.15, pure)
    assert sx == pytest.approx(400.0)
    assert sy == pytest.approx(225.0)

    req_m = pure_env["out"] / "req_u2_montage"
    req_m.mkdir(parents=True)
    store.write_json(req_m / "request.json", {
        "request": req_m.name, "mode": "ui",
        "studies": {
            "1_map": {
                "kind": "montage",
                "montage": {"tiles": [2, 2], "overlap": 0.15},
                "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            },
        },
    })
    assert runner.Run(req_m).run() == 0
    res = store.read_json(req_m / "results.json")
    assert res["state"] == "done"
    assert not res.get("restore_errors")
    m = res["studies"]["1_map"]
    assert m["ok"] is True
    assert m["tiles"] == [2, 2]
    assert m["step_um"] == pytest.approx([400.0, 225.0])
    assert (req_m / m["files"]["tiff"]).exists()
    assert (req_m / m["files"]["png"]).exists()
    assert (req_m / m["sheet"]["png"]).exists()
    # Registration measured all 4 overlapping pairs cleanly despite 1.5 deg stage-to-image angle
    assert m["stitch"]["measured_pairs"] == 4
    assert m["stitch"]["residual_px"] < 2.0
    # Exactly 2 set_hfw calls total (1 to set 500 um, 1 to restore 844 um) -> ZERO mid-montage FW zooms!
    hfw_calls = [c for c in bk.calls if c[0] == "set_hfw"]
    assert len(hfw_calls) == 2
    # Stage returned home cleanly
    assert math.hypot(bk._phys_m[0] - start_phys[0], bk._phys_m[1] - start_phys[1]) * 1e6 < 2.0


def test_stage_u2_stop_mid_move_restores_home(pure_env):
    bk = pure_env["backend"]
    bk.step_delay_s = 0.25
    start_phys = list(bk._phys_m)
    req_s = pure_env["out"] / "req_u2_stop_move"
    req_s.mkdir(parents=True)
    store.write_json(req_s / "request.json", {
        "request": req_s.name, "mode": "ui",
        "studies": {
            "1_move": {"kind": "move", "move": {"x_um": 2400, "y_um": 1200}},
        },
    })
    th = threading.Thread(target=lambda: runner.Run(req_s).run())
    th.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = store.read_json(req_s / "state.json")
        if st.get("state") == "running":
            time.sleep(0.35)
            api.cancel(req_s.name, by="test")
            break
        time.sleep(0.05)
    th.join(timeout=10.0)
    assert not th.is_alive()
    res = store.read_json(req_s / "results.json")
    assert res["state"] == "stopped"
    # Stage returned cleanly back to home after mid-move STOP
    assert math.hypot(bk._phys_m[0] - start_phys[0], bk._phys_m[1] - start_phys[1]) * 1e6 < 10.0
    # kV and HFW still restored after STOP
    assert pure_env["backend"].state["kv"] == pytest.approx(10.0)
    assert pure_env["backend"].state["hfw_m"] == pytest.approx(844e-6)


def test_stage_u2_tracks_live_16_10_viewport_aspect(tmp_path, monkeypatch):
    """Live 16:10 viewport (960x600 .. 7680x4800, y_aspect=0.625) works even with a legacy 16:9 profile."""
    home = tmp_path / "home"
    out = tmp_path / "runs"
    gallery = tmp_path / "Pictures"
    bridge_dir = tmp_path / "ui_bridge"
    monkeypatch.setenv("PHNT_MODE", "ui")
    monkeypatch.setenv("PHNT_HOME", str(home))
    monkeypatch.setenv("PHNT_OUT", str(out))
    monkeypatch.setenv("PHNT_FACILITY", "")
    monkeypatch.setenv("PHNT_UI_BRIDGE", str(bridge_dir))
    monkeypatch.setenv("PHNT_UI_GALLERY", str(gallery))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    profile.clear_cache()

    # Deliberately keep a legacy 16:9 profile on disk (0.5625 + 960x540) while the live Pure UI is 16:10!
    prof = profile.pure_ui_default()
    prof["reviewed"] = True
    prof["ui"]["gallery_dir"] = str(gallery)
    prof["ui"]["stage_y_aspect"] = 0.5625
    prof["ui"]["acquire_sizes"] = [[960, 540], [1920, 1080], [3840, 2160], [7680, 4320]]
    profile.save(prof)

    sizes_16_10 = [(960, 600), (1920, 1200), (3840, 2400), (7680, 4800)]
    backend = ui_bridge.FakeUiBackend(gallery, acquire_delay_s=0.02, focus_delay_s=0.01,
                                      step_delay_s=0.002, acquire_sizes=sizes_16_10)
    br, thr = ui_bridge.start_background(bridge_dir, backend=backend, kind="test")
    try:
        start_phys = list(backend._phys_m)
        # 1. Exact 16:10 axis step: +250 um X (1x Right), +156.25 um Y (1x Up at 500 um FW * 0.625)
        req1 = out / "req_1610_axes"
        req1.mkdir(parents=True)
        store.write_json(req1 / "request.json", {
            "request": req1.name, "mode": "ui",
            "studies": {
                "axes": {
                    "kind": "image",
                    "points": [[0, 0], [250, 0], [250, 156.25]],
                    "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
                },
            },
        })
        assert runner.Run(req1).run() == 0
        res1 = store.read_json(req1 / "results.json")
        assert res1["state"] == "done"
        p3_meta = store.read_json(req1 / "axes_p03.json")
        # Physical <FeiImage> displacement matches planned [250, 156.25] um to < 0.5 um!
        phys_dx = (p3_meta["meta"]["stage_m"][0] - start_phys[0]) * 1e6
        phys_dy = (p3_meta["meta"]["stage_m"][1] - start_phys[1]) * 1e6
        assert phys_dx == pytest.approx(250.0, abs=0.5)
        assert phys_dy == pytest.approx(156.25, abs=0.5)
        # Image geometry recorded actual 16:10 extent (500 x 312.5 um)
        assert p3_meta["geometry"]["extent_um"] == pytest.approx([500.0, 312.5], abs=0.5)
        # Returned cleanly to start_phys with ZERO fine-zoom HFW changes (only set 500 + restore 844)
        assert len([c for c in backend.calls if c[0] == "set_hfw"]) == 2
        assert math.hypot(backend._phys_m[0] - start_phys[0], backend._phys_m[1] - start_phys[1]) * 1e6 < 0.5

        # 2. 2x2 montage on live 16:10 viewport: snaps to [400, 250] um, 0 mid-montage FW changes, 4/4 stitched!
        backend.calls.clear()
        req2 = out / "req_1610_montage"
        req2.mkdir(parents=True)
        store.write_json(req2 / "request.json", {
            "request": req2.name, "mode": "ui",
            "studies": {
                "map": {
                    "kind": "montage",
                    "montage": {"tiles": [2, 2], "overlap": 0.15},
                    "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
                },
            },
        })
        assert runner.Run(req2).run() == 0
        res2 = store.read_json(req2 / "results.json")
        assert res2["state"] == "done"
        m = res2["studies"]["map"]
        assert m["field_um"] == pytest.approx([500.0, 312.5], abs=0.5)
        assert m["step_um"] == pytest.approx([400.0, 250.0], abs=0.5)
        assert m["stitch"]["measured_pairs"] == 4
        assert m["stitch"]["residual_px"] < 2.0
        assert len([c for c in backend.calls if c[0] == "set_hfw"]) == 2
        assert math.hypot(backend._phys_m[0] - start_phys[0], backend._phys_m[1] - start_phys[1]) * 1e6 < 0.5
    finally:
        br.stop_and_wait(timeout=3.0)
        thr.join(timeout=3.0)
        profile.clear_cache()


def test_stage_u3_pure_topography_3d_and_dial(pure_env):
    """End-to-end Pure 3D topographic reconstruction (All + NorthSouth 0° + EastWest 270°) and setup.topo dial."""
    import numpy as np
    from phenom_translator import relief, render

    bk = pure_env["backend"]
    req = pure_env["out"] / "req_u3_topo"
    req.mkdir(parents=True)
    store.write_json(req / "request.json", {
        "request": req.name, "mode": "ui",
        "studies": {
            "1_topo3d": {
                "kind": "montage",
                "montage": {"tiles": [1, 1], "relief": "topography"},
                "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            },
            "2_dial": {
                "kind": "image",
                "setup": {"topo": [135, 0.9]},
                "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500},
            },
        },
    })
    assert runner.Run(req).run() == 0
    res = store.read_json(req / "results.json")
    assert res["state"] == "done"
    assert not res.get("restore_errors")
    t3d = res["studies"]["1_topo3d"]
    assert t3d["ok"] is True
    assert t3d["relief"]["source"] == "topography"
    assert not t3d["relief"].get("one_direction")
    lk = t3d["relief"]["likeness_to_normal"]
    assert abs(lk["EastWest"]) < 0.7
    assert abs(lk["NorthSouth"]) < 0.7
    for key in ("eastwest_png", "northsouth_png", "height_png", "relief_png", "heights_npy", "html"):
        assert key in t3d["files"] and (req / t3d["files"][key]).exists()
    # Reconstructed heights must correlate positively with the raised bright domes (catches 90°/sign swaps!)
    z = np.load(req / t3d["files"]["heights_npy"])
    norm = relief._fit(render.read_tiff((req / t3d["files"]["tiff"]).read_bytes()), max(z.shape))
    a, b = z.ravel() - z.mean(), norm.ravel() - norm.mean()
    corr = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))
    assert corr > 0.35, f"reconstructed topography height did not raise domes (corr={corr:.3f})"
    # setup.topo study drove set_topo_dial(135, 0.9) and recorded it
    d2 = res["studies"]["2_dial"]
    assert d2["ok"] is True
    assert d2["setup"]["topo"]["angle_deg"] == pytest.approx(135.0)
    assert any(c[0] == "set_topo_dial" and c[1]["angle_deg"] == pytest.approx(135.0) for c in bk.calls)
    # Detector restored cleanly back to All
    assert bk.state["detector"] == "All"


def test_pure_stroke_enforces_8_8_mm_travel_and_montage_span(pure_env):
    """Pure Single Mount physical travel (±8.8 mm) is enforced at both validation and pre-loop montage check."""
    bk = pure_env["backend"]
    pure = profile.pure_ui_default()
    assert pure["ranges"]["stage_x_mm"] == [-8.8, 8.8]
    assert pure["ranges"]["stage_y_mm"] == [-8.8, 8.8]
    assert adapter.get().stroke() == {"x_m": [-0.0088, 0.0088], "y_m": [-0.0088, 0.0088]}

    # Validation refuses a 17x28 montage at 1262 µm FW whose span exceeds 17.6 mm travel, even with raised limits
    wide = copy.deepcopy(pure)
    wide["limits"].update({"max_move_mm": 15.0, "montage_tiles_max": 500, "study_minutes_max": 300.0})
    v = fmt.validate({
        "too_big": {"kind": "montage", "montage": {"tiles": [17, 28], "overlap": 0.10},
                    "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 1262}},
        "fits": {"kind": "montage", "montage": {"tiles": [13, 21], "overlap": 0.10},
                 "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 1262}},
    }, wide)
    assert not v["too_big"]["ok"] and any("exceeds the stage's travel" in e for e in v["too_big"]["errors"])
    assert v["fits"]["ok"], v["fits"]["errors"]

    # Runner pre-loop corner check refuses an off-centre montage BEFORE acquiring tile 0 (0 TIFFs taken!)
    prof = profile.load()
    prof["limits"]["max_move_mm"] = 10.0
    profile.save(prof)
    bk._has_fei_anchor = True
    bk.state["stage_m"] = [0.0082, 0.0]
    bk.state["stage_mode"] = "FeiImage"
    bk.calls.clear()
    req = pure_env["out"] / "req_out_of_stroke"
    req.mkdir(parents=True)
    store.write_json(req / "request.json", {
        "request": req.name, "mode": "ui",
        "studies": {
            "1_edge": {
                "kind": "montage",
                "montage": {"tiles": [3, 3], "overlap": 0.10},
                "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 1000},
            },
        },
    })
    assert runner.Run(req).run() == 0
    res = store.read_json(req / "results.json")
    s1 = res["studies"]["1_edge"]
    assert s1["ok"] is False
    assert "outside the stage's stroke" in s1["error"]
    assert not any(c[0] == "acquire_sem" for c in bk.calls)


def test_ui_bridge_client_seq_unique_when_clock_frozen_and_move_payload_guard(pure_env, monkeypatch):
    """2026-12-22 mosquito stress test: concurrent main (move_stage) and watchdog (status) calls in the same PID
    must never collide on time.time_ns(), and move_to rejects unexpected payloads with AdapterError (not KeyError)."""
    import threading
    from phenom_translator.adapter import AdapterError

    a = adapter.get()
    monkeypatch.setattr(ui_bridge.time, "time_ns", lambda: 1797951804000000000)
    errors: list[Exception] = []
    lock = threading.Lock()

    def watchdog_spam():
        try:
            for _ in range(15):
                st = a._call("status", timeout_s=10.0)
                assert st["instrument_mode"] == "Operational"
        except Exception as e:  # noqa: BLE001
            with lock:
                errors.append(e)

    def move_spam():
        try:
            for k in range(10):
                pos = a.move_to(0.0, (k % 2) * 50e-6)
                assert "x_m" in pos and "y_m" in pos
        except Exception as e:  # noqa: BLE001
            with lock:
                errors.append(e)

    t1 = threading.Thread(target=watchdog_spam)
    t2 = threading.Thread(target=move_spam)
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)
    assert not errors, errors

    # Belt-and-suspenders guard if a bridge answer ever lacks stage coordinates
    monkeypatch.setattr(a, "_call", lambda verb, args=None, timeout_s=30.0: {"instrument_mode": "Operational"})
    with pytest.raises(AdapterError, match="without stage coordinates"):
        a.move_to(0.0, 0.0)


def test_pure_autofocus_false_end_warns_and_aborts_montage(tmp_path, monkeypatch):
    """2026-12-22 mosquito stress test: Phenom Pure autofocus stopping at 3.3 mm warns without crashing on set_wd
    and aborts a following montage BEFORE acquiring defocused tiles (even if profile.json still has null false_end)."""
    assert profile.pure_ui_default()["ranges"]["autofocus_false_end_mm"] == 3.3

    home = tmp_path / "home"
    out = tmp_path / "runs"
    bdir = tmp_path / "bridge"
    gdir = tmp_path / "Pictures"
    monkeypatch.setenv("PHNT_HOME", str(home))
    monkeypatch.setenv("PHNT_OUT", str(out))
    monkeypatch.setenv("PHNT_MODE", "ui")
    monkeypatch.setenv("PHNT_UI_BRIDGE", str(bdir))
    monkeypatch.setenv("PHNT_UI_GALLERY", str(gdir))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setenv("PHNT_EXCLUSIVE", "0")
    profile.clear_cache()

    prof = profile.pure_ui_default()
    prof["reviewed"] = True
    # Simulate an existing deployed profile.json that still has autofocus_false_end_mm: null
    prof["ranges"]["autofocus_false_end_mm"] = None
    profile.save(prof)

    bk = ui_bridge.FakeUiBackend(gdir, acquire_delay_s=0.01, focus_delay_s=0.01, step_delay_s=0.0, autofocus_wd_mm=3.3)
    br, thr = ui_bridge.start_background(bdir, backend=bk, kind="session")
    try:
        req = out / "req_false_end"
        req.mkdir(parents=True)
        store.write_json(req / "request.json", {
            "request": req.name, "mode": "ui",
            "studies": {
                "a_focus": {"kind": "focus", "focus": {"mode": "auto"}},
                "b_finder": {
                    "kind": "montage",
                    "focus": {"mode": "none"},
                    "montage": {"tiles": [2, 2], "overlap": 0.20, "relief": "none"},
                    "acquire": {"size_px": [960, 540], "frames": 1},
                },
            },
        })
        assert runner.Run(req).run() == 0
        res = store.read_json(req / "results.json")
        assert res["state"] == "done"
        f_res = res["studies"]["a_focus"]
        assert f_res["ok"] is True
        assert f_res["false_end"] is True
        assert f_res["rejected"] == {"wd_mm": 3.3, "from_wd_mm": 7.122}
        assert "autofocus_false_end_mm" in f_res["warning"]
        m_res = res["studies"]["b_finder"]
        assert m_res["ok"] is False
        assert "false end" in m_res["error"]
        assert not any(c[0] == "acquire_sem" for c in bk.calls)
    finally:
        br.stop_and_wait(timeout=3.0)
        thr.join(timeout=3.0)
        profile.clear_cache()


def test_pure_montage_detects_actual_540_aspect_vs_600_uia_preset(tmp_path, monkeypatch):
    """2026-12-21 penny stress test: when OperationalSettings reports 960x600 (0.625) after RDP reconnect while
    saved TIFFs are 960x540 (0.5625), overlap=0.10 must still achieve ~10% real vertical overlap and clean 3D stitch."""
    home = tmp_path / "home"
    out = tmp_path / "runs"
    bdir = tmp_path / "bridge"
    gdir = tmp_path / "Pictures"
    monkeypatch.setenv("PHNT_HOME", str(home))
    monkeypatch.setenv("PHNT_OUT", str(out))
    monkeypatch.setenv("PHNT_MODE", "ui")
    monkeypatch.setenv("PHNT_UI_BRIDGE", str(bdir))
    monkeypatch.setenv("PHNT_UI_GALLERY", str(gdir))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setenv("PHNT_EXCLUSIVE", "0")
    profile.clear_cache()

    prof = profile.pure_ui_default()
    prof["reviewed"] = True
    prof["ui"]["acquire_sizes"] = [[960, 600], [1920, 1200], [3840, 2400]]
    profile.save(prof)

    bk = ui_bridge.FakeUiBackend(
        gdir, acquire_delay_s=0.01, focus_delay_s=0.01, step_delay_s=0.0,
        acquire_sizes=[[960, 600], [1920, 1200]],
        saved_size_px=(960, 540),
    )
    br, thr = ui_bridge.start_background(bdir, backend=bk, kind="session")
    try:
        # Run 1: fresh bridge (no prior TIFF yet) — tile 1 detects 960x540 and tightens row step for Pass 1 & 3D passes
        req1 = out / "req_aspect_first"
        req1.mkdir(parents=True)
        store.write_json(req1 / "request.json", {
            "request": req1.name, "mode": "ui",
            "studies": {
                "a_map": {
                    "kind": "montage",
                    "montage": {"tiles": [2, 2], "overlap": 0.10, "relief": "topography", "full_res": False},
                    "acquire": {"size_px": [960, 600], "frames": 1, "hfw_um": 500},
                },
            },
        })
        assert runner.Run(req1).run() == 0
        res1 = store.read_json(req1 / "results.json")
        m1 = res1["studies"]["a_map"]
        assert m1["ok"] is True
        # True 960x540 height at 500 µm FW is 281.25 µm; 10% overlap -> ~253 µm step (vs 281.25 µm = 0% overlap before!)
        assert m1["field_um"] == pytest.approx([500.0, 281.25], abs=0.5)
        assert m1["step_um"][1] <= 260.0
        pairs1 = store.read_json(req1 / "a_map.json")["montage"]["pairs"]
        vert1 = [p for p in pairs1 if p["a"][0] == p["b"][0]]
        assert len(vert1) == 2 and all(p["measured"] for p in vert1), vert1
        assert m1["stitch"]["measured_pairs"] >= 3
        assert m1["stitch"]["residual_px"] < 2.5
        assert m1["relief"]["source"] == "topography"

        # Run 2: bridge now already knows fei_size_px == [960, 540] before tile 0 via actual_image_aspect()
        assert adapter.get().actual_image_aspect() == pytest.approx(540.0 / 960.0)
        bk.calls.clear()
        req2 = out / "req_aspect_second"
        req2.mkdir(parents=True)
        store.write_json(req2 / "request.json", {
            "request": req2.name, "mode": "ui",
            "studies": {
                "a_map": {
                    "kind": "montage",
                    "montage": {"tiles": [2, 3], "overlap": 0.15, "relief": "none", "full_res": False},
                    "acquire": {"size_px": [960, 600], "frames": 1, "hfw_um": 500},
                },
            },
        })
        assert runner.Run(req2).run() == 0
        m2 = store.read_json(req2 / "results.json")["studies"]["a_map"]
        assert m2["ok"] is True
        assert m2["field_um"] == pytest.approx([500.0, 281.25], abs=0.5)
        # 15% overlap on 281.25 µm height snaps to Ctrl+Down grid (0.10 * 500 * 0.625 = 31.25 µm -> 7 * 31.25 = 218.75 µm)
        assert m2["step_um"][1] == pytest.approx(218.75, abs=0.1)
        # Zero mid-montage fine-zoom set_hfw calls across all 3 rows (only initial 500 µm + restore 844 µm)
        assert len([c for c in bk.calls if c[0] == "set_hfw"]) == 2
        pairs2 = store.read_json(req2 / "a_map.json")["montage"]["pairs"]
        vert2 = [p for p in pairs2 if p["a"][0] == p["b"][0]]
        assert len(vert2) == 4 and all(p["nominal"][1] <= 430.0 and p["measured"] for p in vert2), vert2
        assert m2["stitch"]["measured_pairs"] >= 5
        assert m2["stitch"]["residual_px"] < 2.5
    finally:
        br.stop_and_wait(timeout=3.0)
        thr.join(timeout=3.0)
        profile.clear_cache()


def test_ui_adapter_emission_si_heartbeat_quick_and_move_cache_patch(pure_env, monkeypatch):
    """Wave 1C: UiAdapter.emission() returns SI current_a, quick() trusts fresh heartbeat (0 IPCs),
    and move_stage patches _cache in place instead of wiping it."""
    a = adapter.get()
    # 1. emission() uses SI Amperes key matching PhenomAdapter / FakeAdapter
    em = a.emission()
    assert "current_a" in em and "current_ua" not in em
    assert em["current_a"] == pytest.approx(40.3e-6)

    # 2. Warm bridge heartbeat -> quick() serves from fresh heartbeat with ZERO "status" IPC calls
    st_init = a.status()
    assert st_init["operational_mode"] == "LiveSem"
    # Ensure heartbeat carries fresh instrument snapshot (published by bridge watch / verb)
    pure_env["bridge"].heartbeat()
    ipc_calls = []
    orig_call = a.client.call

    def spy_call(verb, args=None, timeout_s=30.0):
        ipc_calls.append(verb)
        return orig_call(verb, args or {}, timeout_s=timeout_s)

    monkeypatch.setattr(a.client, "call", spy_call)
    # Trigger one verb so heartbeat has fresh instrument payload
    a.move_to(50e-6, 0.0)
    assert ipc_calls == ["move_stage"]
    # _cache was patched in place (NOT wiped!), and stage() reads without a new status IPC
    assert a._cache is not None and a._cache["stage_m"][0] == pytest.approx(50e-6, abs=2e-6)
    pos = a.stage()
    assert pos["x_m"] == pytest.approx(50e-6, abs=2e-6)
    assert ipc_calls == ["move_stage"]
    # quick() reads from fresh heartbeat.json (< 2.0 s) with ZERO "status" IPC
    q = a.quick()
    assert q["operational_mode"] == "LiveSem"
    assert ipc_calls == ["move_stage"]


def test_pure_wake_from_standby_and_select_navcam_end_to_end(pure_env, monkeypatch):
    """End-to-end Pure UI wake (StandbyOrUnloaded -> LiveNavCam) and SEM <-> NavCam switching."""
    from lab_translator import goahead
    bk = pure_env["backend"]

    # Auto-approve tier-3 wake confirmation in test
    def _auto_yes(folder, q, *args, **kwargs):
        return {"answer": "yes", "by": "test"}

    monkeypatch.setattr(goahead, "ask", _auto_yes)

    # 1) Full Standby -> wake + select NavCam in one request
    bk.state["instrument_mode"] = "StandbyOrUnloaded"
    bk.state["operational_mode"] = "Unavailable"
    bk.state["sem_mode"] = "Off"
    req_wake = pure_env["out"] / "req_pure_wake_navcam"
    req_wake.mkdir(parents=True)
    store.write_json(req_wake / "request.json", {
        "request": req_wake.name, "mode": "ui",
        "studies": {
            "1_wake": {"kind": "wake"},
            "2_navcam": {"kind": "select", "select": {"device": "NavCam"}},
        },
    })
    assert runner.Run(req_wake).run() == 0
    res_w = store.read_json(req_wake / "results.json")
    assert res_w["state"] == "done"
    assert res_w["studies"]["1_wake"]["ok"] is True
    assert res_w["studies"]["2_navcam"]["ok"] is True
    assert bk.state["instrument_mode"] == "Operational"
    assert bk.state["operational_mode"] == "LiveNavCam"

    # 2) Starting in LiveNavCam, an image study switches NavCam -> SEM and restores back to LiveNavCam
    req_img = pure_env["out"] / "req_pure_from_navcam"
    req_img.mkdir(parents=True)
    store.write_json(req_img / "request.json", {
        "request": req_img.name, "mode": "ui",
        "studies": {"1_img": {"kind": "image", "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 500}}},
    })
    assert runner.Run(req_img).run() == 0
    res_i = store.read_json(req_img / "results.json")
    assert res_i["state"] == "done"
    assert res_i["restored"]["device"] == "LiveNavCam"
    assert bk.state["operational_mode"] == "LiveNavCam"

    # 3) Explicit select Sem -> stays in LiveSem, then explicit select NavCam -> switches & stays in LiveNavCam
    req_sem = pure_env["out"] / "req_pure_to_sem"
    req_sem.mkdir(parents=True)
    store.write_json(req_sem / "request.json", {
        "request": req_sem.name, "mode": "ui",
        "studies": {"1_sem": {"kind": "select", "select": {"device": "Sem"}}},
    })
    assert runner.Run(req_sem).run() == 0
    assert bk.state["operational_mode"] == "LiveSem"

    req_nav = pure_env["out"] / "req_pure_to_navcam"
    req_nav.mkdir(parents=True)
    store.write_json(req_nav / "request.json", {
        "request": req_nav.name, "mode": "ui",
        "studies": {"1_nav": {"kind": "select", "select": {"device": "NavCam"}}},
    })
    assert runner.Run(req_nav).run() == 0
    res_n = store.read_json(req_nav / "results.json")
    assert res_n["state"] == "done" and res_n["studies"]["1_nav"]["ok"] is True
    assert bk.state["operational_mode"] == "LiveNavCam"

    # 4) Unloaded/door-open StandbyOrUnloaded (no 'Start imaging' tooltip) fails wake cleanly
    bk.state["instrument_mode"] = "StandbyOrUnloaded"
    bk.state["operational_mode"] = "Unavailable"
    bk.wake_tooltip = None
    assert api.instrument("status")["summary"]["can_image"] is False
    req_fail = pure_env["out"] / "req_pure_wake_unloaded"
    req_fail.mkdir(parents=True)
    store.write_json(req_fail / "request.json", {
        "request": req_fail.name, "mode": "ui",
        "studies": {"1_wake": {"kind": "wake"}},
    })
    assert runner.Run(req_fail).run() != 0
    res_f = store.read_json(req_fail / "results.json")
    assert res_f["studies"]["1_wake"]["ok"] is False
    assert "Start imaging" in (res_f["studies"]["1_wake"].get("error") or "")


def test_pure_standby_validation_and_end_to_end(pure_env, monkeypatch):
    """Pure UI standby: last-study validation, XL gating, end-to-end LiveSem -> StandbyOrUnloaded, and no-op when already Standby."""
    from lab_translator import goahead
    bk = pure_env["backend"]
    pure = profile.pure_ui_default()
    xl = profile.DEFAULT

    # XL default profile keeps standby disabled; Pure (including legacy profile.json lacking explicit key) enables it
    assert profile.cap(xl, "standby") is False
    assert profile.cap(pure, "standby") is True
    legacy_pure = copy.deepcopy(pure)
    legacy_pure["capabilities"].pop("standby", None)
    assert profile.cap(legacy_pure, "standby") is True

    assert fmt.validate({"1_stby": {"kind": "standby"}}, xl)["1_stby"]["ok"] is False
    assert fmt.validate({"1_stby": {"kind": "standby"}}, pure)["1_stby"]["ok"] is True
    # Must be last in name order
    v_order = fmt.validate({"1_stby": {"kind": "standby"}, "2_img": {"kind": "image"}}, pure)
    assert not v_order["1_stby"]["ok"] and "last" in v_order["1_stby"]["errors"][0]

    asked = []
    monkeypatch.setattr(goahead, "ask", lambda folder, q, *a, **k: (asked.append(q) or {"answer": "yes", "by": "test"}))

    # 1) Image + Standby: takes image, enters Standby without watchdog tripping or restore reversing it
    req_s = pure_env["out"] / "req_pure_standby"
    req_s.mkdir(parents=True)
    store.write_json(req_s / "request.json", {
        "request": req_s.name, "mode": "ui",
        "studies": {
            "1_img": {"kind": "image", "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 500}},
            "2_standby": {"kind": "standby"},
        },
    })
    assert runner.Run(req_s).run() == 0
    res = store.read_json(req_s / "results.json")
    assert res["state"] == "done"
    assert res["studies"]["1_img"]["ok"] is True
    assert res["studies"]["2_standby"]["ok"] is True
    assert res["restored"] == {"standby": True}
    assert bk.state["instrument_mode"] == "StandbyOrUnloaded"
    assert asked and "Standby" in asked[-1]
    assert "left in Standby at the end" in asked[-1]
    assert "put back at the end" not in asked[-1]
    assert "comes back at the end" not in asked[-1]

    # 2) Already in StandbyOrUnloaded -> standalone standby is a clean no-op
    assert api.instrument("status")["instrument_mode"] == "StandbyOrUnloaded"
    req_again = pure_env["out"] / "req_pure_standby_already"
    req_again.mkdir(parents=True)
    store.write_json(req_again / "request.json", {
        "request": req_again.name, "mode": "ui",
        "studies": {"1_standby": {"kind": "standby"}},
    })
    assert runner.Run(req_again).run() == 0
    res2 = store.read_json(req_again / "results.json")
    assert res2["state"] == "done" and res2["studies"]["1_standby"]["already"] is True


def test_pure_montage_sets_label_cleans_pictures_and_zips_tiles(pure_env):
    """Pure 3D montage sets Databar sample label (restoring it at end), leaves 0 TIFFs in gallery_dir,
    and archives all per-tile files into <name>_tiles.zip while keeping stitched/3D outputs loose."""
    import zipfile

    bk = pure_env["backend"]
    bk.state["label"] = "Ni-post-flash"
    req_dir = pure_env["out"] / "req_pure_zip_label"
    req_dir.mkdir(parents=True)
    store.write_json(req_dir / "request.json", {
        "request": req_dir.name, "mode": "ui",
        "studies": {
            "shale_3d": {
                "kind": "montage",
                "sample": {"name": "coffee bean / sec 1"},
                "setup": {"kv": 10, "spot": "Image", "detector": "All"},
                "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 500},
                "focus": {"mode": "none"},
                "montage": {"tiles": [2, 2], "overlap": 0.15, "relief": "topography"},
            },
        },
    })
    assert runner.Run(req_dir).run() == 0
    res = store.read_json(req_dir / "results.json")
    assert res["state"] == "done"
    m = res["studies"]["shale_3d"]
    assert m["ok"] is True

    # 1) Databar label was set to sanitized sample.name during the run and restored to original at the end
    label_calls = [args["label"] for fn, args in bk.calls if fn == "set_label"]
    assert "coffee_bean_sec_1" in label_calls
    assert bk.state["label"] == "Ni-post-flash"
    assert res["restored"]["label"] == "Ni-post-flash"

    # 2) Zero leftover TIFFs remain in ~/Pictures (gallery_dir)
    leftover = list(pure_env["gallery_dir"].glob("*.tif*"))
    assert leftover == [], f"leftover gallery TIFFs: {leftover}"

    # 3) All 20 per-tile files (4*(tiff+png+json) + 4*eastwest + 4*northsouth) zipped into shale_3d_tiles.zip
    zpath = req_dir / m["files"]["tiles_zip"]
    assert zpath.name == "shale_3d_tiles.zip" and zpath.exists()
    assert m["tiles_archive"]["count"] == 20
    with zipfile.ZipFile(zpath) as zf:
        znames = set(zf.namelist())
    assert "shale_3d_t01_01.tiff" in znames
    assert "shale_3d_t01_01_eastwest.tiff" in znames
    assert "shale_3d_t02_02_northsouth.tiff" in znames
    assert not list(req_dir.glob("shale_3d_t*.tiff"))
    # Top-level stitched & 3D outputs stay loose and directly readable
    for k in ("tiff", "png", "relief_png", "height_png", "html"):
        assert (req_dir / m["files"][k]).exists(), k
    assert (req_dir / m["sheet"]["png"]).exists()


def test_pure_navcam_capture_end_to_end_and_non_tiff_gallery(pure_env, tmp_path):
    """Pure UI kind='navcam' captures an RGB optical image from LiveNavCam, moves it out of gallery_dir,
    sets/restores label, skips XL socket_fit_error on Single Mount, and also handles non-TIFF (.png) NavCam saves."""
    from PIL import Image
    import numpy as np

    bk = pure_env["backend"]
    bk.state["operational_mode"] = "LiveNavCam"
    bk.state["sem_mode"] = "Blank"
    bk.state["label"] = "old-sample"

    req_dir = pure_env["out"] / "req_pure_navcam"
    req_dir.mkdir(parents=True)
    store.write_json(req_dir / "request.json", {
        "request": req_dir.name, "mode": "ui",
        "studies": {
            "1_nav": {"kind": "navcam", "sample": {"name": "lincoln penny"}},
        },
    })
    assert runner.Run(req_dir).run() == 0
    res = store.read_json(req_dir / "results.json")
    assert res["state"] == "done"
    nav = res["studies"]["1_nav"]
    assert nav["ok"] is True
    assert "socket_fit_error" not in nav
    assert (req_dir / nav["files"]["tiff"]).exists()
    assert (req_dir / nav["files"]["png"]).exists()
    assert nav["meta"]["device"] == "NavCam"
    assert nav["meta"]["hfw_m"] == pytest.approx(0.012)
    assert nav["meta"]["pixel_m"][0] == pytest.approx(0.012 / 960.0)
    # Single Mount Pure NavCam writes stage geometry so move.image works directly on it
    assert nav["geometry"]["top_left_mm"] == pytest.approx([-6.0, 3.375], abs=1e-3)
    assert nav["geometry"]["extent_um"] == pytest.approx([12000.0, 6750.0], abs=1.0)
    side = store.read_json(req_dir / "1_nav.json")
    assert side["geometry"] == nav["geometry"]

    # Follow-up move.image directly targets a feature picked on that NavCam image (at [0.75, 0.25] -> [+3.0, +1.6875] mm)
    req_mv = pure_env["out"] / "req_pure_move_from_navcam"
    req_mv.mkdir(parents=True)
    store.write_json(req_mv / "request.json", {
        "request": req_mv.name, "mode": "ui",
        "studies": {
            "1_go": {"kind": "move", "move": {"image": f"{req_dir.name}/1_nav", "at": [0.75, 0.25], "stay": True}},
        },
    })
    assert runner.Run(req_mv).run() == 0
    res_mv = store.read_json(req_mv / "results.json")
    assert res_mv["state"] == "done"
    go = res_mv["studies"]["1_go"]
    assert go["ok"] is True
    assert go["from_image"]["stage_mm"] == pytest.approx([3.0, 1.6875], abs=1e-3)
    assert go["at_um"][0] == pytest.approx(3000.0, abs=150.0)
    assert go["at_um"][1] == pytest.approx(1687.5, abs=150.0)
    # RGB preview written cleanly
    with Image.open(req_dir / nav["files"]["png"]) as im:
        assert im.mode == "RGB"
    # Label updated for capture and restored, and gallery_dir left empty
    assert "lincoln_penny" in [a["label"] for fn, a in bk.calls if fn == "set_label"]
    assert bk.state["label"] == "old-sample"
    assert list(pure_env["gallery_dir"].glob("*")) == []

    # Non-TIFF (.png) file saved into gallery_dir (in case Pure NavCam writes PNG/JPG) loads and saves as RGB TIFF
    png_src = pure_env["gallery_dir"] / "navcam_shot.png"
    Image.fromarray(np.full((120, 160, 3), [180, 120, 80], dtype=np.uint8), "RGB").save(png_src)
    loaded = fei_tiff.read_fei_tiff(png_src, crop=True, meta={"device": "NavCam", "hfw_m": 0.012})
    assert loaded["array"].shape == (120, 160, 3)
    ad = ui_adapter.UiAdapter(pure_env["bridge_dir"])
    ad._gallery_tiffs.append(png_src)
    dst_tif = tmp_path / "converted.tiff"
    ad.save(loaded, dst_tif)
    assert dst_tif.exists() and not png_src.exists()
    with Image.open(dst_tif) as im:
        assert im.size == (160, 120) and im.mode == "RGB"


def test_win_pure_acquire_navcam_full_lookup_and_no_sem_stage_pollution(tmp_path):
    """WinPureBackend.acquire_navcam uses full UIA lookup (use_cache=False), handles instant PNG/TIFF saves
    without TimedProgressIndicator, refuses LiveSem, and never mutates SEM _pos_m."""
    from pathlib import Path
    from PIL import Image
    import numpy as np
    from phenom_translator import ui_win

    gdir = tmp_path / "Pictures"
    gdir.mkdir()
    nav_nodes = [
        {"type": "Pane", "class_base": "LiveToolbar", "offscreen": False, "rect": [0, 0, 50, 400]},
        {"type": "Button", "class_base": "MoveToSemButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class_base": "AcquireButton", "offscreen": False, "rect": [0, 110, 50, 50]},
        {"type": "Button", "class_base": "NavCamFocusButton", "offscreen": False, "rect": [0, 210, 50, 50]},
        {"type": "Pane", "class_base": "Databar", "offscreen": False},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": "58"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": " ×"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": "12"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": " mm"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": "6.755"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": " mm"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": "penny"},
        {"type": "Edit", "class_base": "TextField", "ancestry": "Databar", "value": ""},
    ]

    class _FakeWin:
        def find_window(self, *_a, **_k):
            return {"hwnd": 100, "pid": 4242, "title": "Phenom User Interface", "minimized": False}
        def focus_window(self, _hwnd):
            return True
        def is_desktop_locked(self):
            return False, "Default"
        def click_screen(self, x, y, **_k):
            # Simulate Phenom UI writing an instant NavCam PNG without showing TimedProgressIndicator
            Image.fromarray(np.full((60, 80, 3), 128, dtype=np.uint8), "RGB").save(gdir / "penny01.png")
            return {"x": x, "y": y}

    class _FakeUia:
        def snapshot(self, _hwnd):
            return nav_nodes, [None] * len(nav_nodes)
        def fast_busy_poll(self, _hwnd):
            return {"busy": None, "acquire_visible": True, "acquire_rect": None, "cancel_rect": None, "countdown": None}

    bk = ui_win.WinPureBackend.__new__(ui_win.WinPureBackend)
    bk.gallery_dir = gdir
    bk.process_name = "PhenomUserInterface"
    bk.win = _FakeWin()
    bk._uia_local = type("_L", (), {"reader": _FakeUia()})()
    bk._pos_m = [0.00123, -0.00045]
    bk._has_fei_anchor = False
    bk._fei_offset_m = None
    bk._last_fei_pos_m = None
    bk._last_beam_shift_m = None
    bk._last_fei_size_px = None
    bk._last_snap = None
    bk._last_state = None
    bk._last_state_at = float("-inf")
    bk._acquire_btn_cache = None

    use_cache_flags = []
    orig_find = ui_win.WinPureBackend._find_toolbar_button
    def _spy_find(self, cls, **kw):
        use_cache_flags.append((cls, kw.get("use_cache")))
        return orig_find(self, cls, **kw)
    bk._find_toolbar_button = _spy_find.__get__(bk, ui_win.WinPureBackend)

    out = bk.acquire_navcam(timeout_s=5.0)
    assert use_cache_flags == [("AcquireButton", False)]
    assert Path(out["image_path"]).name == "penny01.png"
    assert out["meta"]["device"] == "NavCam"
    assert out["meta"]["hfw_m"] == pytest.approx(0.012)
    assert out["meta"]["wd_m"] == pytest.approx(0.006755)
    assert bk._pos_m == [0.00123, -0.00045]

    # Refuses when in LiveSem
    sem_nodes = [
        {"type": "Button", "class_base": "SemFocusButton", "offscreen": False, "rect": [0, 210, 50, 50]},
        {"type": "Button", "class_base": "AcquireButton", "offscreen": False, "rect": [0, 110, 50, 50]},
    ]
    bk._uia_local.reader.snapshot = lambda _hwnd: (sem_nodes, [None] * len(sem_nodes))
    with pytest.raises(RuntimeError, match="LiveSem"):
        bk.acquire_navcam(timeout_s=2.0)


def test_win32_error_5_diagnosis_desktop_keep_awake_and_locked_warning(pure_env, monkeypatch):
    """Win32 error 5 diagnoses locked desktop vs UIPI elevation mismatch; DesktopKeepAwake holds display awake,
    nudges idle only when unlocked+idle, and restores ES_CONTINUOUS on stop; status() warns when locked."""
    from phenom_translator import ui_win

    # 1) Win32Input.diagnose_access_denied() distinguishes locked desktop vs UIPI mismatch
    w = ui_win.Win32Input.__new__(ui_win.Win32Input)
    w._last_target_pid = 9999
    w.is_desktop_locked = lambda: (True, "Winlogon")
    w.uipi_mismatch = lambda _pid: False
    msg_locked = w.diagnose_access_denied(9999)
    assert "locked" in msg_locked.lower() and "Winlogon" in msg_locked

    w.is_desktop_locked = lambda: (False, "Default")
    w.uipi_mismatch = lambda _pid: True
    msg_uipi = w.diagnose_access_denied(9999)
    assert "Administrator" in msg_uipi and "UIPI" in msg_uipi

    # 2) DesktopKeepAwake sets ES_CONTINUOUS|DISPLAY|SYSTEM, nudges only when unlocked and idle >= threshold,
    #    and releases ES_CONTINUOUS cleanly on stop()
    events: list[tuple] = []
    state = {"locked": False, "idle": 5.0}

    class _StubWin:
        def set_execution_state(self, flags: int) -> int:
            events.append(("es", flags))
            return flags
        def is_desktop_locked(self):
            return state["locked"], "Winlogon" if state["locked"] else "Default"
        def idle_seconds(self):
            return state["idle"]
        def nudge_idle(self):
            events.append(("nudge",))
            return True

    ka = ui_win.DesktopKeepAwake(_StubWin(), every_s=10.0, idle_nudge_s=25.0)
    ka.tick()  # active user (5 s idle) -> sets execution state, does NOT nudge
    assert events == [("es", ui_win.ES_CONTINUOUS | ui_win.ES_DISPLAY_REQUIRED | ui_win.ES_SYSTEM_REQUIRED)]

    events.clear()
    state["idle"] = 30.0
    ka.tick()  # idle unlocked -> sets execution state AND nudges
    assert ("nudge",) in events

    events.clear()
    state["locked"] = True
    ka.tick()  # locked -> does NOT nudge
    assert ("nudge",) not in events

    # Thread lifecycle via start()/stop() releases ES_CONTINUOUS on exit
    events.clear()
    state["locked"] = False
    state["idle"] = 40.0
    assert ka.start() is True
    time.sleep(0.08)
    ka.stop()
    assert events[-1] == ("es", ui_win.ES_CONTINUOUS)

    # PHNT_KEEP_AWAKE=0 disables keep-awake cleanly
    monkeypatch.setenv("PHNT_KEEP_AWAKE", "0")
    assert ka.start() is False
    monkeypatch.delenv("PHNT_KEEP_AWAKE", raising=False)

    # 3) _UiBridge.serve() starts/stops backend keep-awake automatically
    ka_calls: list[str] = []
    bk = pure_env["backend"]
    bk.start_keep_awake = lambda: ka_calls.append("start")
    bk.stop_keep_awake = lambda: ka_calls.append("stop")
    bdir2 = pure_env["bridge_dir"].parent / "bridge_ka_test"
    br2 = ui_bridge.make_bridge(bdir2, backend=bk, kind="session")
    t2 = br2.serve_in_background(poll=0.02)
    time.sleep(0.08)
    br2.stop_and_wait(timeout=3.0)
    t2.join(timeout=2.0)
    assert ka_calls == ["start", "stop"]

    # 4) UiAdapter.status() reports a clear warning when desktop_locked is True
    bk.state["desktop_locked"] = True
    st = api.instrument("status")
    assert any("desktop on the Pure PC is locked" in w_txt for w_txt in (st.get("warnings") or []))
    bk.state.pop("desktop_locked", None)


def test_auto_confirm_wake_and_navcam_on_pure_and_profile_override(pure_env, monkeypatch):
    """Pure UI defaults confirm.skip_kinds to ['wake', 'navcam'] (including legacy profile.json lacking 'confirm');
    XL defaults to (); wake/navcam-only requests run without asking Yes, while any SEM study still asks."""
    from lab_translator import goahead
    from phenom_translator import runner_lock

    bk = pure_env["backend"]
    xl = profile.DEFAULT
    pure = profile.pure_ui_default()
    legacy_pure = copy.deepcopy(pure)
    legacy_pure.pop("confirm", None)

    assert profile.confirm_skip_kinds(xl) == ()
    assert profile.confirm_skip_kinds(pure) == ("wake", "navcam")
    assert profile.confirm_skip_kinds(legacy_pure) == ("wake", "navcam")
    assert runner_lock.auto_confirm_reason({"1_w": {"kind": "wake"}, "2_n": {"kind": "navcam"}}, pure) == "auto (wake, navcam)"
    assert runner_lock.auto_confirm_reason({"1_w": {"kind": "wake"}, "2_i": {"kind": "image"}}, pure) is None
    assert runner_lock.auto_confirm_reason({"1_w": {"kind": "wake"}}, xl) is None

    # Invalid skip_kinds (e.g. SEM 'image') is rejected by profile.check()
    bad_p = copy.deepcopy(pure)
    bad_p["confirm"] = {"skip_kinds": ["image"]}
    assert any("confirm.skip_kinds" in e for e in profile.check(bad_p))

    monkeypatch.setenv("PHNT_CONFIRM", "request")
    asked = []
    monkeypatch.setattr(goahead, "ask", lambda folder, q, *a, **k: (asked.append(q) or {"answer": "yes", "by": "test"}))

    # 1) Wake + NavCam on Pure runs immediately without calling goahead.ask (and api.run_studies reports confirm='auto')
    bk.state["instrument_mode"] = "StandbyOrUnloaded"
    bk.state["operational_mode"] = "Unavailable"
    bk.state["sem_mode"] = "Off"
    monkeypatch.setattr(api, "_spawn", lambda f: "in-test")
    sub = api.run_studies({"1_wake": {"kind": "wake"}, "2_nav": {"kind": "navcam"}})
    assert sub["ok"] and sub["confirm"] == "auto" and "auto-confirmed" in sub["next"]
    req_auto = pure_env["out"] / sub["request"]
    assert runner.Run(req_auto).run() == 0
    res = store.read_json(req_auto / "results.json")
    assert res["state"] == "done" and res["studies"]["1_wake"]["ok"] and res["studies"]["2_nav"]["ok"]
    assert asked == []
    assert res["confirmations"] == [{"studies": ["1_wake", "2_nav"], "answer": "yes", "by": "auto (wake, navcam)"}]

    # 2) Mixed request (navcam + SEM image) STILL asks for confirmation
    req_mix = pure_env["out"] / "req_pure_mixed_confirm"
    req_mix.mkdir(parents=True)
    store.write_json(req_mix / "request.json", {
        "request": req_mix.name, "mode": "ui",
        "studies": {
            "1_nav": {"kind": "navcam"},
            "2_img": {"kind": "image", "acquire": {"size_px": [960, 540], "frames": 1, "hfw_um": 500}},
        },
    })
    assert runner.Run(req_mix).run() == 0
    assert len(asked) == 1

    # 3) Admin override `confirm.skip_kinds = []` forces confirmation even on standalone navcam
    assert profile.set_value("confirm.skip_kinds", [])["ok"]
    asked.clear()
    req_opt = pure_env["out"] / "req_pure_optout_confirm"
    req_opt.mkdir(parents=True)
    store.write_json(req_opt / "request.json", {
        "request": req_opt.name, "mode": "ui",
        "studies": {"1_nav": {"kind": "navcam"}},
    })
    assert runner.Run(req_opt).run() == 0
    assert len(asked) == 1
    assert profile.set_value("confirm.skip_kinds", ["wake", "navcam"])["ok"]


def test_standby_clears_stale_sem_stage_and_select_navcam_retries_once(pure_env, monkeypatch):
    """Entering Standby clears sem_stage.json so the next wake -> SEM move doesn't trip _check_start;
    WinPureBackend.select_navcam retries right-clicking SemEjectButton once if the menu is slow to enable."""
    from lab_translator import goahead
    from phenom_translator import runner_lock, ui_win

    bk = pure_env["backend"]
    monkeypatch.setattr(goahead, "ask", lambda folder, q, *a, **k: {"answer": "yes", "by": "test"})

    # Seed a stale pre-standby stage position (3.2, 1.7) mm in sem_stage.json
    store.write(runner_lock.STAGE_MEMORY, {
        "pure-single": {"x_m": 0.0032, "y_m": 0.0017, "how": "prior run", "request": "old", "time": time.time()}
    })
    assert runner_lock.sem_stage("pure-single") is not None

    req_stby = pure_env["out"] / "req_standby_clears_stage"
    req_stby.mkdir(parents=True)
    store.write_json(req_stby / "request.json", {
        "request": req_stby.name, "mode": "ui",
        "studies": {"1_standby": {"kind": "standby"}},
    })
    assert runner.Run(req_stby).run() == 0
    assert runner_lock.sem_stage("pure-single") is None

    # WinPureBackend.select_navcam retries right-click once when attempt 1 misses the popup menu
    sem_nodes = [
        {"type": "Button", "class_base": "SemEjectButton", "offscreen": False, "rect": [0, 0, 50, 50]},
        {"type": "Button", "class_base": "SemFocusButton", "offscreen": False, "rect": [0, 210, 50, 50]},
    ]
    menu_nodes = sem_nodes + [
        {"type": "MenuItem", "name": "Move to NavCam", "offscreen": False, "rect": [52, 4, 140, 40]},
    ]
    nav_nodes = [
        {"type": "Button", "class_base": "MoveToSemButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class_base": "NavCamFocusButton", "offscreen": False, "rect": [0, 210, 50, 50]},
    ]
    right_clicks = []
    left_clicks = []
    switched = {"done": False}

    class _FakeWin:
        def find_window(self, *_a, **_k):
            return {"hwnd": 100, "pid": 4242, "title": "Phenom User Interface", "minimized": False}
        def focus_window(self, _hwnd):
            return True
        def is_desktop_locked(self):
            return False, "Default"
        def send_key(self, _vk, **_k):
            return 2
        def click_screen(self, x, y, *, button="left", **_k):
            if button == "right":
                right_clicks.append((x, y))
            else:
                left_clicks.append((x, y))
                switched["done"] = True
            return {"x": x, "y": y}

    class _FakeUia:
        def snapshot(self, _hwnd):
            if switched["done"]:
                return nav_nodes, [None] * len(nav_nodes)
            # First right-click attempt sees no popup menu; second right-click sees 'Move to NavCam'
            if len(right_clicks) >= 2:
                return menu_nodes, [None] * len(menu_nodes)
            return sem_nodes, [None] * len(sem_nodes)

    now = [0.0]
    monkeypatch.setattr(ui_win.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(ui_win.time, "sleep", lambda s: now.__setitem__(0, now[0] + float(s)))
    wbk = ui_win.WinPureBackend.__new__(ui_win.WinPureBackend)
    wbk.gallery_dir = pure_env["gallery_dir"]
    wbk.process_name = "PhenomUserInterface"
    wbk.win = _FakeWin()
    wbk._uia_local = type("_L", (), {"reader": _FakeUia()})()
    wbk._pos_m = [0.0, 0.0]
    wbk._has_fei_anchor = False
    wbk._fei_offset_m = None
    wbk._last_fei_pos_m = None
    wbk._last_beam_shift_m = None
    wbk._last_fei_size_px = None
    wbk._last_snap = None
    wbk._last_state = None
    wbk._last_state_at = float("-inf")
    wbk._acquire_btn_cache = None

    st_out = wbk.select_navcam(timeout_s=5.0)
    assert st_out["operational_mode"] == "LiveNavCam"
    assert len(right_clicks) == 2
    assert len(left_clicks) == 1 and left_clicks[0][0] > 50  # clicked 'Move to NavCam', never SemEjectButton!
