"""Shared test runner and fake-state helpers for phenom_translator tests."""
from __future__ import annotations

import threading
from pathlib import Path

from phenom_translator import api, fake, runner, store


def start_run(studies: dict) -> tuple[Path, threading.Thread, runner.Run]:
    """Create a request folder and start runner.Run in a background daemon thread."""
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": studies})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    r = runner.Run(f)
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    return f, t, r


def run_done(studies: dict, timeout: float = 180.0) -> tuple[dict, Path, runner.Run]:
    """Run studies to completion in a thread and return (results_json, folder, Run)."""
    f, t, r = start_run(studies)
    t.join(timeout)
    return store.read_json(f / "results.json"), f, r


def setup_never(monkeypatch, *, eds_settle_s: float | None = 0.02, **fake_state) -> None:
    """Disable confirmation prompts, shorten EDS settle time if requested, and set fake XL state."""
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    if eds_settle_s is not None:
        monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", eds_settle_s)
    if fake_state:
        fake.set_state(**fake_state)
