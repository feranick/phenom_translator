"""The tkinter panel opens, refreshes and closes, with and without a question waiting (2026.12.02.2's Yes delay
crashed its first refresh: the installer's build caught it). Needs tkinter and a display: skipped otherwise."""
import os
import time

import pytest

tk = pytest.importorskip("tkinter")
if os.name != "nt" and not os.environ.get("DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)

from phenom_translator import api, panel  # noqa: E402

IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


def test_the_window_opens_and_closes_with_nothing_asked():
    assert panel.main(every_s=0.2, close_after_s=1.0) == 0


def test_the_window_opens_and_closes_with_a_question_waiting():
    r = api.run_studies({"a": IMG})
    end = time.time() + 20
    while api.study_status(r["request"]).get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.1)
    assert api.study_status(r["request"])["state"] == "awaiting_confirmation"
    try:
        assert panel.main(every_s=0.2, close_after_s=2.5) == 0      # the Yes counts down, then enables
    finally:
        api.confirm(r["request"], "no")
