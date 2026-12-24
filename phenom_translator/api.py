"""api.py — what the CLI and the MCP server call. Every function returns JSON-friendly data; failures that a
person can act on come back as {"ok": false, "error": "..."} instead of exceptions.
"""
from __future__ import annotations

import datetime as _dt
import functools
import importlib.metadata
import json
import os
import platform
import re
import secrets
import sys
import time
from pathlib import Path

from . import __version__, adapter, config, profile, store
from . import facility
from . import format as fmt


def _runner():
    r = sys.modules.get("phenom_translator.runner")
    if r is not None:
        return r
    from . import runner_lock
    return runner_lock

PHASE = "5"
PHASE_NOTE = "5: surveys of a holder's stubs"
RUNNABLE = ("image", "navcam", "move", "focus", "montage", "series", "calibration", "particles", "eds_point",
            "eds_grid", "select", "wake", "standby")

REPORTING = ("phnt's own judgements (`warnings`, `warning`, `charging`, `pileup`, `start_check`, "
             "`could_also_be`) are its text: quote them, and add none of your own about the Phenom, "
             "PyPhenom or the sample; standardless EDS compositions are approximate.")


def _reporting_note() -> str:
    from lab_translator import reporting
    return reporting.note(REPORTING)


def tool_status() -> dict:
    """Versions and what this machine has (the shape of the llm-translators contract): translator, the backend
    (pyphenom: {version, path} or {error}), how it runs, the settings and the profile. Does not connect to the
    microscope (`instrument status` does)."""
    out = {"translator": __version__, "phase": PHASE, "phase_note": PHASE_NOTE,
           "python": platform.python_version(), "platform": platform.platform(terse=True),
           "executor": {"kind": "local", "note": "one request at a time on the instrument PC; no SLURM"}}
    try:
        out["settings"] = config.settings()
    except ValueError as exc:
        out["settings_error"] = str(exc)
        return out
    if config.mode() == "fake":
        out["pyphenom"] = {"version": None, "note": "PHNT_MODE=fake: phnt's own XL, PyPhenom not used"}
    elif config.mode() == "ui":
        from . import ui_bridge
        out["pyphenom"] = {"version": None, "note": "PHNT_MODE=ui: Phenom Pure over UI Automation, PyPhenom not used"}
        cl = ui_bridge.client(config.ui_bridge_dir())
        hb = cl.heartbeat()
        ok, why = cl.alive(hb)
        out["ui_bridge"] = {
            "dir": str(config.ui_bridge_dir()),
            "gallery_dir": str(config.ui_gallery_dir()),
            "alive": ok,
            "why": why,
            **({k: hb.get(k) for k in ("state", "pid", "mode", "version", "verb")} if hb.get("present") else {}),
        }
    else:
        out["pyphenom"] = adapter.find_pyphenom()[1]
    np_ver = _version_of("numpy")
    if np_ver is not None:
        out["numpy"] = np_ver
    else:
        out["missing"] = "No module named 'numpy'"
    out["mcp"] = _version_of("mcp")
    out["labt"] = _labt_version()
    prof = profile.load()
    out["profile"] = {"path": str(config.profile_path()), "exists": config.profile_path().exists(),
                      "reviewed": prof.get("reviewed", False), "source": prof.get("source")}
    return out


def _labt_version() -> str | None:
    """labt (lab_translator), the facility layer phnt pins."""
    try:
        from lab_translator import __version__ as v
        return v
    except ImportError:
        return None


def _session():
    """labt's facility session in this process (`phnt session`), or None."""
    try:
        from lab_translator import sessions
        return sessions.active()
    except ImportError:
        return None


PANEL_HINT = ("start it there with phnt panel --web --network (or Start > phnt > phnt panel (network), or the "
              "installer's log-in option); from the Mac without it: phnt panel --web --ssh USER@PC")


def panel_access() -> dict:
    """The operator panel in the person's own browser: a one-time link (5 minutes, one use) and the certificate's
    fingerprint. A facility session running on this PC serves the panel on its own port (`phnt session`): its link,
    from any process (this MCP server inside the session, or over SSH: labt's `live\\panel_codes.json`, labt .19);
    otherwise the network panel (`phnt panel --web --network`), through labt's netpanel."""
    from lab_translator import netpanel, sessions
    if facility.FAC.folder() is not None:                 # sessions run on a facility PC only (labt raises elsewhere)
        out = sessions.panel_link(facility.FAC)
        if out.get("ok"):
            return out
    out = netpanel.access(facility.panel_dir(), facility.panel_code_file())
    if not out.get("ok"):
        out["error"] = f"{out.get('error')}: {PANEL_HINT}"
    return out


@functools.lru_cache(maxsize=None)
def _version_of(dist: str):
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def study_format(kind: str | None = None) -> dict:
    prof = profile.load()
    fr = facility.for_request({}, prof)          # a facility user's template shows that account's own caps
    st = tool_status()
    fac = facility.status()
    if fac.get("mode") != "single":
        st["facility"] = fac
    out = {"version": __version__, **fmt.study_format(fr["profile"]), "profile": profile.summary(fr["profile"]),
           "status": {"instrument": profile.instrument_name(fr["profile"]), **st}}
    allowed = (fr["effective"] or {}).get("kinds") if fr["mode"] == "user" else None
    if allowed is not None and isinstance(out.get("kinds"), dict):
        out["kinds"] = {k: v for k, v in out["kinds"].items() if k in allowed}    # what this account may run
        used = {b for v in out["kinds"].values() for b in (v.get("blocks") or ())}
        if used and isinstance(out.get("blocks"), dict):
            out["blocks"] = {b: v for b, v in out["blocks"].items() if b in used}    # and only the blocks they use
        if isinstance(out.get("example"), dict):
            out["example"], fb = fmt._example_for(out["kinds"])
            if fb:
                out["example_note"] = fmt.EXAMPLE_FALLBACK_NOTE
    if kind and isinstance(out.get("kinds"), dict):
        avail = list(out["kinds"])
        req = [x.strip() for x in re.split(r"[,\s]+", str(kind)) if x.strip()]
        picked = [k for k in req if k in out["kinds"]]
        unknown = [k for k in req if k not in out["kinds"]]
        out["kinds"] = {k: out["kinds"][k] for k in picked}
        used = {b for v in out["kinds"].values() for b in (v.get("blocks") or ())}
        if isinstance(out.get("blocks"), dict):
            out["blocks"] = {b: v for b, v in out["blocks"].items() if b in used}
        if isinstance(out.get("example"), dict):
            out["example"], fb = fmt._example_for(picked)
            if fb:
                out["example_note"] = fmt.EXAMPLE_FALLBACK_NOTE
            else:
                out.pop("example_note", None)
        out["all_kinds"] = avail
        if unknown:
            out["unknown_kinds"] = unknown
    return out


