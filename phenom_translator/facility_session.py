"""facility_session.py: `phnt session` on a facility PC, through labt's session and its window.

labt's window shows whose session it is and until when, the line to pair a chat (with its QR code), the instrument
now and the request with its question (Yes after 3 s, No) and STOP; phnt gives the instrument's part through
`Panel`: the same reads, request line and question as the operator panel (panel.Local), and its page for the browser
panel on the session's port (the one-time link from the chat's panel_access).

End session: the chat loses access at once; a running request runs on in its own runner process (nothing the runner
needs lives in the session's process), puts the instrument back and ends by itself.

phnt opens no windows of its own during a request (the operator panel is a separate program a person starts), so
the session window is the only one with STOP and the question (ADOPTING_LABT.md step 5.7).
"""
from __future__ import annotations

from . import panel, webpanel
from .facility import FAC, ensure_cert, with_instructions

WHERE = "the session window at the PC"


def _before_this_session(rq: dict) -> bool:
    """The request shown ended before the session running in this process began."""
    import time
    from lab_translator import sessions
    s = sessions.active()
    if not rq.get("request") or rq.get("can_stop") or rq.get("can_answer") or s is None:
        return False
    try:
        ended = time.mktime(time.strptime(str(rq.get("updated")), "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return False
    return ended < float(s.started) - 1.0


ACTIONS = {"unload": "Unload sample", "load": "Load sample"}
ADMIN_EVERY_S = 300.0


class Panel(webpanel.NetPanel):
    """What labt's session window and its browser panel show of phnt (view, stop, answer, close; page), and the
    window's own buttons (labt 2026.12.17.1): Unload sample / Load sample for an admin (2026.12.17.2)."""

    def __init__(self, every_s: float = 1.0):
        super().__init__(panel.Local(every_s), where="this PC")
        import threading
        self._admin = None                 # unknown until the first check: no buttons meanwhile
        self._admin_done = threading.Event()
        threading.Thread(target=self._admin_watch, name="admin-check", daemon=True).start()

    def _admin_watch(self):
        """Whether this session's account is an admin (the policy on the share): read here, off the window's thread,
        at the start and every ADMIN_EVERY_S, so actions() never waits on it."""
        from . import facility
        while not self._admin_done.is_set():
            try:
                self._admin = not facility.is_user()
            except Exception:  # noqa: BLE001 - not known: no buttons
                self._admin = None
            self._admin_done.wait(ADMIN_EVERY_S)

    def actions(self) -> list:
        """The window's buttons, every second on its thread (never waits): for an admin, Unload sample while the
        sample is under the SEM or the NavCam, Load sample while it is at the loading position, from the reads the
        window already has; none otherwise (labt hides them while a request runs)."""
        from . import config
        if self._admin is not True or config.mode() == "ui":
            return []
        r = getattr(self.src, "reader", None)
        if r is None:
            s = {}
        elif hasattr(r, "snapshot"):
            full, quick = r.snapshot()[:2]
            s = panel.merge(full, quick)
        else:
            s = panel.merge(r.full, r.quick)
        if s.get("instrument_mode") != "Operational":
            return []
        om = s.get("operational_mode")
        if om == "Loadpos":
            return [{"id": "load", "label": ACTIONS["load"]}]
        if om in ("LiveSem", "LiveNavCam"):
            return [{"id": "unload", "label": ACTIONS["unload"]}]
        return []

    def act(self, action_id: str) -> dict:
        """A click (labt runs it in a thread of its own): the sample exchange's request, whose question then shows in
        this window as usual. api.exchange refuses by itself for a user, with a request running (the buttons hide
        then, but a chat's may start the moment of the click), with a survey active; a request that starts between
        its check and the runner's is refused by the runner's lock."""
        from . import api
        if action_id not in ACTIONS:
            return {"ok": False, "error": f"no action {action_id!r}"}
        return api.exchange(action_id)

    def view(self, query: dict | None = None) -> dict:
        v = super().view(query)
        v["rows"] = [[r[0], r[1]] for r in v.get("rows") or [] if len(r) >= 2]
        if _before_this_session(v.get("request") or {}):
            # a request that ended before this session began (yesterday's, another account's) is not this
            # session's: the window shows none (2026.12.10.5: it showed the account's last request of the day before)
            v["request"] = panel.request_view({})
        return v

    def stop(self, request):
        from . import api, runner_lock
        runner_lock.write_stop(request or "*", by=WHERE)
        if request:
            api.cancel(request, by=WHERE)

    def answer(self, request, yes: bool, body: dict | None = None):
        """The window's Yes / No (labt passes the request it showed as body) or the browser panel's: only for the
        question shown (its question_id); otherwise refused, the error shown where the click was."""
        from . import api
        r = api.confirm(request, "yes" if yes else "no", by=WHERE, question_id=(body or {}).get("question_id"))
        return r if not r.get("ok") else None

    def close(self):
        self._admin_done.set()
        self.src.close()


def main(port: int | None = None, network_host: str | None = None, console: bool = False) -> int:
    """`phnt session` (the window) or `phnt session --no-window` (the line printed)."""
    from lab_translator import bridge as B, sessions
    from . import config, lifecycle
    lifecycle.watch_exit()             # the installer's request to end (it may not see this process)
    try:
        ensure_cert()                  # phnt's own certificate (cert.pem) adopted first: its fingerprint stays
    except Exception:  # noqa: BLE001 - labt makes one if it must; the window says what failed
        pass
    with_instructions()
    ui_br = None
    if config.mode() == "ui":
        from . import ui_bridge
        cl = ui_bridge.client(config.ui_bridge_dir())
        if not cl.alive()[0]:
            ui_br, _ = ui_bridge.start_background(kind="session")
    p = Panel(1.0)
    try:
        if console:
            return sessions.run_console(FAC, port, network_host, p)
        from lab_translator import sessionui
        return sessionui.main(lambda: sessions.Session(FAC, port=port, network_host=network_host, panel=p), p)
    finally:
        p.close()
        if ui_br is not None:
            from . import runner_lock
            ui_br.end_when_free(holding=lambda: runner_lock.request_active() is not None)
