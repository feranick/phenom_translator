"""2026.12.17.2: the session window's own buttons (labt 2026.12.17.1's actions): Unload sample / Load sample for an
admin, from the reads the window already has; actions() never waits (the admin check is read off the window's thread
and cached); act() starts the sample exchange's request, which refuses by itself for a user or a busy instrument."""
import threading
import time

from lab_translator import sessionui

from phenom_translator import api, facility, facility_session, fake, runner_lock


def _panel(monkeypatch, user=False, slow_s=0.0):
    def is_user():
        time.sleep(slow_s)
        return user
    monkeypatch.setattr(facility, "is_user", is_user)
    return facility_session.Panel(0.05)


def _wait(fn, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return fn()


def test_an_admin_gets_the_button_that_fits(monkeypatch):
    p = _panel(monkeypatch)
    try:
        assert _wait(lambda: p.actions()) == [{"id": "unload", "label": "Unload sample"}]      # under the SEM
        fake.set_state(operational_mode="Loadpos", door="Open")
        assert _wait(lambda: p.actions() == [{"id": "load", "label": "Load sample"}])
        fake.set_state(operational_mode="SelectingNavCam")
        assert _wait(lambda: p.actions() == [])
        fake.set_state(operational_mode="LiveNavCam")
        assert _wait(lambda: p.actions() == [{"id": "unload", "label": "Unload sample"}])
        fake.set_state(instrument_mode="Standby")
        assert _wait(lambda: p.actions() == [])
        # labt's own reading of them: the window's buttons
        fake.set_state(instrument_mode="Operational", operational_mode="LiveSem")
        assert _wait(lambda: sessionui.panel_actions(p) == [{"id": "unload", "label": "Unload sample",
                                                             "enabled": True}])
    finally:
        p.close()


def test_a_user_gets_none(monkeypatch):
    p = _panel(monkeypatch, user=True)
    try:
        time.sleep(0.5)
        assert p._admin is False and p.actions() == []
    finally:
        p.close()


def test_actions_never_wait_on_the_admin_check(monkeypatch):
    p = _panel(monkeypatch, slow_s=2.0)                 # the policy on a slow share
    try:
        t = time.time()
        assert p.actions() == [] and time.time() - t < 0.1          # not known yet: no buttons, no wait
        assert _wait(lambda: p.actions(), timeout=10)              # known once the check ends, off this thread
        t = time.time()
        for _ in range(20):
            p.actions()
        assert time.time() - t < 0.2
    finally:
        p.close()


def test_act_starts_the_exchange_or_says_why_not(monkeypatch):
    calls = []
    monkeypatch.setattr(api, "exchange", lambda action, then="navcam": calls.append(action) or
                        {"ok": True, "request": "run_x"})
    p = _panel(monkeypatch)
    try:
        assert p.act("unload") == {"ok": True, "request": "run_x"} and calls == ["unload"]
        assert sessionui.act(p, "load", "Load sample") == "Load sample: request run_x started"
        assert calls == ["unload", "load"]
        r = p.act("eject")
        assert not r["ok"] and "no action" in r["error"] and calls == ["unload", "load"]
    finally:
        p.close()


def test_act_refuses_while_a_request_holds_the_instrument(monkeypatch):
    monkeypatch.setattr(api, "_window_open", lambda: True)
    p = _panel(monkeypatch)
    try:
        runner_lock.take_lock("run_from_the_chat")          # a chat's request started the moment of the click
        r = p.act("unload")
        assert not r["ok"] and "run_from_the_chat" in r["error"], r
        line = sessionui.act(p, "unload", "Unload sample")
        assert "run_from_the_chat" in line and "started" not in line
    finally:
        runner_lock.release_lock("run_from_the_chat")
        p.close()


def test_act_refuses_a_user(monkeypatch):
    monkeypatch.setattr(api, "_window_open", lambda: True)
    p = _panel(monkeypatch, user=True)
    try:
        r = p.act("unload")
        assert not r["ok"] and "for the instrument's admins" in r["error"]
    finally:
        p.close()
    assert threading.active_count() < 50
