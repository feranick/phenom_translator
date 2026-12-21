"""End-to-end Stage U1 tests for PHNT_MODE=ui: Pure profile gating, ui_bridge, UiAdapter, runner & STOP."""
from __future__ import annotations

import threading
import time

import pytest

from phenom_translator import adapter, api, config, fei_tiff, format as fmt, profile, runner, store, ui_adapter, ui_bridge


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
    assert profile.cap(pure, "stage_moves") is False
    assert profile.cap(pure, "direct_wd") is False
    assert profile.cap(pure, "exclusive_lock") is False

    sf = fmt.study_format(pure)
    assert sf["kinds"]["image"].get("available", True) is True
    assert sf["kinds"]["focus"].get("available", True) is True
    assert sf["kinds"]["series"].get("available", True) is True
    assert sf["kinds"]["particles"].get("available", True) is True
    assert sf["kinds"]["eds_point"]["available"] is False
    assert sf["kinds"]["move"]["available"] is False
    assert sf["kinds"]["montage"]["available"] is False
    assert sf["kinds"]["navcam"]["available"] is False
    assert sf["kinds"]["wake"]["available"] is False
    assert sf["blocks"]["setup"]["detector"]["choices"] == ["All", "Topo"]

    # Valid Pure studies pass validation
    ok_studies = {
        "1_img": {"kind": "image", "setup": {"kv": 5.3, "spot": "Image", "detector": "Topo"},
                  "acquire": {"size_px": [960, 540], "frames": 4, "hfw_um": 500}, "focus": {"mode": "auto"}},
        "2_parts": {"kind": "particles", "acquire": {"size_px": [1920, 1080], "frames": 4, "hfw_um": 400}},
        "3_ser": {"kind": "series", "series": {"count": 2}, "acquire": {"size_px": [960, 540], "frames": 1}},
        "4_grid": {"kind": "calibration", "calibration": {"target": "grid", "pitch_um": 20.0}},
        "5_sel": {"kind": "select", "select": {"device": "Sem"}},
    }
    res_ok = fmt.validate(ok_studies, pure)
    for k, r in res_ok.items():
        assert r["ok"], f"{k} failed validation: {r['errors']}"

    # Unsupported studies & fields are cleanly refused
    bad_cases = {
        "eds": {"kind": "eds_point", "eds": {"live_s": 2}},
        "move": {"kind": "move", "move": {"x_um": 100}},
        "montage": {"kind": "montage", "montage": {"tiles": [2, 2]}},
        "pts": {"kind": "image", "points": [[0, 0], [50, 0]]},
        "nav": {"kind": "navcam"},
        "wake": {"kind": "wake"},
        "sel_nav": {"kind": "select", "select": {"device": "NavCam"}},
        "cr": {"kind": "image", "setup": {"charge_reduction": "Low"}},
        "wd": {"kind": "image", "setup": {"wd_mm": 7.0}},
        "sed": {"kind": "image", "setup": {"detector": "Sed"}},
        "curve": {"kind": "focus", "focus": {"mode": "curve"}},
        "bad_kv": {"kind": "image", "setup": {"kv": 7.5}},
        "bad_spot": {"kind": "image", "setup": {"spot": 3.8}},
        "stage_cal": {"kind": "calibration", "calibration": {"target": "stage_repeatability"}},
    }
    res_bad = fmt.validate(bad_cases, pure)
    for k, r in res_bad.items():
        assert not r["ok"], f"{k} should have been refused on Pure UI profile"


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
    assert prop["capabilities"]["stage_moves"] is False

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
    # kV and HFW still restored after STOP
    assert pure_env["backend"].state["kv"] == pytest.approx(10.0)
    assert pure_env["backend"].state["hfw_m"] == pytest.approx(844e-6)