def validate(studies) -> dict:
    """{name: {ok, kind, errors, warnings, estimate, runs_from_phase}} (the llm-translators contract). For a facility
    user, against the profile with that account's caps, its allowed kinds and its longest request; the errors in the
    policy's words."""
    prof = profile.load()
    fr = facility.for_request(studies if isinstance(studies, dict) else {}, prof)
    v = fmt.validate(studies, fr["profile"], config.max_minutes_env())
    if fr["mode"] != "user":
        return v
    user = fr["user"]
    lim = fr["profile"]["limits"]
    total = round(sum(r.get("estimate", {}).get("minutes", 0) for r in v.values()), 2)
    over = (fr["effective"] is not None and fr["effective"].get("allowed")
            and total > lim.get("request_minutes_max", float("inf")))
    for n, r in v.items():
        errs = list(fr["errors"]) + list(fr["study_errors"].get(n, [])) + list(r.get("errors", []))
        if over:
            errs.append(f"the request takes about {total:g} min, longer than the facility's longest request for "
                        f"{user} ({lim['request_minutes_max'] / 60:g} h): shorten it or split it, or "
                        f"{facility.ASK}")
        r["warnings"] = [w for w in r.get("warnings", []) if "request_minutes_max" not in w]
        r["errors"] = facility.user_errors(errs, user, fr["profile"])
        r["ok"] = not r["errors"]
    return v


def all_ok(results: dict) -> bool:
    return bool(results) and all(r.get("ok") for r in results.values())


def instrument(action: str = "status") -> dict:
    """status: every read-only value the adapter has, with a summary and warnings. discover: the same plus the
    instrument's properties, saved to the discovery folder, and a profile proposal next to the profile."""
    if action not in ("status", "discover"):
        return {"ok": False, "error": f"action {action!r}: use status or discover"}
    if action == "discover" and facility.is_user():
        return {"ok": False, "error": f"discover is for the instrument's admins (a facility user has status): "
                                      f"{facility.ASK}"}
    try:
        a = adapter.get()
        if action == "status":
            skip = adapter.QUIET_WHILE_RUNNING if _runner().request_active() else None
            s = a.status(skip)
            nav = _runner().stage_under_navcam(s)
            if nav:
                s.setdefault("summary", {})["stage_under_navcam"] = {k: v for k, v in nav.items() if k != "warning"}
                s.setdefault("warnings", []).append(nav["warning"])
            return {"ok": True, "name": profile.instrument_name(), **s, "reporting": _reporting_note()}
        d = a.discover()
    except adapter.AdapterError as e:
        return {"ok": False, "error": str(e)}
    folder = (config.out_dir() / "sim_discovery") if config.simulated() else config.discovery_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"discovery_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    store.write_json(path, {"version": __version__, "mode": config.mode(), **d})
    before = profile.load()
    prop = profile.propose(d)
    return {"ok": True, "discovery": str(path), "proposal": str(profile.proposed_path()),
            "summary": d.get("summary"), "warnings": d.get("warnings"), "read_errors": d.get("read_errors"),
            "changes": _changes(before, prop), "reporting": _reporting_note(),
            "next": "a person reviews the proposal and runs: phnt profile import " + str(profile.proposed_path())}


WATCH_KEYS = ("instrument_mode", "operational_mode", "door")   # all in adapter.QUICK, so quick and full reads compare


def report(watch_s: float = 0.0, every_s: float = 0.5, ppisim: bool = True, out: str | None = None,
           progress=None) -> dict:
    """Everything a test session at the instrument needs, in one call: versions, the instrument now (and how long a
    status read takes), the profile and its proposal, PyPhenom's simulator, and with watch_s > 0 the status read
    every every_s seconds for watch_s seconds while a person uses the Phenom UI (TESTING T1, T3): every change of
    mode, door, EDS (idle, acquiring, busy elsewhere), vacuum, SED, read errors, with the time since the start. Read only.
    Writes two files: the short text (out, default PHNT_OUT/report_<time>.txt) and the full report next to it
    (.json). Returns the paths and the text. progress(line), if given, gets each change as it happens and a line
    every 30 s during the watch (the CLI prints them, so a person sees it working)."""
    started = _dt.datetime.now()
    rep = {"report": started.isoformat(timespec="seconds"), "status": tool_status()}
    try:
        a = adapter.get()
    except adapter.AdapterError as e:
        rep["instrument"] = {"ok": False, "error": str(e)}
        a = None
    if a is not None:
        t0 = time.perf_counter()
        rep["instrument"] = {"ok": True, **a.discover()}
        rep["instrument"]["read_s"] = round(time.perf_counter() - t0, 3)
    p, prop = profile.load(), store.read_json(profile.proposed_path())
    rep["profile"] = {"in_use": {"reviewed": p.get("reviewed"), "source": p.get("source"), "limits": p["limits"]},
                      "proposal": ({"proposed_at": prop.get("proposed_at"), "limits": prop.get("limits"),
                                    "differs_from_in_use": _changes(p, prop)} if prop else None)}
    if ppisim and config.mode() == "phenom" and a is not None:
        try:
            s = adapter.PhenomAdapter(simulator=True).status()
            rep["ppisim"] = {"ok": True, "read_errors": s.get("read_errors"), "summary": s.get("summary")}
        except adapter.AdapterError as e:
            rep["ppisim"] = {"ok": False, "error": str(e)}
    if a is not None and watch_s > 0:
        rep["watch"] = _watch(a, watch_s, max(every_s, 0.2), progress)
    txt = Path(out).expanduser() if out else config.out_dir() / f"report_{started.strftime('%Y%m%d_%H%M%S')}.txt"
    js = txt.with_suffix(".json")
    txt.parent.mkdir(parents=True, exist_ok=True)
    rep["files"] = {"text": str(txt), "json": str(js)}
    rep["text"] = _report_text(rep)
    store.write_json(js, rep)
    txt.write_text(rep["text"] + "\n", encoding="utf-8")
    return {"ok": True, "files": rep["files"], "text": rep["text"]}


