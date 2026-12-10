"""2026.12.09.7: moving onto labt, step 1 (ADOPTING_LABT.md): labt pinned, carried by the installer and CI, its
version in `phnt status`, its modules checked by the installer's check."""
import importlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _labt():
    sys.path.insert(0, str(ROOT / "installer"))
    try:
        return importlib.import_module("labt")
    finally:
        sys.path.pop(0)


def test_labt_is_pinned_and_its_tag_follows():
    pin = re.search(r'"lab_translator==([0-9.]+)"', (ROOT / "pyproject.toml").read_text()).group(1)
    labt = _labt()
    assert labt.version() == pin
    y, m, d, n = labt.tag().split(".")
    assert len(m) == 2 and len(d) == 2 and labt.tag(pin).replace(".0", ".") == pin.replace(".0", ".")
    assert labt.requirement() == f"lab_translator @ git+https://github.com/feranick/lab_translator@{labt.tag()}"


def test_the_installed_labt_is_the_pinned_one():
    import lab_translator
    assert lab_translator.__version__ == _labt().tag()


def test_status_says_labts_version():
    from phenom_translator import api
    import lab_translator
    assert api.tool_status()["labt"] == lab_translator.__version__


def test_the_installer_builds_labts_wheel_and_checks_its_modules():
    b = (ROOT / "installer" / "build_installer.py").read_text()
    assert "def labt_wheel" in b and '"--find-links", labt_wheel(None)' in b
    w = (ROOT / "phenom_translator" / "winsetup.py").read_text()
    for mod in ("lab_translator", "cryptography", "segno"):
        assert f'"{mod}"' in w
    ci = (ROOT / ".github" / "workflows" / "installer.yml").read_text()
    assert ci.index("installer/labt.py install") < ci.index('pip install ".[mcp]" cryptography pytest')
