"""2026.12.22.12: the stage-repeatability estimate reads the study's distance_um, and the history comments that
2026.12.22.11's refactor dropped are back where the code they explain went."""
from __future__ import annotations

from pathlib import Path

from phenom_translator import plan, profile

PKG = Path(plan.__file__).parent


def test_the_repeatability_estimate_follows_distance_um():
    prof = profile.load()
    assert '"distance_um": F("number", "away and back (stage_repeatability)"' in (PKG / "format.py").read_text(
        encoding="utf-8")

    def moves(**c):
        return plan.estimate("calibration", {"kind": "calibration", "calibration": {
            "target": "stage_repeatability", "repeats": 5, **c}}, prof)["parts_s"]["moves"]
    assert moves(distance_um=3000) > moves(distance_um=1000) == moves()
    assert moves(offset_um=50) == moves()                        # not a field of the study: no effect


def test_the_dated_notes_are_kept():
    runner = (PKG / "runner.py").read_text(encoding="utf-8")
    imaging = (PKG / "runner_imaging.py").read_text(encoding="utf-8")
    ui_fake = (PKG / "ui_fake.py").read_text(encoding="utf-8")
    form = (PKG / "format.py").read_text(encoding="utf-8")
    for s, note in ((runner, "(J5, 2026-12-01: (0.007,"), (runner, "J4: a points study stopped part way"),
                    (runner, "as in labt's template (2026.12.12.1)"), (runner, "M9 at the XL (2026-12-04)"),
                    (runner, "the watchdog now only keeps the beam clock (2026.12.08.1)"),
                    (imaging, "2026-12-22 mosquito run"), (imaging, "the 100-tile penny"),
                    (ui_fake, "verified 2026-12-21 on BRKRSPC-SEM2"),
                    (form, "a STOP may have to wait for an image being acquired (Q24)")):
        assert note in s, note
