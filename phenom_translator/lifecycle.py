"""lifecycle.py — the installer's request to phnt's own processes: end now.

The setup must end phnt's processes before it replaces their files. It cannot always see or end them: on a PC where
the account is an administrator, the processes Windows' SSH server starts (the MCP server the Claude app on another
computer runs, a panel feed) run elevated, and the setup runs without elevation (2026-12-01, 2026.12.01.17: "no phnt
process is running", yet python.exe stayed in use). So the request goes the other way: the setup writes
`<this Python's folder>\\phnt-exit` and every long-running phnt process started before it ends by itself within a
second or two (`watch_exit`): the MCP server (the app shows it disconnected), the panels and their feeds. A runner
does not just end: its watchdog treats the file as STOP (`exit_requested`), so the request stops cleanly first.

The file sits next to this Python (`sys.prefix`), which only phnt's own installation uses; with a pip install
nobody writes it.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

NAME = "phnt-exit"
STARTED = time.time()           # this process (the module is imported at start)


def exit_file() -> Path:
    return Path(sys.prefix) / NAME


def exit_requested(since: float = STARTED) -> bool:
    """True when the setup asked phnt's processes started before it to end."""
    try:
        return exit_file().stat().st_mtime >= since - 1.0
    except OSError:
        return False


def watch_exit(every_s: float = 1.0, on_exit=None) -> threading.Thread:
    """A daemon thread: when the setup asks, run on_exit (best effort) and end this process."""
    def loop():
        while True:
            time.sleep(every_s)
            if exit_requested():
                try:
                    if on_exit:
                        on_exit()
                finally:
                    sys.stderr.write("phnt: ending, the setup is replacing phnt's files\n")
                    sys.stderr.flush()
                    os._exit(0)
    t = threading.Thread(target=loop, name="phnt-exit-watch", daemon=True)
    t.start()
    return t
