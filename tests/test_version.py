"""The version is set in one place (phenom_translator/__init__.py) and the installer builds from it: the newest
CHANGELOG row must name it (2026-12-08: 2026.12.08.2 was tagged with __version__ still .1; the installer built .1)."""
import re
from pathlib import Path

from phenom_translator import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_the_newest_changelog_row_is_the_version():
    rows = re.findall(r"^\| (\d{4}\.\d{2}\.\d{2}\.\d+) \|", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
    assert rows and rows[0] == __version__, (rows[:2], __version__)


def test_the_version_is_the_date_scheme():
    assert re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.\d+", __version__)
