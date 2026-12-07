"""2026.12.07.1 on the fake XL: a wake study (Activate, Standby -> Operational) before anything is read, asked like
any other study; a select study (the sample under the SEM or the NavCam, left there); the status no longer sends an
LLM to the Phenom UI for what phnt does itself."""
import threading
import time

import pytest

from phenom_translator import adapter, api, facility, fake, profile, runner, store
from phenom_translator import format as fmt

IMG = {"kind": "image", "acquire": {"size_px": [128, 96], "frames": 1}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    return f, t


def _done(studies):
    f, t = _run(studies)
    t.join(60)
    return store.read_json(f / "results.json")


def _question(f):
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    return store.read_json(f / "state.json")["question"]


def test_the_format_has_wake_and_select_and_says_phnt_switches_itself():
    f = fmt.study_format(profile.load())
    assert {"wake", "select"} <= set(f["kinds"])
    assert any("puts the sample under the SEM itself" in c and "wake study" in c for c in f["conventions"])
    v = api.validate({"1_w": {"kind": "wake"}, "2_s": {"kind": "select", "select": {"device": "Sem"}}})
    assert v["1_w"]["ok"] and v["2_s"]["ok"], v
    v = api.validate({"s": {"kind": "select"}, "z": {"kind": "select", "select": {"device": "Detector"}}})
    assert "select.device is required" in " ".join(v["s"]["errors"]) and not v["z"]["ok"]


def test_a_wake_must_come_first():
    v = api.validate({"1_img": dict(IMG), "2_wake": {"kind": "wake"}})
    assert not v["2_wake"]["ok"] and "runs first" in " ".join(v["2_wake"]["errors"])
    assert v["1_img"]["ok"]


def test_the_question_says_the_wake_takes_minutes_and_a_no_leaves_it_asleep(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable")
    f, t = _run({"1_wake": {"kind": "wake"}, "2_img": dict(IMG)})
    q = _question(f)
    assert "wake the Phenom from Standby (Activate): a few minutes" in q, q
    api.confirm(f.name, "no")
    t.join(10)
    assert fake.state()["instrument_mode"] == "Standby" and not fake.state().get("activations")


def test_a_yes_wakes_it_then_the_rest_runs(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable", wake_to="LiveNavCam")
    f, t = _run({"1_wake": {"kind": "wake"}, "2_img": dict(IMG)})
    _question(f)
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    w = res["studies"]["1_wake"]
    assert w["ok"] and w["from"] == "Standby" and w["instrument_mode"] == "Operational", w
    assert res["studies"]["2_img"]["ok"], res["studies"]["2_img"]
    assert fake.state()["activations"] == 1 and fake.state()["instrument_mode"] == "Operational"
    assert len(res.get("confirmations") or []) == 1                  # one question, the wake in it


def test_without_a_wake_standby_is_refused_and_says_how():
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable")
    res = _done({"img": dict(IMG)})
    assert res["state"] == "refused" and "a wake study first wakes it" in res["stopped"]
    assert not fake.state().get("activations")


def test_a_wake_when_awake_does_nothing():
    res = _done({"1_wake": {"kind": "wake"}, "2_img": dict(IMG)})
    assert res["studies"]["1_wake"] == {**res["studies"]["1_wake"], "ok": True, "already": True}
    assert res["studies"]["2_img"]["ok"] and not fake.state().get("activations")


def test_a_failed_wake_runs_nothing_else(monkeypatch):
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable")
    monkeypatch.setattr(fake.FakeAdapter, "activate",
                        lambda self, timeout_s=900.0: (_ for _ in ()).throw(adapter.AdapterError("vacuum")))
    f, t = _run({"1_wake": {"kind": "wake"}, "2_img": dict(IMG)})
    assert "wake the Phenom" in _question(f)          # asked although PHNT_CONFIRM is never: tier 3
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    assert not res["studies"]["1_wake"]["ok"] and "vacuum" in res["studies"]["1_wake"]["error"]
    assert "2_img" not in res["studies"] and res["state"] == "stopped"


def test_select_sem_moves_the_sample_and_leaves_it_there(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(operational_mode="LiveNavCam")
    f, t = _run({"sel": {"kind": "select", "select": {"device": "Sem"}}})
    q = _question(f)
    assert "the sample under the SEM, left there at the end (no image)" in q
    assert "left under the SEM at the end" in q and "SEM and back" not in q, q
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    assert res["studies"]["sel"]["ok"] and res["studies"]["sel"]["device"] == "Sem"
    assert fake.state()["operational_mode"] == "LiveSem" and "device" not in (res.get("restored") or {})


def test_select_navcam_then_an_image_ends_under_the_navcam():
    fake.set_state(operational_mode="LiveSem")
    res = _done({"1_img": dict(IMG), "2_sel": {"kind": "select", "select": {"device": "NavCam"}},
                 "3_img": dict(IMG)})
    assert all(r["ok"] for r in res["studies"].values()), res["studies"]
    assert fake.state()["operational_mode"] == "LiveNavCam"


def test_the_status_no_longer_sends_the_switch_or_the_wake_to_the_ui():
    _, w = adapter.summarise({"instrument_mode": "Operational", "operational_mode": "LiveNavCam", "door": "Closed"})
    assert any("any SEM study moves it under the SEM itself" in x for x in w) and not any("Phenom UI" in x for x in w)
    _, w = adapter.summarise({"instrument_mode": "Standby", "operational_mode": "Unavailable", "door": "Closed"})
    assert any("a wake study wakes it" in x for x in w)


def test_activate_is_the_only_tier_3_call():
    assert adapter.PPI_ALLOWED["Activate"] == 3
    src = open(adapter.__file__, encoding="utf-8").read()
    for n in ("Load", "UnloadSample", "OpenDoor", "CloseDoor", "Standby"):
        assert f"._p.{n}(" not in src
    assert src.count("._p.Activate(") == 1


def test_facility_select_comes_with_image_wake_only_when_listed():
    assert "select" in facility.KINDS and "wake" in facility.KINDS


def test_run_studies_accepts_both():
    assert api.runnable("w", {"kind": "wake"}) == [] and api.runnable("s", {"kind": "select"}) == []