def _watch_key(s: dict, quick=adapter.Adapter.QUICK) -> dict:
    """The states whose change is worth a line. Not the pressure (it moves at every read while the chamber pumps:
    the first watch on the XL logged 17 'changes' for one pump-down); it goes in the line and the trace instead."""
    sm = s.get("summary") or {}
    return {**{k: s.get(k) for k in WATCH_KEYS if k in s},
            "eds": sm.get("eds"), "scan": (s.get("viewing_mode") or {}).get("scan_mode"),
            "vacuum_stable": sm.get("vacuum_stable"), "sed": sm.get("sed"), "can_image": sm.get("can_image"),
            # only reads made every time: a read only in the full status (hfw while unloading) would otherwise be a
            # 'change' at every full status and again at the next quick read
            "read_errors": sorted(r for r in (s.get("read_errors") or {}) if r in quick),
            "unavailable": sorted(r for r in (s.get("unavailable") or {}) if r in quick)}


def _watch(a, watch_s: float, every_s: float, progress=None, full_every_s: float = 30.0) -> dict:
    """Quick reads (adapter.QUICK) every every_s, a full status every full_every_s; a line per change of state."""
    t_start, quick_n, full_n, changes, last = time.perf_counter(), 0, 0, [], None
    q_dur, f_dur, errors, trace, next_full, next_beat = [], [], {}, [], 0.0, 30.0
    unavailable, t_change = {}, 0.0
    while True:
        t = time.perf_counter() - t_start
        if t > watch_s:
            break
        t0 = time.perf_counter()
        if t >= next_full:
            s = a.status()
            f_dur.append(time.perf_counter() - t0)
            full_n += 1
            next_full += full_every_s
        else:
            s = a.quick()
            q_dur.append(time.perf_counter() - t0)
            quick_n += 1
        for r, msg in (s.get("read_errors") or {}).items():
            key = f"{r} during {s.get('operational_mode')}"
            errors.setdefault(key, {"count": 0, "first": msg})["count"] += 1
        for r, why in (s.get("unavailable") or {}).items():
            unavailable.setdefault(f"{r} during {s.get('operational_mode')}", {"count": 0, "why": why})["count"] += 1
        p = _g((s.get("summary") or {}).get("pressure_pa"))
        trace.append([round(t, 2), p, s.get("operational_mode")])
        k = _watch_key(s)
        if k != last:
            t_change = t
            changes.append({"t_s": round(t, 1), **k, "pressure_pa": p,
                            "warnings": s.get("warnings") or [], "errors": s.get("read_errors") or {}})
            last = k
            if progress:
                progress(_change_line(changes[-1]))
        if progress and t >= next_beat:
            progress(f"  +{t:6.1f} s  {quick_n + full_n} reads so far"
                     + (", no change in the last 30 s" if t - t_change >= 30 else "")
                     + (f" ({p:g} Pa)" if p is not None else ""))
            next_beat += 30.0
        time.sleep(max(0.0, every_s - (time.perf_counter() - t0)))

    def stats(d):
        return {"n": len(d), "mean": round(sum(d) / len(d), 3), "max": round(max(d), 3)} if d else None
    return {"seconds": watch_s, "every_s": every_s, "full_every_s": full_every_s, "samples": quick_n + full_n,
            "read_s": {"quick": stats(q_dur), "full": stats(f_dur)}, "read_errors": errors,
            "unavailable": unavailable, "changes": changes,
            "trace": {"columns": ["t_s", "pressure_pa", "operational_mode"], "rows": trace}}


def _g(x, n=3):
    return None if x is None else float(f"{x:.{n}g}")


def _hfw_max_um(ins: dict):
    r = (ins.get("hfw") or {}).get("range_m")
    return round(r[1] * 1e6, 1) if r else None


def _change_line(c: dict) -> str:
    p = c.get("pressure_pa")
    return (f"  +{c['t_s']:>6.1f} s  {c.get('instrument_mode')}/{c.get('operational_mode')}"
            + (f"/{c['sem_mode']}" if c.get("sem_mode") else "")
            + f" scan {c['scan']}, door {c.get('door')}, EDS {c['eds']}, vacuum "
            + ("stable" if c["vacuum_stable"] else "NOT stable") + (f" {p:g} Pa" if p is not None else "")
            + f", SED {c['sed']}, can_image {c['can_image']}"
            + (f", READ ERRORS {c['errors']}" if c.get("errors") else ""))


def _report_text(rep: dict) -> str:
    st, ins = rep["status"], rep.get("instrument") or {}
    pp = st.get("pyphenom") or {}
    lines = [f"phnt {st.get('translator')} | Python {st.get('python')} | mode {st.get('settings', {}).get('PHNT_MODE')}"
             f" | PyPhenom {pp.get('version') or pp.get('error') or pp.get('note')}"
             + (f" ({pp['found_by']})" if pp.get("found_by") else "")]
    if not ins.get("ok"):
        lines.append(f"INSTRUMENT: {ins.get('error')}")
    else:
        sm = ins.get("summary") or {}
        in_sem = ins.get("operational_mode") in ("LiveSem", "AcquireSemImage")
        lines.append(f"NOW: {ins.get('instrument_mode')}/{ins.get('operational_mode')}, door {ins.get('door')}, "
                     f"{sm.get('kv')} kV, spot {(ins.get('spot') or {}).get('value')}, WD {sm.get('wd_mm')} mm, "
                     f"HFW {sm.get('hfw_um')} um"
                     + (f", max HFW {_hfw_max_um(ins)} um" if in_sem else " (not in SEM)")
                     + f", vacuum {'stable' if sm.get('vacuum_stable') else 'NOT stable'} {_g(sm.get('pressure_pa'))} Pa, "
                     f"SED {sm.get('sed')}, EDS {(ins.get('spectrometer') or {}).get('temperature_k')} K, "
                     f"can_image {sm.get('can_image')}")
        lines.append(f"STATUS READ: {ins.get('read_s')} s | warnings: {ins.get('warnings') or 'none'} | read errors: "
                     f"{ins.get('read_errors') or 'none'}"
                     + (f" | unavailable: {ins['unavailable']}" if ins.get("unavailable") else ""))
    pr = rep["profile"]
    lines.append(f"PROFILE in use: reviewed {pr['in_use']['reviewed']} ({pr['in_use']['source']})"
                 + (f" | proposal of {pr['proposal']['proposed_at']}, differs: "
                    f"{list(pr['proposal']['differs_from_in_use']) or 'no'}" if pr.get("proposal") else
                    " | no proposal"))
    lim = (pr.get("proposal") or pr["in_use"]).get("limits") or {}
    lines.append("LIMITS: " + ", ".join(f"{k} {v}" for k, v in lim.items()))
    if "ppisim" in rep:
        x = rep["ppisim"]
        lines.append("PPISIM: " + (f"ok, read errors: {x.get('read_errors') or 'none'}" if x.get("ok")
                                   else f"{x.get('error')}"))
    w = rep.get("watch")
    if w:
        rs = w["read_s"]
        lines.append(f"WATCH {w['seconds']:g} s: {w['samples']} reads (quick every {w['every_s']:g} s: "
                     + (f"{rs['quick']['mean']} s mean / {rs['quick']['max']} s max" if rs["quick"] else "none")
                     + f"; full every {w['full_every_s']:g} s: "
                     + (f"{rs['full']['mean']} s mean / {rs['full']['max']} s max" if rs["full"] else "none")
                     + "), read errors: "
                     + (", ".join(f"{k} x{v['count']} ({v['first']})" for k, v in w["read_errors"].items()) or "none")
                     + "; unavailable (expected): "
                     + (", ".join(f"{k} x{v['count']} ({v['why']})" for k, v in w["unavailable"].items()) or "none"))
        lines += [_change_line(c) for c in w["changes"]]
    lines.append(f"FILES: {rep['files']['text']} and {rep['files']['json']} (all details)")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------- requests (phase 2)

