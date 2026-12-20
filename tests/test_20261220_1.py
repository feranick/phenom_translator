"""phnt 2026.12.20.1: Audit Tier 1 fixes — thread-safe panel Reader/Remote snapshots, MCP serverInfo.version &
lab_translator.reporting.note() parity, build_wheel() build/lib cleanup, and macOS Aqua guard in test_session_window."""
from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from lab_translator import reporting

from phenom_translator import __version__, adapter, api, facility_session, mcp_server, panel
from helpers import start_run

ROOT = Path(__file__).resolve().parents[1]


# ---- panel.Reader and panel.Remote thread safety --------------------------------------------------------------------
def test_panel_reader_snapshot_is_atomic_across_full_and_quick_updates(monkeypatch):
    """A full status read replaces (full, quick=None) atomically so consumers never merge a new full with a stale quick."""
    seq = {"n": 0}

    class FakeA:
        def status(self, skip=None):
            seq["n"] += 1
            return {"instrument_mode": "Operational", "operational_mode": "LiveSem", "gen": seq["n"]}

        def quick(self, skip=None):
            return {"operational_mode": "LiveSem", "gen": seq["n"]}

    monkeypatch.setattr(adapter, "get", lambda: FakeA())
    monkeypatch.setattr(panel, "FULL_EVERY_S", 0.005)
    r = panel.Reader(every_s=0.001)
    r.start()
    try:
        seen_full = 0
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            full, quick, err, when, read_s = r.snapshot()
            if full is not None:
                seen_full += 1
                assert err is None and when is not None and read_s is not None
                if quick is not None:
                    assert quick["gen"] >= full["gen"], (full, quick)
        assert seen_full > 0
        v = panel.view(r)
        assert v["rows"] and "read " in v["when"]
    finally:
        r.done.set()
        r.join(timeout=2.0)


def test_panel_reader_snapshot_never_blocks_on_slow_adapter(monkeypatch):
    """PyPhenom I/O happens outside Reader._lock so snapshot() and Panel.actions() return immediately."""
    in_read = threading.Event()
    release = threading.Event()

    class SlowA:
        def status(self, skip=None):
            in_read.set()
            release.wait(2.0)
            return {"instrument_mode": "Operational", "operational_mode": "LiveSem"}

        def quick(self, skip=None):
            return {"operational_mode": "LiveSem"}

    monkeypatch.setattr(adapter, "get", lambda: SlowA())
    r = panel.Reader(every_s=0.5)
    r.start()
    try:
        assert in_read.wait(2.0)
        t0 = time.monotonic()
        snap = r.snapshot()
        assert time.monotonic() - t0 < 0.1
        assert snap == (None, None, None, None, None)
    finally:
        release.set()
        r.done.set()
        r.join(timeout=2.0)


def test_facility_session_actions_reads_via_reader_snapshot():
    """Panel.actions() uses Reader.snapshot() instead of tearing r.full and r.quick."""
    called = []

    class SnapReader:
        full = {"instrument_mode": "Standby"}
        quick = {"operational_mode": "Standby"}

        def snapshot(self):
            called.append(True)
            return ({"instrument_mode": "Operational", "operational_mode": "Loadpos"}, None, None, "12:00:00", 0.01)

    p = object.__new__(facility_session.Panel)
    p._admin = True
    p.src = type("Src", (), {"reader": SnapReader()})()
    assert p.actions() == [{"id": "load", "label": "Load sample"}]
    assert called


def test_panel_remote_view_is_safe_under_concurrent_reconnect():
    """Remote.view() reads (latest, error) under _state_lock and never crashes if latest resets to None."""
    rem = object.__new__(panel.Remote)
    rem.where = "op@sem-pc"
    rem.latest = {"rows": [], "when": "read 12:00:00"}
    rem.error = None
    rem._state_lock = threading.Lock()
    stop = threading.Event()

    def flip():
        while not stop.is_set():
            with rem._state_lock:
                rem.latest, rem.error = None, "the connection ended"
            with rem._state_lock:
                rem.latest, rem.error = {"rows": [], "when": "read 12:00:01"}, None

    t = threading.Thread(target=flip, daemon=True)
    t.start()
    try:
        for _ in range(500):
            v = rem.view()
            assert "rows" in v and "when" in v
            if v["when"].startswith("read "):
                assert "the connection ended" not in v["when"]
    finally:
        stop.set()
        t.join(timeout=2.0)


