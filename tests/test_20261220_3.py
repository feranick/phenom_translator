"""phnt 2026.12.20.3: no watcher that ends its process is left running inside pytest (conftest), and the
instructions say again that a survey takes one Yes."""
import io
import threading

from phenom_translator import lifecycle, mcp_server, panel


def _watchers():
    return [t.name for t in threading.enumerate() if t.name.endswith(("-exit-watch", "-parent-watch"))]


def test_the_feed_inside_pytest_leaves_no_watcher():
    before = _watchers()
    assert panel.feed(every_s=0.05, out=io.StringIO(), inp=io.StringIO("")) == 0
    assert _watchers() == before


def test_the_watchers_are_off_in_tests_and_tested_in_their_own_processes():
    assert lifecycle.watch_exit() is None and lifecycle.watch_parents() is None


def test_a_survey_takes_one_yes():
    text = " ".join(mcp_server.INSTRUCTIONS.split())
    assert "start_survey for one Yes" in text and len(mcp_server.INSTRUCTIONS) < 3000
