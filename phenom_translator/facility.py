"""facility.py — phnt on a shared facility PC: who is asking (admin or user), the admin's policy, and the usage log.

Phase 2c, step 1 (2026-12-03), built the way ls6t built it (its USER_MODE_FOR_PHNT.md) so that users and admins see
the same thing on both instruments.

  The facility folder   config.facility_dir() (%ProgramData%\\phnt, PHNT_FACILITY), active when it holds
                        facility.json. Then every account's phnt works on it: the profile, the instrument lock, the
                        panel folder, everything phnt learns about the XL, the survey, the policy, the usage log.
                        Requests and results stay in each account's own PHNT_OUT.
  Three modes           single (no facility folder: as before), admin (an account in the policy's admins, or an
                        elevated Administrator), user (any other account, or PHNT_ACCESS=user, which only lowers
                        rights: an admin's second chat entry sees exactly what a user sees).
  The policy            policy.json: limits (each at most the profile's: the instrument's own, reviewed by a person),
                        defaults for accounts without a row, a row per account, the admins. Written only by an
                        elevated Administrator (the admin page, `phnt admin init`, the installer): atomic, logged in
                        policy_log.jsonl, the file's permissions set again after each write. Missing or invalid: every
                        user request is refused.
  What a user gets      effective(): for each limit the lowest of the instrument's, the policy's, the defaults' and
                        the account's own; apply_limits() puts them on a copy of the profile and validation runs as
                        always against it. Refusals say so in the policy's words and end "ask the instrument's admin".
  The usage log         usage/<account>.jsonl, a line per request (and per session, from step 2): who, when, how long,
                        the acquisition time, the kinds, the outcome. CSV for the admin page.

The limits are guardrails on what an LLM does through phnt, not a security boundary: a person with a Windows login at
the PC can use the Phenom UI anyway.
"""
from __future__ import annotations

import copy
import csv
import getpass
import io
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config, store

_POLICY_LOCK = threading.Lock()
_POLICY_RAW_CACHE: dict[str, tuple[tuple[int, int, int], tuple]] = {}
_POLICY_VAL_CACHE: dict[tuple, tuple] = {}


def clear_policy_cache() -> None:
    """Drop all cached policy reads and validations (used by tests)."""
    with _POLICY_LOCK:
        _POLICY_RAW_CACHE.clear()
        _POLICY_VAL_CACHE.clear()

ASK = "ask the instrument's admin"
VERSION = 1

# policy limit -> (profile limit, factor): the policy's units are a person's (hours), the profile's phnt's (minutes)
LIMITS = {
    "kv_max": ("kv_max", 1.0),
    "spot_max": ("spot_max", 1.0),
    "frames_max": ("frames_max", 1.0),
    "image_s_max": ("image_s_max", 1.0),
    "eds_live_s_max": ("eds_live_s_max", 1.0),
    "eds_points_max": ("eds_points_max", 1.0),
    "montage_tiles_max": ("montage_tiles_max", 1.0),
    "series_count_max": ("series_count_max", 1.0),
    "max_move_mm": ("max_move_mm", 1.0),
    "study_minutes_max": ("study_minutes_max", 1.0),
    "request_hours_max": ("request_minutes_max", 60.0),
}
# for the admin page and the refusals: what each limit is, and its unit
LIMIT_LABELS = {
    "kv_max": ("highest kV", "kV"), "spot_max": ("largest spot", ""), "frames_max": ("most frames", ""),
    "image_s_max": ("longest image", "s"), "eds_live_s_max": ("longest EDS spectrum", "s"),
    "eds_points_max": ("most EDS spectra", ""), "montage_tiles_max": ("most montage tiles", ""),
    "series_count_max": ("most images in a series", ""), "max_move_mm": ("longest move from home", "mm"),
    "study_minutes_max": ("longest study", "min"), "request_hours_max": ("longest request", "h"),
}
INT_LIMITS = ("frames_max", "eds_points_max", "montage_tiles_max", "series_count_max")
KINDS = ("image", "navcam", "move", "focus", "montage", "series", "calibration", "particles", "eds_point",
         "eds_grid", "survey", "select", "wake")
