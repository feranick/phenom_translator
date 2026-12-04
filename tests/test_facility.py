"""Phase 2c step 1 (2026.12.03.11): the facility folder, the three modes, the policy, validation with it, refusals in
its words, each account's own requests, the usage log and the admin page."""
import json
import sys
import threading
import urllib.error
import urllib.request

import pytest

from phenom_translator import adminpanel, api, config, facility, fake, profile, runner, store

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


def test_not_root_the_folders_owner_is_its_administrator(tmp_path, monkeypatch):
    # tests and a developer's Mac run as an ordinary account (2026.12.03.11 on the Mac: init refused there)
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    monkeypatch.setattr(facility.os, "geteuid", lambda: 4242, raising=False)
    monkeypatch.setattr(facility.os, "getuid", lambda: tmp_path.stat().st_uid, raising=False)
    assert facility.is_windows_admin()
    monkeypatch.setattr(facility.os, "getuid", lambda: tmp_path.stat().st_uid + 1, raising=False)
    assert not facility.is_windows_admin()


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


def test_check_policy_finds_every_problem(fac):
    prof = profile.load()
    pol = facility.load_policy()[0]
    pol["limits"]["kv_max"] = 99
    pol["users"] = {"WIN\\a": {"kinds": ["image", "teleport"], "email": "nope", "colour": "red"}}
    pol["extra"] = 1
    errs = " | ".join(facility.check_policy(pol, prof))
    for want in ("above the instrument's own", "teleport", "email", "colour", "extra"):
        assert want in errs, want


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


def test_another_accounts_request_is_named_by_its_account(fac, monkeypatch):
    store.write_json(runner.lock_path(), {"request": "run_x", "pid": facility.os.getpid(), "since": "now",
                                          "user": "WIN\\someone"})
    _allow({"allowed": True, "kinds": ["image"]})
    _as_user(monkeypatch)
    r = api.run_studies({"a": IMG})
    assert not r["ok"] and "another account's request (WIN\\someone" in r["error"] and "run_x" not in r["error"]
    assert "run_x" not in json.dumps(api.jobs()["holder"])
    runner.lock_path().unlink()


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


def test_usage_filters_and_csv(fac):
    facility.record_usage({"type": "request", "user": "WIN\\a", "start": "2026-12-01 10:00:00", "kinds": ["image"]})
    facility.record_usage({"type": "request", "user": "WIN\\b", "start": "2026-12-03 10:00:00", "kinds": []})
    assert [r["user"] for r in facility.read_usage()] == ["WIN\\b", "WIN\\a"]
    assert [r["user"] for r in facility.read_usage(since="2026-12-02")] == ["WIN\\b"]
    assert [r["user"] for r in facility.read_usage(user="win\\A")] == ["WIN\\a"]
    assert (fac / "usage" / "WIN_a.jsonl").exists()


# ---- the admin page -------------------------------------------------------------------------------------------------
def test_admin_page_changes_the_policy_and_a_user_cannot(fac, monkeypatch):
    src = adminpanel.Local()
    st = src.state()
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
    assert "<b>admin</b>" in adminpanel.PAGE and "every kind" in adminpanel.PAGE
    # an admin's own row is shown beside "admin", and Edit starts allowed for a row that never set it, an unticked
    # allowed said beside it (2026-12-04, U2 on the Pure)
    assert "its own row (used with --access user" in adminpanel.PAGE
    assert '(r.allowed??true)?"checked"' in adminpanel.PAGE and "this account may run nothing" in adminpanel.PAGE
    _as_user(monkeypatch)
    assert not src.who()["ok"]
    with pytest.raises(adminpanel.Refused):
        src.act("set_admins", {"admins": []})


def test_admin_page_over_http_checks_its_callers(fac):
    httpd = adminpanel.make_server(adminpanel.Local())
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        page = urllib.request.urlopen(f"{base}/?k={httpd.key}", timeout=5).read().decode()
        assert "phnt admin" in page
        st = json.loads(urllib.request.urlopen(f"{base}/state?k={httpd.key}", timeout=5).read())
        assert st["who"]["write"]

        def post(headers, body=b'{"change":"set_admins","args":{"admins":["WIN\\\\x"]}}', key=httpd.key):
            req = urllib.request.Request(f"{base}/act?k={key}", data=body, headers=headers, method="POST")
            try:
                return urllib.request.urlopen(req, timeout=5).status
            except urllib.error.HTTPError as e:
                return e.code
        assert post({"Content-Type": "application/json"}) == 403                   # no X-Phnt
        assert post({"X-Phnt": "1"}, key="wrong") == 403
        assert post({"X-Phnt": "1", "Origin": "http://evil.example"}) == 403
        assert post({"X-Phnt": "1"}, body=b"[1]") == 400
        assert post({"X-Phnt": "1"}) == 200
        assert facility.load_policy()[0]["admins"] == ["WIN\\x"]
        csv = urllib.request.urlopen(f"{base}/usage.csv?k={httpd.key}&since=2026-01-01", timeout=5)
        assert 'filename="phnt_usage_2026-01-01.csv"' in csv.headers["Content-Disposition"]
        try:
            urllib.request.urlopen(f"{base}/usage.csv?k={httpd.key}&since=2026%0d%0aX", timeout=5)
            code = 200
        except urllib.error.HTTPError as e:
            code = e.code
        assert code == 400
    finally:
        httpd.shutdown()


def test_admin_page_fed_over_a_pipe_as_over_ssh(fac, monkeypatch, tmp_path):
    cmd = [sys.executable, "-m", "phenom_translator.cli", "admin-feed"]
    src = adminpanel.Ssh("pc", remote=cmd)
    st = src.state()
    assert st["who"]["write"] and st["where"] == "the PC, over SSH"
    src.act("set_user", {"user": "WIN\\remote", "row": {"allowed": False}})
    assert "WIN\\remote" in facility.load_policy()[0]["users"]
    src.p.stdin.close()
