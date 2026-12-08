"""2026.12.08.4: from the films after lunch (2026-12-08, .3).
- the continuum's end read 4.0-4.4 keV on sound carbon films with 27 000-100 000 counts (the threshold estimate falls
  with the counts on a light matrix), so the 0.85 test flagged them: now Kramers' continuum fitted and extrapolated;
- the unexplained-peak hint offered Zn Lb at 1.03 keV: main lines only now (Na Ka);
- a charged field was remembered with no end: a reload moved the slides; now let go after 8 h."""
import threading
import time

import pytest

from phenom_translator import api, eds, fake, runner, store

FILM = {"C": 0.88, "N": 0.07, "O": 0.03, "Cu": 0.02}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6, eds_busy=False,
                   stage={"mode": "Rest", "x_m": 0.0, "y_m": 0.0}, operational_mode="LiveSem",
                   spectrometer={"temperature_k": 234.7, "acquiring": False})


@pytest.mark.parametrize("kv, landing", [(5.0, 5.0), (5.0, 4.2), (5.0, 3.2), (15.0, 15.0), (15.0, 11.0)])
@pytest.mark.parametrize("live_s, rate", [(10, 2800), (30, 9000)])            # ~28 000 and ~270 000 counts
def test_the_landing_energy_does_not_depend_on_the_counts(kv, landing, live_s, rate):
    sp = fake.eds_spectrum(FILM, landing, live_s, seed=7, rate_cps=rate)
    assert eds.continuum_end_kev(sp, kv) == pytest.approx(landing, abs=max(0.15, 0.02 * kv))   # 0.3 keV at 15 kV


def test_a_sound_film_with_few_counts_is_not_charging():
    sp = fake.eds_spectrum(FILM, 5.0, 10, seed=3, rate_cps=2800)              # the pilot's ~27 000 counts
    assert eds._continuum_end_threshold(sp, 5.0) < 4.95                      # the old estimate read low
    assert not eds.charging_signs(sp, 5.0)
    charged = fake.eds_spectrum(FILM, 4.0, 10, seed=3, rate_cps=2800)
    assert eds.charging_signs(charged, 5.0)


def test_the_hint_offers_main_lines_only():
    assert eds.suggest_line(1030.0, 5.0, exclude=["C", "N", "O"]) == "Na Ka"
    assert eds.suggest_line(930.0, 5.0, exclude=["C", "N", "O", "Si", "Na", "Mg"]) == "Cu La"


def _field_spectrum():
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"pt": {
        "kind": "eds_point", "setup": {"kv": 5}, "acquire": {"size_px": [256, 256], "frames": 1, "hfw_um": 100},
        "eds": {"live_s": 1}}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(120)
    return store.read_json(f / "results.json")["studies"]["pt"].get("warnings", [])


def test_a_charged_field_is_let_go_after_8_hours():
    from phenom_translator import adapter
    hid = str((adapter.get().holder() or {}).get("id") or "unknown")
    row = {"x_m": 0.0, "y_m": 0.0, "hfw_um": 700.0, "request": "run_old", "spectrum": "s01"}
    store.write_json(store.path("charged_fields.json"), {hid: [dict(row, time=time.time() - 9 * 3600)]})
    assert not any("overlaps one where a spectrum charged" in w for w in _field_spectrum())
    store.write_json(store.path("charged_fields.json"), {hid: [dict(row, time=time.time() - 3600)]})
    w = [x for x in _field_spectrum() if "overlaps one where a spectrum charged" in x]
    assert w and "unless the sample was moved or exchanged since" in w[0]
