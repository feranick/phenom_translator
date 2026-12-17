"""2026.12.17.1: the sample exchange (planning "Sample exchange from phnt"; TESTING X1-X1c at the XL). Unload and
load are requests of their own, for admins only, their Yes taken only from the session window at the PC; on the
XL the door has a motor (OpenDoor after unloading, CloseDoor before loading, and the XL loads by itself once it is
closed); a manual door (the Pure) is moved by the person and Load is called. phnt's records for the holder (the
stage under the SEM, the WD in focus) are dropped after a load: it may carry another sample."""
import threading
import time

import pytest

from phenom_translator import api, config, facility, facility_session, fake, mcp_server, profile, runner, store
from phenom_translator.runner_lock import STAGE_MEMORY

WINDOW = api.EXCHANGE_WHERE


@pytest.fixture
def ex(monkeypatch):
    monkeypatch.setattr(api, "_window_open", lambda: True)
    fake.set_state(unload_s=0.05, load_s=0.05, door_close_s=0.02)
    yield


def _start(action, then="navcam"):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "exchange": action, "then": then, "studies": {}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    return f, t


def _state(f, want, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        st = store.read_json(f / "state.json")
        if st.get("state") in want:
            return st
        time.sleep(0.02)
    raise AssertionError(store.read_json(f / "state.json"))


def _run(action, then="navcam", answer="yes", by=WINDOW):
    f, t = _start(action, then)
    st = _state(f, ("awaiting_confirmation",) + tuple(runner.FINAL))
    if st["state"] == "awaiting_confirmation":
        assert api.confirm(f.name, answer, by=by, question_id=st.get("question_id"))["ok"]
    t.join(30)
    return store.read_json(f / "results.json"), store.read_json(f / "state.json"), st


def test_an_xl_exchange_unload_then_load(ex):
    res, st, asked = _run("unload")
    assert st["state"] == "done", res
    assert "keep clear of the door" in asked["question"] and "about 33 s" in asked["question"]
    assert asked["answer_where"].startswith("only in the session window at the PC")
    e = res["exchange"]
    assert e["door"] == "motor" and e["before"]["operational_mode"] == "LiveSem"
    assert set(e["steps"]) == {"unload_s", "open_door_s"}
    assert e["after"]["operational_mode"] == "Loadpos" and e["after"]["door"] == "Open"
    assert res["confirmations"][0]["by"] == WINDOW and res["studies"] == {}

    hid = fake.state()["holder"]["id"]
    store.write(STAGE_MEMORY, {hid: {"x_m": 0.01, "y_m": 0.02}, "other": {"x_m": 0.0, "y_m": 0.0}})
    store.write("sem_focus.json", {hid: {"wd_m": 0.006}})
    res, st, asked = _run("load")
    assert st["state"] == "done", res
    assert "hands clear of the door" in asked["question"]
    e = res["exchange"]
    assert set(e["steps"]) == {"close_door_s", "load_s"} and e["loaded_by_itself"] is True
    assert e["after"]["operational_mode"] == "LiveNavCam" and e["after"]["door"] == "Closed"
    assert fake.state().get("loads", 0) == 0                     # closing the door loaded it: Load not called
    assert hid not in store.read(STAGE_MEMORY) and "other" in store.read(STAGE_MEMORY)
    assert hid not in store.read("sem_focus.json")


def test_a_load_on_to_the_sem(ex):
    fake.set_state(operational_mode="Loadpos", door="Open", sem_mode="Blank")
    res, st, asked = _run("load", "sem")
    assert st["state"] == "done", res
    assert "then under the SEM" in asked["question"]
    assert res["exchange"]["after"]["operational_mode"] == "LiveSem" and "to_sem_s" in res["exchange"]["steps"]


def test_the_yes_is_taken_only_from_the_session_window(ex):
    f, t = _start("unload")
    st = _state(f, ("awaiting_confirmation",))
    for by in ("chat", "panel", "phnt request confirm"):
        r = api.confirm(f.name, "yes", by=by, question_id=st["question_id"])
        assert not r["ok"] and "only in the session window at the PC" in r["error"], r
    r = mcp_server.confirm(f.name, "yes", st["question_id"])
    assert not r["ok"] and "only in the session window" in r["error"]
    assert store.read_json(f / "state.json")["state"] == "awaiting_confirmation"      # still waiting
    assert api.confirm(f.name, "no", by=WINDOW, question_id=st["question_id"])["ok"]
    t.join(30)
    assert store.read_json(f / "state.json")["state"] == "not_confirmed"
    assert fake.state()["operational_mode"] == "LiveSem" and fake.state().get("unloads", 0) == 0
    assert facility_session.WHERE == WINDOW                       # the window's own name for its answers


@pytest.mark.parametrize("setup, action, said", [
    ({"instrument_mode": "Standby", "operational_mode": "Loadpos"}, "load", "wake it first"),
    ({"operational_mode": "Loadpos"}, "unload", "at the loading position already"),
    ({}, "load", "nothing to load"),
    ({"operational_mode": "Loadpos", "door": "Open",
      "holder": {"status": "Absent", "type": -1, "type_name": None, "id": "0"}}, "load", "no holder reads in"),
])
def test_refused_before_the_question(ex, setup, action, said):
    fake.set_state(**setup)
    res, st, asked = _run(action)
    assert st["state"] == "refused" and said in (res.get("stopped") or ""), (st, res.get("stopped"))
    assert asked["state"] == "refused" and not res.get("confirmations")


def test_a_manual_door_is_left_to_the_person(ex, monkeypatch):
    real = profile.load
    monkeypatch.setattr(profile, "load", lambda *a, **k: {**real(*a, **k), "instrument": {
        **real(*a, **k)["instrument"], "model": "Phenom Pure", "door": None}})
    fake.set_state(door_motor=False, load_on_close=False)
    res, st, asked = _run("unload")
    assert st["state"] == "done" and res["exchange"]["door"] == "manual", res
    assert "open it by hand" in asked["question"] and set(res["exchange"]["steps"]) == {"unload_s"}
    assert fake.state()["door"] == "Closed"                       # phnt did not touch it
    fake.set_state(door="Open")                                   # the person opens it, swaps the sample ...
    res, st, asked = _run("load")
    assert st["state"] == "refused" and "close it first" in res["stopped"]
    fake.set_state(door="Closed")                                 # ... and closes it
    res, st, asked = _run("load")
    assert st["state"] == "done", res
    assert "hands clear" not in asked["question"] and res["exchange"]["loaded_by_itself"] is False
    assert fake.state()["loads"] == 1 and fake.state()["operational_mode"] == "LiveNavCam"


def test_stop_while_loading_ends_the_wait_and_says_so(ex):
    fake.set_state(operational_mode="Loadpos", door="Open", load_s=3.0)
    f, t = _start("load")
    st = _state(f, ("awaiting_confirmation",))
    assert api.confirm(f.name, "yes", by=WINDOW, question_id=st["question_id"])["ok"]
    _state(f, ("running",))
    time.sleep(0.3)
    api.cancel(f.name, by="the test")
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["state"] == "stopped" and "the Phenom's own sequence goes on" in res["stopped"], res.get("stopped")
    end = time.time() + 10                     # the Phenom goes on: the fake's load arrives by itself
    while fake.state()["operational_mode"] != "LiveNavCam" and time.time() < end:
        time.sleep(0.05)
    assert fake.state()["operational_mode"] == "LiveNavCam"


def test_api_refusals(monkeypatch):
    assert "unload or load" in api.exchange("eject")["error"]
    assert "navcam" in api.exchange("load", "stage")["error"]
    monkeypatch.setattr(api, "_window_open", lambda: False)
    r = api.exchange("unload")
    assert not r["ok"] and "start phnt session there" in r["error"]
    monkeypatch.setattr(api, "_window_open", lambda: True)
    monkeypatch.setattr(facility, "is_user", lambda: True)
    r = api.exchange("unload")
    assert not r["ok"] and "for the instrument's admins" in r["error"]


def test_a_users_session_does_not_offer_it(monkeypatch):
    names = lambda: [t["name"] for t in facility._LazyTools().list()]   # noqa: E731
    monkeypatch.setattr(facility, "is_user", lambda: False)
    assert "sample_exchange" in names() and "sample_exchange" in mcp_server.USER_TOOLS
    monkeypatch.setattr(facility, "is_user", lambda: True)
    assert "sample_exchange" not in names()


def test_the_profile_door():
    p = profile.load()
    assert profile.door_kind(p) == "motor" and p["instrument"]["door"] is None
    assert profile.door_kind({"instrument": {"model": "Phenom Pure"}}) == "manual"
    assert profile.door_kind({"instrument": {"model": "Phenom XL", "door": "manual"}}) == "manual"
    bad = profile.load()
    bad["instrument"]["door"] = "auto"
    assert any(e.startswith("instrument.door") for e in profile.check(bad))
    assert config.mode() == "fake"


def test_an_unload_from_standby_wakes_the_phenom_first(ex):
    # 2026.12.17.3 (Nicola): no wake request first; the same Yes in the window covers both
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable", wake_to="LiveNavCam")
    res, st, asked = _run("unload")
    assert st["state"] == "done", res
    assert "in Standby: it wakes first (about 2 minutes)" in asked["question"]
    e = res["exchange"]
    assert e["woken"] and list(e["steps"]) == ["wake_s", "unload_s", "open_door_s"]
    assert fake.state()["activations"] == 1 and fake.state()["unloads"] == 1
    assert e["after"]["instrument_mode"] == "Operational" and e["after"]["operational_mode"] == "Loadpos"


def test_a_no_to_an_unload_from_standby_leaves_it_asleep(ex):
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable")
    res, st, asked = _run("unload", answer="no")
    assert st["state"] == "not_confirmed" and fake.state()["instrument_mode"] == "Standby"
    assert fake.state().get("activations", 0) == 0

