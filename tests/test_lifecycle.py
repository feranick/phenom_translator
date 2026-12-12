"""The setup's request to end (python\\phnt-exit): phnt's processes end by themselves, a request stops cleanly
(2026-12-01: the setup could neither see nor end the Claude app's server started over SSH as an administrator)."""
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from phenom_translator import api, fake, lifecycle, runner, store

ROOT = Path(__file__).resolve().parents[1]
IMG = {"kind": "image", "setup": {"kv": 10, "spot": "Image"},
       "acquire": {"size_px": [256, 192], "frames": 1, "hfw_um": 300}}


def test_only_a_request_newer_than_the_process_counts(tmp_path, monkeypatch):
    p = tmp_path / lifecycle.NAME
    monkeypatch.setattr(lifecycle.LIFE, "prefix", tmp_path)          # labt's Lifecycle("phnt"): <prefix>/phnt-exit
    assert lifecycle.exit_file() == p
    assert not lifecycle.exit_requested(time.time())                  # no file
    p.write_text("1")
    assert lifecycle.exit_requested(time.time())                      # written now: a process started now ends
    assert not lifecycle.exit_requested(time.time() + 60)            # a process started after it does not


def test_a_process_ends_by_itself_when_the_setup_asks(tmp_path):
    p = tmp_path / lifecycle.NAME
    code = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(ROOT)!r})
        from pathlib import Path
        from phenom_translator import lifecycle
        lifecycle.LIFE.prefix = Path({str(tmp_path)!r})
        lifecycle.watch_exit(every_s=0.2)
        print("up", flush=True)
        time.sleep(30)
        print("not ended", flush=True)
    """)
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "up"
    time.sleep(0.3)
    t0 = time.time()
    p.write_text("1")
    out, err = proc.communicate(timeout=10)
    assert proc.returncode == 0 and "not ended" not in out and time.time() - t0 < 3
    assert "setup is replacing" in err


def test_a_running_request_stops_cleanly_on_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    p = tmp_path / lifecycle.NAME
    monkeypatch.setattr(lifecycle.LIFE, "prefix", tmp_path)
    fake.set_state(acq_time_s=5.0)
    f = api._new_folder()
    store.write_json(f / "request.json", {"request": f.name, "studies": {"a": IMG, "b": IMG}})
    store.write_json(f / "state.json", {"request": f.name, "state": "queued"})
    t = threading.Thread(target=lambda: runner.Run(f).run(), daemon=True)
    t.start()
    end = time.time() + 10
    while store.read_json(f / "state.json").get("state") != "running" and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.3)
    p.write_text("1")
    t.join(20)
    res = store.read_json(f / "results.json")
    assert res["state"] == "stopped" and "setup" in res["stopped"]
    assert res["studies"]["b"]["not_started"] and res["studies"]["b"]["message"] == "STOP before it started"
    s = fake.state()
    assert abs(s["high_tension_v"]) == 15000.0 and not s["exclusive"]["held"] and runner.lock_holder() is None


@pytest.mark.parametrize("module,call", [("mcp_server", "lifecycle.watch_exit()"), ("panel", "lifecycle.watch_exit()"),
                                         ("webpanel", "lifecycle.watch_exit()"),
                                         ("facility_session", "lifecycle.watch_exit()"),
                                         ("mcp_server", "lifecycle.watch_parents()")])
def test_long_running_entry_points_watch_for_it(module, call):
    assert call in (ROOT / "phenom_translator" / f"{module}.py").read_text(encoding="utf-8")


def test_the_setup_writes_it_and_offers_to_end_the_rest_as_administrator():
    ps1 = (ROOT / "installer" / "phnt-end.ps1").read_text(encoding="utf-8")
    nsi = (ROOT / "installer" / "phnt.nsi").read_text(encoding="utf-8")
    assert "python\\phnt-exit" in ps1 and ps1.index("phnt-exit") < ps1.index("Stop-Process")
    assert "cannot inspect" in ps1 and "Wait-Free" in ps1
    assert 'ExecShellWait "runas"' in nsi and "${Silent}" in nsi and "!macro PhntLocked" in nsi


def test_the_mcp_server_ends_when_the_process_that_started_it_is_gone(tmp_path):
    """Step 8 (labt's watch_parents): a stdio server whose launcher ended (an SSH session closed) ends too."""
    code = textwrap.dedent(f"""
        import subprocess, sys
        c = "import sys, time; sys.path.insert(0, {str(ROOT)!r}); from phenom_translator import lifecycle; " \\
            "assert lifecycle.watch_parents(every_s=0.2); print('up', flush=True); time.sleep(30); print('not ended')"
        p = subprocess.Popen([sys.executable, "-c", c], stdout=open({str(tmp_path / 'out.txt')!r}, "w"),
                             stderr=subprocess.STDOUT)
        import time, pathlib
        while "up" not in pathlib.Path({str(tmp_path / 'out.txt')!r}).read_text():
            time.sleep(0.05)                                  # it has noted this process above it
        print(p.pid, flush=True)
    """)
    launcher = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    pid = int(launcher.stdout.split()[0])
    import psutil
    end = time.time() + 15
    while "process that started" not in (tmp_path / "out.txt").read_text() and time.time() < end:
        time.sleep(0.1)
    time.sleep(0.3)
    gone = not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    out = (tmp_path / "out.txt").read_text()
    assert gone and "up" in out and "not ended" not in out and "process that started this one" in out, out
