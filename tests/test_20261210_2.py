"""2026.12.10.2: labt 2026.12.10.3. On the Phenom (10 Dec) a session ended by a log-off kept its record
(live\\session.json); after the account logged in again Windows had given the session's pid to another process, labt
took that for the session still running, and `phnt session` refused: "WIN\\ferralis has the Phenom (a session since
10:14, until 22:14)". labt now keeps each session's process start time and tells a reused pid apart; a record written
before (no start time) is stale when its pid belongs to a process started after the record was made."""
import subprocess
import sys
import time

from lab_translator import sessions

from phenom_translator import facility, store
from test_session import fac  # noqa: F401 - fixture


def test_a_session_ended_by_a_log_off_does_not_block_the_next(fac):  # noqa: F811
    files = sessions.Files(facility.FAC)
    s = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
    rec = s.to_dict()
    sessions._ACTIVE = None                                   # the log-off: the process gone without closing
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])   # the pid's new owner
    try:
        time.sleep(0.2)
        # as phnt 2026.12.10.1 wrote it (labt .26: no pid_started), an hour before, with the pid Windows gave away
        old = {k: v for k, v in rec.items() if k != "pid_started"}
        store.write_json(files.session_path(), {**old, "pid": other.pid, "started_at": time.time() - 3600})
        assert files.current() is None                        # not taken for a running session
        assert store.read_json(files.session_path())["ended"].startswith("ended without closing")
        s2 = sessions.Session(facility.FAC, port=0, network_host="127.0.0.1", serve=False)
        assert s2.user == facility.current_user()             # the same account's next session starts
        assert s2.to_dict()["pid_started"] is not None        # the new record keeps its process's start time
        s2.end("test over")
        s2.close(wait=False)
        outcomes = [r.get("outcome", "") for r in facility.read_usage() if r.get("type") == "session"]
        assert any(o.startswith("ended without closing") for o in outcomes), outcomes
    finally:
        other.kill()
        other.wait(10)
        s.close(wait=False)
