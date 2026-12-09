"""winsetup.py — what the Windows installer does beyond copying files (installer/phnt.nsi calls it).

The installer puts a private Python (python.org's embeddable build, with every dependency already in its
Lib/site-packages) in <install>/python and the launchers in <install>/bin. Then it runs, with that Python:

  python -m phenom_translator.winsetup install [--path] [--compile] [--machine --admins "DOM\\a;DOM\\b"]
  python -m phenom_translator.winsetup uninstall [--machine]
  python -m phenom_translator.winsetup check

--machine (2026.12.03.17, the per-machine installer in C:\\Program Files\\phnt, run elevated): the PATH is the
machine's (every account, and SSH logins); the facility folder is set up (`facility.init`: C:\\ProgramData\\phnt with
this account's data copied in, live\\, the certificate, a first policy) with this account and --admins as admins;
connect.txt gives `phnt-mcp` (on the PATH) for the entry; the folder's permissions are set again last, so that every
file made here takes them (ls6t's order).

install:   checks that every package imports and that the MCP server starts; looks for PyPhenom (the instrument's
           own, never shipped: PyPhenom.pyd in C:\\Program Files\\Python312\\DLLs on the XL's PC, loaded by this
           Python from there); precompiles the packages (--compile); adds <install>/bin to the user's PATH (--path);
           writes connect.txt in PHNT_HOME: how the Claude app on another computer starts phnt here over SSH.
uninstall: removes the PATH entry. The profile and the results (PHNT_HOME, PHNT_OUT) are kept.
check:     the imports only.
Exit codes: 0 done, 1 failed, 2 done with warnings (the installer then asks to read its details).
Without --machine nothing here needs administrator rights (the per-user install of before 2026.12.03.17). ls6t's
winsetup is the model; phnt connects no app on this PC (the Claude app does not run on Windows 10): `phnt connect`
writes the entry for the other computer.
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


MACHINE_ENV = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


def _env_key(machine: bool):
    import winreg
    return (winreg.HKEY_LOCAL_MACHINE, MACHINE_ENV) if machine else (winreg.HKEY_CURRENT_USER, "Environment")


def _user_path(machine: bool = False) -> tuple[str, int]:
    import winreg
    root, sub = _env_key(machine)
    with winreg.OpenKey(root, sub) as k:
        try:
            v, t = winreg.QueryValueEx(k, "Path")
            return v, t
        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ


def _set_user_path(value: str, kind: int, machine: bool = False):
    import ctypes
    import winreg
    root, sub = _env_key(machine)
    with winreg.OpenKey(root, sub, 0, winreg.KEY_SET_VALUE) as k:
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
    for mod in ("numpy", "mcp", "phenom_translator", "lab_translator", "cryptography", "segno"):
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


def write_connect(python: Path, log: Log, on_path: bool = False) -> Path | None:
    from phenom_translator import config, connect
    try:
        p = config.home() / "connect.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(connect.text(connect.instructions(python=str(python), on_path=on_path)), encoding="utf-8")
        log(f"how to connect from another computer (the Claude app on your Mac): {p}")
        return p
    except OSError as exc:
        log.warn(f"connect.txt not written ({exc}): run `phnt connect` later")
        return None


def split_admins(text: str | None) -> list:
    """The installer's Admins box: accounts separated by ';' (or ',' or new lines)."""
    import re
    return [x.strip() for x in re.split(r"[;,\n]", text or "") if x.strip()]


