"""2026.12.10.4: labt's request machinery (white paper section 11, labt 2026.12.10.7), phnt's names kept as thin
layers: the runner started by procs.spawn_detached, the setup's helpers from labt.winsetup, the lock labt's
InstrumentLock (an operating-system lock and its record: a record left by an ended process is never a holder), STOP
recorded as labt's cancel.json beside phnt's immediate stop file, the go-ahead labt's goahead (a question id)."""
import json
import subprocess
import sys
import time
from pathlib import Path

from lab_translator import goahead, procs
from lab_translator import requests as R

from phenom_translator import api, config, fake, mcp_server, runner, store, winsetup

ROOT = Path(__file__).resolve().parents[1]
IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


def test_the_runner_is_started_by_labt(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(procs, "spawn_detached", lambda cmd, folder, **kw: seen.update(cmd=cmd, folder=folder, **kw)
                        or "detached (own session)")
    assert api._spawn(tmp_path) == "detached (own session)"
    assert seen["cmd"][1:] == ["-m", "phenom_translator.cli", "run-request", str(tmp_path)]
    assert Path(seen["pythonpath"]) == ROOT


def test_the_setup_uses_labts_helpers_and_logs_the_line_the_installer_looks_for(capsys):
    from lab_translator import winsetup as L
    assert winsetup.Log is L.Log and winsetup.add_to_path is L.add_to_path and winsetup.path_add is L.path_add
    log = winsetup.Log(None)
    assert winsetup.check(log)
    out = capsys.readouterr().out
    assert "the MCP server loads" in out and "lab_translator" in out and "filelock" in out
    assert winsetup.exit_code(True, log) == 0


def test_the_lock_is_labts_a_holder_only_while_its_process_holds_the_os_lock(tmp_path):
    p = runner.lock_path()
    code = ("import sys, time; sys.path.insert(0, %r); from lab_translator.lock import InstrumentLock; "
            "assert InstrumentLock(%r).take('run_other', extra={'user': 'WIN\\\\other'}) is None; "
            "print('held', flush=True); time.sleep(30)") % (str(ROOT), str(p))
    other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        h = runner.lock_holder()
        assert h and h["request"] == "run_other" and h["user"] == "WIN\\other" and h["os_lock"]
        assert runner.take_lock("run_mine") == h                     # busy: the holder's record
        r = api.run_studies({"a": IMG})
        assert not r["ok"] and "another account's request (WIN\\other" in r["error"]
    finally:
        other.kill()
        other.wait(10)
    # the holder's process ended without releasing (a log-off): the system freed its lock; its record is no holder
    assert runner.lock_holder() is None
    assert runner.take_lock("run_mine") is None
    rec = store.read_json(p)
    assert rec["request"] == "run_mine" and rec["took_over_from"]["request"] == "run_other"
    runner.release_lock("run_mine")


def test_stop_is_recorded_as_labts_cancel_and_stops_the_runner(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    fake.set_state(acq_time_s=0.2)
    r = api.run_studies({"s": {"kind": "series", "acquire": {"size_px": [128, 128], "frames": 1},
                               "series": {"count": 30, "interval_s": 0.5}}})
    assert r["ok"], r
    f = config.out_dir() / r["request"]
    for _ in range(200):
        if store.read_json(f / "state.json").get("state") == "running":
            break
        time.sleep(0.05)
    assert api.cancel(r["request"], by="the test")["ok"]
    c = R.cancelled(f)
    assert c and c["by"] == "the test"                              # cancel.json: who and when
    for _ in range(300):
        st = store.read_json(f / "state.json")
        if st.get("state") in runner.FINAL:
            break
        time.sleep(0.1)
    assert st["state"] == "stopped" and "the test" in json.dumps(store.read_json(f / "results.json")), st


def test_the_window_and_panels_stop_write_the_requests_record_too(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    r = api.run_studies({"a": IMG})
    f = config.out_dir() / r["request"]
    for _ in range(200):
        if store.read_json(f / "state.json").get("state") == "awaiting_confirmation":
            break
        time.sleep(0.05)
    runner.write_stop(r["request"], by="the session window at the PC")
    assert R.cancelled(f)["by"] == "the session window at the PC"
    assert store.read_json(runner.panel_dir() / "stop")["request"] == r["request"]     # the watchdog's, at once
    for _ in range(300):
        st = store.read_json(f / "state.json")
        if st.get("state") in runner.FINAL:
            break
        time.sleep(0.1)
    assert st["state"] in ("stopped", "not_confirmed"), st


def test_the_go_ahead_is_labts_with_a_question_id(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "request")
    r = api.run_studies({"a": IMG})
    f = config.out_dir() / r["request"]
    st = {}
    for _ in range(200):
        st = store.read_json(f / "state.json")
        if st.get("question_id"):
            break
        time.sleep(0.05)
    q = goahead.pending(f)
    assert q and q["id"] == st["question_id"] and q["text"] == st["question"]
    out = mcp_server.confirm(r["request"], "yes", question_id=q["id"])     # the chat names the question it showed
    assert out["ok"] and out["question_id"] == q["id"]
    assert store.read_json(f / "answer.json")["id"] == q["id"]
    for _ in range(300):
        if store.read_json(f / "state.json").get("state") in runner.FINAL:
            break
        time.sleep(0.1)
    res = store.read_json(f / "results.json")
    assert res["confirmations"][0] == {"studies": ["a"], "answer": "yes", "by": "the chat", "question": q["id"]}
    assert not (f / "question.json").exists()                     # withdrawn once answered


def test_the_chats_confirm_takes_the_question_id():
    tools = {t["name"]: t for t in json.loads((ROOT / "client_tools" / "phnt.json").read_text())}
    assert "question_id" in tools["confirm"]["inputSchema"]["properties"]
