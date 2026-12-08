"""2026.12.07.11, step 3 of the 7 Dec next steps: light-element quantification (planning.md).
- the absorption in the sample (Philibert-Duncumb-Heinrich) in eds.approx_composition, with a table of mass
  absorption coefficients taken from xraylib 4.3.0 (mac_table.json);
- an approximate composition in every spectrum's result (pile-up taken off);
- a light_elements calibration (Kapton, melamine): N and O detector efficiency against C, kept per kV;
- a peak no given element explains: its likely line said (the carbon films' 0.93 keV peak: Cu La)."""
import threading

import pytest

from phenom_translator import api, eds, fake, runner, store

IMG = {"acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100}}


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
    t.join(180)
    return f, store.read_json(f / "results.json")["studies"]


def _as(monkeypatch, comp):
    real = fake.eds_spectrum

    def spec(_comp, kv, live_s, *a, **k):
        return real(comp, kv, live_s, *a, **k)
    monkeypatch.setattr(fake, "eds_spectrum", spec)


# ---- the table and the absorption ------------------------------------------------------------------------------

def test_the_mac_table_gives_xraylibs_values():
    # xraylib 4.3.0 CS_Photo: C Ka, N Ka, O Ka in carbon (the 7 Dec report's numbers)
    assert eds.mac("C", 0.2774) == pytest.approx(2631, rel=0.015)
    assert eds.mac("C", 0.3924) == pytest.approx(24041, rel=0.015)
    assert eds.mac("C", 0.5249) == pytest.approx(11931, rel=0.015)
    assert eds.mac("Fe", 7.05) * 5 < eds.mac("Fe", 7.2)               # the Fe K edge (7.11 keV) is a jump
    assert eds.mac("H", 0.5) > 0 and eds.mac("Xx", 1.0) is None and eds.mac("C", 50.0) is None


def test_absorption_of_n_and_o_in_carbon_at_5kv():
    w = {"C": 0.88, "N": 0.085, "O": 0.035}
    f = {el: eds.absorption(el, "K", 5.0, w) for el in w}
    assert f["C"] == pytest.approx(0.81, abs=0.03) and f["N"] == pytest.approx(0.28, abs=0.03) \
        and f["O"] == pytest.approx(0.47, abs=0.03)
    assert eds.absorption("C", "K", 15.0, w) < f["C"]                 # deeper at 15 kV: more absorbed
    assert eds.absorption("W", "K", 15.0, w) == 1.0                   # not excited: nothing said


def test_a_spectrum_composition_is_the_7_dec_reports():
    # S1 right top place a, 2026-12-07 (5 kV, spot Point): the report's 88.1 / 8.5 / 3.4 wt % after pile-up
    fams = [{"element": "C", "family": "K", "detected": True, "cps": 2949.67},
            {"element": "N", "family": "K", "detected": True, "cps": 187.2},
            {"element": "O", "family": "K", "detected": True, "cps": 192.49}]
    c = eds.spectrum_composition(fams, 5.0, eds.pileup(fams, 8218))
    assert c["pileup_removed_cps"] == {"O": pytest.approx(22.6, abs=0.1)}
    assert c["wt"] == pytest.approx({"C": 88.1, "N": 8.45, "O": 3.45}, abs=0.1)
    assert c["at"]["N"] == pytest.approx(7.4, abs=0.1)
    raw, _ = eds.approx_composition({"C": 2949.67, "N": 187.2, "O": 192.49}, {"C": "K", "N": "K", "O": "K"}, 5.0,
                                    absorb=False)
    assert raw["N"] == pytest.approx(3.4, abs=0.1) and raw["O"] == pytest.approx(2.4, abs=0.1)   # the report's "uncorrected"


def test_efficiency_factors_scale_the_sensitivities():
    fams = {"C": "K", "N": "K", "O": "K"}
    net = {"C": 3000.0, "N": 180.0, "O": 170.0}
    a, _ = eds.approx_composition(net, fams, 5.0)
    b, _ = eds.approx_composition(net, fams, 5.0, efficiency={"N": 0.5})       # N seen half as well: twice as much
    assert b["N"] > 1.6 * a["N"] and b["O"] < a["O"]


# ---- the light_elements calibration ------------------------------------------------------------------------------

def test_light_efficiency_recovers_a_detector_that_sees_n_low():
    comp = eds.reference_wt("kapton")
    assert comp["N"] == pytest.approx(0.0733, abs=1e-3) and comp["O"] == pytest.approx(0.2092, abs=1e-3)
    seen = {"C": 1.0, "N": 0.6, "O": 0.9}
    net = {el: comp[el] * eds.sensitivity(el, "K", 5.0) * eds.absorption(el, "K", 5.0, comp) * seen[el]
           for el in ("C", "N", "O")}
    net = {el: v * 2000.0 / net["C"] for el, v in net.items()}           # 2 000 cps of C
    eff = eds.light_efficiency(net, 5.0, "kapton", live_s=30.0)
    assert eff["N"]["factor"] == pytest.approx(0.6, rel=1e-3) and eff["O"]["factor"] == pytest.approx(0.9, rel=1e-3)
    assert 0 < eff["N"]["rel_sigma"] < 0.05
    assert "O" not in eds.light_efficiency(net, 5.0, "melamine")               # melamine has no O


def test_a_kapton_calibration_is_kept_and_used(monkeypatch):
    _as(monkeypatch, {"C": 0.70, "N": 0.075, "O": 0.215})
    f, r = _run({"cal": {**IMG, "kind": "calibration", "setup": {"kv": 5, "spot": "Point"},
                         "calibration": {"target": "light_elements", "reference": "kapton"},
                         "eds": {"live_s": 4, "repeats": 2}}})
    c = r["cal"]
    assert c["ok"], c.get("error")
    assert set(c["efficiency"]) == {"N", "O"} and c["kept"].startswith("eds_light.json at 5.0 kV")
    # the reference, read with the factors, is what its formula says (C, N, O only)
    assert c["reads_wt"]["calibrated"] == pytest.approx(c["reads_wt"]["true"], abs=0.5)
    kept = store.read("eds_light.json")["5.0"]
    assert kept["N"]["reference"] == "kapton" and kept["N"]["request"] == f.name
    # a spectrum at 5 kV from then on: its approximate composition names the calibration
    _as(monkeypatch, {"C": 0.88, "N": 0.08, "O": 0.04})
    _, r2 = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5}, "eds": {"live_s": 2}}})
    ac = r2["pt"]["spectra"][0]["approx_composition"]
    assert "light_elements calibration" in ac["note"] and set(ac["wt"]) >= {"C", "N", "O"}


