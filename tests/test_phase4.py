"""Phase 4 (EDS) on the fake XL. The fake sample: carbon tape (C, O, some Si), a copper grid, particles of iron oxide
(with 2 % Cr) or of nickel-phosphorus; its spectra come from fake.eds_spectrum (bremsstrahlung, K/L/M lines through
the detector's window, Si escape peaks, Poisson counts) on an axis reading 12 eV low, as the XL's did (Q18)."""
import math
import sys
import threading
import time

import numpy as np
import pytest

from phenom_translator import api, eds, fake, runner, store

IMG = {"acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)          # 0.5 s on the XL
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6)


def _run(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    return f, t, r


def _done(studies):
    f, t, r = _run(studies)
    t.join(120)
    return store.read_json(f / "results.json"), f


def _ids(comp, seed=1, live=4.0, kv=15.0):
    r = eds.analyse(fake.eds_spectrum(comp, kv, live, seed=seed))
    return [c["element"] for c in r["elements"]], r


# ---- the analysis ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,expect", [("background", {"C", "O", "Si"}), ("grid", {"Cu", "O"}),
                                         ("particle_fe", {"Fe", "O", "Cr"}), ("particle_nip", {"Ni", "P"})])
def test_the_fake_materials_are_identified(name, expect):
    for seed in (1, 2, 3):
        got, r = _ids(fake.MATERIALS[name], seed)
        assert set(got) >= expect - {"O"} and set(got) <= expect, (seed, got, r["peaks"])
        assert not [p for p in r["peaks"] if p["is"] == "unidentified"], r["peaks"]


def test_a_minor_element_shows_through_the_fit_residual():
    # steel: 2 % Mn sits between Cr Kb and Fe Ka; found in the residual of the Fe-Cr-Ni fit
    got, r = _ids({"Fe": 0.7, "Cr": 0.18, "Ni": 0.1, "Mn": 0.02})
    assert {"Fe", "Cr", "Ni"} <= set(got) <= {"Fe", "Cr", "Ni", "Mn"}


def test_an_l_line_is_not_taken_without_its_k_family():
    # Na Ka (1.041 keV) is within the tolerance of Zn La (1.012): Zn's K (8.64 keV, excited at 15 kV) is absent
    got, r = _ids({"Na": 0.4, "Cl": 0.6})
    assert set(got) == {"Na", "Cl"} and any("not Zn La" in n for n in r["notes"]), r["notes"]


def test_overlapping_s_mo_pb_is_reported_as_ambiguous_or_split():
    # S Ka 2.308, Mo La 2.293, Pb Ma 2.346 keV: one peak; Pb's L lines at 10.55/12.61 keV say Pb is there
    got, r = _ids({"S": 0.2, "Mo": 0.2, "Pb": 0.2, "C": 0.4})
    assert "Pb" in got
    s_or_mo = [c for c in r["elements"] if c["element"] in ("S", "Mo")]
    assert s_or_mo and (s_or_mo[0]["alternatives"] or len(s_or_mo) == 2)


def test_no_elements_from_noise_alone():
    # bremsstrahlung only (a light, line-free matrix is not possible: B's line is below 200 eV, outside the search)
    sp = fake.eds_spectrum({"B": 1.0}, 15.0, 4.0, seed=4)
    r = eds.analyse(sp)
    assert [c["element"] for c in r["elements"]] == [], r["peaks"]


def test_net_counts_follow_the_counting_time():
    a = eds.analyse(fake.eds_spectrum({"Cu": 0.5, "C": 0.5}, 15, 8.0, seed=5))
    b = eds.analyse(fake.eds_spectrum({"Cu": 0.5, "C": 0.5}, 15, 2.0, seed=6))
    fa = next(f for f in a["families"] if f["element"] == "Cu" and f["family"] == "K")
    fb = next(f for f in b["families"] if f["element"] == "Cu" and f["family"] == "K")
    assert 3.6 < fa["net"] / fb["net"] < 4.4 and abs(fa["cps"] / fb["cps"] - 1) < 0.1      # per live second alike
    assert fa["detected"] and fa["sigma"] < 0.05 * fa["net"] and fb["sigma"] > fa["sigma"] / 4


def test_the_energy_axis_is_calibrated_from_known_lines():
    sp = fake.eds_spectrum({"Cu": 0.5, "Al": 0.3, "C": 0.2}, 15, 8.0, seed=3)
    c = eds.calibrate(sp, ["Cu", "Al", "C"])
    assert c["ok"] and c["rms_ev"] < 4.0
    # the axis reads 12 eV low: corrected, Cu Ka and Al Ka land on the table within 4 eV
    for axis_true in ((8048.0 - 12.0, 8048.0), (1487.0 - 12.0, 1487.0)):
        assert abs(c["offset_ev"] + c["gain"] * axis_true[0] - axis_true[1]) < 4.0, c
    r = eds.analyse(sp, corr=c)
    cu = next(p for p in r["peaks"] if p["is"] == "Cu Ka")
    assert abs(cu["energy_ev"] - 8041.3) < 5.0      # Ka1 with Ka2: the blend's centre


def test_calibration_leaves_out_crowded_lines():
    sp = fake.eds_spectrum({"Ni": 0.3, "Cu": 0.3, "C": 0.4}, 15, 8.0, seed=2)
    c = eds.calibrate(sp, ["Ni", "Cu", "C"])
    assert {s["line"] for s in c["skipped"] if s["element"] in ("Ni", "Cu")} >= {"La"}
    assert all(abs(p["residual_ev"]) < 6 for p in c["lines"] if p["used"])


def test_msa_round_trip(tmp_path):
    sp = fake.eds_spectrum(fake.MATERIALS["grid"], 15, 2.0, seed=1)
    p = eds.write_msa(tmp_path / "a.msa", dict(sp, time_s=0))
    b = eds.read_msa(p)
    assert np.allclose(b["counts"], sp["counts"]) and b["kv"] == 15.0 and b["live_s"] == pytest.approx(2.0)
    assert b["offset_ev"] == pytest.approx(sp["offset_ev"], abs=1e-3)
    assert b["ev_per_ch"] == pytest.approx(sp["ev_per_ch"], abs=1e-4)
    text = p.read_text()
    assert text.startswith("#FORMAT      : EMSA/MAS Spectral Data File") and "#ELEVANGLE-dg: 28.5" in text


def test_the_spectrum_plot_is_an_image():
    sp = fake.eds_spectrum(fake.MATERIALS["particle_nip"], 15, 2.0, seed=1)
    img = eds.plot(sp, eds.analyse(sp), title="Ni-P")
    assert img.shape == (520, 1200, 3) and img.dtype == np.uint8 and (img < 200).any()


# ---- the studies ----------------------------------------------------------------------------------------------------

