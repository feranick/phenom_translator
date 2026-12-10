"""Phase 2c step 1 (2026.12.03.11): the facility folder, the three modes, the policy, validation with it, refusals in
its words, each account's own requests, the usage log and the admin page. From 2026.12.09.13 (ADOPTING_LABT.md step
12) only phnt's use of labt: the policy's checks, usage filtering, the admin page's HTTP checks and who counts as an
administrator are labt's and tested there."""
import json
import sys
import threading

import pytest

from lab_translator import adminpanel

from phenom_translator import api, config, facility, profile, runner, store

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


@pytest.fixture
def fac(tmp_path, monkeypatch):
    """A facility folder made by `phnt admin init` (here the folder's owner counts as an elevated Administrator)."""
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    (tmp_path / "home").mkdir(exist_ok=True)
    store.write_json(tmp_path / "home" / "focus_memory.json", {"x": 1})
    out = facility.init()
    assert out["ok"] and out["made"] and out["policy_made"]
    return tmp_path / "facility"


def _as_user(monkeypatch):
    monkeypatch.setenv("PHNT_ACCESS", "user")


def _allow(row):
    monkeypatch_env = facility.os.environ.pop("PHNT_ACCESS", None)
    try:
        pol, _ = facility.load_policy()
        pol["users"][facility.current_user()] = row
        facility.save_policy(pol, "test")
    finally:
        if monkeypatch_env:
            facility.os.environ["PHNT_ACCESS"] = monkeypatch_env


def _run(studies):
    r = api.run_studies(studies)
    assert r["ok"], r
    f = config.out_dir() / r["request"]
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(60)
    return store.read_json(f / "results.json"), f, r


def test_without_a_facility_folder_phnt_is_one_persons():
    assert facility.access()["mode"] == "single"
    assert "facility" not in api.study_format()["status"]


def test_init_makes_the_folder_and_a_first_policy(fac):
    pol, errs = facility.load_policy()
    assert not errs and pol["admins"] == [facility.current_user()] and pol["users"] == {}
    assert pol["defaults"]["allowed"] is False
    assert pol["limits"]["kv_max"] == profile.load()["limits"]["kv_max"]
    assert (fac / "focus_memory.json").exists()              # the account's data copied in
    assert config.home() == fac and config.profile_path() == fac / "profile.json"
    assert store.path("instrument.lock").parent == fac / "live"   # one lock for every account, in live
    assert facility.access()["mode"] == "admin"
    log = (fac / "policy_log.jsonl").read_text().splitlines()
    assert "first policy" in json.loads(log[-1])["change"]


def test_access_user_only_lowers_rights(fac, monkeypatch):
    _as_user(monkeypatch)
    assert facility.access()["mode"] == "user" and not facility.is_windows_admin()
    with pytest.raises(PermissionError):
        facility.save_policy(facility.load_policy()[0], "x")
    with pytest.raises(PermissionError):
        profile.save(profile.load())
    assert not api.instrument("discover")["ok"]


def test_an_account_not_allowed_is_refused_and_told_why(fac, monkeypatch):
    _as_user(monkeypatch)
    v = api.validate({"a": IMG})["a"]
    assert not v["ok"] and "not allowed to run the Phenom" in v["errors"][0]
    assert v["errors"][0].endswith("ask the instrument's admin")
    st = api.study_format()["status"]["facility"]
    assert st["kinds"] == [] and "may not run" in st["limits"] and "if_allowed" in st


def test_caps_kinds_and_request_time_in_the_policys_words(fac, monkeypatch):
    _allow({"allowed": True, "kinds": ["image"], "limits": {"kv_max": 10}, "request_hours_max": 0.001})
    _as_user(monkeypatch)
    v = api.validate({"a": {**IMG, "setup": {"kv": 15}}, "b": {"kind": "montage", "montage": {"tiles": [2, 2]}}})
    a, b = " ".join(v["a"]["errors"]), " ".join(v["b"]["errors"])
    assert "the facility's cap for" in a and "10 kV" in a and "limits." not in a and "maintainer" not in a
    assert "phnt profile" not in a and a.rstrip().endswith("ask the instrument's admin")
    assert "kind 'montage' is not allowed" in b
    assert "longest request" in a
    st = api.study_format()["status"]["facility"]
    assert st["allowed"] and st["kinds"] == ["image"] and "this account's" in st["limits"]
    sf = api.study_format()
    assert list(sf["kinds"]) == ["image"] and sf["profile"]["limits"]["kv_max"] == 10
    assert len(json.dumps(api.study_format())) < 13000


def test_a_users_request_keeps_its_policy_and_is_logged(fac, monkeypatch):
    _allow({"allowed": True, "kinds": ["image"], "limits": {"kv_max": 12}})
    _as_user(monkeypatch)
    res, f, r = _run({"a": {**IMG, "setup": {"kv": 10}}})
    req = store.read_json(f / "request.json")
    assert req["policy"]["limits"]["kv_max"] == 12 and req["user"] == facility.current_user()
    assert res["studies"]["a"]["ok"], res
    rows = facility.read_usage()
    assert rows[0]["type"] == "request" and rows[0]["request"] == f.name and rows[0]["outcome"] == "done"
    assert rows[0]["kinds"] == ["image"] and rows[0]["access"] == "user"
    assert "request,start,end" in facility.usage_csv(rows).splitlines()[0].replace("user,", "")
    assert rows[0].get("beam_on_s") is not None                          # phnt's usage column (labt's Instrument)
    assert "beam_on_s" in facility.usage_csv(rows).splitlines()[0]


