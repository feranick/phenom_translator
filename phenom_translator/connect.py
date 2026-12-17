"""connect.py — how an LLM app reaches phnt's MCP server.

The Claude app does not run on the XL's PC (Windows 10): it runs on another computer and starts phnt's MCP server
on the instrument PC over SSH, the MCP messages going over the SSH connection's stdin and stdout (README, "From
another computer, over SSH"; INSTALL.md). This module writes the entry for that app with this installation's Python,
this PC's name and this Windows user, and checks that the server starts here.

  phnt connect                   the SSH check command and the Claude app entry, for the other computer
  phnt connect --user U --host H the same with another user or host name
  phnt connect check             starts this installation's MCP server as an app would and lists its tools
"""
from __future__ import annotations

import asyncio
import getpass
import json
import os
import socket
import sys

SERVER_ARGS = ["-m", "phenom_translator.mcp_server"]
TOOLS = ["cancel", "confirm", "element_colors", "end_survey", "get_file", "get_image", "holder_map", "instrument",
         "jobs", "overlay", "panel_access", "run_studies", "sample_exchange", "start_survey", "study_format",
         "study_status", "survey_format", "survey_status", "validate_studies", "validate_survey"]


def this_user() -> str:
    return os.environ.get("USERNAME") or getpass.getuser()


def this_host() -> str:
    """The PC's full name (e.g. sem-pc.example.edu), or its short name when it has no domain."""
    try:
        name = socket.getfqdn()
    except OSError:
        name = ""
    return name if name and name not in ("localhost", "localhost.localdomain") else socket.gethostname()


def remote_command(python: str, on_path: bool = False, access_user: bool = False) -> str:
    """The command line the SSH server runs (Windows OpenSSH runs it with cmd.exe): `phnt-mcp` when the per-machine
    installer put it on every account's PATH (2026.12.03.17), else the Python's path quoted (it may hold a space)."""
    cmd = "phnt-mcp" if on_path else f'"{python}" ' + " ".join(SERVER_ARGS)
    return cmd + (" --access user" if access_user else "")


def machine_installed(python: str) -> bool:
    """This Python is the per-machine installer's (C:\\Program Files\\phnt\\python), whose bin\\ is on the PATH."""
    pf = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    try:
        return os.path.normcase(os.path.abspath(python)).startswith(os.path.normcase(os.path.join(pf, "phnt")) + os.sep)
    except (TypeError, ValueError):
        return False


def remote_entry(user: str, host: str, python: str, on_path: bool = False, access_user: bool = False) -> dict:
    """The Claude app's mcpServers entry on the other computer. -T: no terminal; -x: no X11 forwarding (an SSH config
    may ask for it and Windows refuses, 2026-12-01); BatchMode: fail at once instead of asking for a password (the
    app cannot answer); ServerAliveInterval: notice a dropped connection."""
    return {"command": "ssh",
            "args": ["-T", "-x", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", f"{user}@{host}",
                     remote_command(python, on_path, access_user)]}


def local_entry(python: str) -> dict:
    """An app on this PC (Windows 11, or a later Claude app that runs on Windows 10)."""
    return {"command": python, "args": list(SERVER_ARGS)}


def instructions(user: str | None = None, host: str | None = None, python: str | None = None,
                 on_path: bool | None = None) -> dict:
    user, host, python = user or this_user(), host or this_host(), python or sys.executable
    if on_path is None:
        on_path = machine_installed(python)
    check = (f"ssh -x {user}@{host} phnt instrument status" if on_path
             else f"ssh -x {user}@{host} '\"{python}\" -m phenom_translator.cli instrument status'")
    return {"user": user, "host": host, "python": python, "check": check, "on_path": on_path,
            "remote": {"mcpServers": {"phnt": remote_entry(user, host, python, on_path)}},
            "remote_user_view": {"mcpServers": {"phnt-user": remote_entry(user, host, python, on_path, True)}},
            "local": {"mcpServers": {"phnt": local_entry(python)}}}


def text(info: dict) -> str:
    entry = json.dumps({"phnt": info["remote"]["mcpServers"]["phnt"]}, indent=2)[1:-1].strip("\n")
    return f"""Using phnt from another computer (the Claude app on your Mac), over SSH
==========================================================================
phnt's MCP server runs here, on {info['host']}, as {info['user']}, with
  {info['python']}

1. This PC needs the OpenSSH server, and your other computer's public key here (INSTALL.md, "From another
   computer, over SSH").

2. On the other computer, in a terminal, check that phnt reads the instrument over SSH:

   {info['check']}

   It prints the instrument's status ("ok": true). The first time, answer "yes" to the host key question.

3. In the Claude app on the other computer: Settings > Developer > Edit config. Inside "mcpServers": {{ ... }},
   add this entry (with a comma between it and any other entry):

{entry}

   If the file has no servers yet, its whole content is:

{json.dumps(info['remote'], indent=2)}

   Then quit the app completely and open it again. In a new chat: "What is the state of the Phenom?"

   To see what a facility user sees (their kinds and caps, only their own requests), a second entry:

{json.dumps({"phnt-user": info["remote_user_view"]["mcpServers"]["phnt-user"]}, indent=2)[1:-1].strip(chr(10))}

4. The operator panel on the other computer (optional; the SEM's state live, the request, STOP, Yes/No): with phnt
   and a Python with tkinter there (pip install git+https://github.com/feranick/phenom_translator; on a Mac,
   python.org's Python, or Homebrew's with brew install python-tk):

   phnt panel --ssh {info['user']}@{info['host']}

If a newer phnt is installed in the same folder, nothing changes here. If the PC's name or your user name is
different from the one above, run: phnt connect --host NAME --user NAME
"""


def check(python: str | None = None, timeout_s: float = 60.0) -> dict:
    """Starts the MCP server with this Python as an app would (stdio), and lists its tools."""
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError as e:
        return {"ok": False, "error": f"the mcp package is missing ({e})"}
    params = StdioServerParameters(command=python or sys.executable, args=list(SERVER_ARGS), env=dict(os.environ))

    async def go():
        import anyio      # the MCP client's task groups: asyncio.wait_for around them fails (2026-12-01)
        with anyio.fail_after(timeout_s):
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    init = await s.initialize()
                    tools = sorted(t.name for t in (await s.list_tools()).tools)
                    info = getattr(init, "serverInfo", None) or getattr(init, "server_info", None)
                    return getattr(info, "name", None), tools

    try:
        name, tools = asyncio.run(go())
    except BaseException as e:  # noqa: BLE001 - an ExceptionGroup: say what is inside
        inner = getattr(e, "exceptions", None)
        e = inner[0] if inner else e
        if isinstance(e, KeyboardInterrupt):
            raise
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    missing = [t for t in TOOLS if t not in tools]
    return {"ok": not missing, "server": name, "tools": tools,
            **({"error": f"tools missing: {missing}"} if missing else {})}