def test_light_elements_validation_and_question():
    v = api.validate({"no_ref": {**IMG, "kind": "calibration", "calibration": {"target": "light_elements"}},
                      "hot": {**IMG, "kind": "calibration", "setup": {"spot": "Map"},
                              "calibration": {"target": "light_elements", "reference": "melamine"},
                              "eds": {"live_s": 5}}})
    assert not v["no_ref"]["ok"] and "calibration.reference is required" in v["no_ref"]["errors"][0]
    assert v["hot"]["ok"] and any("piles C Ka up on O Ka" in w for w in v["hot"]["warnings"])
    assert not any("eds block ignored" in w for w in v["hot"]["warnings"])


# ---- a peak no given element explains ----------------------------------------------------------------------------

def test_an_unexplained_peak_says_what_it_may_be(monkeypatch):
    _as(monkeypatch, {"C": 0.88, "N": 0.08, "O": 0.03, "Cu": 0.01})
    _, r = _run({"pt": {**IMG, "kind": "eds_point", "setup": {"kv": 5},
                        "eds": {"live_s": 3, "elements": ["C", "N", "O"]}}})
    sp = r["pt"]["spectra"][0]
    assert any(u.get("maybe") == "Cu La" and u["kev"] == pytest.approx(0.93, abs=0.03) for u in sp["unexplained"])
    assert eds.suggest_line(930.0, 5.0, exclude=["C", "N", "O", "Si", "Na", "Mg"]) == "Cu La"
    assert eds.suggest_line(930.0, 0.9) is None                                  # Cu L not excited at 0.9 kV