def runnable(name: str, s: dict) -> list:
    """What this phase cannot run in a study that validates: each with what to do instead."""
    kind = s.get("kind")
    if kind not in RUNNABLE:
        ph = fmt.KINDS.get(kind, {}).get("phase")
        return [f"{name}: {kind} runs from phase {ph} (this is 5: image, navcam, move, focus, montage, series, "
                "calibration, particles, eds_point, eds_grid, select, wake, standby)"]
    errs = []
    if kind == "calibration":
        t = (s.get("calibration") or {}).get("target")
        if t == "eds_energy" and not (s.get("calibration") or {}).get("elements"):
            errs.append(f"{name}: calibration eds_energy needs calibration.elements (what the sample holds, e.g. "
                        "[\"Cu\", \"Al\"]: lines spread over a few keV)")
        elif t == "grid" and not (s.get("calibration") or {}).get("pitch_um"):
            errs.append(f"{name}: calibration grid needs calibration.pitch_um (the grid's pitch)")
    if kind in ("image", "focus", "montage", "series", "calibration", "particles", "eds_point", "eds_grid"):
        setup = s.get("setup") or {}
        # charge_reduction runs from 2026.12.08.7 (the runner from .6; this gate still refused it at the XL, 15:50)
        for k in ("emission",):
            if k in setup:
                errs.append(f"{name}: setup.{k} is not run yet (later in phase 2): leave it to the Phenom UI")
    return errs


def _new_folder() -> Path:
    base = config.out_dir()
    base.mkdir(parents=True, exist_ok=True)
    f = base / f"run_{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    f.mkdir()
    return f


def _spawn(folder: Path) -> str:
    """The runner in its own process, detached, so that it outlives the MCP server's call (and, over SSH, the
    session when Windows allows it): labt's procs.spawn_detached (phnt 2026.12.10.4; the same 22 lines ls6t, phnt
    and dsxt each had). Returns how, in words."""
    from lab_translator import procs
    return procs.spawn_detached([sys.executable, "-m", "phenom_translator.cli", "run-request", str(folder)], folder,
                                pythonpath=Path(__file__).resolve().parents[1])


def busy(holder: dict) -> str:
    """Who holds the instrument: another account's request by its account, never by its folder."""
    who = holder.get("user")
    if who and facility.norm(who) != facility.norm(facility.current_user()):
        return f"the instrument is busy: another account's request ({who}, since {holder.get('since')})"
    return f"the instrument is busy with request {holder.get('request')}: study_status, or cancel it"


def run_studies(studies: dict, survey: str | None = None) -> dict:
    """Validate, check that 2a runs them, take a request folder and start the runner. Returns at once. With survey
    (the active survey's id), the studies run inside it: each names its stub, takes the stub's settings, and goes
    ahead without a new question (the survey's Yes)."""
    if survey:
        from . import survey as sv_mod
        sv_warn: list = []
        errs, studies = sv_mod.check_request(studies, survey, profile.load(), sv_warn)
        if errs:
            return {"ok": False, "error": "outside the survey: fix or start a new survey", "errors": errs}
    elif any(isinstance(s, dict) and s.get("stub") for s in studies.values()):
        return {"ok": False, "error": "a study names a stub but no survey is given: run_studies(studies, survey=<id>)"}
    v = validate(studies)
    if not all_ok(v):
        return {"ok": False, "error": "the studies do not validate: fix every error (validate_studies)",
                "validation": v}
    gate = [e for n, s in studies.items() for e in runnable(n, s)]
    if gate:
        return {"ok": False, "error": "not runnable in this phase", "errors": gate}
    prof = profile.load()
    if config.mode() in ("phenom", "ui") and not prof.get("reviewed"):
        return {"ok": False, "error": "the machine profile is not reviewed: a person imports it first "
                                      "(phnt profile import FILE --who NAME)"}
    holder = _runner().lock_holder()
    if holder:
        return {"ok": False, "error": busy(holder)}
    sess = _session()
    if sess is not None:
        why = sess.check_request(round(sum(r["estimate"]["minutes"] for r in v.values()), 2))
        if why:
            return {"ok": False, "error": why}
    folder = _new_folder()
    req = {"request": folder.name, "studies": studies, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
           "mode": config.mode(), "version": __version__, "confirm": _runner().confirm_policy(),
           "estimate_min": round(sum(r["estimate"]["minutes"] for r in v.values()), 2),
           "user": facility.current_user(), "access": facility.access()["mode"]}
    pol = facility.policy_for_request(prof)
    if pol:
        req["policy"] = pol            # the limits it was validated with hold for its whole run
    if sess is not None:
        req["session"] = {"id": sess.id, "started_at": sess.started, "user": sess.user, "pid": os.getpid()}
    auto_why = None if survey else _runner().auto_confirm_reason(studies, prof)
    if survey:
        req["survey"], req["confirm"] = survey, "survey"
    elif auto_why:
        req["confirm"] = "auto"
    store.write_json(folder / "request.json", req)
    store.write_json(folder / "state.json", {"request": folder.name, "state": "queued"})
    how = _spawn(folder)
    if sess is not None:
        sess.note_request(folder.name)
    out = {"ok": True, "request": folder.name, "state": "queued", "runner": how, "estimate_min": req["estimate_min"],
           "confirm": req["confirm"]}
    if survey and sv_warn:
        out["warnings"] = sv_warn
    if survey:
        out["next"] = (f"inside survey {survey}: no question; follow it with study_status, then survey_status for "
                       "the survey as a whole")
    elif auto_why:
        out["next"] = f"auto-confirmed ({auto_why}): no question; follow it with study_status"
    elif req["confirm"] != "never":
        out["next"] = ("the runner asks the operator before it starts: call study_status, show its question to the "
                       "person, and call confirm with their own answer (or they answer in the panel on the PC)")
    return out