def _spot_material(x, y):
    s = fake.state()
    st, hfw = s["stage"], s["hfw_m"]
    return fake.material_at(st["x_m"] + x * hfw, st["y_m"] - y * hfw)


def test_spot_spectra_see_the_material_under_each_spot():
    # spots placed where the fake sample has each material
    fake.set_state(hfw_m=100e-6)
    want = {}
    for x in np.linspace(-0.45, 0.45, 31):
        for y in np.linspace(-0.27, 0.27, 19):         # inside the live view's 16:9 frame
            m = _spot_material(x, y)
            if m not in want:
                want[m] = [round(float(x), 4), round(float(y), 4)]
    spots = list(want.values())
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 2, "repeats": 2, "spots": spots}}})
    s = res["studies"]["pt"]
    assert s["ok"], s
    main = {"background": "C", "grid": "Cu", "particle_fe": "Fe", "particle_nip": "Ni"}
    for (m, at), sp in zip(want.items(), s["spectra"]):
        assert sp["at"] == at and sp["elements"][0] == main[m], (m, sp["elements"])
        assert (f / sp["files"]["msa"]).exists() and (f / sp["files"]["png"]).exists()
        assert sp["stability"]["spread_cps"] < 5 * sp["stability"]["poisson_cps"]
    assert (f / s["files"]["spots"]).exists()
    # the live view as found: scan mode, centre and size back at the end
    vm = fake.state()["viewing_mode"]
    assert vm["scan_mode"] == "Imaging" and vm["center"] == [0.0, 0.0] and vm["size_px"] == [960, 540]
    assert "scan" in res["restored"]


def test_a_field_spectrum_holds_everything_in_the_field():
    res, f = _done({"fd": {**IMG, "kind": "eds_point", "eds": {"live_s": 4}}})
    els = set(res["studies"]["fd"]["spectra"][0]["elements"])
    assert {"C", "Cu", "O"} <= els and ({"Fe", "Ni"} & els)
    assert fake.state()["spots"] if "spots" in fake.state() else True


def test_a_grid_maps_the_elements_where_the_sample_has_them():
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [12, 12]}}})
    g = res["studies"]["gr"]
    assert g["ok"] and {"C", "Cu"} <= set(g["elements"]), g
    m = store.read_json(f / g["files"]["maps_json"])
    xs, ys = m["spots_x"], m["spots_y"]
    truth = np.array([[_spot_material(x, y) == "grid" for x in xs] for y in ys], dtype=float)
    cu = np.array(m["maps"]["Cu"])
    assert truth.sum() > 0
    assert np.corrcoef(truth.ravel(), cu.ravel())[0, 1] > 0.9
    assert (f / g["files"]["maps_png"]).exists() and (f / g["files"]["sum_msa"]).exists()
    assert np.load(f / g["files"]["maps_npy"]).shape == (len(m["elements"]), 12, 12)


def test_particles_get_a_spectrum_each():
    res, f = _done({"pa": {**IMG, "kind": "particles", "acquire": {"size_px": [512, 512], "frames": 2,
                                                                     "hfw_um": 100},
                           "eds": {"live_s": 1, "max_spots": 6}}})
    p = res["studies"]["pa"]
    # max_spots spectra from the particles inside the live frame, the largest first (L5 at the XL: the ones outside
    # it counted, 6 spectra for 10 asked)
    inside = p["stats"]["count"] - p["eds"]["outside_frame"]
    assert p["ok"] and p["eds"]["spectra"] == min(6, inside) and p["eds"]["spectra"] >= 1
    for q in p["largest"]:
        if (q.get("eds") or {}).get("elements"):
            assert q["eds"]["elements"][0] in ("Fe", "Ni"), q["eds"]
            assert q["eds"]["where"] == "deepest inside"
    csv = (f / p["files"]["csv"]).read_text().splitlines()
    assert csv[0].endswith(",elements") and (" Ni" in csv[1] or "Fe" in csv[1] or "Ni" in csv[1])


def test_an_energy_calibration_is_kept_and_used():
    cal = {"kind": "calibration", **IMG, "calibration": {"target": "eds_energy", "elements": ["C", "O", "Cu"]},
           "eds": {"live_s": 4, "repeats": 2, "spots": [[-0.093, 0.0]]}}
    # a spot on a grid bar would be best; the field holds the grid and the tape either way
    cal["eds"].pop("spots")
    res, f = _done({"1_cal": cal, "2_pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 2}}})
    c = res["studies"]["1_cal"]
    assert c["ok"] and abs(c["calibration"]["offset_ev"] + c["calibration"]["gain"] * 8036 - 8048) < 8, c
    assert "kept" in c and store.read(runner.Run.CALIBRATION)["15.0"]["offset_ev"] == c["calibration"]["offset_ev"]
    assert {t["line"] for t in c["line_table"]} >= {"Cu Ka", "C Ka"} and all(t["diff_ev"] == 0 for t in c["line_table"])
    assert res["studies"]["2_pt"]["spectra"][0]["axis"] == {"calibration": {
        "offset_ev": c["calibration"]["offset_ev"], "gain": c["calibration"]["gain"]}}


def test_a_spectrum_that_adds_to_the_last_is_refused():
    fake.set_state(eds_no_clear=True)
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "repeats": 3}}})
    s = res["studies"]["pt"]
    assert not s["ok"] and "added to an earlier one" in s["error"]


def _refused(studies):
    f, t, r = _run(studies)
    t.join(60)
    return store.read_json(f / "state.json")


def test_a_busy_detector_is_refused_before_anything():
    # refused before the question (L7 at the XL, 2026-12-02: asked first, then refused on the Yes)
    fake.set_state(spectrometer={"temperature_k": 234.7, "acquiring": True})
    st = _refused({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    assert st["state"] == "refused" and "counting for someone else" in st["message"] and not st.get("question")
    # the Phenom UI's EDS holding the detector: PyPhenom's 'Access denied ...', said plainly
    fake.set_state(eds_busy=True, spectrometer={"temperature_k": 234.7, "acquiring": False}, spectra=0)
    st = _refused({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    assert st["state"] == "refused" and "in use by another application" in st["message"]
    assert not fake.FakeAdapter().s.get("spectra")


def test_a_warm_detector_is_refused():
    fake.set_state(spectrometer={"temperature_k": 290.0, "acquiring": False})
    st = _refused({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    assert st["state"] == "refused" and "not cold yet" in st["message"]


def test_a_spectrum_said_done_early_is_read_again_until_its_time_is_in():
    # L2, L6 at the XL (2026-12-02): spectra read at 3.4 and 4.2 s live of 4 and 5 asked, real = live
    fake.set_state(eds_early_done=0.7, eds_time_scale=0.2)
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2], [0.2, 0.1]]}}})
    for sp in res["studies"]["pt"]["spectra"]:
        assert sp["live_s"] >= 0.97 and sp["real_s"] > sp["live_s"] and sp.get("read_again", 0) >= 1, sp
        assert not sp.get("short")


