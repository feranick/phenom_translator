"""2026.12.07.9, the bugs of the 7 Dec session at the XL (planning.md, "Next steps from the 7 Dec session", 1):
(a) an eds_point with eds.at_um as a request's first study, sent under the NavCam, failed "no start position yet";
(b) the question did not name eds.at_um moves;
(c) a focus sweep whose images all scored 0 left the WD at the sweep's lower end, its warning out of sight."""
import os
import threading
import time

import numpy as np
import pytest

from phenom_translator import api, fake, runner, store
from phenom_translator.runner_focus import _FocusMixin

IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   spectrometer={"temperature_k": 234.7, "acquiring": False})


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    return f, t


def _question(studies):
    os.environ["PHNT_CONFIRM"] = "request"
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json").get("question")
    api.confirm(f.name, "no")
    t.join(10)
    os.environ["PHNT_CONFIRM"] = "never"
    return q


# ---- (a) ------------------------------------------------------------------------------------------------------------

def test_an_eds_study_with_at_um_first_from_the_navcam_runs():
    fake.set_state(stage={"mode": "Rest", "x_m": 0.001, "y_m": 0.002}, operational_mode="LiveNavCam",
                   navcam_stage_reads=[0.000007, -0.000014])
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5},
                        "eds": {"live_s": 1, "at_um": [300, -200]}}})
    t.join(120)
    res = store.read_json(f / "results.json")
    r = res["studies"]["pt"]
    assert r["ok"], r.get("error")
    assert res["home_m"] == pytest.approx([0.001, 0.002], abs=1e-9)          # the start taken under the SEM
    assert r["move"]["at_um"] == pytest.approx([300, -200], abs=2)


# ---- (b) ------------------------------------------------------------------------------------------------------------

def test_the_question_names_eds_at_um_moves():
    fake.set_state(stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem")
    q = _question({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "at_um": [1500, -250]}},
                   "gd": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.2, "at_um": [-400, 900]},
                          "eds_grid": {"grid": [2, 2]}}})
    assert "pt: the stage to (1500, -250) µm from the start, then an SEM image" in q
    assert "gd: the stage to (-400, 900) µm from the start, then an SEM image" in q


# ---- (c) ------------------------------------------------------------------------------------------------------------

class _A:
    def __init__(self, arrays):
        self.wd_m, self.arrays = 0.0069, arrays

    def wd(self):
        return {"wd_m": self.wd_m}

    def set_wd(self, v):
        self.wd_m = v
        return v

    def acquire_sem(self, acq):
        return {"array": self.arrays(self.wd_m)}


class _Sweep(_FocusMixin):
    prof = {"ranges": {"wd_mm": [1.0, 60.0]}}

    def __init__(self, arrays):
        self.a, self.notes = _A(arrays), []

    def check(self):
        pass

    def _field_now_um(self):
        return 100.0

    def note(self, w):
        self.notes.append(w)


def test_a_sweep_with_no_detail_puts_the_wd_back_and_says_not_found():
    run = _Sweep(lambda wd: np.zeros((64, 64)))
    got, out = run.focus_curve({"mode": "curve", "range_mm": 0.8, "steps": 17}, {})
    assert got == pytest.approx(0.0069) and run.a.wd_m == pytest.approx(0.0069)
    assert out["not_found"] and out["warning"].startswith("focus not found: no image of the sweep (6.10-7.70 mm)")
    assert "put back to 6.90 mm" in out["warning"]


def test_a_sweep_whose_best_is_its_end_says_not_found():
    rng = np.random.default_rng(1)

    def img(wd):              # detail growing towards the low end: the best at the sweep's first WD
        a = rng.normal(0, 1, (64, 64))
        a[::8, :] += 40 * (7.8 - wd * 1e3)
        return a
    got, out = _Sweep(img).focus_curve({"mode": "curve", "range_mm": 0.3, "steps": 7}, {})
    assert out.get("not_found") and "focus not found: the images get sharper toward the end of the sweep at 6.60 mm" in out["warning"]


def test_a_focus_warning_reaches_the_studys_warnings():
    # the image's focus sweep finds nothing on a blank field: the study's own warnings say so
    fake.set_state(stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem")
    orig = fake.FakeAdapter.acquire_sem

    def blank(self, acq):
        r = orig(self, acq)
        if r.get("array") is not None and tuple(acq.get("size_px") or ()) == (256, 256):
            r["array"] = np.zeros_like(r["array"])
        return r
    fake.FakeAdapter.acquire_sem = blank
    try:
        f, t = _run({"im": {"kind": "image", "acquire": {"size_px": [128, 96], "frames": 1},
                            "focus": {"mode": "curve", "range_mm": 0.2, "steps": 5}}})
        t.join(60)
    finally:
        fake.FakeAdapter.acquire_sem = orig
    r = store.read_json(f / "results.json")["studies"]["im"]
    assert r["ok"] and any(w.startswith("focus (curve): focus not found") for w in r.get("warnings", []))