# ---- phase 5: holders and surveys ----------------------------------------------------------------------------------
def holder_map() -> dict:
    """The holder map for the holder in the profile (and the others recorded): socket codes, centres, stub sizes,
    sockets that exclude each other. Read only: a person records it (phnt holder ...)."""
    prof = profile.load()
    return {"ok": True, "holder_type": str(prof["instrument"].get("holder_type")),
            "holder": prof["instrument"].get("holder"), "map": profile.holder(prof),
            "others": sorted(k for k in (prof.get("holders") or {}) if k != str(prof["instrument"].get("holder_type"))),
            "note": "stage positions in mm (under the SEM); a stub's studies stay within d_mm/2 - "
                    f"{0.5} mm of its centre"}


def holder_here(code: str, d_mm: float, name: str = "", who: str = "", htype=None) -> dict:
    """A person, at the microscope, with the stub centred in the SEM: its socket recorded at the stage's position
    now (read only). Refused under the NavCam (the stage reads a fixed position there)."""
    a = adapter.get()
    om = a.operational_mode()
    if om not in _runner().SEM_MODES:
        return {"ok": False, "error": f"the sample is not under the SEM ({om}): centre the stub in the SEM first"}
    st = a.stage()
    prof = profile.load()
    t = htype if htype is not None else str(prof["instrument"].get("holder_type"))
    return profile.holder_set_socket(t, code, st["x_m"] * 1e3, st["y_m"] * 1e3, d_mm, name, who)


def survey_format() -> dict:
    from . import survey
    return {"format": survey.FORMAT, "kinds": list(survey.KINDS), "eds_choices": list(survey.EDS_CHOICES),
            "workflow": "holder_map; a NavCam overview (navcam study) to see which sockets hold stubs; write the "
                        "survey; validate_survey; start_survey (the operator's one Yes: study_status on the request "
                        "it returns, as for any request); then run_studies(studies, survey=<id>), each study with its "
                        "stub; survey_status for progress, the time left and the report material (report.html: every "
                        "image with a caption, per stub); end_survey at the end (puts back what was found). A survey "
                        "that stopped: start_survey with {\"resume\": <its id>} goes on with the stubs not done",
            "tips": ["low signal (under 8 kV, charge reduction, sensitive samples): 8-16 frames per image, and a "
                     "focus study at ~300 µm before the overview if it looks like noise",
                     "EDS at a chosen place: eds.at_um (µm from the stub's centre); EDS with charge reduction on "
                     "is weaker and spreads (the gas scatters the beam)",
                     "particles: threshold \"dim\" for dim particles beside bright ones (salts, organics)",
                     "the contact sheet's tiles: S sharpness, N snr (under ~10: mostly noise), C contrast, F coverage"],
            "example": {"stubs": {"A1": {"name": "W powder", "setup": {"kv": 15, "spot": "Map", "detector": "All"},
                                         "plan": {"regions": 3, "hfw_um": [100, 20], "eds": "particles"}},
                                  "B2": {"name": "polymer film", "sensitive": True,
                                         "setup": {"kv": 5.3, "spot": "Image", "charge_reduction": "Low"},
                                         "plan": {"regions": 2, "eds": "none"}}},
                        "kinds": ["image", "move", "focus", "montage", "particles", "eds_point", "calibration"],
                        "unsupervised": True}}


def validate_survey(sv: dict) -> dict:
    from . import survey
    return survey.validate(sv, profile.load())


def start_survey(sv: dict) -> dict:
    """Validate the survey and ask the operator once (a request with only the question: study_status on it, confirm
    with the person's own answer). A Yes makes it the active survey."""
    from . import survey
    prof0 = profile.load()
    fr = facility.for_request({"survey": {"kind": "survey"}}, prof0)
    if fr["errors"] or fr["study_errors"]:
        return {"ok": False, "error": "facility policy",
                "errors": facility.user_errors(fr["errors"] + fr["study_errors"].get("survey", []), fr["user"],
                                               fr["profile"])}
    prof = fr["profile"]
    if isinstance(sv, dict) and "resume" in sv:           # go on with a stopped or ended survey (2026-12-04)
        sv, why = survey.resumed(sv)
        if why:
            return {"ok": False, "error": "resume", "errors": why}
    v = survey.validate(sv, prof)
    if fr["mode"] == "user":
        if sv.get("unsupervised") and not (fr["effective"] or {}).get("unsupervised"):
            v["errors"].append(f"facility policy: {fr['user']} is not allowed unsupervised runs: {facility.ASK}")
        v["errors"] = facility.user_errors(v["errors"], fr["user"], prof)
        v["ok"] = not v["errors"]
    if not v["ok"]:
        return {"ok": False, "error": "the survey does not validate: fix every error (validate_survey)", **v}
    act = survey.active()
    if act and act.get("state") == "approved":
        who = act.get("user")
        mine = not who or facility.norm(who) == facility.norm(facility.current_user())
        return {"ok": False, "error": f"survey {act['id']} is active: end_survey first" if mine else
                f"another account's survey is active ({who}): wait for it to end, or ask them or {facility.ASK[4:]}"}
    if config.mode() == "phenom" and not prof.get("reviewed"):
        return {"ok": False, "error": "the machine profile is not reviewed: a person imports it first "
                                      "(phnt profile import FILE --who NAME)"}
    holder = _runner().lock_holder()
    if holder:
        return {"ok": False, "error": busy(holder)}
    sess = _session()
    if sess is not None and not sess.unsupervised:
        why = sess.check_request(v["estimate"]["minutes"])
        if why:
            return {"ok": False, "error": why}
    base = config.out_dir()
    base.mkdir(parents=True, exist_ok=True)
    folder = base / f"survey_{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    folder.mkdir()
    req = {"request": folder.name, "survey_new": sv, "studies": {}, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
           "mode": config.mode(), "version": __version__, "confirm": "survey",
           "estimate_min": v["estimate"]["minutes"], "user": facility.current_user(),
           "access": facility.access()["mode"]}
    pol = facility.policy_for_request(prof0)
    if pol:
        req["policy"] = pol
    if sess is not None:
        req["session"] = {"id": sess.id, "started_at": sess.started, "user": sess.user, "pid": os.getpid()}
    store.write_json(folder / "request.json", req)
    store.write_json(folder / "state.json", {"request": folder.name, "state": "queued"})
    how = _spawn(folder)
    return {"ok": True, "survey": folder.name, "request": folder.name, "state": "queued", "runner": how,
            "estimate": v["estimate"], "warnings": v["warnings"],
            "next": "the runner asks the operator once for the whole survey: call study_status on this request, "
                    "show its question to the person word for word, and confirm only with their own answer"}