def test_stop_during_a_spectrum_waits_for_it_and_keeps_the_spots_done():
    fake.set_state(eds_time_scale=1.0)              # 1 s live: ~1.06 s here, as on the XL
    spots = [[0.0, 0.0], [0.1, 0.1], [0.2, 0.2], [-0.2, 0.1]]
    f, t, r = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": spots}}})
    end = time.time() + 30
    while not (r._counting and len(r._partial.get("points") or []) >= 1) and time.time() < end:
        time.sleep(0.005)
    time.sleep(0.2)                                 # inside the second spectrum
    api.cancel(f.name)
    t.join(30)
    res = store.read_json(f / "results.json")
    assert res.get("stopped_during", "").startswith("an EDS spectrum")
    s = res["studies"]["pt"]
    assert s.get("stopped") and 1 <= len(s.get("points") or []) < len(spots), s
    assert fake.state()["viewing_mode"]["scan_mode"] == "Imaging"


def test_the_question_names_the_spots_and_the_grid(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f, t, r = _run({"1_pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 2, "repeats": 3,
                                                                  "spots": [[0, 0], [0.1, 0.1]]}},
                    "2_gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [8, 6]}}})
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "EDS spectra at 2 spot(s) in it (3 x 2 s live each" in q and "a 8 x 6 grid of EDS spot spectra" in q
    api.confirm(f.name, "no")
    t.join(10)


def test_eds_kinds_validate_with_estimates():
    v = api.validate({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 2, "spots": [[0, 0], [0.2, 0.1]]}},
                      "gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [32, 32]}},
                      "bad": {**IMG, "kind": "eds_point", "eds": {"spots": [[0.7, 0]]}}})
    assert v["pt"]["ok"] and v["gr"]["ok"] and not v["bad"]["ok"]
    assert 18 < v["gr"]["estimate"]["minutes"] < 25            # 0.66-0.70 s per point (Q17) + the 0.5 s settle (L2)
    assert any("outside the field" in e for e in v["bad"]["errors"])


def test_tungsten_minor_lines_are_not_other_elements():
    # L0 at the XL (2026-12-02): W M-zeta (1.38 keV) was named Se L and W L-beta2 (9.96 keV) Ge K; and a large
    # peak's misfit shoulder must not become an element (Si beside W M)
    for seed in (1, 2, 3, 4, 5):
        got, r = _ids({"W": 0.6, "C": 0.35, "O": 0.05}, seed=seed)
        assert {"W", "C"} <= set(got) <= {"W", "C", "O"}, (seed, got)
        named = {p["is"] for p in r["peaks"]}
        assert not {"Se La", "Ge Ka"} & named
    lw = {n: e for d in eds.lines_for("W").values() for n, e, _ in d["lines"]}
    assert lw["Mz"] == 1384 and lw["Lb2"] == 9962 and lw["Lg1"] == 11286


def test_a_known_line_stronger_than_its_weight_is_not_another_element():
    # L0 at the XL, 2026.12.02.11: W M-zeta (1.38 keV) stronger than the table's weight; the residual named Se L
    sp = fake.eds_spectrum({"W": 0.6, "C": 0.35, "O": 0.05}, 15, 4.0, seed=1)
    e = eds.energies(sp)
    s = float(eds.fwhm(1384, sp["mn_fwhm_ev"])) / 2.3548
    sp["counts"] = sp["counts"] + np.random.default_rng(1).poisson(
        600 * np.exp(-0.5 * ((e - (1384 - 12)) / s) ** 2) * sp["ev_per_ch"] / (s * math.sqrt(2 * math.pi)))
    r = eds.analyse(sp)
    assert "Se" not in [c["element"] for c in r["elements"]]
    assert any(p["is"] == "W Mz" for p in r["peaks"])


def test_each_spot_records_the_beam_read_back():
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]]}}})
    b = res["studies"]["pt"]["spectra"][0]["beam"]
    # parked as the Phenom UI parks it (2026-12-02: Spot, scale 0, 128 x 128, 1 frame), placed in the live frame
    assert b["scan_mode"] == "Spot" and b["center"] == [0.1, -0.2] and b["size_px"] == [128, 128]
    assert b["scale"] == 0.0 and b["frames"] == 1 and b["frame_px"] == [960, 540]
    assert b["waited_s"] >= runner.Run.EDS_SETTLE_S
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]],
                                                               "spot_frame": "image"}}})
    b = res["studies"]["pt"]["spectra"][0]["beam"]
    assert b["frame_px"] == [512, 512] and b["size_px"] == [128, 128]


def test_a_spot_that_keeps_the_scan_scale_is_refused():
    # L2 at the XL (2026-12-02, 2026.12.02.13-.17): Spot with scale 1.0 read back Spot, yet gave the field's
    # spectrum on carbon and on tungsten alike
    fake.set_state(spot_keeps_scale=True)
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]]}}})
    s = res["studies"]["pt"]
    assert not s["ok"] and "Spot reads back with scale 1.0" in s["error"]


def test_the_scan_comes_back_as_it_was_after_the_spots():
    fake.set_state(viewing_mode={"scan_mode": "Imaging", "size_px": [1440, 810], "center": [0.0, 0.0],
                                 "scale": 1.0, "frames": 16, "detector": "All"})
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2], [0.2, 0.1]]}}})
    assert res["studies"]["pt"]["ok"]
    assert all(sp["beam"]["frame_px"] == [1440, 810] for sp in res["studies"]["pt"]["spectra"])
    vm = fake.FakeAdapter().viewing_mode()
    assert vm["scan_mode"] == "Imaging" and vm["size_px"] == [1440, 810] and vm["scale"] == 1.0
    assert vm["frames"] == 16


def test_a_spot_outside_the_live_frame_is_refused_clearly():
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.0, 0.4]]}}})
    assert "outside the scanned frame (960 x 540" in res["studies"]["pt"]["error"]


def test_a_beam_that_does_not_park_is_refused():
    # L2 at the XL (2026-12-02): spot spectra alike on a crystal and on carbon; if the scan mode does not read Spot,
    # no spectrum is taken as a spot's
    fake.set_state(spot_ignored=True)
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]]}}})
    s = res["studies"]["pt"]
    assert not s["ok"] and "the beam is not parked: the scan mode reads Imaging" in s["error"]


