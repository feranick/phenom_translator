"""2026.12.08.6: sample 5 (2026-12-08, .5) charged on glass, grounded with copper tape or not; charge reduction was the
way left, and setup.charge_reduction, validated, was never applied outside a survey (the operator found no switch in
the UI: under Advanced). Now applied, said in the question, put back at the end. And the status message is cleared
when a study starts ('waiting for the image signal' stood through 24 studies)."""
import threading

import pytest

from phenom_translator import api, fake, runner, store


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem",
                   spectrometer={"temperature_k": 234.7, "acquiring": False},
                   charge_reduction={"target": "Off", "stable": True, "pressure_pa": 0.1,
                                     "allowed": ["Off", "Low", "High"]})


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json"), r


PT = {"kind": "eds_point", "setup": {"kv": 5, "charge_reduction": "Low"},
      "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}, "eds": {"live_s": 0.3}}


def test_the_request_gate_lets_charge_reduction_through():
    # 2026-12-08 at the XL with .6: "setup.charge_reduction is not run yet (later in phase 2)": the runner ran it,
    # the gate before it did not let it through
    assert api.runnable("pt", PT) == []
    assert api.runnable("pt", dict(PT, setup={"kv": 5, "emission": "x"}))


def test_charge_reduction_is_applied_and_put_back():
    res, _ = _run({"pt": PT})
    st = res["studies"]["pt"]
    assert st["ok"]
    assert st["setup"]["charge_reduction"] == "Low"
    assert fake.state()["charge_reduction"]["target"] == "Off"              # put back
    assert res["restored"]["charge_reduction"] == "Off"
    assert any("air adds N and O" in (sp.get("warning") or "") for sp in st["spectra"]) or \
        any("air adds N and O" in w for w in st.get("warnings", []))


def test_the_question_says_the_vacuum_changes():
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"pt": PT}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    from phenom_translator import adapter
    r.a = adapter.get()
    q = r.question(["pt"])
    assert "charge reduction Low" in q and "back to high vacuum at the end" in q and "N and O" in q


def test_charge_reduction_already_set_is_not_switched():
    fake.set_state(charge_reduction={"target": "Low", "stable": True, "pressure_pa": 10.0,
                                     "allowed": ["Off", "Low", "High"]})
    n0 = int(fake.state().get("charge_reductions", 0))
    res, _ = _run({"pt": PT})
    assert res["studies"]["pt"]["ok"]
    assert int(fake.state().get("charge_reductions", 0)) == n0
    assert fake.state()["charge_reduction"]["target"] == "Low"


def test_the_status_message_is_cleared_when_a_study_starts(monkeypatch):
    seen = {}
    real = runner.Run.run_image

    def image(self, name, s):
        if name == "a":
            self.state(message="under the SEM: waiting for the image signal (up to 1 min)")
        else:
            seen["message"] = store.read_json(self.folder / "state.json").get("message")
        return real(self, name, s)

    monkeypatch.setattr(runner.Run, "run_image", image)
    im = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1, "hfw_um": 100}}
    res, _ = _run({"a": im, "b": im})
    assert res["studies"]["b"]["ok"]
    assert seen["message"] is None
