"""Wave 3 tests: ui_fake extraction, declarative fei_tiff XML parsing, labt winsetup/connect delegation,
dead-code removal, plan.py estimate fixes, and modularized entry points."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from lab_translator import winsetup as labt_winsetup

from phenom_translator import cli, connect, facility, fei_tiff, plan, profile, runner, ui_bridge, ui_fake, winsetup

ROOT = Path(__file__).resolve().parents[1]


def test_ui_fake_extracted_and_lazily_reexported():
    assert ui_bridge.FakeUiBackend is ui_fake.FakeUiBackend
    # Importing ui_bridge in a clean Python process should not load ui_fake or numpy
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
        "import phenom_translator.ui_bridge as ub; "
        "assert 'phenom_translator.ui_fake' not in sys.modules; "
        "assert 'numpy' not in sys.modules; "
        "cls = ub.FakeUiBackend; "
        "assert 'phenom_translator.ui_fake' in sys.modules and cls.__name__ == 'FakeUiBackend'"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
    assert res.returncode == 0, (res.stdout, res.stderr)


def test_fei_tiff_declarative_parser_round_trip():
    xml = fei_tiff.build_fei_xml({
        "width": 1024, "height": 640, "databar_height": 48, "crop_hint": [0, 0, 1024, 640],
        "databar_label": "shale-test", "pixel_m": [250e-9, 250e-9], "stage_m": [1.25e-3, -0.75e-3],
        "beam_shift_m": [1e-6, -2e-6], "wd_m": 6.42e-3, "kv": 5.3, "spot": 3.3, "spot_preset": "Image",
        "dwell_s": 400e-9, "frames": 8, "detector": "EastWest", "pressure_pa": 1.2,
        "contrast": 0.48, "brightness": 0.52, "rotation_rad": 0.15,
    })
    meta = fei_tiff.parse_fei_xml(xml)
    assert meta["databar_height"] == 48 and meta["databar_label"] == "shale-test"
    assert meta["crop_hint"] == [0, 0, 1024, 640]
    assert abs(meta["pixel_m"][0] - 250e-9) < 1e-12 and abs(meta["wd_m"] - 6.42e-3) < 1e-9
    assert meta["stage_m"] == [1.25e-3, -0.75e-3] and meta["beam_shift_m"] == [1e-6, -2e-6]
    assert meta["kv"] == 5.3 and meta["spot"] == 3.3 and meta["spot_preset"] == "Image"
    assert meta["frames"] == 8 and meta["detector"] == "EastWest"
    assert meta["holder_type"] == 1 and meta["holder_id"] == "pure-single"
    assert meta["instrument_id"] == "MVE093710-60515-S"


def test_connect_and_winsetup_delegate_to_labt(monkeypatch):
    assert winsetup.check_tk is labt_winsetup.check_tk
    assert winsetup.precompile is labt_winsetup.precompile
    monkeypatch.setattr(labt_winsetup, "this_host", lambda limit_s=None: "sem-pc.example.edu")
    assert connect.this_host() == "sem-pc.example.edu"


def test_facility_dead_facade_constants_removed():
    for dead in ("LIMITS", "LIMIT_LABELS", "INT_LIMITS", "DEFAULTS", "_safe"):
        assert not hasattr(facility, dead), dead
    # Active facade still intact
    assert callable(facility.access) and callable(facility.for_request) and callable(facility.request_usage)


def test_plan_estimates_accuracy_for_curve_topo_and_light_elements():
    prof = profile.load()
    # focus_curve uses 256x256 (matching runner_focus.focus_curve)
    fc_s = plan.focus_s({"mode": "curve", "steps": 10}, {}, prof)
    assert abs(fc_s - 10 * (plan.image_s({"size_px": [256, 256], "frames": 1}, prof) + 0.1)) < 1e-9

    # topography montage bills 3x moves for the 3 passes
    base_m = {"kind": "montage", "acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 200},
              "montage": {"tiles": [2, 2], "relief": "brightness"}}
    topo_m = {**base_m, "montage": {"tiles": [2, 2], "relief": "topography"}}
    e_base = plan.estimate("montage", base_m, prof)
    e_topo = plan.estimate("montage", topo_m, prof)
    assert e_topo["parts_s"]["moves"] > 2.0 * e_base["parts_s"]["moves"]
    assert e_topo["parts_s"]["images"] > 2.9 * e_base["parts_s"]["images"]

    # calibration.light_elements bills spectra, not grid images/moves
    e_le = plan.estimate("calibration", {"kind": "calibration", "calibration": {"target": "light_elements", "reference": "kapton"},
                                         "eds": {"live_s": 5, "repeats": 2}}, prof)
    assert "spectra" in e_le["parts_s"] and "images" not in e_le["parts_s"] and "moves" not in e_le["parts_s"]

    # stage_repeatability respects the study's distance_um (2026.12.22.12: .11 read offset_um, not a field)
    def rep(**c):
        return plan.estimate("calibration", {"kind": "calibration", "calibration": {
            "target": "stage_repeatability", "repeats": 5, **c}}, prof)["parts_s"]["moves"]
    assert rep(distance_um=2000) > rep(distance_um=100)
    assert rep() == rep(distance_um=1000.0)                      # the default the format and the runner use


def test_runner_sed_share_and_cli_parser(monkeypatch):
    assert runner.Run.sed_share({"setup": {"detector": "Mix"}}) == 0.5
    monkeypatch.setattr(runner.Run, "MIX_SED", 0.25)
    assert runner.Run.sed_share({"setup": {"detector": "Mix"}}) == 0.25
    assert runner.Run.sed_share({"setup": {"detector": "Mix", "topo": [45, 0.8]}}) == 0.0

    ap = cli._build_parser()
    assert ap.parse_args(["status"]).cmd == "status"
    assert ap.parse_args(["ui-bridge", "--fake"]).fake is True