def survey_status() -> dict:
    from . import survey
    out = survey.status(profile.load())
    act = survey.active()
    if act.get("stubs"):
        try:                                     # the report material, as far as it goes (2026-12-04)
            out["report"] = survey.write_report(act)
        except Exception as e:  # noqa: BLE001
            out["report_error"] = f"{type(e).__name__}: {e}"
    return out


def end_survey() -> dict:
    """End the active survey: a short request puts back what was found when it was approved (stage, kV, spot, WD,
    charge reduction). No question: it only puts things back."""
    from . import survey
    act = survey.active()
    if not act:
        return {"ok": False, "error": "no active survey"}
    who = act.get("user")
    if who and facility.norm(who) != facility.norm(facility.current_user()) and facility.is_user():
        return {"ok": False, "error": f"the active survey is another account's ({who}): {facility.ASK}"}
    holder = _runner().lock_holder()
    if holder:
        return {"ok": False, "error": busy(holder) + ": wait for it"}
    folder = _new_folder()
    req = {"request": folder.name, "survey_end": act["id"], "studies": {}, "created": time.strftime(
        "%Y-%m-%d %H:%M:%S"), "mode": config.mode(), "version": __version__, "confirm": "none"}
    store.write_json(folder / "request.json", req)
    store.write_json(folder / "state.json", {"request": folder.name, "state": "queued"})
    how = _spawn(folder)
    return {"ok": True, "request": folder.name, "survey": act["id"], "runner": how,
            "next": "study_status on the request: when done, the survey is closed and its summary written"}


def _folder_stamp(name: str) -> str:
    """run_/survey_ timestamp portion YYYYMMDD_HHMMSS for sorting."""
    return name.split("_", 1)[1].rsplit("_", 1)[0]


def _request_folders(base: Path) -> list[tuple[str, Path]]:
    """All run_/survey_ folders containing request.json as (stamp, folder), single scandir pass."""
    out: list[tuple[str, Path]] = []
    try:
        with os.scandir(base) as it:
            for e in it:
                nm = e.name
                if not (nm.startswith("run_") or nm.startswith("survey_")):
                    continue
                if not e.is_dir():
                    continue
                p = Path(e.path)
                if (p / "request.json").exists():
                    out.append((_folder_stamp(nm), p))
    except OSError:
        return []
    return out


def _folder(request: str | None) -> Path | None:
    base = config.out_dir()
    if request:
        f = base / Path(request).name
        return f if (f / "request.json").exists() else None
    # the newest request of either kind (a survey's approval too: 2026-12-03, its question was missed)
    entries = _request_folders(base)
    if not entries:
        return None
    max_stamp = max(s for s, _ in entries)
    best = [p for s, p in entries if s == max_stamp]
    if len(best) == 1:
        return best[0]
    return max(best, key=lambda p: (p / "request.json").stat().st_mtime)


WAIT_MAX_S = 50.0      # an MCP call should come back well within the apps' tool timeouts


def study_status(request: str | None = None, wait_s: float = 0.0) -> dict:
    """The request's state. wait_s (at most 50): wait on the PC until the request is final or asks a (new) question,
    so an answer given in the panel, and the run after it, come back without the person having to say so
    (2026-12-01: the app learned of a panel answer only when Nicola told it)."""
    f = _folder(request)
    if f is None:
        return {"ok": False, "error": f"no request {request!r}" if request else "no request yet"}
    r_mod = _runner()
    r_mod.interrupted(f)                               # a runner ended without finishing: marked so
    st = store.read_json(f / "state.json")
    wait_s = max(0.0, min(float(wait_s or 0.0), WAIT_MAX_S))
    if wait_s:
        asked = st.get("question") if st.get("state") == "awaiting_confirmation" else None
        end = time.monotonic() + wait_s
        polls = 0
        while time.monotonic() < end:
            if st.get("state") in r_mod.FINAL:
                break
            if st.get("state") == "awaiting_confirmation" and st.get("question") and st.get("question") != asked:
                break                                  # a new question (PHNT_CONFIRM=study): the person is asked
            # (not when the runner clears the answered question: the wait went on to the end of the run, 2026-12-01)
            if st.get("pid") and polls % 4 == 0 and not r_mod.record_alive(st):
                r_mod.interrupted(f)
                st = store.read_json(f / "state.json")
                break
            time.sleep(0.25)
            polls += 1
            st = store.read_json(f / "state.json")
        if st.get("state") not in r_mod.FINAL and st.get("pid") and not r_mod.record_alive(st):
            r_mod.interrupted(f)
            st = store.read_json(f / "state.json")
        st["waited_s"] = round(wait_s - max(0.0, end - time.monotonic()), 1)
    out = {"ok": True, **st, "final": st.get("state") in r_mod.FINAL, "folder": str(f)}
    res = store.read_json(f / "results.json")
    if res:
        out["results"] = {n: {k: v for k, v in r.items() if k != "meta"} for n, r in res.get("studies", {}).items()}
        for k in ("placed", "sem_online", "arrivals", "restored", "restore_errors", "stopped", "stop",
                  "stopped_during", "error", "confirmations", "exclusive", "watchdog", "beam_on_s", "interrupted",
                  "session_ended_during_run"):
            if k in res:
                out[k] = res[k]
    out["reporting"] = _reporting_note()                # each value by itself (labt 2026.12.16.1)
    return out


