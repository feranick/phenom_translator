"""facility.py: phnt on a shared facility PC, through labt (lab_translator), as dsxt and ls6t.

phnt describes itself once (`INSTRUMENT`) and labt does the rest: who is asking (single, admin, user), the admin's
policy and each account's limits, the usage log, `admin init`, the folder's permissions. The names phnt's code and
tests used (`facility.access`, `for_request`, `user_errors`, ...) stay, as a facade on `FAC` (ADOPTING_LABT.md step 3).

  The facility folder   config.facility_dir() (%ProgramData%\\phnt, PHNT_FACILITY), active when it holds
                        facility.json. Then every account's phnt works on it: the profile, the instrument lock and
                        what phnt learns about the XL in live\\ (the one folder users may change), the policy, the
                        usage log. Requests and results stay in each account's own PHNT_OUT.
  Three modes           single (no facility folder), admin (an account in the policy's admins, or an elevated
                        Administrator), user (any other account, or PHNT_ACCESS=user).
  The policy            policy.json: limits (each at most the profile's), defaults, a row per account, the admins;
                        written only by an elevated Administrator. Missing or invalid: every user request is refused.
  The usage log         usage/<account>.jsonl, a line per request (with phnt's beam_on_s) and per session.

The limits are guardrails on what an LLM does through phnt, not a security boundary: a person with a Windows login at
the PC can use the Phenom UI anyway.
"""
from __future__ import annotations

import os  # noqa: F401  (the tests patch os through this module: the same os labt uses)
from pathlib import Path

from lab_translator.facility import ASK, USER_KEYS, VERSION, Facility, current_user, norm, safe_name  # noqa: F401
from lab_translator.instrument import Instrument, Limit

from . import __version__, config, profile

KINDS = ("image", "navcam", "move", "focus", "montage", "series", "calibration", "particles", "eds_point",
         "eds_grid", "survey", "select", "wake")
DEFAULT_KINDS = ("navcam", "image", "move", "focus")

LIMITS_LIST = [
    Limit("kv_max", "highest kV", "kV", "kv_max", lowers=("kv_max_sensitive",)),
    Limit("spot_max", "largest spot", "", "spot_max", lowers=("spot_max_sensitive",)),
    Limit("frames_max", "most frames", "", "frames_max", integer=True),
    Limit("image_s_max", "longest image", "s", "image_s_max"),
    Limit("eds_live_s_max", "longest EDS spectrum", "s", "eds_live_s_max"),
    Limit("eds_points_max", "most EDS spectra", "", "eds_points_max", integer=True),
    Limit("montage_tiles_max", "most montage tiles", "", "montage_tiles_max", integer=True),
    Limit("series_count_max", "most images in a series", "", "series_count_max", integer=True),
    Limit("max_move_mm", "longest move from home", "mm", "max_move_mm"),
    Limit("study_minutes_max", "longest study", "min", "study_minutes_max"),
    Limit("request_hours_max", "longest request", "h", "request_minutes_max", factor=60.0),
]
# What changes while the Phenom runs, in live\\ (2026.12.03.13), each also as sim_<name> with a simulator; labt adds
# instrument.lock, panel and session.json
LIVE_NAMES = ("instrument.lock", "panel", "sem_focus.json", "calibration.json", "eds_calibration.json",
              "eds_light.json", "fake_state.json", "survey.json", "session.json", "navcam_map.json", "sem_stage.json",
              "charged_fields.json", "point_times.json", "instrument.lock.lock")


def _kind_errors(name: str, s, kinds: list, user: str) -> list:
    """phnt's own kind rule: a select study comes with an image or navcam (the switch they make themselves,
    2026.12.07.1); a montage's EDS grids need eds_grid (phase 7 step 5); otherwise the kind must be allowed."""
    k = (s or {}).get("kind") if isinstance(s, dict) else None
    if k is None:
        return []
    if k == "select" and k not in kinds and {"image", "navcam"} & set(kinds):
        return []
    if k not in kinds:
        return [f"facility policy: kind '{k}' is not allowed for {user} (allowed: {', '.join(sorted(kinds)) or 'none'})"
                f": {ASK}"]
    if k == "montage" and (s.get("montage") or {}).get("eds_grid") and "eds_grid" not in kinds:
        return [f"facility policy: a montage with eds_grid needs kind 'eds_grid', not allowed for {user}: {ASK}"]
    return []