# ---- MCP serverInfo.version and lab_translator.reporting.note() parity ----------------------------------------------
def test_mcp_server_reports_phnt_version():
    low = getattr(mcp_server.server, "_mcp_server", mcp_server.server)
    assert getattr(low, "version", None) == __version__


def test_mcp_stdio_initialize_reports_phnt_version():
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        py_path = os.pathsep.join(p for p in (str(ROOT), os.environ.get("PYTHONPATH")) if p)
        params = StdioServerParameters(command=sys.executable, args=["-m", "phenom_translator.mcp_server"],
                                       env={**os.environ, "PYTHONPATH": py_path}, cwd=str(ROOT))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                return await s.initialize()

    init = asyncio.run(go())
    info = getattr(init, "serverInfo", None) or getattr(init, "server_info", None)
    assert getattr(info, "version", None) == __version__


def test_reporting_note_present_on_instrument_and_study_status(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    expected = reporting.note(api.REPORTING)
    st = api.instrument("status")
    assert st["ok"] and st["reporting"] == expected
    disc = api.instrument("discover")
    assert disc["ok"] and disc["reporting"] == expected

    f, t, _ = start_run({"img": {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}})
    t.join(60)
    ss = api.study_status(f.name)
    assert ss["ok"] and ss["final"] is True and ss["reporting"] == expected
    assert mcp_server.compacted(ss)["reporting"] == expected


def test_study_status_reports_final_boolean_for_active_and_terminal_states(monkeypatch):
    from phenom_translator import config, store
    f = config.out_dir() / "run_20991231_000000_0001"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image"}}})
    for st_name in ("queued", "starting", "awaiting_confirmation", "running"):
        store.write_json(f / "state.json", {"request": f.name, "state": st_name})
        assert api.study_status(f.name)["final"] is False, st_name
    for st_name in ("done", "failed", "stopped", "refused", "not_confirmed", "interrupted"):
        store.write_json(f / "state.json", {"request": f.name, "state": st_name})
        assert api.study_status(f.name)["final"] is True, st_name


def test_instructions_mention_reporting_and_final_states_and_stay_compact():
    for text in (mcp_server.INSTRUCTIONS, mcp_server.SESSION_INSTRUCTIONS):
        flat = " ".join(text.split())
        assert "Reporting:" in flat and "`reporting`" in flat
        for st_name in ("done", "stopped", "failed", "refused", "not_confirmed", "interrupted"):
            assert st_name in flat, st_name
        assert "final: true" in flat
    assert len(mcp_server.INSTRUCTIONS) < 3000


# ---- installer build_wheel clears stale build/lib -------------------------------------------------------------------
def test_build_wheel_clears_stale_build_lib(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "installer" / "build_installer.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)

    stale = tmp_path / "build" / "lib" / "phenom_translator" / "deleted_old.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("# stale\n", encoding="utf-8")

    monkeypatch.setattr(b, "ROOT", tmp_path)
    monkeypatch.setattr(b, "BUILD", tmp_path / "build" / "installer")

    seen = {}

    def fake_run(cmd, **kw):
        seen["lib_exists_at_wheel_time"] = (tmp_path / "build" / "lib").exists()
        out = Path(cmd[cmd.index("-w") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / f"phenom_translator-{__version__}-py3-none-any.whl").write_bytes(b"whl")

    monkeypatch.setattr(b, "run", fake_run)
    whl = b.build_wheel()
    assert seen["lib_exists_at_wheel_time"] is False
    assert whl.name == f"phenom_translator-{__version__}-py3-none-any.whl"
