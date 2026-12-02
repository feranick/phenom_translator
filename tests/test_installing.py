"""While phnt's setup replaces the files (phnt-installing next to the bundled Python's folder), a phnt started then
ends at once on importing the package (2026-12-02: '_bz2.pyd' could not be written, the Claude app having started
its server again over SSH during the update)."""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(prefix_parent: Path, age_s: float | None):
    marker = prefix_parent / "phnt-installing"
    if age_s is not None:
        marker.write_text("x")
        t = time.time() - age_s
        os.utime(marker, (t, t))
    code = ("import sys; sys.prefix = sys.argv[1]; sys.path.insert(0, sys.argv[2]); import phenom_translator; "
            "print('loaded', phenom_translator.__version__)")
    return subprocess.run([sys.executable, "-c", code, str(prefix_parent / "python"), str(ROOT)],
                          capture_output=True, text=True, timeout=60)


def test_a_phnt_started_during_the_setup_ends_at_once(tmp_path):
    r = _run(tmp_path, 5.0)
    assert r.returncode == 75 and "being updated" in r.stderr and "loaded" not in r.stdout


def test_without_the_marker_phnt_starts(tmp_path):
    r = _run(tmp_path, None)
    assert r.returncode == 0 and "loaded" in r.stdout


def test_a_marker_left_by_a_setup_that_did_not_finish_is_ignored(tmp_path):
    r = _run(tmp_path, 3600.0)
    assert r.returncode == 0 and "loaded" in r.stdout