DEFAULTS = {"allowed": False, "kinds": ["navcam", "image", "move", "focus"], "unsupervised": False,
            "session_hours_max": 4.0}
USER_KEYS = ("allowed", "kinds", "unsupervised", "request_hours_max", "session_hours_max", "limits", "email",
             "name", "note")
TOP_KEYS = ("version", "limits", "defaults", "users", "admins", "updated", "updated_by")
DEFAULT_KEYS = ("allowed", "kinds", "unsupervised", "request_hours_max", "session_hours_max", "limits")
# copied into a new facility folder by `phnt admin init`: everything but the live files and what init makes itself
_SKIP = {"instrument.lock", "panel", "facility.json", "policy.json", "policy_log.jsonl", "usage", "survey.json",
         "session.json", "session_end.json"}


# ---- who ------------------------------------------------------------------------------------------------------------
def current_user() -> str:
    """DOMAIN\\user on Windows (the account phnt runs as), else the login name. phnt keeps no logins of its own."""
    if os.name == "nt":
        dom, usr = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
        if usr:
            return f"{dom}\\{usr}" if dom else usr
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return os.environ.get("USER") or "?"


def norm(name) -> str:
    return str(name or "").strip().lower()


def forced_user() -> bool:
    """PHNT_ACCESS=user: this process is a user whatever its account (any other value changes nothing)."""
    return os.environ.get("PHNT_ACCESS", "").strip().lower() == "user"


def is_windows_admin() -> bool:
    """An elevated Administrator (Windows), root, or (elsewhere: tests, a developer's Mac) the facility folder's
    owner. Never with PHNT_ACCESS=user. An SSH login on Windows is elevated."""
    if forced_user():
        return False
    if os.name == "nt":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return True
    f = config.facility_dir()
    if not f:
        return False
    # the facility folder's owner; before `phnt admin init` makes it, the owner of the folder it would be made in
    p = f
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return p.stat().st_uid == os.getuid()
    except (OSError, AttributeError):
        return False


def access() -> dict:
    """{facility, mode (single / admin / user), user, why}."""
    user = current_user()
    if not config.facility_active():
        return {"facility": False, "mode": "single", "user": user, "why": "no facility folder: one person's phnt"}
    if forced_user():
        return {"facility": True, "mode": "user", "user": user, "why": "PHNT_ACCESS=user"}
    pol, _ = load_policy()
    if pol and norm(user) in {norm(a) for a in pol.get("admins", [])}:
        return {"facility": True, "mode": "admin", "user": user, "why": "listed in the policy's admins"}
    if is_windows_admin():
        return {"facility": True, "mode": "admin", "user": user, "why": "an elevated Administrator"}
    return {"facility": True, "mode": "user", "user": user, "why": "a facility user"}


def is_user() -> bool:
    return access()["mode"] == "user"


# ---- files ----------------------------------------------------------------------------------------------------------
def policy_path() -> Path:
    return config.facility_dir() / "policy.json"


def policy_log_path() -> Path:
    return config.facility_dir() / "policy_log.jsonl"


def usage_dir() -> Path:
    return config.facility_dir() / "usage"


def _safe(account: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(account or "unknown")) or "unknown"


# ---- the policy -----------------------------------------------------------------------------------------------------
def instrument_max(prof: dict) -> dict:
    """The profile's limits in the policy's units: the instrument's own maxima (a person reviewed them)."""
    lim = prof.get("limits", {})
    out = {}
    for k, (pk, fac) in LIMITS.items():
        if pk in lim:
            v = float(lim[pk]) / fac
            out[k] = int(v) if k in INT_LIMITS else round(v, 4)
    return out


def default_policy(prof: dict) -> dict:
    return {"version": VERSION, "limits": instrument_max(prof), "defaults": copy.deepcopy(DEFAULTS), "users": {},
            "admins": []}


from .format import _num


