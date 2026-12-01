"""winsetup.py — what the Windows installer does beyond copying files (installer/phnt.nsi calls it).

The installer puts a private Python (python.org's embeddable build, with every dependency already in its
Lib/site-packages) in <install>/python and the launchers in <install>/bin. Then it runs, with that Python:

  python -m phenom_translator.winsetup install [--path] [--compile]
  python -m phenom_translator.winsetup uninstall
  python -m phenom_translator.winsetup check

install:   checks that every package imports and that the MCP server starts; looks for PyPhenom (the instrument's
           own, never shipped: PyPhenom.pyd in C:\\Program Files\\Python312\\DLLs on the XL's PC, loaded by this
           Python from there); precompiles the packages (--compile); adds <install>/bin to the user's PATH (--path);
           writes connect.txt in PHNT_HOME: how the Claude app on another computer starts phnt here over SSH.
uninstall: removes the PATH entry. The profile and the results (PHNT_HOME, PHNT_OUT) are kept.
check:     the imports only.
Exit codes: 0 done, 1 failed, 2 done with warnings (the installer then asks to read its details).
Nothing here needs administrator rights: everything is per user. ls6t's winsetup is the model; phnt connects no
app on this PC (the Claude app does not run on Windows 10): `phnt connect` writes the entry for the other computer.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path


def _norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p))).rstrip("\\/")


def path_add(current: str, d: str) -> tuple[str, bool]:
    """The PATH string with d appended (once). Returns (new, changed)."""
    parts = [p for p in (current or "").split(";") if p]
    if any(_norm(os.path.expandvars(p)) == _norm(d) for p in parts):
        return current or "", False
    return ";".join(parts + [str(d)]), True


def path_remove(current: str, d: str) -> tuple[str, bool]:
    parts = [p for p in (current or "").split(";") if p]
    keep = [p for p in parts if _norm(os.path.expandvars(p)) != _norm(d)]
    return ";".join(keep), len(keep) != len(parts)


def _user_path() -> tuple[str, int]:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        try:
            v, t = winreg.QueryValueEx(k, "Path")
            return v, t
        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ


def _set_user_path(value: str, kind: int):
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "Path", 0, kind or winreg.REG_EXPAND_SZ, value)
    res = ctypes.c_ulong()      # tell open programs (Explorer: new terminals) that the environment changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(res))


class Log:
    def __init__(self, logfile: Path | None):
        self.file = logfile
        self.warnings: list[str] = []

    def __call__(self, msg: str):
        print(msg, flush=True)
        if self.file:
            try:
                with open(self.file, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
            except OSError:
                pass

    def warn(self, msg: str):
        self.warnings.append(msg)
        self("WARNING: " + msg)


def check(log: Log) -> bool:
    ok = True
    for mod in ("numpy", "mcp", "phenom_translator"):
        try:
            m = __import__(mod)
            log(f"{mod} {getattr(m, '__version__', '')}".rstrip())
        except Exception as exc:  # noqa: BLE001
            log(f"FAILED: {mod}: {type(exc).__name__}: {exc}")
            ok = False
    if ok:
        try:
            from phenom_translator import mcp_server  # noqa: F401
            log("the MCP server loads")
        except Exception as exc:  # noqa: BLE001
            log(f"FAILED: {type(exc).__name__}: {exc}")
            ok = False
    return ok


def pyphenom(log: Log) -> bool:
    """PyPhenom is the instrument's (licensed, never shipped): found and imported here, or a warning that says
    where it was looked for. Importing it does not connect to the microscope."""
    from phenom_translator import adapter
    mod, info = adapter.find_pyphenom()
    if mod is not None:
        log(f"PyPhenom {info.get('version')}: {info.get('path')} (found by {info.get('found_by')})")
        return True
    log.warn(f"PyPhenom was not found ({info.get('error')}); looked in: {', '.join(map(str, info.get('searched', [])))}. "
             "phnt cannot read the instrument until it is: on the XL's PC it is C:\\Program Files\\Python312\\DLLs\\"
             "PyPhenom.pyd; elsewhere set PHNT_PYPHENOM to its folder (INSTALL.md). PHNT_MODE=fake works without it")
    return False


def write_connect(python: Path, log: Log) -> Path | None:
    from phenom_translator import config, connect
    try:
        p = config.home() / "connect.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(connect.text(connect.instructions(python=str(python))), encoding="utf-8")
        log(f"how to connect from another computer (the Claude app on your Mac): {p}")
        return p
    except OSError as exc:
        log.warn(f"connect.txt not written ({exc}): run `phnt connect` later")
        return None


def install(python: Path, bindir: Path, add_path: bool, compile_: bool, log: Log) -> int:
    from phenom_translator import __version__
    log(f"phnt {__version__}: Python {sys.version.split()[0]} at {python}")
    if not check(log):
        log("the installed packages do not load: the installation is incomplete")
        return 1
    pyphenom(log)
    try:
        import tkinter  # noqa: F401
        log(f"tkinter {tkinter.TkVersion}: the operator panel (phnt panel) can run")
    except Exception as exc:  # noqa: BLE001
        log(f"no tkinter ({exc}): the operator panel cannot run here; the chat asks and stops instead")
    if compile_:
        import compileall
        import re
        site = Path(python).parent / "Lib" / "site-packages"
        log(f"precompiling {site}")
        compileall.compile_dir(str(site), quiet=1, rx=re.compile(r"[\\/](tests?|testing)[\\/]"), workers=1)
    if add_path:
        try:
            cur, kind = _user_path()
            new, changed = path_add(cur, str(bindir))
            if changed:
                _set_user_path(new, kind)
                log(f"PATH: added {bindir} (new terminals see it)")
            else:
                log(f"PATH: {bindir} already there")
        except Exception as exc:  # noqa: BLE001
            log.warn(f"PATH not changed ({exc}): use the Start menu's 'phnt PowerShell'")
    write_connect(python, log)
    return 2 if log.warnings else 0


def uninstall(bindir: Path, log: Log) -> int:
    try:
        cur, kind = _user_path()
        new, changed = path_remove(cur, str(bindir))
        if changed:
            _set_user_path(new, kind)
            log(f"PATH: removed {bindir}")
    except Exception as exc:  # noqa: BLE001
        log.warn(f"PATH not changed ({exc})")
    log("kept: the profile, the discoveries and the results (PHNT_HOME, PHNT_OUT); remove the 'phnt' entry from the "
        "Claude app on the other computer yourself")
    return 2 if log.warnings else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="winsetup", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "check"])
    ap.add_argument("--path", action="store_true", help="add the launchers' folder to the user's PATH")
    ap.add_argument("--compile", action="store_true", help="precompile the packages")
    ap.add_argument("--python", help="the Python the server runs with (default: this one)")
    ap.add_argument("--bin", help="the launchers' folder (default: <python>/../bin)")
    a = ap.parse_args(argv)
    python = Path(a.python or sys.executable).resolve()
    bindir = Path(a.bin).resolve() if a.bin else python.parent.parent / "bin"
    log = Log(python.parent.parent / "install.log" if a.action in ("install", "uninstall") else None)
    if a.action == "check":
        return 0 if check(log) else 1
    if os.name != "nt":
        log("winsetup install/uninstall are for Windows")
        return 1
    if a.action == "install":
        return install(python, bindir, a.path, a.compile, log)
    return uninstall(bindir, log)


if __name__ == "__main__":
    sys.exit(main())
