"""The tkinter panel opens, refreshes and closes, with and without a question waiting (2026.12.02.2's Yes delay
crashed its first refresh: the installer's build caught it). Needs tkinter and a display: skipped otherwise."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")
if os.name != "nt" and not os.environ.get("DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)

from phenom_translator import api  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


def _run_panel(close_after_s: float) -> int:
    """Run panel.main() in a child process so Tk/X11 event-loop teardown never destabilizes pytest."""
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
        f"from phenom_translator import panel; "
        f"sys.exit(panel.main(every_s=0.2, close_after_s={close_after_s!r}))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, env=dict(os.environ))
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return r.returncode


def test_the_window_opens_and_closes_with_nothing_asked():
    assert _run_panel(1.0) == 0


def test_the_window_opens_and_closes_with_a_question_waiting():
    r = api.run_studies({"a": IMG})
    end = time.time() + 20
    while api.study_status(r["request"]).get("state") != "awaiting_confirmation" and time.time() < end:
        time.sleep(0.1)
    assert api.study_status(r["request"])["state"] == "awaiting_confirmation"
    try:
        assert _run_panel(2.5) == 0      # the Yes counts down, then enables
    finally:
        api.confirm(r["request"], "no")