def _check_limits(where: str, lim, maxima: dict) -> list:
    errs = []
    if not isinstance(lim, dict):
        return [f"{where}: an object of limits"]
    for k, v in lim.items():
        if k not in LIMITS:
            errs.append(f"{where}.{k}: not a limit (limits: {', '.join(LIMITS)})")
        elif not _num(v) or v <= 0:
            errs.append(f"{where}.{k}: a positive number")
        elif k in maxima and v > maxima[k] + 1e-9:
            errs.append(f"{where}.{k} {v:g} is above the instrument's own {maxima[k]:g} (the profile's limits)")
    return errs


def _check_row(where: str, row, maxima: dict, keys) -> list:
    errs = []
    if not isinstance(row, dict):
        return [f"{where}: an object"]
    for k, v in row.items():
        if k not in keys:
            errs.append(f"{where}.{k}: unknown (allowed: {', '.join(keys)})")
        elif k in ("allowed", "unsupervised") and not isinstance(v, bool):
            errs.append(f"{where}.{k}: true or false")
        elif k == "kinds":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                errs.append(f"{where}.kinds: a list of study kinds")
            else:
                bad = [x for x in v if x not in KINDS]
                if bad:
                    errs.append(f"{where}.kinds: {', '.join(bad)} not a kind ({', '.join(KINDS)})")
        elif k in ("request_hours_max", "session_hours_max") and (not _num(v) or v <= 0):
            errs.append(f"{where}.{k}: a positive number of hours")
        elif k == "request_hours_max" and "request_hours_max" in maxima and v > maxima["request_hours_max"] + 1e-9:
            errs.append(f"{where}.request_hours_max {v:g} is above the instrument's own {maxima['request_hours_max']:g}")
        elif k == "limits":
            errs += _check_limits(f"{where}.limits", v, maxima)
        elif k == "email" and v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(v)):
            errs.append(f"{where}.email: not an address")
        elif k in ("name", "note", "email") and not isinstance(v, str):
            errs.append(f"{where}.{k}: text")
    return errs


def check_policy(pol, prof: dict) -> list:
    """Every problem with a policy; [] when it is valid."""
    if not isinstance(pol, dict):
        return ["the policy is not a JSON object"]
    maxima = instrument_max(prof)
    errs = []
    if pol.get("version") != VERSION:
        errs.append(f"version: {VERSION}")
    for k in pol:
        if k not in TOP_KEYS:
            errs.append(f"{k}: unknown (allowed: {', '.join(TOP_KEYS)})")
    errs += _check_limits("limits", pol.get("limits", {}), maxima)
    errs += _check_row("defaults", pol.get("defaults", {}), maxima, DEFAULT_KEYS)
    users = pol.get("users", {})
    if not isinstance(users, dict):
        errs.append("users: an object {account: settings}")
    else:
        for u, row in users.items():
            if not str(u).strip():
                errs.append("users: an account with no name")
            errs += _check_row(f"users[{u}]", row, maxima, USER_KEYS)
    adm = pol.get("admins", [])
    if not isinstance(adm, list) or not all(isinstance(a, str) and a.strip() for a in adm):
        errs.append("admins: a list of accounts (DOMAIN\\user)")
    return errs


def _stat_sig(p: Path) -> tuple[int, int, int] | None:
    try:
        st = p.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read_policy_cached(p: Path) -> tuple[dict | None, str | None, tuple[int, int, int] | None]:
    key = str(p)
    sig = _stat_sig(p)
    if sig is None:
        with _POLICY_LOCK:
            _POLICY_RAW_CACHE.pop(key, None)
        return None, f"no policy ({p})", None
    with _POLICY_LOCK:
        hit = _POLICY_RAW_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            pol_c, err_c = hit[1]
            return copy.deepcopy(pol_c), err_c, sig
    try:
        pol = json.loads(p.read_text(encoding="utf-8"))
        res = (pol, None)
    except (OSError, ValueError) as e:
        # not cached: one failed read (Windows holding the file while it is replaced, an antivirus scan) would
        # refuse every facility user until policy.json changed (the bug found in ls6t's store cache, 2026-12-05)
        return None, f"the policy cannot be read ({type(e).__name__}: {e})", sig
    with _POLICY_LOCK:
        if len(_POLICY_RAW_CACHE) >= 16:
            _POLICY_RAW_CACHE.clear()
        _POLICY_RAW_CACHE[key] = (sig, (copy.deepcopy(res[0]), res[1]))
    return res[0], res[1], sig


