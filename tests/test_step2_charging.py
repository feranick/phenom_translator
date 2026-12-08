"""2026.12.07.10, step 2 of the 7 Dec next steps: EDS on charging samples (planning.md).
- eds.beam "raster" (and sample.insulating): a small square scanned round each spot instead of a parked beam;
- a pile-up estimate in each spectrum (tau 2.6 us from the 7 Dec pilot), warned at >= 10 % of another line;
- a record of fields where a spectrum charged, said when a later spectrum is taken there."""
import os
import threading
import time

import pytest

from phenom_translator import api, eds, fake, runner, store

IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}
FILM = {"C": 0.9, "N": 0.05, "O": 0.05}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem",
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


# ---- the raster --------------------------------------------------------------------------------------------------

def test_a_raster_scans_a_small_square_round_each_spot():
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5},
                        "eds": {"live_s": 1, "spots": [[0.1, 0.05], [-0.2, 0.0]], "beam": "raster", "raster_um": 10}}})
    t.join(120)
    r = store.read_json(f / "results.json")["studies"]["pt"]
    assert r["ok"], r.get("error")
    for sp in r["spectra"]:
        b = sp["beam"]
        assert b["mode"] == "raster" and b["scan_mode"] == "Imaging" and b["scale"] == pytest.approx(0.1, rel=1e-3)
    assert fake.state()["viewing_mode"]["scan_mode"] == "Imaging" and fake.state()["viewing_mode"]["scale"] == 1.0


def test_insulating_means_raster_and_the_question_says_so():
    st = {"pt": {**IMG, "kind": "eds_point", "sample": {"insulating": True},
                 "eds": {"live_s": 1, "spots": [[0.0, 0.0]], "raster_um": 20}}}
    assert "EDS spectra at 1 spot(s) in it (1 s live each; a 20 µm square scanned round each spot)" in _question(st)
    f, t = _run(st)
    t.join(120)
    assert store.read_json(f / "results.json")["studies"]["pt"]["spectra"][0]["beam"]["mode"] == "raster"


def test_validation_of_the_raster_and_of_an_insulator():
    v = api.validate({"big": {**IMG, "kind": "eds_point", "eds": {"spots": [[0, 0]], "beam": "raster",
                                                                    "raster_um": 150}},
                      "ins": {**IMG, "kind": "eds_point", "sample": {"insulating": True}, "setup": {"spot": "Map"},
                              "eds": {"spots": [[0, 0]], "beam": "spot"}}})
    assert not v["big"]["ok"] and "eds.raster_um 150 µm is not smaller than the field" in v["big"]["errors"][0]
    w = " ".join(v["ins"]["warnings"])
    assert v["ins"]["ok"] and "a parked beam charges an insulator" in w and "at a high current" in w


def test_a_raster_that_would_leave_the_frame_is_refused():
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.48, 0.0]], "beam": "raster",
                                                            "raster_um": 10}}})
    t.join(60)
    r = store.read_json(f / "results.json")["studies"]["pt"]
    assert not r["ok"] and "runs outside the scanned frame" in r["error"]


# ---- pile-up -----------------------------------------------------------------------------------------------------

def _fams(c, n, o):
    return [{"element": "C", "family": "K", "detected": True, "cps": c},
            {"element": "N", "family": "K", "detected": True, "cps": n},
            {"element": "O", "family": "K", "detected": True, "cps": o}]


def test_pileup_reproduces_the_pilot():
    # 2026-12-07 pilot, spot Map: C 30 269, N 213, O 3 542 cps; the C+C sum on O Ka
    p = eds.pileup(_fams(30269.23, 213.48, 3541.57), total_cps=90000)
    cc = next(x for x in p["sums"] if x["sum"] == "C K + C K")
    assert cc["on"] == "O K" and cc["at_kev"] == pytest.approx(0.555, abs=0.002)
    assert cc["share"] == pytest.approx(2.6e-6 * 30269.23 ** 2 / 3541.57, rel=1e-3)      # ~0.67
    assert p["total_cps_for_5pct"] == pytest.approx(90000 * 0.05 / cc["share"], rel=1e-2)
    low = eds.pileup(_fams(1334.33, 10.37, 55.67))                                        # spot Image: ~8 %
    assert next(x for x in low["sums"] if x["sum"] == "C K + C K")["share"] < eds.PILEUP_SHARE_WARN


def test_a_spectrum_says_its_pileup(monkeypatch):
    real = fake.eds_spectrum

    def heavy(comp, kv, live_s, *a, **k):          # a carbon film: C strong, O weak (its line under C+C)
        return real({"C": 0.97, "O": 0.03}, kv, live_s, *a, **k)
    monkeypatch.setattr(fake, "eds_spectrum", heavy)
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5}, "eds": {"live_s": 2}}})
    t.join(120)
    r = store.read_json(f / "results.json")["studies"]["pt"]
    sp = r["spectra"][0]
    assert sp["pileup"]["tau_us"] == 2.6 and any(x["sum"] == "C K + C K" for x in sp["pileup"]["sums"])
    cc = next(x for x in sp["pileup"]["sums"] if x["sum"] == "C K + C K")
    if cc.get("share", 0) >= eds.PILEUP_SHARE_WARN:
        assert any("pile-up: about" in w for w in r["warnings"])


# ---- charged fields ----------------------------------------------------------------------------------------------

def test_a_field_that_charged_is_said_next_time(monkeypatch):
    real = fake.eds_spectrum

    def landing_low(comp, kv, live_s, *a, **k):
        return real(comp, min(kv, 1.2), live_s, *a, **k)
    monkeypatch.setattr(fake, "eds_spectrum", landing_low)
    f, t = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5}, "eds": {"live_s": 1, "spots": [[0, 0]]}}})
    t.join(120)
    assert store.read_json(f / "results.json")["studies"]["pt"]["spectra"][0].get("charging")
    monkeypatch.setattr(fake, "eds_spectrum", real)
    f2, t2 = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5}, "eds": {"live_s": 1}}})
    t2.join(120)
    w = store.read_json(f2 / "results.json")["studies"]["pt"].get("warnings", [])
    assert any("this field overlaps one where a spectrum charged" in x and f.name in x for x in w)
    # far away: nothing said
    fake.set_state(stage={"mode": "Rest", "x_m": 0.01, "y_m": 0.0})
    f3, t3 = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5}, "eds": {"live_s": 1}}})
    t3.join(120)
    w3 = store.read_json(f3 / "results.json")["studies"]["pt"].get("warnings", [])
    assert not any("overlaps one where a spectrum charged" in x for x in w3)
