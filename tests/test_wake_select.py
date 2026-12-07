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


def test_after_the_wake_neither_device_phnt_selects_the_navcam_then_the_sem(monkeypatch):
    # W1 at the XL (2026-12-07): Operational in 1.6 s, then Unavailable until the UI's switcher chose the NavCam
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable", wake_to="Unavailable")
    f, t = _run({"1_wake": {"kind": "wake"}, "2_img": dict(IMG)})
    q = _question(f)
    assert "phnt first puts the sample under the NavCam" in q and "moved under the SEM and back at the end" in q, q
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    assert res["placed"]["device"] == "NavCam" and res["placed"]["mode"] == "LiveNavCam", res.get("placed")
    assert res["studies"]["1_wake"]["ok"] and res["studies"]["2_img"]["ok"], res["studies"]
    assert fake.state()["operational_mode"] == "LiveNavCam"           # back where phnt put it first


def test_awake_and_unplaced_a_request_places_it_without_a_wake():
    fake.set_state(operational_mode="Unavailable")
    res = _done({"img": dict(IMG)})
    assert res["placed"]["device"] == "NavCam" and res["studies"]["img"]["ok"], res
    _, w = adapter.summarise({"instrument_mode": "Operational", "operational_mode": "Unavailable", "door": "Closed",
                              "holder": {"status": "Present"}})
    assert any("neither the SEM nor the NavCam" in x for x in w) and not any("Phenom UI" in x for x in w)


def test_no_holder_nothing_is_selected():
    fake.set_state(operational_mode="Unavailable",
                   holder={"id": "", "type": 0, "type_name": "None", "status": "Absent"})
    r = runner.Run.__new__(runner.Run)
    r.a = adapter.get()
    assert r._unplaced() is False


def test_justins_message_for_a_bill_under_100_usd():
    msg = "Message from Justin: We won't image any paper bill less than 100USD"
    for name in ("1 dollar bill", "a $5 bill", "20 USD banknote", "one-dollar bill corner", "a ten bill",
                 "5 euro note"):
        v = api.validate({"img": {**IMG, "sample": {"name": name}}})
        assert v["img"]["ok"] and msg in v["img"]["warnings"], (name, v)
    for name in ("100 dollar bill", "$100 banknote", "C-Ni grid", "Bill's copper tape", "billet"):
        v = api.validate({"img": {**IMG, "sample": {"name": name}}})
        assert msg not in v["img"]["warnings"], (name, v)
    assert any(msg in c for c in fmt.study_format(profile.load())["conventions"])


def test_after_a_wake_the_sem_offline_is_waited_for(monkeypatch):
    # W1 at the XL (2026-12-07, .2): "SelectImagingDevice: Command rejected, SEM offline" ~30 s after the wake
    monkeypatch.setattr(runner.Run, "SEM_RETRY_S", 0.2)
    fake.set_state(instrument_mode="Standby", operational_mode="Unavailable", wake_to="Unavailable",
                   sem_online_after_s=1.0)
    f, t = _run({"1_wake": {"kind": "wake"}, "2_sel": {"kind": "select", "select": {"device": "Sem"}}})
    assert "the SEM once it is online: phnt waits for it" in _question(f)
    api.confirm(f.name, "yes")
    t.join(60)
    st = api.study_status(f.name)
    assert st["results"]["2_sel"]["ok"], st["results"]
    assert st["placed"]["device"] == "NavCam" and st["sem_online"]["waited_s"] >= 0.5
    assert st["sem_online"]["seen"] and fake.state()["operational_mode"] == "LiveSem"


def test_the_sem_offline_too_long_fails_that_study(monkeypatch):
    monkeypatch.setattr(runner.Run, "SEM_RETRY_S", 0.1)
    monkeypatch.setattr(runner.Run, "SEM_ONLINE_S", 0.5)
    fake.set_state(operational_mode="LiveNavCam", sem_online_at=time.time() + 600)
    res = _done({"sel": {"kind": "select", "select": {"device": "Sem"}}})
    assert not res["studies"]["sel"]["ok"] and "stayed offline" in res["studies"]["sel"]["error"]


def test_a_select_to_the_sem_keeps_the_sems_wd_not_the_navcams(monkeypatch):
    # W1 at the XL (2026-12-07, .3): the WD found under the NavCam (14.1 mm) was put back over the SEM's focus
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(operational_mode="LiveNavCam", wd_m=0.003)
    f, t = _run({"sel": {"kind": "select", "select": {"device": "Sem"}}})
    q = _question(f)
    assert "field width and WD stay as set under the SEM" in q and "kV and spot are put back at the end" in q, q
    assert "kV, spot, field width and WD are put back" not in q
    api.confirm(f.name, "yes")
    t.join(60)
    res = store.read_json(f / "results.json")
    assert res["studies"]["sel"]["ok"] and res["kept_under"] == "Sem"
    assert "wd_m" not in res.get("restored", {}) and "hfw_m" not in res.get("restored", {}), res.get("restored")
    assert abs(fake.state()["wd_m"] - 0.003) > 1e-4                   # the SEM's WD, not the NavCam's 3 mm


def test_a_select_of_the_device_already_there_still_puts_settings_back(monkeypatch):
    fake.set_state(operational_mode="LiveSem")
    res = _done({"1_img": dict(IMG), "2_sel": {"kind": "select", "select": {"device": "Sem"}}})
    assert res["studies"]["2_sel"]["ok"] and "kept_under" not in res


def test_the_steps_after_the_switch_say_what_they_wait_for(monkeypatch):
    msgs = []
    orig = runner.Run.state

    def spy(self, **kw):
        if kw.get("message"):
            msgs.append(kw["message"])
        return orig(self, **kw)
    monkeypatch.setattr(runner.Run, "state", spy)
    fake.set_state(operational_mode="LiveNavCam")
    res = _done({"sel": {"kind": "select", "select": {"device": "Sem"}}})
    assert res["studies"]["sel"]["ok"]
    for m in ("moving the sample under the SEM", "waiting for the vacuum", "setting the WD", "image signal"):
        assert any(m in x for x in msgs), (m, msgs)


def test_a_field_beyond_the_range_is_narrowed_and_said():
    # 2026-12-07 at the XL: 836 µm asked, the largest 817 µm: the map failed before any spectrum
    fake.set_state(operational_mode="LiveSem")
    lo, hi = adapter.get().hfw()["range_m"]
    res = _done({"img": {**IMG, "acquire": {**IMG["acquire"], "hfw_um": hi * 1e6 * 1.03}}})
    r = res["studies"]["img"]
    assert r["ok"], r
    lim = r["setup"]["hfw_limited"]
    assert lim["set_um"] < hi * 1e6 and lim["asked_um"] > hi * 1e6, lim


def test_the_question_names_the_elements_given(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    fake.set_state(operational_mode="LiveSem")
    f, t = _run({"m": {"kind": "eds_grid", "eds": {"live_s": 0.2, "elements": ["Mo", "S", "Si"]},
                       "eds_grid": {"grid": [2, 2]}}})
    q = _question(f)
    assert "the spectra fitted for Mo, S, Si (given)" in q, q
    api.confirm(f.name, "no")
    t.join(10)
