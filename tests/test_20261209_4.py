"""2026.12.09.4.
- V5 at the XL (2026-12-09, .3): a montage's first tile, right after 5.3 -> 15 kV and a spot change, came back white;
  the automatic contrast made it black, and the three tiles after it were taken black with that contrast. Now: the
  beam is waited for and the contrast tried once more; still blank, the montage stops instead.
- the facility's refusal put the account (DOMAIN\\name) through re.sub as a replacement string: PC\\nina gave a line
  break, PC\\1x an error. The replacement is a function now."""
import threading

import pytest

from phenom_translator import api, facility, fake, runner, store

IMG = {"acquire": {"size_px": [256, 160], "frames": 1, "hfw_um": 200}}
MT = {**IMG, "kind": "montage", "montage": {"tiles": [2, 2], "overlap": 0.15}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(sed={"present": True, "state": "Disabled"}, stage_error_m=1e-6, bad_images=[])


def _done(studies):
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=runner.Run(f).run, daemon=True)
    t.start()
    t.join(180)
    return store.read_json(f / "results.json")["studies"]


def test_a_first_tile_blank_after_the_contrast_is_tried_again_after_the_beam_settles():
    fake.set_state(bad_images=["white", "black"])          # as at the XL; the third image is right
    m = _done({"mt": MT})["mt"]
    assert m["ok"], m
    r = m["retaken_first_tile"]
    assert r["first"] == {"saturated": 1.0} and r["after"]["black"] == 1.0 and "still" not in r
    assert r["after_wait"]["black"] < 0.5 and r["auto_contrast_again"]
    assert all(t["snr"] > 5 for t in m["sheet"]["tiles"])


def test_a_montage_stops_when_its_first_tile_stays_blank():
    fake.set_state(bad_images=["white", "black", "black"])
    m = _done({"mt": MT})["mt"]
    assert not m["ok"]
    assert "no montage taken" in m["error"], m
    assert not m.get("tile_files")


def test_a_single_image_still_blank_is_kept_with_a_warning():
    fake.set_state(bad_images=["white", "black", "black"])
    m = _done({"im": {**IMG, "kind": "image"}})["im"]
    assert m["ok"] and m["retaken"]["still"] == "black"
    assert any("even after the automatic contrast" in w for w in m.get("warnings", [])), m


@pytest.mark.parametrize("user", ["PC\\nina", "PC\\alex", "PC\\tom", "PC\\1st", "PC\\gina"])
def test_user_errors_keep_the_account_name_literal(user):
    out = facility.user_errors(["kv 30 is above limits.kv_max = 20 kV"], user, {"limits": {"kv_max": 20}})
    assert user in out[0] and "\n" not in out[0] and "\t" not in out[0] and "\a" not in out[0], out


def test_a_blank_tile_scores_no_sharpness():
    import numpy as np
    from phenom_translator import analysis
    a = np.zeros((256, 256))
    a[::7, ::5] = 0.001                                     # a black float tile with a few stray values
    m = analysis.tile_metrics(a)
    assert m["sharpness"] == 0.0 and m["snr"] == 0.0, m