def _holder() -> dict | None:
    from . import runner_lock
    h = runner_lock.lock_holder() or {}
    if not h.get("request"):
        return None
    return {"request": h["request"], "user": h.get("user"), "since": h.get("since"), "pid": h.get("pid")}


def _cancel(request: str, by: str) -> dict:
    from . import api
    return api.cancel(request, by=by)


REACH_NOTE = ("phnt cannot reach the Phenom from this Windows account. The Phenom software may be open in another "
              "account (switch to it and close the Phenom software there, or log that account off), or PyPhenom's "
              "license may be installed for one account only: ask the instrument's admin. The session stays open; "
              "requests fail until this is fixed")


def _reach() -> dict:
    """Can this account's phnt read the Phenom? (U-row, 2026-12-04: the Phenom software left open in another account,
    or a PyPhenom license per account, would otherwise show only at the first request.) A plain read."""
    from . import api
    try:
        r = api.instrument("status")
    except Exception as e:  # noqa: BLE001
        r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if r.get("ok"):
        return {"ok": True, "instrument_mode": r.get("instrument_mode")}
    return {"ok": False, "error": r.get("error"), "note": REACH_NOTE}


def _interrupted() -> list:
    """This account's requests a log-off cut short (said at pairing)."""
    from . import api
    return [{"request": r["request"], "created": r.get("created"), "studies": r.get("studies")}
            for r in api.jobs(10)["requests"] if r.get("state") == "interrupted"]


class _LazyTools:
    """The MCP server's tools, imported when a session first lists them (the mcp package only where it is used)."""

    def __init__(self):
        self._t = None

    def _get(self):
        if self._t is None:
            from lab_translator.sessions import MCPTools
            from . import mcp_server
            self._t = MCPTools(mcp_server.server, names=mcp_server.USER_TOOLS)
        return self._t

    def list(self) -> list:
        out = []
        user = is_user()
        for t in self._get().list():
            if t.get("name") == "sample_exchange" and user:
                continue            # admins only (2026.12.17.1): a user's session does not offer it; api refuses it
            if t.get("name") == "instrument":
                desc = ("status: the instrument now, read only (instrument and operational mode, door, sample holder, "
                        "stage position and stroke, kV, spot, emission, WD, HFW, SED, vacuum / charge reduction, "
                        "exclusive access, EDS detector temperature, health, PPI licenses; summary.can_image, "
                        "eds_ready, warnings). In a facility session only action 'status' answers.")
                out.append({**t, "description": desc})
                continue
            out.append(t)
        return out          # descriptions cleaned by labt (.22): the same on Python 3.12 and 3.13

    def call(self, name: str, args: dict) -> dict:
        return self._get().call(name, args)


INSTRUMENT = Instrument(
    tool="phnt", title="the Phenom", prefix="PHNT", port=8773, version=__version__,
    home=config.home, facility_dir=config.facility_dir,
    profile=profile.load, profile_path=config.profile_path, profile_checked=profile.load_checked,
    limits=LIMITS_LIST, kinds=KINDS, default_kinds=DEFAULT_KINDS, kind_errors=_kind_errors,
    live_names=tuple(n for n in LIVE_NAMES if n not in ("instrument.lock", "panel", "session.json")),
    init_skip=("survey.json", "session_end.json", "instrument.lock", "instrument.lock.lock"), usage_columns=("beam_on_s",),
    tools=_LazyTools(), instrument_name=profile.instrument_name,
    lock_holder=_holder, cancel=_cancel, reach_check=_reach, interrupted=_interrupted,
    repo="https://github.com/feranick/phenom_translator")    # its releases hold labt-client-phnt (labt .26)
FAC = Facility(INSTRUMENT)


def with_instructions() -> Instrument:
    """INSTRUMENT with the MCP server's instructions (imported only where a session serves them)."""
    if not INSTRUMENT.instructions:
        from . import mcp_server
        INSTRUMENT.instructions = mcp_server.SESSION_INSTRUCTIONS     # as phnt's own session sent them
    return INSTRUMENT


