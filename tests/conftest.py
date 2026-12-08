"""Every test runs on the fake XL in its own folders (PHNT_HOME, PHNT_OUT under tmp_path)."""
import sys

import pytest

from phenom_translator import adapter


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_MODE", "fake")
    monkeypatch.setenv("PHNT_OUT", str(tmp_path / "runs"))
    monkeypatch.setenv("PHNT_HOME", str(tmp_path / "home"))
    for v in ("PHNT_PROFILE", "PHNT_MAX_MINUTES", "PHNT_PYPHENOM", "PHNT_ACCESS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("PHNT_FACILITY", "")          # no facility folder (Windows' default would be ProgramData)
    adapter._PPI.clear()
    from phenom_translator import runner
    monkeypatch.setattr(runner.Run, "SED_SETTLE_S", 0.01)      # 5 s on the XL
    monkeypatch.setattr(runner.Run, "BEAM_SETTLE_S", 0.0)      # 30 s on the XL
    monkeypatch.setattr(runner.Run, "CR_SETTLE_S", 5.0)        # 240 s on the XL
    yield
    adapter._PPI.clear()
    sys.modules.pop("PyPhenom", None)