def test_a_yes_read_while_still_being_written_is_not_a_no(monkeypatch):
    # L2 at the XL: answer.json read empty for a moment (Windows) ended the request as 'answered No (None)'. From
    # 2026.12.10.4 labt's goahead reads it (lab_translator.store): an empty read is read again, never a No
    from lab_translator import store as labt_store
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    real = labt_store.read_json
    calls = {"n": 0}

    def flaky(p):
        if str(p).endswith("answer.json"):
            calls["n"] += 1
            if calls["n"] <= 3:
                return {}
        return real(p)
    monkeypatch.setattr(labt_store, "read_json", flaky)
    f, t, r = _run({"pt": {**IMG, "kind": "image"}})
    end = time.time() + 10
    while real(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    api.confirm(f.name, "yes")
    t.join(30)
    res = real(f / "results.json")
    assert calls["n"] > 3 and res["confirmations"][-1]["answer"] == "yes" and res["studies"]["pt"]["ok"]


def test_spots_beyond_the_live_frame_are_refused_at_validation():
    v = api.validate({"a": {**IMG, "kind": "eds_point", "eds": {"spots": [[0.0, 0.35]]}},
                      "b": {**IMG, "kind": "eds_point", "eds": {"spots": [[0.0, 0.35]], "spot_frame": "image"}}})
    assert not v["a"]["ok"] and any("|y| <= 0.281" in e for e in v["a"]["errors"]) and v["b"]["ok"]


def test_the_beam_is_unparked_right_after_each_spot():
    # L2 at the XL: a runner that died with the beam parked left the Phenom locked in 'analysis mode'
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2], [0.2, 0.1]]}}})
    assert all(sp["beam"]["after"]["scan_mode"] == "Imaging" for sp in res["studies"]["pt"]["spectra"])


@pytest.mark.parametrize("method", ["phenom", "sync", "detector"])
def test_each_counting_method_gives_a_spectrum(method):
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]],
                                                               "method": method}}})
    sp = res["studies"]["pt"]["spectra"][0]
    assert res["studies"]["pt"]["ok"] and sp["method"] == method and sp["counts"] > 1000


def test_spot_titles_and_times_read_right():
    # L2 (2026-12-02): the plot titles showed '?' for the spot's brackets; the real time beside the live time
    from phenom_translator import render
    f = render.font(2)
    notdef = f.getmask("\ue000")          # the font's missing-glyph box (it has ink too: 2026.12.08.8 passed on it)
    assert all(f.getmask(ch).getbbox() and bytes(f.getmask(ch)) != bytes(notdef)
               for ch in "l2_spots spot 2 [-0.339, -0.051] 15 kV µm" if ch != " ")    # every character has a glyph
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]]}}})
    sp = res["studies"]["pt"]["spectra"][0]
    assert sp["real_s"] >= sp["live_s"] > 0


def test_a_w_crystal_is_not_given_s_or_sb():
    # L2 at the XL (2026.12.02.20): a spot on a W crystal (W M 32,900 cps, 28 % dead time) was given S (112 cps,
    # W M2-N4 at 2.28 keV) and Sb (135 cps, the pile-up of W Ma + W Mb at 3.61 keV)
    for seed in (1, 2, 3):
        sp = fake.eds_spectrum({"W": 0.95, "O": 0.05}, 15, 4.0, seed=seed, rate_cps=230000.0)  # W M ~130 k counts, as at the XL
        e = eds.energies(sp)
        wm = float(sp["counts"][(e > 1650) & (e < 1900)].sum())
        rng = np.random.default_rng(seed)
        for at, share, width in ((2281, 0.008, 1.0), (3610, 0.01, 1.3)):
            s = width * float(eds.fwhm(at, sp["mn_fwhm_ev"])) / 2.3548
            sp["counts"] = sp["counts"] + rng.poisson(share * wm * np.exp(-0.5 * ((e - (at - 12)) / s) ** 2)
                                                      * sp["ev_per_ch"] / (s * math.sqrt(2 * math.pi)))
        r = eds.analyse(sp)
        got = {c["element"] for c in r["elements"]}
        # before 2026.12.02.21: Sb (the pile-up) and Tl or Mo (M2-N4) on this fake, S and Sb at the XL
        assert got == {"W", "O"}, (seed, got)
        # a peak found at 2.28 keV is W's own
        assert all(p["is"] == "W M2N4" for p in r["peaks"] if abs(p["energy_ev"] - 2275) < 40), (seed, r["peaks"])


def test_the_energy_calibration_uses_every_resolved_line():
    # L1 at the XL (2026.12.02.21, W on carbon): W La and O Ka only (two points: rms 0.0 means nothing), while W Lb,
    # Lb2 and Lg1 stood clear up to 11.3 keV
    sp = fake.eds_spectrum({"W": 0.6, "C": 0.35, "O": 0.05}, 15, 30.0, seed=2, rate_cps=19000.0)
    cal = eds.calibrate(sp, ["W", "C", "O"])
    used = {p["element"] + " " + p["line"] for p in cal["lines"] if p["used"]}
    assert {"W La", "W Lb", "W Lg1"} <= used and len(used) >= 4, used
    assert abs(cal["offset_ev"] - 12.0) < 3 and abs(cal["gain"] - 1.0) < 0.001 and cal["rms_ev"] < 5, cal


def test_the_line_table_asks_pyphenom_by_its_own_line_names():
    # L1: phnt asked LineEnergy for 'Ka', 'La', 'Ma'; PyPhenom names them Ka1, La1, Ma1: the table came back empty
    from phenom_translator.adapter import PYPHENOM_LINE
    assert PYPHENOM_LINE["La"] == "La1" and PYPHENOM_LINE["Ma"] == "Ma1" and "M2N4" not in PYPHENOM_LINE
    res, f = _done({"cal": {**IMG, "kind": "calibration", "calibration": {"target": "eds_energy",
                                                                          "elements": ["W", "C", "O"]},
                            "eds": {"live_s": 2}}})
    names = {r["line"] for r in res["studies"]["cal"]["line_table"]}
    assert {"W La", "W Lb", "W Ma", "C Ka", "O Ka"} <= names and "W M2N4" not in names


def test_stop_records_when_and_where_it_took_effect():
    # L6 at the XL (2026-12-02): STOP sent during the third spectrum, a fourth taken, and nothing said when STOP came
    fake.set_state(eds_time_scale=0.5)
    f, t, r = _run({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2], [0.2, 0.1],
                                                                                        [0.0, 0.0], [-0.1, 0.1]]}}})
    end = time.time() + 30
    while (store.read_json(f / "state.json").get("point") or 0) < 2 and time.time() < end:
        time.sleep(0.05)
    api.cancel(f.name)
    t.join(60)
    res = store.read_json(f / "results.json")
    st = res["stop"]
    assert st["point"] == 2 and st["after_sent_s"] < 1.0, st
    assert res["studies"]["pt"]["points_done"] == 2
    assert api.study_status(f.name)["stop"]["point"] == 2        # shown by study_status too (.23 kept it in the file only)