def test_the_same_request_runs_for_an_admin(fac, monkeypatch):
    """Step 12.2: what a user's caps refuse, an admin (no PHNT_ACCESS) runs, within the instrument's own limits."""
    _allow({"allowed": True, "kinds": ["image"], "limits": {"kv_max": 10}})
    studies = {"a": {**IMG, "setup": {"kv": 15}}, "b": {"kind": "montage", "montage": {"tiles": [2, 2]}}}
    monkeypatch.setenv("PHNT_ACCESS", "user")
    v = api.validate(studies)
    assert not v["a"]["ok"] and not v["b"]["ok"]
    monkeypatch.delenv("PHNT_ACCESS")
    v = api.validate(studies)
    assert v["a"]["ok"] and v["b"]["ok"], v
    res, f, r = _run({"a": {**IMG, "setup": {"kv": 15}}})
    assert res["studies"]["a"]["ok"] and store.read_json(f / "request.json")["access"] == "admin"


def test_another_accounts_request_is_named_by_its_account(fac, monkeypatch):
    # another account's request holding the instrument (labt's lock: a record is a holder only with its OS lock held)
    from lab_translator.lock import InstrumentLock
    assert InstrumentLock(runner.lock_path()).take("run_x", extra={"user": "WIN\\someone"}) is None
    _allow({"allowed": True, "kinds": ["image"]})
    _as_user(monkeypatch)
    r = api.run_studies({"a": IMG})
    assert not r["ok"] and "another account's request (WIN\\someone" in r["error"] and "run_x" not in r["error"]
    assert "run_x" not in json.dumps(api.jobs()["holder"])
    InstrumentLock(runner.lock_path()).release("run_x")


def test_a_survey_belongs_to_its_account(fac, monkeypatch):
    from phenom_translator import survey
    store.write_json(survey.active_path(), {"id": "survey_x", "state": "approved", "user": "WIN\\someone",
                                            "survey": {"stubs": {}}})
    errs, _ = survey.check_request({"a": {**IMG, "stub": "A1"}}, "survey_x", profile.load())
    assert "another account's" in errs[0]
    _allow({"allowed": True, "kinds": ["image"]})
    _as_user(monkeypatch)
    assert not api.end_survey()["ok"]
    r = api.start_survey({"stubs": {"A1": {"name": "x"}}})
    assert not r["ok"] and "survey" in json.dumps(r)


# ---- the admin page: labt's, on phnt's facility (2026.12.09.9; the page itself is tested in labt) -------------------------------------------------------------------------------------------------
def test_admin_page_changes_the_policy_and_a_user_cannot(fac, monkeypatch):
    src = adminpanel.Local(facility.FAC)
    st = src.state()
    assert st["tool"] == "phnt" and st["labels"]["kv_max"] == ["highest kV", "kV"]
    assert st["who"]["write"] and "kv_max" in st["instrument_max"]
    src.act("set_user", {"user": "WIN\\jdoe", "row": {"allowed": True, "kinds": ["image"], "limits": {"kv_max": 8},
                                                     "email": "jdoe@example.edu"}})
    pol = facility.load_policy()[0]
    assert pol["users"]["WIN\\jdoe"]["limits"]["kv_max"] == 8
    with pytest.raises(ValueError):
        src.act("set_limits", {"limits": {"kv_max": 999}})          # above the instrument's own: not written
    assert facility.load_policy()[0]["limits"]["kv_max"] != 999
    src.act("remove_user", {"user": "win\\JDOE"})
    assert "WIN\\jdoe" not in facility.load_policy()[0]["users"]
    # an admin's row is marked as such (the page then says "admin", not the defaults' "Allowed: no": 2026-12-04, U2)
    facility.record_usage({"type": "session", "user": facility.current_user(), "start": "2026-12-04 00:31:26",
                           "end": "2026-12-04 00:33:14", "minutes": 1.8, "requests": 0, "outcome": "ended"})
    rows = {facility.norm(u["user"]): u for u in src.state()["users"]}
    assert rows[facility.norm(facility.current_user())]["admin"] is True
    _as_user(monkeypatch)
    assert not src.who()["ok"]
    with pytest.raises(adminpanel.Refused):
        src.act("set_admins", {"admins": []})


def test_admin_page_fed_over_a_pipe_as_over_ssh(fac, monkeypatch, tmp_path):
    cmd = [sys.executable, "-m", "phenom_translator.cli", "admin-feed"]
    src = adminpanel.Ssh("pc", remote=cmd)              # phnt admin-feed: labt's feed on phnt's facility
    st = src.state()
    assert st["who"]["write"] and st["where"] == "the PC, over SSH"
    src.act("set_user", {"user": "WIN\\remote", "row": {"allowed": False}})
    assert "WIN\\remote" in facility.load_policy()[0]["users"]
    src.p.stdin.close()
