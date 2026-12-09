"""2026.12.09.8: onto labt, steps 2-3 (ADOPTING_LABT.md): phnt's Instrument and facility.py as a facade on labt's
Facility. The policy's keys and a policy.json written by phnt before the move stay valid; every limit refuses a study
over it in the policy's words; phnt's kind rule (select with image, a montage's EDS grids); the live files."""
import copy

import pytest

from lab_translator.facility import Facility
from phenom_translator import api, facility, profile, store

POLICY_KEYS = ("kv_max", "spot_max", "frames_max", "image_s_max", "eds_live_s_max", "eds_points_max",
               "montage_tiles_max", "series_count_max", "max_move_mm", "study_minutes_max", "request_hours_max")


@pytest.fixture
def fac(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    out = facility.init()
    assert out["ok"] and out["made"] and out["policy_made"]
    return tmp_path / "facility"


def _allow(row):
    pol, _ = facility.load_policy()
    pol["users"][facility.current_user()] = row
    facility.save_policy(pol, "test")


def test_phnt_is_described_once_and_the_facade_is_labts():
    assert isinstance(facility.FAC, Facility) and facility.FAC.inst is facility.INSTRUMENT
    assert facility.INSTRUMENT.tool == "phnt" and facility.INSTRUMENT.port == 8773
    assert facility.access == facility.FAC.access and facility.load_policy == facility.FAC.load_policy
    prof = copy.deepcopy(profile.DEFAULT)
    mx = facility.FAC.instrument_max(prof)
    assert tuple(mx) == POLICY_KEYS                           # every policy key phnt had, the same names
    assert mx["request_hours_max"] == prof["limits"]["request_minutes_max"] / 60.0
    assert facility.FAC.check_policy(facility.FAC.default_policy(prof), prof) == []


def test_a_policy_written_before_the_move_loads(fac):
    # as phnt's own facility.py (to 2026.12.09.7) wrote it on the XL's PC: version 1, its limits and rows
    old = {"version": 1, "limits": {"kv_max": 15.0, "spot_max": 5.1, "frames_max": 64, "image_s_max": 120.0,
                                    "eds_live_s_max": 10.0, "eds_points_max": 4096, "montage_tiles_max": 400,
                                    "series_count_max": 500, "max_move_mm": 10.0, "study_minutes_max": 60.0,
                                    "request_hours_max": 2.0},
           "defaults": {"allowed": False, "kinds": ["navcam", "image", "move", "focus"], "unsupervised": False,
                        "session_hours_max": 4.0},
           "users": {"WIN\\alice": {"allowed": True, "kinds": ["image", "eds_point"], "limits": {"kv_max": 10.0},
                                    "request_hours_max": 1.0, "session_hours_max": 2.0, "email": "alice@example.org"}},
           "admins": ["WIN\\ferralis"], "updated": "2026-12-04T10:00:00", "updated_by": "WIN\\ferralis"}
    store.write_json(facility.policy_path(), old)
    facility.clear_policy_cache()
    pol, why = facility.load_policy()
    assert pol is not None and not why, why
    eff = facility.effective(pol, "win\\ALICE", profile.load())
    assert eff["allowed"] and eff["limits"]["kv_max"] == 10.0


def test_the_kv_and_spot_caps_also_lower_their_sensitive_limits():
    prof = facility.apply_limits(copy.deepcopy(profile.DEFAULT), {"kv_max": 8, "spot_max": 3})
    lim = prof["limits"]
    assert lim["kv_max"] == lim["kv_max_sensitive"] == 8 and lim["spot_max"] == lim["spot_max_sensitive"] == 3


OVER = {   # policy key: (the user's cap, a study over it)
    "kv_max": (10, {"kind": "image", "setup": {"kv": 15}}),
    "spot_max": (3, {"kind": "image", "setup": {"spot": 4.3}}),
    "frames_max": (4, {"kind": "image", "acquire": {"frames": 16}}),
    "image_s_max": (2, {"kind": "image", "acquire": {"size_px": [2048, 2048], "frames": 64}}),
    "eds_live_s_max": (2, {"kind": "eds_point", "eds": {"live_s": 8}}),
    "eds_points_max": (20, {"kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [10, 10]}}),
    "montage_tiles_max": (10, {"kind": "montage", "montage": {"tiles": [5, 5]}}),
    "series_count_max": (5, {"kind": "series", "series": {"count": 20}}),
    "max_move_mm": (1, {"kind": "move", "move": {"x_um": 3000}}),
    "study_minutes_max": (1, {"kind": "series", "series": {"count": 5, "interval_s": 60}}),
    "request_hours_max": (0.02, {"kind": "series", "series": {"count": 5, "interval_s": 60}}),
}


@pytest.mark.parametrize("key", POLICY_KEYS)
def test_every_limit_refuses_a_study_over_it_in_the_policys_words(fac, monkeypatch, key):
    cap, study = OVER[key]
    _allow({"allowed": True, "kinds": list(facility.KINDS), "limits": {key: cap}, "unsupervised": True})
    monkeypatch.setenv("PHNT_ACCESS", "user")
    v = api.validate({"s": study})
    errs = " ".join(v["s"]["errors"]) if "s" in v else " ".join(v.get("errors", []))
    assert not v.get("ok", v.get("s", {}).get("ok", True)) and errs, (key, v)
    said = "the facility's longest request" if key == "request_hours_max" else "the facility's cap for"
    assert said in errs and "limits." not in errs and "PHNT_" not in errs, (key, errs)
    monkeypatch.delenv("PHNT_ACCESS")
    v = api.validate({"s": study})                                   # an admin: the instrument's own limits
    assert "the facility's cap" not in str(v)


def test_phnts_kind_rule(fac, monkeypatch):
    _allow({"allowed": True, "kinds": ["image", "montage"], "unsupervised": True})
    monkeypatch.setenv("PHNT_ACCESS", "user")
    fr = facility.for_request({"a": {"kind": "select", "select": {"device": "Sem"}},
                               "b": {"kind": "montage", "montage": {"tiles": [2, 2], "eds_grid": [2, 2]}},
                               "c": {"kind": "eds_point"}})
    se = fr["study_errors"]
    assert "a" not in se                                     # a select comes with an image
    assert "needs kind 'eds_grid'" in se["b"][0] and "kind 'eds_point' is not allowed" in se["c"][0]


def test_what_phnt_writes_while_the_xl_runs_is_live(fac):
    for name in ("sem_focus.json", "sem_stage.json", "calibration.json", "eds_calibration.json", "eds_light.json",
                 "charged_fields.json", "point_times.json", "navcam_map.json", "survey.json", "fake_state.json",
                 "sim_sem_focus.json"):
        assert facility.FAC.is_live(name), name
    for name in ("profile.json", "policy.json", "facility.json", "usage"):
        assert not facility.FAC.is_live(name), name
    store.write(store.STAGE_MEMORY if hasattr(store, "STAGE_MEMORY") else "sem_stage.json", {"x": 1})
    assert (fac / "live").is_dir()


def test_init_carries_the_accounts_learned_files_into_live(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    store.write_json(home / "sem_focus.json", {"holder": {"wd_m": 0.009}})
    store.write_json(home / "instrument.lock", {"request": "old", "pid": 1})
    monkeypatch.setenv("PHNT_HOME", str(home))
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    out = facility.init()
    f = tmp_path / "facility"
    assert (f / "live" / "sem_focus.json").exists() and not (f / "sem_focus.json").exists()
    assert not (f / "live" / "instrument.lock").exists() and not (f / "instrument.lock").exists()
    assert out.get("copied_to_live", 0) >= 1