def test_weak_w_m_on_carbon_is_w_not_sr():
    # L6 at the XL (2026-12-02): spots with a little W (W M ~90 cps, no W L) were given Sr: W Ma with Mb reads
    # ~1.80 keV, nearer Sr La (1.806) than W Ma (1.775)
    for seed in (1, 2, 3, 4):
        sp = fake.eds_spectrum({"C": 0.9, "O": 0.07, "W": 0.03}, 15, 4.0, seed=seed, rate_cps=3000.0)
        r = eds.analyse(sp)
        got = {c["element"] for c in r["elements"]}
        assert "Sr" not in got and "Rb" not in got, (seed, got)


def test_w_mz_off_its_table_place_is_not_se():
    # L6 at the XL (2026-12-02, with an energy calibration in use): W Mz named Se L (65 cps)
    sp = fake.eds_spectrum({"W": 0.6, "C": 0.35, "O": 0.05}, 15, 5.0, seed=1, rate_cps=20000.0)
    e = eds.energies(sp)
    s = float(eds.fwhm(1384, sp["mn_fwhm_ev"])) / 2.3548
    sp["counts"] = sp["counts"] + np.random.default_rng(1).poisson(
        500 * np.exp(-0.5 * ((e - (1350 - 12)) / s) ** 2) * sp["ev_per_ch"] / (s * math.sqrt(2 * math.pi)))
    got = {c["element"] for c in eds.analyse(sp)["elements"]}
    assert "Se" not in got and "W" in got, got


def test_the_calibration_leaves_out_a_line_on_a_stronger_ones_tail():
    # L1 at the XL (2026.12.02.22): W Lb2, 1.8 FWHM from W Lb, read 11.6 eV off (rms 5.67 eV)
    sp = fake.eds_spectrum({"W": 0.6, "C": 0.35, "O": 0.05}, 15, 30.0, seed=2, rate_cps=19000.0)
    cal = eds.calibrate(sp, ["W", "C", "O"])
    used = {p["element"] + " " + p["line"] for p in cal["lines"] if p["used"]}
    assert "W Lb2" not in used and {"W La", "W Lb", "W Lg1"} <= used, used
    assert any(k["line"] == "Lb2" for k in cal["skipped"]) and cal["rms_ev"] < 5
    la = {n: e for n, e, _ in eds.lines_for("W")["L"]["lines"]}
    assert abs(la["La2"] - 8335.2) < 1


def test_a_spectrum_that_ended_short_is_not_read_for_long():
    # L6 at the XL (2026.12.02.23): a carbon spot ended at 4.202 s live of 5 (real = live); 110 reads over 22 s
    fake.set_state(eds_ends_short=0.84)
    t0 = time.time()
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.1, -0.2]]}}})
    sp = res["studies"]["pt"]["spectra"][0]
    assert sp.get("short") and sp.get("read_again", 0) <= 6 and time.time() - t0 < 20, sp


def _label_slow(mask) -> tuple[np.ndarray, int]:
    """The label spreading used before 2026.12.02.24 (kept in tests to verify analysis.label)."""
    mask = np.asarray(mask, dtype=bool)
    h, w = mask.shape
    big = h * w + 1
    lab = np.where(mask, np.arange(1, h * w + 1).reshape(h, w), 0)
    for _ in range(10000):
        m = np.where(mask, lab, big)
        n = m.copy()
        n[1:, :] = np.minimum(n[1:, :], m[:-1, :])
        n[:-1, :] = np.minimum(n[:-1, :], m[1:, :])
        n[:, 1:] = np.minimum(n[:, 1:], m[:, :-1])
        n[:, :-1] = np.minimum(n[:, :-1], m[:, 1:])
        n = np.where(mask, n, 0)
        flat = n.ravel()
        sel = flat > 0
        for _j in range(4):
            flat[sel] = flat[flat[sel] - 1]
        n = flat.reshape(h, w)
        if np.array_equal(n, lab):
            break
        lab = n
    uniq, inv = np.unique(lab, return_inverse=True)
    out = inv.reshape(h, w)
    if uniq[0] != 0:
        out = out + 1
    return out, int(len(uniq) - (1 if uniq[0] == 0 else 0))


def test_label_is_fast_and_gives_the_same_labels():
    # L5 at the XL (2026-12-02): the old label spreading took many minutes on a dense powder's 2048 px image
    from phenom_translator import analysis as A
    rng = np.random.default_rng(3)
    for k in range(30):
        m = rng.random((rng.integers(1, 50), rng.integers(1, 50))) < rng.uniform(0.1, 0.9)
        a, na = A.label(m)
        b, nb = _label_slow(m)
        assert na == nb and np.array_equal(a, b), k
    n = 2048
    yy, xx = np.mgrid[0:n, 0:n]
    img = np.zeros((n, n), bool)
    for _ in range(600):
        cx, cy, r = rng.integers(0, n), rng.integers(0, n), rng.integers(8, 60)
        img |= (xx - cx) ** 2 + (yy - cy) ** 2 < r * r
    t0 = time.time()
    A.label(~img)
    A.label(img)
    assert time.time() - t0 < 5.0


def test_no_peak_is_sought_near_the_beam_energy():
    # L4 at the XL (2026-12-02): 'unidentified 14.0 keV' at 15 kV, a bump of the background's fit
    sp = fake.eds_spectrum({"W": 0.6, "C": 0.35, "O": 0.05}, 15, 30.0, seed=2, rate_cps=19000.0)
    assert all(p["energy_ev"] <= 13500 for p in eds.peaks(sp))


def test_a_cluster_is_aimed_at_its_material_not_its_centroid():
    # L5 at the XL (2026-12-02): a W cluster of aspect 1.8 gave C and O at its centroid
    from phenom_translator import analysis as A
    m = np.zeros((60, 60), bool)
    m[5:55, 5:15] = True          # an L: its centroid lies outside it
    m[45:55, 5:55] = True
    ys, xs = np.nonzero(m)
    cx, cy = xs.mean(), ys.mean()
    assert not m[int(round(cy)), int(round(cx))]
    x, y = A._inside_point(m, cx, cy)
    assert m[y, x] and 4 <= min(x - 5, 14 - x, y - 5, 54 - y) or (m[y, x] and 45 <= y <= 54)
    img = np.where(m, 200.0, 40.0)
    big = np.full((200, 200), 40.0)
    big[70:130, 70:130] = img
    r = A.particles(big, 0.1, min_diameter_um=1.0)
    q = r["particles"][0]
    assert big[int(q["spot_y_px"]), int(q["spot_x_px"])] > 100


