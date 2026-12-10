"""2026.12.10.3: phnt's lock and runner records tell a reused pid apart, as labt 2026.12.10.3 does for sessions.
After a log-off Windows soon gives a dead runner's pid to another process; phnt trusted the pid in lock.json even
after taking the operating system's lock (which proves the last holder gone), and in a runner's state.json, so the
dead runner could seem to hold the Phenom. Now: holding the OS lock takes the record over; every record keeps its
process's start time (pid_started) beside its pid."""
import os
import subprocess
import sys
import time

import pytest

from phenom_translator import api, config, runner, store


@pytest.fixture
def other():
    """A process started now: the new owner of a pid Windows reused."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    time.sleep(0.2)
    yield p
    p.kill()
    p.wait(10)


def test_taking_the_os_lock_takes_over_a_record_whose_pid_was_reused(other):
    # a runner ended by a log-off: its record, as phnt 2026.12.10.2 wrote it (no start time), its pid now another's
    store.write_json(runner.lock_path(), {"request": "run_gone", "pid": other.pid, "since": "10:14", "user": "WIN\\a"})
    assert runner.take_lock("run_new") is None                   # the OS lock was free: the record is taken over
    try:
        d = store.read_json(runner.lock_path())
        assert d["request"] == "run_new" and d["pid"] == os.getpid() and d["pid_started"] is not None
        assert d["took_over_from"]["request"] == "run_gone"         # labt says whose record it replaced
        assert runner.lock_holder()["request"] == "run_new"
    finally:
        runner.release_lock("run_new")
    assert runner.lock_holder() is None


def test_a_record_with_another_processes_start_time_is_gone(other):
    rec = {"request": "run_gone", "pid": other.pid, "pid_started": runner.started_at() - 3600}
    store.write_json(runner.lock_path(), rec)
    assert runner.lock_holder() is None               # no operating-system lock behind it: no holder
    assert runner.record_alive({"pid": os.getpid(), "pid_started": runner.started_at()})
    assert not runner.record_alive({"pid": os.getpid(), "pid_started": runner.started_at() + 100})


def test_a_runner_whose_pid_was_reused_is_marked_interrupted(other):
    f = config.out_dir() / "run_20261210_101500_gone01"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": {"kind": "image"}}, "user": "u",
                                          "created": "2026-12-10 10:15:00"})
    store.write_json(f / "state.json", {"request": f.name, "state": "running", "pid": other.pid,
                                        "pid_started": runner.started_at() - 3600, "study": "a"})
    res = runner.interrupted(f)
    assert res and res["state"] == "interrupted"
    st = api.study_status(f.name)
    assert st["state"] == "interrupted"


def test_a_runner_records_its_start_time(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    r = api.run_studies({"a": {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}})
    assert r["ok"], r
    f = config.out_dir() / r["request"]
    for _ in range(200):
        st = store.read_json(f / "state.json")
        if st.get("pid_started"):
            break
        time.sleep(0.05)
    assert st.get("pid_started")                                 # beside the runner's pid
    for _ in range(300):
        if store.read_json(f / "state.json").get("state") in runner.FINAL:
            break
        time.sleep(0.1)