# ---- the facade: the names phnt's code and tests use ---------------------------------------------------------------
# the old tables, from the Limit list (the admin page and the session read them until they are labt's, steps 4-7)
LIMITS = {x.key: (x.profile_key, x.factor) for x in LIMITS_LIST}
LIMIT_LABELS = {x.key: (x.label, x.unit) for x in LIMITS_LIST}
INT_LIMITS = tuple(x.key for x in LIMITS_LIST if x.integer)
DEFAULTS = {"allowed": False, "kinds": list(DEFAULT_KINDS), "unsupervised": False, "session_hours_max": 4.0}

access, is_user, forced_user, is_windows_admin = FAC.access, FAC.is_user, FAC.forced_user, FAC.is_windows_admin
policy_path, policy_log_path, usage_dir, live_dir = FAC.policy_path, FAC.policy_log_path, FAC.usage_dir, FAC.live_dir
instrument_max, default_policy, check_policy = FAC.instrument_max, FAC.default_policy, FAC.check_policy
load_policy, save_policy, effective, apply_limits = FAC.load_policy, FAC.save_policy, FAC.effective, FAC.apply_limits
for_request, user_errors, status, policy_for_request = (FAC.for_request, FAC.user_errors, FAC.status,
                                                        FAC.policy_for_request)
record_usage, read_usage, usage_csv, known_users = FAC.record_usage, FAC.read_usage, FAC.usage_csv, FAC.known_users
acl_plan, apply_acls, protect = FAC.acl_plan, FAC.apply_acls, FAC.protect
clear_policy_cache = FAC.clear_cache
_safe = safe_name


def migrate_live() -> list:
    """labt's (the live files and the certificate into live\\ and tls\\), and 2026.12.03.12's session_last.json,
    no longer used, removed."""
    moved = FAC.migrate_live()
    f = FAC.folder()
    if f:
        try:
            (f / "session_last.json").unlink()
        except OSError:
            pass
    return moved


def ensure_cert(folder: Path | None = None) -> dict:
    """The session's and the network panel's certificate, labt's (phnt-cert.pem in the facility folder's tls\\, or
    this account's panel\\tls). phnt's own self-made one, kept as cert.pem / key.pem before labt (the names labt
    keeps for a person's own certificate, never renewed), is adopted first: renamed to phnt-cert.pem, so labt keeps
    it up to date and its fingerprint stays (users' clients pinned it). ADOPTING_LABT.md step 9."""
    from lab_translator import tls
    d = Path(folder or FAC.tls_dir())
    try:
        tls.adopt_self_made(d, "phnt")
    except OSError:
        pass                                   # a user cannot rename in the facility's tls\: the admin's init does
    return tls.ensure_cert(d, "phnt")


def panel_dir() -> Path:
    """Where the network panel says it runs (web.json) and keeps its one-time codes."""
    from . import runner_lock
    return runner_lock.panel_dir()


def panel_code_file() -> Path:
    """The network panel's one-time codes, shared between the panel's process and the MCP server's panel_access."""
    return panel_dir() / "panel_code.json"


def init(from_dir=None) -> dict:
    """`phnt admin init` (an elevated Administrator): labt's, with the certificate adopted (ensure_cert)."""
    out = FAC.init(from_dir, make_cert=lambda d: ensure_cert(d))
    migrate_live()
    return out


def request_usage(folder: Path, req: dict, results: dict, state: str) -> dict:
    """The usage line of a finished request: labt's, with phnt's acquisition time (images and spectra) and the beam
    time (beam_on_s, from the watchdog's reads)."""
    from .format import _num
    if isinstance(results.get("acquisition_s"), dict):          # counted as the runner took them (2026.12.10.5:
        acq = sum(float(v or 0) for v in results["acquisition_s"].values())    # particles and EDS were 0 before)
        return FAC.request_usage(folder, req, state, acquisition_s=round(acq, 1), beam_on_s=results.get("beam_on_s"))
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
    return FAC.request_usage(folder, req, state, acquisition_s=acq, beam_on_s=results.get("beam_on_s"))


CSV_COLUMNS = FAC.csv_columns()