def test_an_eds_grid_draws_its_element_maps_in_colour_over_its_image():
    # phase 7, step 1 (Nicola, 2026-12-04): Okabe-Ito colours, cells as blocks, a dominant-element picture too
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [12, 12]}}})
    g = res["studies"]["gr"]
    ov = g["overlay"]
    assert ov["elements"] and len(ov["elements"]) <= 4 and ov["cells"] == "blocks"
    assert "Cu" in ov["elements"], ov                       # the fake's copper grid
    for k in ("overlay", "overlay_dominant", "overlay_json"):
        assert (f / g["files"][k]).exists()
    assert all((f / x).exists() for x in g["files"]["overlay_elements"])
    js = store.read_json(f / g["files"]["overlay_json"])
    from phenom_translator import overlay
    table = overlay.element_colors()           # each element its own colour (2026.12.05.5), collisions aside
    assert js["palette"] == "Okabe-Ito" and js["colors"][ov["elements"][0]] == list(table[ov["elements"][0]])


def test_the_overlay_colours_only_the_cells_where_the_element_is():
    from phenom_translator import overlay
    base = np.full((200, 200), 128, np.uint8)
    xs = [-0.25, 0.25]
    ys = [-0.25, 0.25]
    fe = np.array([[100.0, 0.0], [0.0, 0.0]])          # Fe at the top-left spot only
    ni = np.array([[0.0, 0.0], [0.0, 80.0]])           # Ni at the bottom-right
    img, info = overlay.compose(base, {"Fe": fe, "Ni": ni}, xs, ys, 1.0, 1.0)
    assert info["elements"] == ["Fe", "Ni"]
    tl, br, tr = img[50, 50].astype(int), img[150, 150].astype(int), img[50, 150].astype(int)
    assert tl[2] > tl[0] + 40                           # blue over the grey where Fe is
    assert br[0] > br[2] + 40                           # orange where Ni is
    assert abs(tr[0] - 128) <= 1 and abs(tr[2] - 128) <= 1     # grey where neither is
    dom, _ = overlay.compose(base, {"Fe": fe, "Ni": ni}, xs, ys, 1.0, 1.0, mode="dominant")
    assert dom[50, 50, 2] > dom[50, 50, 0] and dom[150, 150, 0] > dom[150, 150, 2]
    sm, info_s = overlay.compose(base, {"Fe": fe}, xs, ys, 1.0, 1.0, smooth=True)
    assert info_s["cells"].startswith("smoothed") and sm[100, 100, 2] != sm[100, 100, 0]   # blended between spots
    leg = overlay.legend(img, info, "gr", 3.0)
    assert leg.shape[0] > img.shape[0] and leg.shape[1] == img.shape[1]


def test_a_trace_element_scattered_by_the_fit_is_not_chosen_for_colour():
    # O1 at the XL (2026-12-04): Pb and Cr at ~0.2 % of the W crystals' counts came first by their change
    from phenom_translator import overlay
    rng = np.random.default_rng(3)
    w = np.zeros((8, 8))
    w[2:5, 2:5] = 20000.0
    c = np.full((8, 8), 9000.0)
    c[2:5, 2:5] = 500.0
    o = c * 0.1
    pb = np.where(rng.random((8, 8)) > 0.9, 190.0, 0.0)          # sparse, weak: a big change, few counts
    assert overlay.choose({"W": w, "C": c, "O": o, "Pb": pb}) == ["W", "C", "O"]
    assert overlay.choose({"W": w, "Pb": pb}, given=["Pb"]) == ["Pb"]       # asked for: drawn


def test_an_eds_grid_writes_a_3d_page_with_its_elements_as_layers():
    # phase 7, step 2: the same elements and colours as the overlay, a checkbox each, packed in one RGBA texture
    import base64
    import json
    import re
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [12, 12]}}})
    g = res["studies"]["gr"]
    html = (f / g["files"]["html"]).read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const C=(\{.*?\}), TEX=", html).group(1))
    lay = cfg["layers"]
    assert lay["names"] == g["overlay"]["elements"] and lay["nx"] == 12 and lay["ny"] == 12 and lay["nearest"]
    assert [list(c) for c in lay["colors"][:len(lay["names"])]] == [g["overlay"]["colors"][n] for n in lay["names"]]
    lb = re.search(r'LB="([^"]*)"', html).group(1)
    assert len(base64.b64decode(lb)) == 12 * 12 * 4
    assert html.count('data-l="') == len(lay["names"]) and 'id="op"' in html and "no matrix correction" in html
    assert "http://" not in html and "https://" not in html            # one file, nothing from the network
    # O2 (2026-12-04): opens with each cell in its strongest element's colour, as in the legend; mixing and
    # smoothing are buttons; the mixed opacity is the 2D picture's min(opacity, sum), not opacity squared
    assert 'id="lmix" aria-pressed="false"' in html and 'id="lsm" aria-pressed="false"' in html
    assert "__DMIN__" not in html and "if(a>=0.150)base=mix(base,cc,op)" in html
    assert "texture2D(e,q)*on;" in html and "*on*op" not in html


def test_a_relief_page_without_layers_is_as_before():
    from phenom_translator import relief
    z = np.random.default_rng(0).random((20, 20))
    html = relief.page(z, z, [100.0, 100.0], "t", "brightness")
    assert '"layers"' not in html and 'data-l="' not in html and 'LB=""' in html


def test_an_eds_grid_with_topography_takes_its_heights_from_the_bsd_slopes():
    # phase 7, step 3: two images more at the field (EastWest, NorthSouth), the page's heights from them
    from phenom_translator import format as fmt, plan
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5},
                           "eds_grid": {"grid": [8, 8], "relief": "topography"}}})
    g = res["studies"]["gr"]
    assert g["relief"]["source"] == "topography" and set(g["relief"]["likeness_to_normal"]) == {"EastWest", "NorthSouth"}
    assert (f / g["files"]["eastwest_png"]).exists() and (f / g["files"]["northsouth_png"]).exists()
    assert "NorthSouth and EastWest" in (f / g["files"]["html"]).read_text(encoding="utf-8")
    s = {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [8, 8], "relief": "topography"}}
    from phenom_translator import profile
    assert "relief" in plan.estimate("eds_grid", s, profile.load())["parts_s"]


def test_the_question_says_the_topography_images(monkeypatch):
    # O3 at the XL (2026-12-04): the question left out the two images taken after the grid
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    f, t, r = _run({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5},
                           "eds_grid": {"grid": [4, 4], "relief": "topography"}}})
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.02)
    q = store.read_json(f / "state.json")["question"]
    assert "then the BSD's EastWest and NorthSouth images (its 3D relief)" in q
    api.confirm(f.name, "no")
    t.join(10)


