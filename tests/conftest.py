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
    # a facility folder that does not exist (ADOPTING_LABT.md 12.3): a developer's or the CI runner's own
    # %ProgramData%\phnt (the installed phnt's) never leaks into a test; a test that needs one sets its own
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "no-facility"))
    adapter._PPI.clear()
    from phenom_translator import fake, runner
    monkeypatch.setattr(runner.Run, "SED_SETTLE_S", 0.01)      # 5 s on the XL
    monkeypatch.setattr(runner.Run, "BEAM_SETTLE_S", 0.0)      # 30 s on the XL
    monkeypatch.setattr(runner.Run, "CR_SETTLE_S", 0.05)       # 240 s on the XL
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.0)       # 0.5 s on the XL
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_GRID_S", 0.0)  # 0.1 s on the XL
    monkeypatch.setattr(runner.Run, "EDS_OPEN_WAIT_S", 0.01)   # 0.5 s on the XL
    monkeypatch.setattr(runner.Run, "EXCHANGE_AUTOLOAD_WAIT_S", 0.1)  # 10 s on the XL
    for k, v in (("acq_time_s", 0.0), ("stage_s_per_mm", 0.0), ("switch_s", 0.0),
                 ("wake_s", 0.0), ("unload_s", 0.0), ("load_s", 0.0),
                 ("door_close_s", 0.0), ("eds_time_scale", 0.0)):
        monkeypatch.setitem(fake.DEFAULT_STATE, k, v)
    # No watcher that ends its process runs inside pytest (2026.12.20.3): panel.feed, the panels and the session call
    # lifecycle.watch_exit (and the MCP server watch_parents); a daemon thread left from one test read labt's
    # Lifecycle.prefix as each later test set it (labt 2026.12.18.4) and could end pytest at a test that writes the
    # request to end there (test_lifecycle). The watchers themselves are tested in their own processes.
    from phenom_translator import lifecycle
    monkeypatch.setattr(lifecycle, "watch_exit", lambda *a, **k: None)
    monkeypatch.setattr(lifecycle, "watch_parents", lambda *a, **k: None)
    monkeypatch.setattr(lifecycle.LIFE, "watch_exit", lambda *a, **k: None)
    monkeypatch.setattr(lifecycle.LIFE, "watch_parents", lambda *a, **k: None)
    yield
    adapter._PPI.clear()
    sys.modules.pop("PyPhenom", None)