def facility_setup(admins: list, log: Log) -> bool:
    """The facility folder (facility.init, as `phnt admin init`), then this account and the installer's admins
    merged into the policy's admins (compared with facility.norm, the existing ones kept, a log line naming who was
    added). Returns False when it could not be set up (a warning: phnt still runs, in single mode)."""
    from phenom_translator import config, facility
    try:
        r = facility.init()
    except Exception as exc:  # noqa: BLE001
        log.warn(f"the facility folder was not set up ({type(exc).__name__}: {exc}): run `phnt admin init` in an "
                 "elevated PowerShell")
        return False
    log(f"facility folder {r['facility']}: {'made' if r['made'] else 'already there'}; "
        f"{r['copied']} file(s) copied from this account's phnt folder, {r['already_there']} kept as they were; "
        f"moved into live\\: {', '.join(r.get('moved_to_live') or []) or 'nothing'}; certificate {r.get('certificate')}")
    try:
        from phenom_translator import profile
        pol, why = facility.load_policy(profile.load())
        if pol is None:
            log.warn(f"the policy does not load ({'; '.join(why)}): the admins were not added; fix it on the admin page")
            return True
        have = {facility.norm(a) for a in pol.get("admins") or []}
        want = [facility.current_user()] + list(admins)
        new = [a for a in want if facility.norm(a) not in have]
        if new:
            pol["admins"] = list(pol.get("admins") or []) + new
            facility.save_policy(pol, f"admins added by the installer: {', '.join(new)}")
            log(f"admins: added {', '.join(new)} (now {', '.join(pol['admins'])})")
        else:
            log(f"admins: {', '.join(pol.get('admins') or [])} (unchanged)")
    except Exception as exc:  # noqa: BLE001
        log.warn(f"the admins were not added ({type(exc).__name__}: {exc}): add them on the admin page")
    log(f"PHNT_HOME and PHNT_PROFILE are ignored on this PC from now on: the instrument's state is in "
        f"{config.facility_dir()}")
    return True


def facility_acls(log: Log):
    """The facility folder's permissions, last (every file made above takes them): Users read everywhere, change only
    live\\ and their own usage file; Administrators and SYSTEM full control (facility.acl_plan)."""
    from phenom_translator import config, facility
    if not config.facility_active():
        return
    for r in facility.apply_acls():
        if r.get("error") or r.get("exit") not in (0, None):
            log.warn(f"permissions: {r['cmd']} -> {r.get('error') or r.get('exit')}")
        else:
            log(f"permissions: {r['cmd']} -> 0")


def install(python: Path, bindir: Path, add_path: bool, compile_: bool, log: Log, machine: bool = False,
            admins: list | None = None) -> int:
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
    if machine:
        facility_setup(admins or [], log)
    if add_path:
        try:
            cur, kind = _user_path(machine)
            new, changed = path_add(cur, str(bindir))
            if changed:
                _set_user_path(new, kind, machine)
                log(f"PATH ({'every account' if machine else 'this account'}): added {bindir} (new terminals and SSH "
                    "logins see it)")
            else:
                log(f"PATH: {bindir} already there")
        except Exception as exc:  # noqa: BLE001
            log.warn(f"PATH not changed ({exc}): use the Start menu's 'phnt PowerShell'")
    write_connect(python, log, on_path=machine and add_path)
    if machine:
        facility_acls(log)
    return 2 if log.warnings else 0


def uninstall(bindir: Path, log: Log, machine: bool = False) -> int:
    for m in ((True, False) if machine else (False,)):
        try:
            cur, kind = _user_path(m)
            new, changed = path_remove(cur, str(bindir))
            if changed:
                _set_user_path(new, kind, m)
                log(f"PATH ({'every account' if m else 'this account'}): removed {bindir}")
        except Exception as exc:  # noqa: BLE001
            log.warn(f"PATH not changed ({exc})")
    log("kept: the profile, the discoveries and the results (PHNT_HOME, PHNT_OUT"
        + (", and the facility folder C:\\ProgramData\\phnt" if machine else "")
        + "); remove the 'phnt' entry from the Claude app on the other computer yourself")
    return 2 if log.warnings else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="winsetup", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "check"])
    ap.add_argument("--path", action="store_true", help="add the launchers' folder to the user's PATH")
    ap.add_argument("--compile", action="store_true", help="precompile the packages")
    ap.add_argument("--python", help="the Python the server runs with (default: this one)")
    ap.add_argument("--bin", help="the launchers' folder (default: <python>/../bin)")
    ap.add_argument("--machine", action="store_true", help="the per-machine install (elevated): machine PATH, facility")
    ap.add_argument("--admins", default="", help="more admins for the policy, separated by ';' (with --machine)")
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
        return install(python, bindir, a.path, a.compile, log, a.machine, split_admins(a.admins))
    return uninstall(bindir, log, a.machine)


if __name__ == "__main__":
    sys.exit(main())