# ---- the sample exchange (2026.12.17.1; planning "Sample exchange from phnt", TESTING X1-X1c) -------------------------
EXCHANGE_WHERE = "the session window at the PC"     # facility_session.WHERE: the only place its Yes is taken


def _window_open() -> bool:
    """A session (its window, or its console line) runs on this PC: the one place an exchange's question is
    answered."""
    if not config.facility_active():
        return False
    try:
        from lab_translator.sessions import Files
        from .facility import FAC
        return Files(FAC).current() is not None
    except Exception:  # noqa: BLE001
        return False


def exchange(action: str, then: str = "navcam") -> dict:
    """The sample unloaded or loaded, a request of its own (never inside a study or a survey), for the instrument's
    admins only; its Yes is given only in the session window at the PC, by the person at the instrument. unload: the
    sample to the loading position (~33 s from the SEM, ~4 s from the NavCam), then the door opened (its motor, on
    the XL). load: the door closed (the XL's motor: the XL then loads by itself), the sample under the NavCam, then
    under the SEM if then="sem"."""
    action, then = str(action or "").strip().lower(), str(then or "navcam").strip().lower()
    if action not in ("unload", "load"):
        return {"ok": False, "error": "action is unload or load"}
    if then not in ("navcam", "sem"):
        return {"ok": False, "error": "then is navcam (where loading leaves the sample) or sem"}
    if facility.is_user():
        return {"ok": False, "error": "the sample exchange is for the instrument's admins (Nicola, 2026-12-17): a "
                                      f"facility user loads and unloads in the Phenom UI, as the facility shows: {facility.ASK}"}
    if not _window_open():
        return {"ok": False, "error": f"the sample exchange is asked and answered only in {EXCHANGE_WHERE}, by the "
                                      "person at the instrument: start phnt session there (the desktop's phnt session, "
                                      "or Start > phnt > phnt session) and ask again"}
    from . import survey
    if survey.active():
        return {"ok": False, "error": "a survey is active: end it first (end_survey), then unload"}
    holder = _runner().lock_holder()
    if holder:
        return {"ok": False, "error": busy(holder) + ": wait for it"}
    sess = _session()
    folder = _new_folder()
    req = {"request": folder.name, "exchange": action, "then": then if action == "load" else None, "studies": {},
           "created": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": config.mode(), "version": __version__,
           "confirm": "window", "user": facility.current_user(), "access": facility.access()["mode"]}
    if sess is not None:
        req["session"] = {"id": sess.id, "started_at": sess.started, "user": sess.user, "pid": os.getpid()}
    store.write_json(folder / "request.json", req)
    store.write_json(folder / "state.json", {"request": folder.name, "state": "queued"})
    how = _spawn(folder)
    return {"ok": True, "request": folder.name, "action": action, "runner": how,
            "next": f"the question waits in {EXCHANGE_WHERE}: the person there answers it (not the chat); then "
                    "study_status(request, wait_s=50) until final"}


def confirm(request: str, answer: str, by: str = "chat", question_id: str | None = None) -> dict:
    """The person's answer to the request's question, through labt's goahead: question_id (the question they were
    shown: study_status's question_id, the panels' and the window's) is refused when another question waits by then;
    without it, the answer is for the question waiting when it is given."""
    from lab_translator import goahead
    f = _folder(request)
    if f is None:
        return {"ok": False, "error": f"no request {request!r}"}
    st = store.read_json(f / "state.json")
    if st.get("state") != "awaiting_confirmation":
        return {"ok": False, "error": f"request {f.name} is not waiting for a confirmation ({st.get('state')})"}
    a = str(answer).strip().lower()
    if a not in ("yes", "no"):
        return {"ok": False, "error": "answer is yes or no: the person's own answer"}
    if store.read_json(f / "request.json").get("exchange") and by != EXCHANGE_WHERE:
        return {"ok": False, "error": f"a sample exchange is answered only in {EXCHANGE_WHERE}, by the person at "
                                      f"the instrument (not from {by}): ask them to answer there"}
    r = goahead.answer(f, question_id or None, a, by)
    if not r.get("ok"):
        err = r.get("error") or ""
        if question_id and "not the one waiting" in err:
            err = (f"the question changed since it was shown (now: {st.get('question')}): not answered; answer the "
                   "question shown now")
        return {"ok": False, "error": err}
    return {"ok": True, "request": f.name, "answer": a, "question_id": r.get("id")}


def cancel(request: str | None = None, by: str = "cancel") -> dict:
    f = _folder(request)
    if f is None:
        return {"ok": False, "error": f"no request {request!r}" if request else "no request"}
    st = store.read_json(f / "state.json")
    if st.get("state") in _runner().FINAL:
        return {"ok": True, "request": f.name, "state": st.get("state"), "note": "already finished"}
    from lab_translator import requests as R
    R.cancel(f, by)                                     # cancel.json, who and when (labt; phnt 2026.12.10.4)
    return {"ok": True, "request": f.name, "note": "STOP sent: the runner stops within about a second (an image "
            "already being acquired may finish first), puts the settings back and releases the instrument"}


def get_file(request: str, path: str) -> dict:
    """A file of a request's results, whole, as text: a plot page (.html, the plot_file a result names), a .csv or a
    .json, at most labt's 512 KB (requests.read_output); only from that request's own folder among this account's
    requests, and on a facility PC only a request this account made (labt 2026.12.17.3; phnt 2026.12.17.4)."""
    from lab_translator.requests import read_output
    name = Path(str(request or "")).name
    f = _folder(name) if name and name == str(request).strip() else None
    try:
        ours = f is not None and f.resolve().parent == config.out_dir().resolve()
    except OSError:
        ours = False
    if not ours:
        return {"ok": False, "errors": [f"request {request!r} not found (jobs lists them)"]}
    who = store.read_json(f / "request.json").get("user")
    if config.facility_active() and facility.norm(who or "") != facility.norm(facility.current_user()):
        return {"ok": False, "errors": [f"request {name} is another account's: only your own requests' files"]}
    return read_output(f, path)