def test_overlay_draws_a_grid_again_from_its_saved_files(monkeypatch):
    # phase 7, step 4: other elements, colours, cells from the saved maps; nothing asked, the run's files kept
    import json
    import re
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [8, 8]}}})
    g = res["studies"]["gr"]
    before = {p.name: p.read_bytes() for p in f.iterdir() if p.is_file() and p.name.startswith("gr_")}
    el = g["elements"][-1]
    out = api.overlay(f"{f.name}/gr", el, {el: "vermillion"}, 0.8, "smooth", "")
    assert out["ok"], out
    assert out["as"] == "gr_r1" and out["overlay"]["elements"] == [el] and out["overlay"]["colors"][el] == [213, 94, 0]
    assert out["overlay"]["cells"].startswith("smoothed") and out["relief"] == "brightness"
    for k in ("overlay", "overlay_dominant", "overlay_json", "html"):
        assert (f / out["files"][k]).exists() and out["files"][k].startswith("gr_r1_")
    html = (f / out["files"]["html"]).read_text(encoding="utf-8")
    cfg = json.loads(re.search(r"const C=(\{.*?\}), TEX=", html).group(1))
    assert cfg["layers"]["names"] == [el] and not cfg["layers"]["nearest"] and 'id="lsm" aria-pressed="true"' in html
    assert {p.name: p.read_bytes() for p in f.iterdir() if p.is_file() and p.name in before} == before
    assert api.overlay(f.name, "", None, None, "", "")["as"] == "gr_r2"          # one eds_grid: the study found
    # O4 at the XL (2026-12-05): an element not given keeps the run's colour (O took orange beside W's vermillion)
    a, b = g["overlay"]["elements"][:2]
    o = api.overlay(f"{f.name}/gr", f"{a},{b}", {a: "vermillion"})
    assert o["overlay"]["colors"] == {a: [213, 94, 0], b: g["overlay"]["colors"][b]}
    o = api.overlay(f"{f.name}/gr", f"{a},{b}", {a: g["overlay"]["colors"][b]})          # b's colour taken: another
    assert o["overlay"]["colors"][b] != o["overlay"]["colors"][a]
    for bad, words in (({"elements": "Xx"}, "not mapped in gr"), ({"colors": {el: "mauve"}}, "Okabe"),
                       ({"opacity": 3}, "opacity"), ({"cells": "dots"}, "blocks or smooth"),
                       ({"relief": "topography"}, "no topography images")):
        o = api.overlay(f"{f.name}/gr", **{"elements": "", "colors": None, "opacity": None, "cells": "",
                                            "relief": "", **bad})
        assert not o["ok"] and words in o["error"], (bad, o)
    assert "no request" in api.overlay("run_nope/gr")["error"]


def test_overlay_again_with_topography_uses_the_saved_heights_or_the_slope_images(monkeypatch):
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5},
                           "eds_grid": {"grid": [4, 4], "relief": "topography"}}})
    g = res["studies"]["gr"]
    assert (f / g["files"]["heights_npy"]).exists()
    out = api.overlay(f"{f.name}/gr")
    assert out["ok"] and out["relief"] == "topography", out
    (f / g["files"]["heights_npy"]).unlink()                      # a run before 2026.12.05.1: from the PNGs
    out = api.overlay(f"{f.name}/gr", relief="topography")
    assert out["ok"] and out["relief"] == "topography" and "NorthSouth and EastWest" in \
        (f / out["files"]["html"]).read_text(encoding="utf-8")
    assert api.overlay(f"{f.name}/gr", relief="brightness")["relief"] == "brightness"


def test_the_grid_estimate_learns_the_time_a_point_takes():
    # O2/O3 at the XL (2026-12-04): 1.1 s a point against 0.7 s estimated from a saved profile's spot_move_s
    from phenom_translator import plan, profile
    s = {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}
    assert plan.point_extra_s() is None and "point_s" not in plan.estimate("eds_grid", s, profile.load())
    _done({"gr": s})
    d = store.read("point_times.json")
    assert len(d["eds_grid_extra_s"]) == 1 and d["last"]["points"] == 16
    store.write("point_times.json", {"eds_grid_extra_s": [0.4, 0.43, 5.0]})
    e = plan.estimate("eds_grid", s, profile.load())
    assert plan.point_extra_s() == 0.43 and "point_s" in e
    assert abs(e["parts_s"]["spectra"] - 16 * (plan.spectrum_s(s["eds"], profile.load()) + 0.43)) < 0.2


def test_phnt_overlay_on_the_command_line(capsys, monkeypatch):
    from phenom_translator import cli
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}})
    el = res["studies"]["gr"]["elements"][0]
    assert cli.main(["overlay", f"{f.name}/gr", "--elements", el, "--color", f"{el}=#112233", "--cells", "smooth"]) == 0
    assert '"gr_r1"' in capsys.readouterr().out
    assert cli.main(["overlay", f"{f.name}/gr", "--color", "nocolour"]) == 2



def test_element_colours_are_the_persons_own_in_every_picture(capsys):
    # Nicola (2026-12-05): "Oxygen is red, Nitrogen blue": a file of their own, set from the chat or phnt colors
    from phenom_translator import cli, overlay
    t = api.element_colors()
    assert t["ok"] and t["colors"]["O"] == {"color": "#d55e00", "own": False} and "red" in t["names"]
    r = api.element_colors({"o": "red", "Fe": "#123456"})
    assert r["colors"]["O"] == {"color": "#e41a1c", "own": True} and r["colors"]["Fe"]["color"] == "#123456"
    assert list(r["colors"])[:2] == ["Fe", "O"]                            # the person's first
    assert store.read_json(overlay.colors_path())["colors"] == {"O": "#e41a1c", "Fe": "#123456"}
    assert not api.element_colors({"O": "mauve"})["ok"] and not api.element_colors({"Xx": "red"})["ok"]
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [8, 8]}}})
    ov = res["studies"]["gr"]["overlay"]
    assert "Fe" in ov["colors"] and ov["colors"]["Fe"] == [0x12, 0x34, 0x56]
    assert api.element_colors(reset="O")["colors"]["O"]["own"] is False
    assert cli.main(["colors", "set", "N=blue"]) == 0 and '"own": true' in capsys.readouterr().out
    assert cli.main(["colors", "reset", "all"]) == 0
    assert not any(v["own"] for v in api.element_colors()["colors"].values())
    assert cli.main(["colors", "set", "N"]) == 2


