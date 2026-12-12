"""2026.12.12.1: every study a STOP kept from starting is recorded, "STOP before it started" (as in labt's template);
a No answer records none; the survey's refusal on an unreviewed profile gives the command, as run_studies's does."""
import time

from helpers import start_run

from phenom_translator import api, config, profile, store

IMG = {"acquire": {"size_px": [128, 128], "frames": 1, "hfw_um": 100}, "focus": {"mode": "none"}}
IMAGE = {"kind": "image", **IMG}


def _final(f, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = store.read_json(f / "state.json")
        if st.get("state") in ("done", "stopped", "failed", "refused", "not_confirmed"):
            return st
        time.sleep(0.05)
    raise AssertionError(store.read_json(f / "state.json"))


def test_studies_a_stop_kept_from_starting_are_recorded(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    f, t, r = start_run({"1_s": {"kind": "series", **IMG, "series": {"count": 30, "interval_s": 0.3}},
                         "2_img": dict(IMAGE), "3_s": {"kind": "series", **IMG, "series": {"count": 4, "interval_s": 1}}})
    end = time.time() + 30
    while (store.read_json(f / "state.json").get("point") or 0) < 2 and time.time() < end:
        time.sleep(0.05)
    api.cancel(f.name, by="the test")
    t.join(30)
    st, res = store.read_json(f / "state.json"), store.read_json(f / "results.json")
    assert st["state"] == "stopped" and st["studies_stopped"] == 3 and st["studies_failed"] == 0, st
    assert res["studies"]["1_s"]["stopped"] and not res["studies"]["1_s"].get("not_started")
    for n, of in (("2_img", 1), ("3_s", 4)):
        s = res["studies"][n]
        assert s == {"ok": False, "kind": s["kind"], "stopped": True, "not_started": True, "points_done": 0,
                     "of": of, "message": "STOP before it started"}, s
    assert list(res["studies"]) == ["1_s", "2_img", "3_s"]


def test_a_no_answer_records_no_study(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "always")
    f, t, r = start_run({"1_img": dict(IMAGE), "2_img": dict(IMAGE)})
    end = time.time() + 30
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.05)
    assert api.confirm(f.name, "no")["ok"]
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res["state"] == "not_confirmed" and not res.get("studies"), res


def test_the_survey_refusal_names_the_command(monkeypatch):
    monkeypatch.setattr(config, "mode", lambda: "phenom")
    real = profile.load
    monkeypatch.setattr(profile, "load", lambda *a, **k: dict(real(*a, **k), reviewed=False))
    from phenom_translator import survey
    monkeypatch.setattr(survey, "validate", lambda sv, prof: {"ok": True, "errors": [], "warnings": []})
    r = api.start_survey({"stubs": {"A1": {"name": "x"}}})
    assert not r["ok"] and "phnt profile import FILE --who NAME" in r["error"], r