def load_policy(prof: dict | None = None) -> tuple:
    """(policy, []) or (None, [why]): missing, unreadable or invalid."""
    if not config.facility_dir():
        return None, ["no facility folder"]
    p = policy_path()
    pol, read_err, pol_sig = _read_policy_cached(p)
    if read_err is not None:
        return None, [read_err]
    if prof is None:
        prof_p = config.profile_path()
        vkey = (str(p), pol_sig, str(prof_p), _stat_sig(prof_p))
        with _POLICY_LOCK:
            vhit = _POLICY_VAL_CACHE.get(vkey)
            if vhit is not None:
                return (copy.deepcopy(vhit[0]), list(vhit[1]))
        from . import profile
        prof_now, prof_read = profile.load_checked()
        errs = check_policy(pol, prof_now)
        out = (None, errs) if errs else (pol, [])
        if prof_read:                            # a check against a profile not read well is not kept
            with _POLICY_LOCK:
                if len(_POLICY_VAL_CACHE) >= 16:
                    _POLICY_VAL_CACHE.clear()
                _POLICY_VAL_CACHE[vkey] = (copy.deepcopy(out[0]), list(out[1]))
        return out
    errs = check_policy(pol, prof)
    return (None, errs) if errs else (pol, [])


def _row(pol: dict, user: str):
    for u, row in (pol.get("users") or {}).items():
        if norm(u) == norm(user):
            return u, row
    return None, None


def effective(pol: dict, user: str, prof: dict) -> dict:
    """An account's settings: the defaults with its own row on top; each limit the lowest of the instrument's, the
    policy's, the defaults' and its own."""
    name, row = _row(pol, user)
    d = {k: v for k, v in DEFAULTS.items()}
    d.update({k: v for k, v in (pol.get("defaults") or {}).items() if k != "limits"})
    d.update({k: v for k, v in (row or {}).items() if k != "limits"})
    lim = dict(instrument_max(prof))
    for src in (pol.get("limits"), (pol.get("defaults") or {}).get("limits"), (row or {}).get("limits")):
        for k, v in (src or {}).items():
            if k in lim:
                lim[k] = min(lim[k], v)
            else:
                lim[k] = v
    if d.get("request_hours_max"):
        lim["request_hours_max"] = min(lim.get("request_hours_max", math.inf), d["request_hours_max"])
    d["limits"] = lim
    d["user"] = name or user
    d["listed"] = name is not None
    return d


def apply_limits(prof: dict, limits: dict) -> dict:
    """A copy of the profile with these limits where lower (the kV and spot caps also lower their sensitive ones)."""
    p = copy.deepcopy(prof)
    lim = p.setdefault("limits", {})
    for k, v in (limits or {}).items():
        if k not in LIMITS:
            continue
        pk, fac = LIMITS[k]
        val = v * fac
        if pk not in lim or val < lim[pk]:
            lim[pk] = int(val) if k in INT_LIMITS else val
    for cap, sens in (("kv_max", "kv_max_sensitive"), ("spot_max", "spot_max_sensitive")):
        if cap in lim and sens in lim:
            lim[sens] = min(lim[sens], lim[cap])
    return p