def test_an_eds_grid_says_when_many_points_came_back_nearly_empty():
    from phenom_translator import overlay
    c = np.full((10, 10), 4000.0)
    info, warn = overlay.low_counts(c)
    assert info["low_points"] == 0 and warn is None
    c[:, 4:7] = 300.0                                       # a band shaded from the detector (O5 at the XL)
    info, warn = overlay.low_counts(c)
    assert info["low_points"] == 30 and "blocked on their way to the EDS detector" in warn
    # O6 at the XL (2026-12-05): carbon tape at a tenth of the tungsten crystals' counts is not blocked; only the tape
    # points well under the tape's own counts are
    c = np.where(np.arange(100) < 60, 2000.0, 20000.0)
    vals = {"C": np.where(np.arange(100) < 60, 1500.0, 50.0), "W": np.where(np.arange(100) < 60, 0.0, 15000.0)}
    info, warn = overlay.low_counts(c, vals)
    assert info["low_points"] == 0 and warn is None and info["median_by_main_element"] == {"C": 2000, "W": 20000}
    assert overlay.low_counts(c)[0]["low_points"] == 0           # half and half: the median of all is not a tenth
    c[:10] = 100.0                                              # tape points by a crystal pile: blocked
    info, warn = overlay.low_counts(c, vals)
    assert info["low_points"] == 10 and "typical for their main element (median 2000 with C, 20000 with W)" in warn
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}})
    assert res["studies"]["gr"]["counts_per_point"]["median"] > 0


def test_phnts_tiff_reader():
    from phenom_translator import render
    for a in (np.arange(35 * 21, dtype=np.uint8).reshape(35, 21), (np.arange(35 * 21) * 50).astype(np.uint16).reshape(35, 21)):
        p = runner.config.out_dir() / "t.tiff"
        p.parent.mkdir(parents=True, exist_ok=True)
        render.tiff(p, a)
        assert (render.read_tiff(p.read_bytes()) == a).all()
    with pytest.raises(ValueError):
        render.read_tiff(b"\x89PNG....")


# ---- overlapping families told apart by their shape (2026-12-07, MoS2 on Si at the XL) ----------------------------

@pytest.mark.parametrize("seed", [1, 2, 3])
def test_mos2_gives_both_mo_and_s(seed):
    got, r = _ids({"Mo": 0.6, "S": 0.4}, seed)
    assert {"Mo", "S"} <= set(got) and "Tl" not in got and "Pb" not in got, (got, r["notes"])


@pytest.mark.parametrize("seed", [1, 2])
def test_pure_mo_and_pure_s_get_no_partner(seed):
    got, _ = _ids({"Mo": 1.0}, seed)
    assert got == ["Mo"]
    got, r = _ids({"S": 0.5, "C": 0.5}, seed)
    assert "S" in got and "Mo" not in got, got
    s = next(e for e in r["elements"] if e["element"] == "S")
    assert s.get("from", "").startswith("in place of") or not s.get("from")


def test_the_xl_case_s_and_tl_becomes_s_and_mo():
    # at the XL: S found, then Tl Ma from the residual; the fit with Mo's whole L family explains the peak better
    sp = fake.eds_spectrum({"Mo": 0.6, "S": 0.4}, 15.0, 4.0, seed=5)
    y = np.asarray(sp["counts"], dtype=float)
    e = eds.energies(sp)
    mn = float(sp.get("mn_fwhm_ev") or 130.0)
    bg = eds.background(y, e, mn)
    names = ["S", "Tl"]
    idn = {"elements": [{"element": "S"}, {"element": "Tl", "from": "the fit's residual"}]}
    f = eds.fit(sp, names, bg=bg)
    f2 = eds._overlaps(sp, names, idn, bg, None, f, 15.0, float(e[-1]), mn, lambda en, tol: [])
    assert "Mo" in names and "Tl" not in names, names
    assert f2["chi2_per_ch"] <= f["chi2_per_ch"] * (1 + eds.UNSUPPORTED_LOSS)       # a common element, nearly as good


def test_a_flake_strong_where_it_is_is_chosen_for_colour():
    # 2026-12-07 at the XL: a MoS2 flake on Si, Mo and S ~1 % of the field's summed counts, left out of both maps
    from phenom_translator import overlay
    si = np.full((16, 16), 20000.0)
    si[5:10, 6:10] = 9000.0
    o = np.full((16, 16), 3000.0)
    o[5:10, 6:10] = 300.0
    mo = np.zeros((16, 16))
    mo[5:10, 6:10] = 2800.0
    s = np.zeros((16, 16))
    s[5:10, 6:10] = 4100.0
    got = overlay.choose({"Si": si, "O": o, "Mo": mo, "S": s, "C": np.full((16, 16), 80.0)})
    assert {"Mo", "S"} <= set(got) and "C" not in got, got


# ---- approximate composition (2026.12.07.6) --------------------------------------------------------------------------

def test_the_sensitivity_matches_the_xls_mos2():
    # 2026-12-07 at the XL, 15 kV: the field's sum, Mo L 197.59 and S K 392.75 counts/s over MoS2 flakes on Si
    assert eds.sensitivity("Mo", "L", 15.0) / eds.sensitivity("S", "K", 15.0) == pytest.approx(0.336, rel=0.1)
    wt, at = eds.approx_composition({"Mo": 197.59, "S": 392.75}, {"Mo": "L", "S": "K"}, 15.0)
    assert wt["Mo"] == pytest.approx(59.9, abs=3) and at["S"] == pytest.approx(66.7, abs=3)


@pytest.mark.parametrize("comp", [{"Na": 27.7, "C": 14.5, "O": 57.8}, {"Fe": 70.0, "Cr": 18.0, "Ni": 12.0},
                                  {"Si": 46.7, "O": 53.3}])
def test_approx_composition_inverts_its_own_sensitivities(comp):
    fams = {el: eds.main_family(el, 15.0) for el in comp}
    net = {el: c * eds.sensitivity(el, fams[el], 15.0) * 1e7 for el, c in comp.items()}
    wt, at = eds.approx_composition(net, fams, 15.0, absorb=False)
    for el, c in comp.items():
        assert wt[el] == pytest.approx(c, abs=0.01)
    assert sum(at.values()) == pytest.approx(100.0)
    # with the absorption (2026.12.07.11): rates the model gives for the composition, absorbed, come back to it
    w = {el: c / 100.0 for el, c in comp.items()}
    net = {el: w[el] * eds.sensitivity(el, fams[el], 15.0) * eds.absorption(el, fams[el], 15.0, w) * 1e7 for el in w}
    wt, _ = eds.approx_composition(net, fams, 15.0)
    for el, c in comp.items():
        assert wt[el] == pytest.approx(c, abs=0.01)


def test_nothing_counted_gives_zeros_and_an_unexcited_family_is_left_out():
    wt, _ = eds.approx_composition({"Fe": 0.0, "O": 0.0}, {"Fe": "K", "O": "K"}, 15.0)
    assert wt == {"Fe": 0.0, "O": 0.0}
    assert eds.sensitivity("W", "K", 15.0) == 0.0             # W K (69.5 keV) is not excited at 15 kV
