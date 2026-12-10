"""2026.12.04.1: follow-ups of the U tests and the open items: a request whose runner was ended (a log-off) is marked
interrupted; the session's start check; the autofocus fallback; survey additions; a region on the NavCam image."""
import json
import os
import time

import pytest

from phenom_translator import api, config, facility, runner, store

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


def _cut_request(studies: dict, done: dict, during: str) -> str:
    """A request folder as a runner leaves it when Windows ends it at a log-off: running, its pid gone."""
    f = config.out_dir() / "run_20261204_010000_dead01"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"request": f.name, "studies": studies, "created": "2026-12-04 01:00:00"})
    store.write_json(f / "state.json", {"request": f.name, "state": "running", "pid": 999999, "study": during})
    store.write_json(f / "partial_results.json", {"studies": done})
    store.write_json(runner.lock_path(), {"request": f.name, "pid": 999999, "since": "01:00"})
    return f.name


@pytest.fixture
def fac(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    facility.init()
    return tmp_path / "facility"


def test_a_request_whose_runner_was_ended_is_marked_interrupted(fac):
    name = _cut_request({"1_a": IMG, "2_b": IMG, "3_c": IMG}, {"1_a": {"ok": True, "kind": "image"}}, "2_b")
    st = api.study_status(name)
    assert st["state"] == "interrupted" and "log-off" in st["message"], st
    r = st["results"]
    assert r["1_a"]["ok"] and r["2_b"]["not_done"] and "during it" in r["2_b"]["error"]
    assert r["3_c"]["not_done"] and "before it" in r["3_c"]["error"]
    assert st["interrupted"]["during"] == "2_b"
    assert runner.lock_holder() is None                  # the lock freed (its record stays until the next take)
    assert any(u.get("request") == name and u["outcome"] == "interrupted" for u in facility.read_usage())
    # once: looking again changes nothing, and jobs shows it
    assert api.study_status(name)["state"] == "interrupted"
    assert sum(1 for u in facility.read_usage() if u.get("request") == name) == 1
    assert [j["state"] for j in api.jobs()["requests"] if j["request"] == name] == ["interrupted"]


def test_a_running_or_finished_request_is_left_alone():
    f = config.out_dir() / "run_20261204_020000_alive1"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"studies": {"a": IMG}})
    store.write_json(f / "state.json", {"state": "running", "pid": os.getpid()})
    assert runner.interrupted(f) is None
    store.write_json(f / "state.json", {"state": "done", "pid": 999999})
    assert runner.interrupted(f) is None


def test_the_next_session_says_which_requests_were_cut_short(fac):
    from lab_translator import sessions
    name = _cut_request({"1_a": IMG}, {}, "1_a")
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    try:
        out = s.pair(s.code)
        assert out["ok"] and [r["request"] for r in out["interrupted"]] == [name]
        assert "cut short" in out["next"]
    finally:
        s.end("test")
        s.close(wait=False)


def test_the_session_checks_at_start_that_this_account_reaches_the_phenom(fac, monkeypatch):
    from lab_translator import sessions
    monkeypatch.setattr(api, "instrument", lambda action="status": {"ok": False, "error": "Exclusive access held"})
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    try:
        for _ in range(100):
            if store.read_json(sessions.Files(facility.FAC).session_path()).get("instrument_reached") is not None:
                break
            time.sleep(0.05)
        assert s.reach["ok"] is False and "another account" in s.reach["note"]
        assert store.read_json(sessions.Files(facility.FAC).session_path())["instrument_reached"]["ok"] is False
        out = s.pair(s.code)
        assert out["ok"] and "cannot reach the Phenom" in out["instrument"] and out["next"].startswith("tell the person")
    finally:
        s.end("test")
        s.close(wait=False)


def test_the_start_check_passes_on_the_fake_xl(fac):
    from lab_translator import sessions
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    try:
        for _ in range(100):
            if s.reach is not None:
                break
            time.sleep(0.05)
        assert s.reach and s.reach["ok"], s.reach
        assert "instrument" not in s.pair(s.code)
    finally:
        s.end("test")
        s.close(wait=False)


def test_a_request_waits_for_the_phenom_to_finish_selecting_the_sem(monkeypatch):
    # H0c at the XL (2026-12-04): sent while the Phenom went from the NavCam to the SEM, the request failed on
    # GetHFWRange; now it waits (saying so), then runs; and is refused, unchanged, if the Phenom does not settle
    import threading
    import time as _t
    from phenom_translator import api, fake, runner, store
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(operational_mode="SelectingSem")
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image", "acquire": {
        "size_px": [64, 64], "frames": 1}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run)
    t.start()
    _t.sleep(1.5)
    assert "waiting for the Phenom to finish (SelectingSem)" in store.read_json(f / "state.json").get("message", "")
    fake.set_state(operational_mode="LiveSem")
    t.join(30)
    assert store.read_json(f / "state.json")["state"] == "done"
    monkeypatch.setattr(runner.Run, "SETTLE_S", 1.0)
    fake.set_state(operational_mode="SelectingSem")
    g = api._new_folder()
    store.write_json(g / "request.json", {"request": g.name, "studies": {"a": {"kind": "image", "acquire": {
        "size_px": [64, 64], "frames": 1}}}})
    store.write_json(g / "state.json", {"request": g.name, "state": "queued"})
    runner.Run(g).run()
    st = store.read_json(g / "state.json")
    assert st["state"] == "refused" and "stayed in SelectingSem" in str(store.read_json(g / "results.json"))
    fake.set_state(operational_mode="LiveSem")


def test_the_instrument_is_named_in_the_question_the_status_and_the_pairing(fac, monkeypatch):
    # 2026.12.04.11: several instruments, one phnt each: each says which it is
    from lab_translator import sessions
    from phenom_translator import profile
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    assert profile.instrument_name() == "Phenom XL"
    assert api.instrument()["name"] == "Phenom XL" and api.study_format()["status"]["instrument"] == "Phenom XL"
    assert not profile.set_value("instrument.name", " bad ")["ok"]
    assert profile.set_value("instrument.name", "Phenom Pure")["ok"]
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image", "acquire": {
        "size_px": [64, 64], "frames": 1}}}})
    r = runner.Run(f)
    assert r.question(["a"]).startswith(f"phnt request {f.name} on the Phenom Pure: ")
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    try:
        assert s.pair(s.code)["instrument_name"] == "Phenom Pure"
    finally:
        s.end("test")
        s.close(wait=False)
    profile.set_value("instrument.name", None)
    assert profile.instrument_name() == "Phenom XL"