def jobs(n: int = 10) -> dict:
    base = config.out_dir()
    rows = []
    entries = _request_folders(base)
    # Sort descending by timestamp string; only stat request.json for the top slice (+ same-second ties)
    entries.sort(key=lambda pair: pair[0], reverse=True)
    if n > 0 and len(entries) > n:
        cutoff = entries[n - 1][0]
        top = [p for s, p in entries if s >= cutoff]
    else:
        top = [p for _, p in entries]
    top.sort(key=lambda p: (_folder_stamp(p.name), (p / "request.json").stat().st_mtime), reverse=True)
    r_mod = _runner()
    for folder in top[:n]:
        f = folder / "request.json"
        r_mod.interrupted(folder)
        st = store.read_json(folder / "state.json")
        req = store.read_json(f)
        rows.append({"request": folder.name, "state": st.get("state"), "created": req.get("created"),
                     "studies": list((req.get("studies") or {}).keys()), "message": st.get("message")})
    h = r_mod.lock_holder()
    if h and h.get("user") and facility.norm(h["user"]) != facility.norm(facility.current_user()):
        h = {"instrument_busy": f"another account's request ({h['user']})", "since": h.get("since")}
    return {"ok": True, "holder": h, "panel_running": r_mod.panel_alive(), "requests": rows}


def overlay(target: str, elements=None, colors=None, opacity=None, cells: str = "", relief: str = "") -> dict:
    """An eds_grid's overlays and 3D page drawn again from its saved files (phase 7, step 4): target
    "<request>/<study>" (or a request with one eds_grid). Read only for the instrument: nothing is asked or moved;
    the new files are <study>_r<N>_... beside the run's own."""
    from . import overlay as ov
    req, _, study = str(target or "").strip().replace("\\", "/").partition("/")
    f = _folder(req) if req else None
    if f is None:
        return {"ok": False, "error": f"no request {req!r}: give <request>/<study>, e.g. run_20261204_235524_5cd32a/2_grid"}
    if not study:
        grids = [n for n, r in (store.read_json(f / "results.json").get("studies") or {}).items()
                 if r.get("kind") == "eds_grid"]
        if len(grids) != 1:
            return {"ok": False, "error": f"{f.name} has {len(grids)} eds_grid studies ({', '.join(grids) or 'none'}): "
                                          "give <request>/<study>"}
        study = grids[0]
    if isinstance(elements, str):
        elements = [e for e in elements.replace(" ", ",").split(",") if e]
    try:
        return ov.again(f, study, elements=elements or None, colors=colors or None, opacity=opacity,
                        cells=cells or None, relief_from=relief or None)
    except ValueError as e:
        return {"ok": False, "error": str(e)}


def element_colors(colors=None, reset=None) -> dict:
    """The element colours of the overlays: phnt's defaults with the person's own (element_colors.json in their runs
    folder). colors {element: colour} sets theirs; reset [elements] (or "all") puts the defaults back."""
    from . import overlay as ov
    if isinstance(reset, str):
        reset = "all" if reset.strip().lower() == "all" else [e for e in reset.replace(" ", ",").split(",") if e]
    try:
        return ov.set_colors(colors or None, reset or None)
    except ValueError as e:
        return {"ok": False, "error": str(e)}


def image_name(request: str, name: str) -> str:
    """The image a name means: the image of that name, or for a study of several images (a series' frames, an
    image study's points: <study>_001..., <study>_p01...) its last one (2026.12.10.5: get_image "1_series" failed;
    a frame's own name still gives that frame)."""
    f = _folder(request)
    if f is None:
        raise ValueError(f"no request {request!r}")
    stem = Path(name).stem
    if (f / f"{stem}.png").exists():
        return stem
    many = sorted(x.stem for x in f.glob(f"{stem}_*.png")
                  if x.stem[len(stem) + 1:].lstrip("p").isdigit())      # a series' _001..., points' _p01...
    if many:
        return many[-1]
    have = sorted(x.stem for x in f.glob("*.png"))
    raise ValueError(f"no image {name!r} in {f.name}: {', '.join(have) or 'none yet'}")


def image_png(request: str, name: str) -> bytes:
    """A study's image as PNG bytes: the preview the runner wrote (at most 1024 px on its longer side); a study of
    several images gives its last (image_name)."""
    f = _folder(request)
    if f is None:
        raise ValueError(f"no request {request!r}")
    return (f / f"{image_name(request, name)}.png").read_bytes()


def image_where(request: str, name: str) -> str | None:
    """Where a study's image lies on the stage, as a line (images.py), or None for an image without geometry."""
    from . import images
    try:
        name = image_name(request, name)
        return f"{name}: " + images.describe(images.geometry(request, name))
    except (ValueError, KeyError, TypeError):
        return None


def _changes(a: dict, b: dict, prefix: str = "") -> dict:
    out = {}
    for k in ("ranges", "presets", "edx", "licenses", "instrument") if not prefix else b:
        va, vb = a.get(k), b.get(k)
        key = f"{prefix}{k}"
        if isinstance(va, dict) and isinstance(vb, dict):
            out.update(_changes(va, vb, key + "."))
        elif va != vb:
            out[key] = {"was": va, "proposed": vb}
    return out


def profile_show() -> dict:
    return {"path": str(config.profile_path()), "exists": config.profile_path().exists(), "profile": profile.load()}


def profile_default() -> dict:
    if config.profile_path().exists():
        return {"ok": False, "error": f"{config.profile_path()} exists: edit it, or remove it first"}
    p = profile.pure_ui_default() if config.mode() == "ui" else profile.load()
    profile.save(p)
    return {"ok": True, "profile": str(config.profile_path()), "reviewed": False}


def profile_propose(discovery_file: str | None = None) -> dict:
    """A proposal from a saved discovery (the newest one by default)."""
    if discovery_file:
        path = Path(discovery_file)
    else:
        folder = (config.out_dir() / "sim_discovery") if config.simulated() else config.discovery_dir()
        files = sorted(folder.glob("discovery_*.json"))
        if not files:
            return {"ok": False, "error": "no discovery yet: run phnt instrument discover"}
        path = files[-1]
    d = store.read_json(path)
    if not d:
        return {"ok": False, "error": f"{path} is not a discovery file"}
    before = profile.load()
    prop = profile.propose(d)
    return {"ok": True, "from": str(path), "proposal": str(profile.proposed_path()), "changes": _changes(before, prop)}


def profile_import(path: str, who: str = "") -> dict:
    return profile.import_file(path, who)


def profile_set(key: str, value_json: str) -> dict:
    try:
        value = json.loads(value_json)
    except ValueError:
        value = value_json
    return profile.set_value(key, value)


def dumps(o) -> str:
    return json.dumps(o, indent=1, default=str, ensure_ascii=False)