def save_policy(pol: dict, change: str) -> dict:
    """Only an elevated Administrator (never with PHNT_ACCESS=user): stamped, validated, written atomically, logged,
    and protected again (an atomic write makes a new file, which takes the folder's permissions: users may change
    files there)."""
    if not is_windows_admin():
        raise PermissionError(f"only an Administrator (elevated) writes the facility's policy: {ASK}")
    from . import profile
    pol = copy.deepcopy(pol)
    pol["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    pol["updated_by"] = current_user()
    errs = check_policy(pol, profile.load())
    if errs:
        raise ValueError("the policy is not valid: " + "; ".join(errs))
    store.write_json(policy_path(), pol)
    clear_policy_cache()
    with open(policy_log_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": pol["updated"], "by": pol["updated_by"], "change": change}) + "\n")
    protect([policy_path(), policy_log_path()])
    return pol


def protect(paths) -> list:
    """Administrators and SYSTEM full control, Users read (well-known SIDs: any Windows language); elsewhere 0644.
    Returns what was run with its exit code."""
    done = []
    for p in paths:
        p = Path(p)
        if not p.exists():
            continue
        if os.name == "nt":
            cmd = ["icacls", str(p), "/inheritance:r", "/grant:r", "*S-1-5-32-544:F", "*S-1-5-18:F",
                   "*S-1-5-32-545:R"]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                done.append({"cmd": " ".join(cmd), "exit": r.returncode})
            except Exception as e:  # noqa: BLE001
                done.append({"cmd": " ".join(cmd), "error": f"{type(e).__name__}: {e}"})
        else:
            try:
                os.chmod(p, 0o644)
                done.append({"chmod": str(p)})
            except OSError as e:
                done.append({"chmod": str(p), "error": str(e)})
    return done


SID_ADMINS, SID_SYSTEM, SID_USERS, SID_CREATOR = "*S-1-5-32-544", "*S-1-5-18", "*S-1-5-32-545", "*S-1-3-0"
# What changes while the Phenom runs, kept in live\\ (2026.12.03.13), each also as sim_<name> with a simulator
LIVE_NAMES = ("instrument.lock", "panel", "sem_focus.json", "calibration.json", "eds_calibration.json",
              "eds_light.json", "fake_state.json", "survey.json", "session.json", "navcam_map.json", "sem_stage.json",
              "charged_fields.json")


def migrate_live() -> list:
    """Move what changes while the Phenom runs from the facility folder into live\\, and the certificate from
    panel\\tls to tls\\ (an admin, once: `phnt admin init`; nothing in live\\ or tls\\ is overwritten)."""
    f = config.facility_dir()
    live = f / "live"
    live.mkdir(parents=True, exist_ok=True)
    moved = []
    for old in (f / "panel" / "tls", f / "sim_panel" / "tls"):
        if old.is_dir() and not (f / "tls").exists():
            shutil.move(str(old), str(f / "tls"))
            moved.append("tls")
    for name in LIVE_NAMES:
        for n in (name, f"sim_{name}"):
            src, dst = f / n, live / n
            if src.exists() and not dst.exists():
                shutil.move(str(src), str(dst))
                moved.append(n)
    for n in ("session_last.json",):                    # 2026.12.03.12's, no longer used
        try:
            (f / n).unlink()
        except OSError:
            pass
    return moved


def acl_plan(root) -> list:
    """The icacls commands for the facility folder (well-known SIDs: any Windows language). Users read everywhere,
    change only live\\ (the session, the lock, the panel's files, the survey, the learned data), add their own file to
    usage\\, and read the policy files; Administrators and SYSTEM full control. Root first, then its reset, then the
    folders and files the reset would otherwise undo (ls6t's order)."""
    r = str(root)
    lv, us = str(Path(root) / "live"), str(Path(root) / "usage")
    plan = [["icacls", r, "/inheritance:r", "/grant:r", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F",
             f"{SID_USERS}:(OI)(CI)RX"],
            ["icacls", str(Path(root) / "*"), "/reset", "/T", "/C", "/Q"],
            ["icacls", lv, "/inheritance:r", "/grant:r", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F",
             f"{SID_USERS}:(OI)(CI)M"],
            ["icacls", str(Path(lv) / "*"), "/reset", "/T", "/C", "/Q"],
            ["icacls", us, "/inheritance:r", "/grant:r", f"{SID_ADMINS}:(OI)(CI)F", f"{SID_SYSTEM}:(OI)(CI)F",
             f"{SID_USERS}:(RD,WD,AD,X,RA,REA,RC)", f"{SID_CREATOR}:(OI)(IO)M"],
            ["icacls", str(Path(us) / "*"), "/reset", "/C", "/Q"]]
    return plan + _protect_cmds([Path(root) / n for n in ("policy.json", "policy_log.jsonl", "facility.json")])


def _protect_cmds(paths) -> list:
    return [["icacls", str(p), "/inheritance:r", "/grant:r", f"{SID_ADMINS}:F", f"{SID_SYSTEM}:F", f"{SID_USERS}:R"]
            for p in paths]


def apply_acls(root=None, run=None) -> list:
    """Run acl_plan on Windows (elsewhere nothing). A wildcard on an empty folder fails in icacls: skipped. Returns each
    command with its exit code."""
    root = Path(root or config.facility_dir())
    if os.name != "nt" and run is None:
        return []
    run = run or (lambda c: subprocess.run(c, capture_output=True, text=True, timeout=120).returncode)
    out = []
    for c in acl_plan(root):
        target = Path(c[1])
        if target.name == "*" and not (target.parent.is_dir() and any(target.parent.iterdir())):
            continue
        if target.name != "*" and not target.exists():
            continue
        try:
            out.append({"cmd": " ".join(c), "exit": run(c)})
        except Exception as e:  # noqa: BLE001
            out.append({"cmd": " ".join(c), "error": f"{type(e).__name__}: {e}"})
    return out


def init() -> dict:
    """`phnt admin init` (an elevated Administrator): the facility folder with facility.json, this account's phnt
    folder copied in (nothing there overwritten; live files skipped), and a first policy from the profile with
    nobody allowed and this account as admin."""
    if not is_windows_admin():
        raise PermissionError(f"`phnt admin init` needs an Administrator (elevated): {ASK}")
    f = config.facility_dir()
    if not f:
        raise RuntimeError("no facility folder on this computer: set PHNT_FACILITY")
    made = not (f / "facility.json").exists()
    f.mkdir(parents=True, exist_ok=True)
    src = Path(os.environ.get("PHNT_HOME", "").strip() or (Path.home() / "phnt")).expanduser()
    copied, there = [], []
    if src.exists() and src.resolve() != f.resolve():
        for p in src.rglob("*"):
            rel = p.relative_to(src)
            if rel.parts[0] in _SKIP or p.suffix in (".tmp", ".lock"):
                continue
            dst = f / rel
            if p.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif dst.exists():
                there.append(str(rel))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                copied.append(str(rel))
    if made:
        from . import __version__
        store.write_json(f / "facility.json", {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": current_user(),
                                               "copied_from": str(src), "version": __version__})
    (f / "usage").mkdir(exist_ok=True)
    policy_made = False
    if not policy_path().exists():
        from . import profile
        pol = default_policy(profile.load())
        pol["admins"] = [current_user()]
        save_policy(pol, "the first policy (phnt admin init): nobody allowed, the creator an admin")
        policy_made = True
    moved = migrate_live()
    cert = None
    try:
        from . import netpanel
        cert = netpanel.ensure_cert()["fingerprint"]      # made here, by an admin: read-only for users
    except Exception as e:  # noqa: BLE001
        cert = f"not made: {type(e).__name__}: {e}"
    acls = apply_acls(f)
    bad = [a for a in acls if a.get("exit") not in (0, None) or a.get("error")]
    return {"ok": True, "facility": str(f), "made": made, "policy_made": policy_made, "copied": len(copied),
            "already_there": len(there), "moved_to_live": moved, "certificate": cert,
            "permissions": ("set" if acls and not bad else "not on this OS" if not acls else
                            f"{len(bad)} icacls command(s) failed: {bad}"),
            "next": "phnt admin (elevated) to allow accounts and set their limits; each user then runs phnt as "
                    "themselves (their requests in their own phnt_runs)"}


# ---- validation with the policy -------------------------------------------------------------------------------------
def for_request(studies: dict, prof: dict) -> dict:
    """What validation needs: {mode, user, profile (with the account's limits), errors (refuse every study),
    study_errors {name: [...]}, effective}. Single and admin modes: the profile as it is."""
    acc = access()
    out = {"mode": acc["mode"], "user": acc["user"], "profile": prof, "errors": [], "study_errors": {},
           "effective": None}
    if acc["mode"] != "user":
        return out
    user = acc["user"]
    pol, why = load_policy(prof)
    if pol is None:
        out["errors"] = [f"facility policy: {w}" for w in why] + [f"no request can run until it is fixed: {ASK}"]
        return out
    eff = effective(pol, user, prof)
    out["effective"] = eff
    if not eff.get("allowed"):
        out["errors"] = [f"facility policy: the account {user} is not allowed to run the Phenom through phnt: {ASK}"]
        return out
    kinds = eff.get("kinds") or []
    for name, s in (studies or {}).items():
        k = (s or {}).get("kind") if isinstance(s, dict) else None
        if k == "select" and k not in kinds and {"image", "navcam"} & set(kinds):
            continue   # the switch an image or navcam study makes itself (2026.12.07.1); wake: only when listed
        if k and k not in kinds:
            out["study_errors"].setdefault(name, []).append(
                f"facility policy: kind '{k}' is not allowed for {user} (allowed: {', '.join(sorted(kinds)) or 'none'})"
                f": {ASK}")
        elif k == "montage" and (s.get("montage") or {}).get("eds_grid") and "eds_grid" not in kinds:
            # a montage's EDS grids are EDS grids: the same kind allowed (phase 7 step 5)
            out["study_errors"].setdefault(name, []).append(
                f"facility policy: a montage with eds_grid needs kind 'eds_grid', not allowed for {user}: {ASK}")
    out["profile"] = apply_limits(prof, eff["limits"])
    return out


_LIMIT_RE = re.compile(r"limits\.(\w+)(?:\s*=\s*([0-9.]+)\s*(kV|s|mm|min)?)?")


def user_errors(errors: list, user: str, prof: dict) -> list:
    """A user's errors in the policy's words: no profile keys or environment variables (a user can change neither),
    one sentence per limit, ending with whom to ask."""
    out, seen = [], set()
    for e in errors:
        t = str(e)
        m = _LIMIT_RE.search(t)
        if m:
            key = m.group(1)
            pol_key = next((k for k, (pk, _) in LIMITS.items() if pk == key or pk + "_sensitive" == key), None)
            if pol_key in seen:
                continue
            seen.add(pol_key)
            val = prof.get("limits", {}).get(key)
            unit = LIMIT_LABELS.get(pol_key, ("", ""))[1] if pol_key else ""
            shown = f" ({val:g}{(' ' + unit) if unit and unit != 'h' else ''})" if isinstance(val, (int, float)) else ""
            # a function, not a string: re.sub reads a replacement string's backslashes as escapes, and an account
            # is DOMAIN\\name (PC\\nina gave a line break, PC\\1x an error)
            cap = f"the facility's cap for {user}{shown}"
            t = _LIMIT_RE.sub(lambda _m: cap, t, count=1)
        t = re.sub(r"\s*\((?:PHNT_\w+|limits\.\w+)[^)]*\)", "", t)
        t = t.replace("ask the maintainer", ASK).replace("or ask the maintainer", f"or {ASK}")
        if "facility" in t and ASK not in t:
            t = t.rstrip(". ") + f": {ASK}"
        if t not in out:
            out.append(t)
    return out


def status() -> dict:
    """study_format's status.facility: whom the LLM is talking for."""
    acc = access()
    if acc["mode"] == "single":
        return {"mode": "single"}
    if acc["mode"] == "admin":
        return {"mode": "admin", "user": acc["user"], "note": "the instrument's own limits and every kind apply"}
    from . import profile
    prof = profile.load()
    pol, why = load_policy(prof)
    if pol is None:
        return {"mode": "user", "user": acc["user"], "allowed": False, "kinds": [],
                "limits": f"no request can run: the facility policy is missing or invalid ({'; '.join(why)}): {ASK}"}
    eff = effective(pol, acc["user"], prof)
    base = {"mode": "user", "user": eff["user"], **({} if eff["listed"] else {"note": "the policy's defaults apply"})}
    if not eff.get("allowed"):
        return {**base, "allowed": False, "kinds": [],
                "limits": f"this account may not run the Phenom through phnt now: {ASK}",
                "if_allowed": {"kinds": eff.get("kinds"), "limits": eff["limits"]}}
    return {**base, "allowed": True, "kinds": eff.get("kinds"),
            "limits": "the profile's limits in this template are this account's (the facility's caps applied)",
            "request_hours_max": eff["limits"].get("request_hours_max"),
            "unsupervised": bool(eff.get("unsupervised"))}


def policy_for_request(prof: dict) -> dict | None:
    """What a user's request keeps (request.json["policy"]): the limits it was validated with apply to its whole run,
    a lowered limit from the next request."""
    acc = access()
    if acc["mode"] != "user":
        return None
    pol, _ = load_policy(prof)
    if not pol:
        return None
    eff = effective(pol, acc["user"], prof)
    return {"user": eff["user"], "limits": eff["limits"], "kinds": eff.get("kinds"),
            "unsupervised": bool(eff.get("unsupervised")), "request_hours_max": eff["limits"].get("request_hours_max")}


# ---- usage ----------------------------------------------------------------------------------------------------------
def record_usage(row: dict) -> None:
    """A line in usage/<account>.jsonl (facility mode only; a failure never stops a request)."""
    try:
        if not config.facility_active():
            return
        d = usage_dir()
        d.mkdir(parents=True, exist_ok=True)
        row = {"user": current_user(), **row}
        with open(d / f"{_safe(row['user'])}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


def request_usage(folder: Path, req: dict, results: dict, state: str) -> dict:
    """The usage line of a finished request: its time, the acquisition time (images and spectra), kinds, outcome."""
    studies = req.get("studies") or {}
    acq = 0.0
    for r in (results.get("studies") or {}).values():
        if not isinstance(r, dict):
            continue
        si = r.get("seconds_in") or {}
        if si:
            acq += float(si.get("image") or 0) + float(si.get("eds") or 0)
        elif r.get("kind") in ("image", "series") and _num(r.get("seconds")):
            acq += float(r["seconds"])
        for p in r.get("points") or []:
            if isinstance(p, dict) and not si and isinstance(p.get("seconds"), (int, float)):
                acq += float(p["seconds"])
    start = req.get("created")
    end = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        mins = round((time.mktime(time.strptime(end, "%Y-%m-%d %H:%M:%S"))
                      - time.mktime(time.strptime(start, "%Y-%m-%d %H:%M:%S"))) / 60.0, 2)
    except (TypeError, ValueError):
        mins = None
    return {"type": "request", "access": access()["mode"], "request": folder.name, "folder": str(folder),
            "start": start, "end": end, "minutes": mins, "acquisition_s": round(acq, 1),
            "beam_on_s": results.get("beam_on_s"),
            "kinds": sorted({(s or {}).get("kind") for s in studies.values() if isinstance(s, dict)} - {None}),
            "studies": len(studies), "outcome": state}


def read_usage(since: str | None = None, until: str | None = None, user: str | None = None) -> list:
    """Usage lines, newest first, filtered by date (YYYY-MM-DD, inclusive) and account."""
    rows = []
    d = usage_dir() if config.facility_dir() else None
    if not d or not d.exists():
        return rows
    want_stem = _safe(user).lower() if user else None
    want_user = norm(user) if user else None
    for f in d.glob("*.jsonl"):
        if want_stem and f.stem.lower() != want_stem:
            continue
        try:
            fh = open(f, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for ln in fh:
                if not ln.strip():
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if not isinstance(r, dict):
                    continue
                if want_user and norm(r.get("user")) != want_user:
                    continue
                day = str(r.get("start") or "")[:10]
                if since and day < since:
                    continue
                if until and day > until:
                    continue
                rows.append(r)
    rows.sort(key=lambda r: str(r.get("start") or ""), reverse=True)
    return rows


CSV_COLUMNS = ("type", "user", "request", "start", "end", "minutes", "acquisition_s", "beam_on_s", "kinds", "studies",
               "outcome")


def usage_csv(rows: list) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([";".join(r.get(c) or []) if c == "kinds" else "" if r.get(c) is None else r.get(c)
                    for c in CSV_COLUMNS])
    return buf.getvalue()
