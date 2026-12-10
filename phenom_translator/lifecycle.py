"""lifecycle.py: phnt's processes ending when they should, through labt's (2026.12.09.10, ADOPTING_LABT.md step 8;
phnt's own first version, 2026.12.01, became labt's through dsxt).

- The installer's request: the setup must end phnt's processes before it replaces their files, and cannot always see
  or end them (on a PC where the account is an administrator, the processes Windows' SSH server starts run elevated:
  2026-12-01, python.exe stayed in use). So the setup writes `<this Python's folder>\\phnt-exit` and every
  long-running phnt process started before it ends by itself within a second or two (`watch_exit`): the MCP server,
  the panels and their feeds, the session window. A runner does not just end: its watchdog treats the file as STOP
  (`exit_requested`), so the request stops cleanly first. With a pip install nobody writes it.
- The MCP server outliving its SSH connection (dsxt, 2026-12-09: four servers left running with the Claude app
  closed, holding the files pip had to replace): in stdio mode `watch_parents` ends it when a process above it is gone.
"""
from __future__ import annotations

from lab_translator.lifecycle import STARTED, Lifecycle

LIFE = Lifecycle("phnt")
NAME = "phnt-exit"


def exit_file():
    return LIFE.exit_file()


def exit_requested(since: float = STARTED) -> bool:
    return LIFE.exit_requested(since)


def watch_exit(every_s: float = 1.0, on_exit=None):
    return LIFE.watch_exit(every_s, on_exit)


ancestors = Lifecycle.ancestors
gone = Lifecycle.gone


def watch_parents(every_s: float = 5.0, on_gone=None, chain=None):
    return LIFE.watch_parents(every_s, on_gone, chain)
