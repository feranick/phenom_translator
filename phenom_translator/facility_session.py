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


class Panel(webpanel.NetPanel):
    """What labt's session window and its browser panel show of phnt (view, stop, answer, close; page)."""

    def __init__(self, every_s: float = 1.0):
        super().__init__(panel.Local(every_s), where="this PC")

    def view(self, query: dict | None = None) -> dict:
        v = super().view(query)
        v["rows"] = [[r[0], r[1]] for r in v.get("rows") or [] if len(r) >= 2]
        if _before_this_session(v.get("request") or {}):
            # a request that ended before this session began (yesterday's, another account's) is not this
            # session's: the window shows none (2026.12.10.5: it showed the account's last request of the day before)
            v["request"] = panel.request_view({})
        return v

    def stop(self, request):
        from . import api, runner
        runner.write_stop(request or "*", by=WHERE)
        if request:
            api.cancel(request, by=WHERE)

    def answer(self, request, yes: bool, body: dict | None = None):
        """The window's Yes / No (labt passes the request it showed as body) or the browser panel's: only for the
        question shown (its question_id); otherwise refused, the error shown where the click was."""
        from . import api
        r = api.confirm(request, "yes" if yes else "no", by=WHERE, question_id=(body or {}).get("question_id"))
        return r if not r.get("ok") else None

    def close(self):
        self.src.close()


def main(port: int | None = None, network_host: str | None = None, console: bool = False) -> int:
    """`phnt session` (the window) or `phnt session --no-window` (the line printed)."""
    from lab_translator import sessions
    from . import lifecycle
    lifecycle.watch_exit()             # the installer's request to end (it may not see this process)
    try:
        ensure_cert()                  # phnt's own certificate (cert.pem) adopted first: its fingerprint stays
    except Exception:  # noqa: BLE001 - labt makes one if it must; the window says what failed
        pass
    with_instructions()
    p = Panel(1.0)
    if console:
        try:
            return sessions.run_console(FAC, port, network_host, p)
        finally:
            p.close()
    from lab_translator import sessionui
    return sessionui.main(lambda: sessions.Session(FAC, port=port, network_host=network_host, panel=p), p)
