"""survey.py — phase 5: a survey of the stubs loaded in a holder, approved once by the operator.

A survey names the stubs to go through (by their sockets' codes in the holder map), the settings for each (kV, spot,
detector, charge reduction: the samples differ), the study kinds Claude may use, and what is planned on each stub
(for the time estimate). The operator's Yes is given once, for the survey as a whole; requests made inside it
(run_studies with survey=<id>) are then checked against it and go ahead without a new question. Anything outside
it is refused. One NavCam image at the start (outside the survey) and the SEM only after it (Nicola, 2026-12-02).

The active survey is kept in PHNT_HOME/survey.json; its folder (PHNT_OUT/survey_...) holds the approval's request
and, at the end, the summary.
"""
from __future__ import annotations

import math
import time

from . import config, plan, profile, store

KINDS = ("image", "move", "focus", "montage", "series", "particles", "eds_point", "eds_grid", "calibration")
SETUP_KEYS = ("kv", "spot", "detector", "charge_reduction", "sed_fraction")
EDS_CHOICES = ("none", "field", "spots", "particles", "grid")
START_MIN = 3.0           # the first stub's arrival from the NavCam (2026-12-03: 3.4 min)
MARGIN_MM = 0.5            # a study's positions stay this far inside the stub's edge

FORMAT = {
    "holder_type": "the holder's type (default: the one loaded, as the instrument reports it)",
    "stubs": "{socket code: stub}: the stubs to survey, in this order (the codes from the holder map)",
    "kinds": f"the study kinds Claude may use, from {', '.join(KINDS)} (default: all of them)",
    "unsupervised": "true if it may run with nobody at the microscope (said in the question)",
    "time_limit_min": "optional: the survey ends when this is used up (default: no limit)",
    "notes": "free notes kept with the survey",
    "resume": "optional: the id of a stopped or ended survey to go on with: its stubs with no study done yet, their "
              "settings and plans, and its other keys (anything given here replaces them); a new Yes",
    "stub": {
        "name": "what is on the stub (into each study's sample.name)",
        "notes": "free notes",
        "sensitive": "beam-sensitive: the profile's lower kV and spot caps apply",
        "d_mm": "this survey's stub diameter in mm (default: the holder map's for the socket): studies stay within "
                f"d_mm/2 - {MARGIN_MM} mm of its centre",
        "setup": f"this stub's settings, used by every study on it: {', '.join(SETUP_KEYS)} (a study may not set "
                 "them otherwise; wd_mm and the field stay free)",
        "plan": "what is planned on the stub, for the estimate: overview_tiles [nx, ny] (default [3, 3]), "
                "overview_hfw_um (500), regions (3), hfw_um per region (e.g. [100, 20]), eds "
                f"({' / '.join(EDS_CHOICES)}; default none), eds_live_s (5), grid [nx, ny] (for eds grid)",
    },
}


def active_path():
    return config.live_dir() / "survey.json"


def active() -> dict:
    """The active survey's record, or {}."""
    return store.read_json(active_path()) if active_path().exists() else {}


from .format import _num


def _setup_errors(code: str, setup: dict, sensitive: bool, prof: dict) -> list:
    from . import format as fmt
    errs = []
    if not isinstance(setup, dict):
        return [f"stubs.{code}.setup must be an object"]
    for k, v in setup.items():
        if k not in SETUP_KEYS:
            errs.append(f"stubs.{code}.setup.{k}: a stub's settings are {', '.join(SETUP_KEYS)} (the field, WD and "
                        "frames are set per study)")
            continue
        if (e := fmt.BLOCKS["setup"][k].check(v, prof)):
            errs.append(f"stubs.{code}.setup.{k} {e}")
    lim = prof["limits"]
    kv = fmt.resolve_kv(setup.get("kv"), prof) if "kv" in setup else None
    spot = fmt.resolve_spot(setup.get("spot"), prof) if "spot" in setup else None
    kmax = lim["kv_max_sensitive"] if sensitive else lim["kv_max"]
    smax = lim["spot_max_sensitive"] if sensitive else lim["spot_max"]
    if _num(kv) and kv > kmax + 1e-9:
        errs.append(f"stubs.{code}.setup.kv {kv} is above limits.kv_max{'_sensitive' if sensitive else ''} {kmax}")
    if _num(spot) and spot > smax + 1e-9:
        errs.append(f"stubs.{code}.setup.spot {spot} is above limits.spot_max{'_sensitive' if sensitive else ''} "
                    f"{smax}")
    return errs


def _plan_of(stub: dict) -> dict:
    p = dict(stub.get("plan") or {})
    p.setdefault("overview_tiles", [3, 3])
    p.setdefault("overview_hfw_um", 500.0)
    p.setdefault("regions", 3)
    p.setdefault("hfw_um", [100.0, 20.0])
    p.setdefault("eds", "none")
    p.setdefault("eds_live_s", 5.0)
    p.setdefault("grid", [16, 9])
    return p


def _plan_errors(code: str, p: dict) -> list:
    errs = []
    t = p.get("overview_tiles")
    if not (isinstance(t, list) and len(t) == 2 and all(isinstance(x, int) and 1 <= x <= 20 for x in t)):
        errs.append(f"stubs.{code}.plan.overview_tiles: [nx, ny], 1 to 20 each")
    if not (_num(p.get("overview_hfw_um")) and 10 <= p["overview_hfw_um"] <= 2000):
        errs.append(f"stubs.{code}.plan.overview_hfw_um: 10 to 2000 µm")
    if not (isinstance(p.get("regions"), int) and 0 <= p["regions"] <= 50):
        errs.append(f"stubs.{code}.plan.regions: 0 to 50")
    h = p.get("hfw_um")
    if not (isinstance(h, list) and all(_num(x) and 1 <= x <= 2000 for x in h)):
        errs.append(f"stubs.{code}.plan.hfw_um: a list of fields, 1 to 2000 µm")
    if p.get("eds") not in EDS_CHOICES:
        errs.append(f"stubs.{code}.plan.eds: one of {', '.join(EDS_CHOICES)}")
    if not (_num(p.get("eds_live_s")) and 0.1 <= p["eds_live_s"] <= 120):
        errs.append(f"stubs.{code}.plan.eds_live_s: 0.1 to 120 s")
    g = p.get("grid")
    if not (isinstance(g, list) and len(g) == 2 and all(isinstance(x, int) and 1 <= x <= 64 for x in g)):
        errs.append(f"stubs.{code}.plan.grid: [nx, ny], 1 to 64 each")
    return errs


def holder_of(sv: dict, prof: dict) -> tuple[str, dict | None]:
    t = str(sv.get("holder_type") if sv.get("holder_type") is not None else prof["instrument"].get("holder_type"))
    return t, profile.holder(prof, t)


def validate(sv, prof: dict) -> dict:
    """Static checks of a survey (each error says the fix), with its time estimate."""
    errors, warnings = [], []
    if not isinstance(sv, dict):
        return {"ok": False, "errors": ["a survey is an object with stubs"], "warnings": []}
    if "resume" in sv:
        sv, why = resumed(sv)
        if why:
            return {"ok": False, "errors": why, "warnings": []}
        warnings.append(f"resumes survey {sv['resumed_from']}: stubs {', '.join(sv.get('stubs') or {})}")
    for k in sv:
        if k == "resumed_from":
            continue
        if k not in FORMAT or k == "stub":
            errors.append(f"unknown key {k!r}: allowed {', '.join(x for x in FORMAT if x != 'stub')}")
    htype, h = holder_of(sv, prof)
    if h is None or not h.get("sockets"):
        errors.append(f"no holder map for holder type {htype}: a person records its sockets first "
                      "(phnt holder set TYPE CODE X_MM Y_MM)")
    stubs = sv.get("stubs")
    if not isinstance(stubs, dict) or not stubs:
        errors.append("stubs: {socket code: stub}, at least one")
        stubs = {}
    for code, st in stubs.items():
        if h is not None and code not in h.get("sockets", {}):
            errors.append(f"stubs.{code}: no socket {code!r} on holder {htype} (its sockets: "
                          f"{', '.join(sorted(h.get('sockets', {})))})")
        if not isinstance(st, dict):
            errors.append(f"stubs.{code} must be an object")
            continue
        for k in st:
            if k not in ("name", "notes", "sensitive", "setup", "plan", "d_mm"):
                errors.append(f"stubs.{code}.{k}: allowed name, notes, sensitive, setup, plan, d_mm")
        if "d_mm" in st and not (_num(st["d_mm"]) and 1 <= st["d_mm"] <= 60):
            errors.append(f"stubs.{code}.d_mm: the stub's diameter, 1 to 60 mm")
        if "sensitive" in st and not isinstance(st["sensitive"], bool):
            errors.append(f"stubs.{code}.sensitive must be true or false")
        errors += _setup_errors(code, st.get("setup") or {}, bool(st.get("sensitive")), prof)
        errors += _plan_errors(code, _plan_of(st))
        if not (st.get("setup") or {}).get("kv"):
            warnings.append(f"stubs.{code}: no kV set: the kV as found is used on it")
    if h is not None:
        for a, b in h.get("excludes") or []:
            if a in stubs and b in stubs:
                errors.append(f"sockets {a} and {b} cannot hold stubs at the same time on this holder: one of them")
        # this survey's own stub sizes: two neighbours must not overlap (2026-12-04)
        so = h.get("sockets") or {}
        codes = [c for c in stubs if c in so and isinstance(stubs[c], dict)]
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                da = float(stubs[a].get("d_mm") or so[a].get("d_mm") or profile.STUB_D_MM)
                db = float(stubs[b].get("d_mm") or so[b].get("d_mm") or profile.STUB_D_MM)
                if "d_mm" not in stubs[a] and "d_mm" not in stubs[b]:
                    continue                                # the holder map's own sizes: its excludes say it
                gap = math.hypot(so[a]["x_mm"] - so[b]["x_mm"], so[a]["y_mm"] - so[b]["y_mm"])
                if gap < (da + db) / 2.0:
                    errors.append(f"stubs {a} ({da:g} mm) and {b} ({db:g} mm) would overlap: their centres are "
                                  f"{gap:.1f} mm apart; one of them, or smaller d_mm")
    kinds = sv.get("kinds", list(KINDS))
    if not (isinstance(kinds, list) and kinds and all(k in KINDS for k in kinds)):
        errors.append(f"kinds: a list from {', '.join(KINDS)}")
    if "unsupervised" in sv and not isinstance(sv["unsupervised"], bool):
        errors.append("unsupervised must be true or false")
    tl = sv.get("time_limit_min")
    if tl is not None and not (_num(tl) and tl > 0):
        errors.append("time_limit_min: minutes, or leave it out (no limit)")
    est = estimate(sv, prof) if not errors else {"minutes": 0}
    if not errors and tl is not None and est["minutes"] > tl:
        warnings.append(f"the estimate ({est['minutes']:.0f} min) is above time_limit_min ({tl:g}): the survey "
                        "will end before its last stubs")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "estimate": est}


# ---- time --------------------------------------------------------------------------------------------------------

def _stub_minutes(st: dict, prof: dict) -> dict:
    p = _plan_of(st)
    setup = {k: v for k, v in (st.get("setup") or {}).items() if k in ("kv", "spot", "detector")}
    parts = {}
    # focus on arrival: a search at a wide field, then the Phenom's autofocus and a check image (2026.12.03.1)
    af = float(prof["timing"]["autofocus_s"])
    parts["focus"] = (20.0 + af + 8.0) / 60.0
    nx, ny = p["overview_tiles"]
    ov = {"kind": "montage", "setup": setup, "acquire": {"size_px": [1024, 1024], "frames": 2,
                                                         "hfw_um": p["overview_hfw_um"]},
          "montage": {"tiles": [nx, ny], "overlap": 0.15}}
    parts["overview"] = plan.estimate("montage", ov, prof)["minutes"]
    img_m = sum(plan.estimate("image", {"kind": "image", "setup": setup,
                                        "acquire": {"size_px": [2048, 2048], "frames": 4, "hfw_um": f}},
                              prof)["minutes"] for f in p["hfw_um"])
    move_m = plan.move_s(0.3 * float(st.get("d_mm") or profile.STUB_D_MM) * 1000.0, prof) / 60.0
    # each region's image focused first (2026-12-03: 5-15 s each, not counted before)
    parts["regions"] = p["regions"] * (img_m + move_m + len(p["hfw_um"]) * af / 60.0)
    eds = p["eds"]
    sp_m = plan.spectrum_s({"live_s": p["eds_live_s"]}, prof) / 60.0
    if eds == "field":
        parts["eds"] = p["regions"] * sp_m
    elif eds == "spots":
        parts["eds"] = p["regions"] * 3 * (sp_m + float(prof["timing"]["spot_move_s"]) / 60.0)
    elif eds == "particles":
        parts["eds"] = p["regions"] * (10 * (sp_m + float(prof["timing"]["spot_move_s"]) / 60.0) + 0.2)
    elif eds == "grid":
        gx, gy = p["grid"]
        parts["eds"] = p["regions"] * gx * gy * (plan.spectrum_s({"live_s": min(p["eds_live_s"], 1.0)}, prof)
                                                 + float(prof["timing"]["spot_move_s"])) / 60.0
    else:
        parts["eds"] = 0.0
    return {k: round(v, 2) for k, v in parts.items()}


def estimate(sv: dict, prof: dict) -> dict:
    """Minutes: per stub (focus, overview, regions, EDS), the moves between the stubs, settings changed between
    them (charge reduction ~2 min, kV ~0.3 min), an EDS energy calibration once per kV that has EDS, and the start
    (the sample to the SEM, ~3 min) on the first stub."""
    htype, h = holder_of(sv, prof)
    sockets = (h or {}).get("sockets", {})
    per, prev, extra, kvs = {}, None, 0.0, set()
    prev_setup = {}
    for code, st in (sv.get("stubs") or {}).items():
        so = sockets.get(code) or {}
        st = dict(st, d_mm=st.get("d_mm") or so.get("d_mm"))
        parts = _stub_minutes(st, prof)
        setup = st.get("setup") or {}
        if prev is not None and so:
            d = math.hypot(so["x_mm"] - prev["x_mm"], so["y_mm"] - prev["y_mm"]) * 1000.0
            parts["move_here"] = round(plan.move_s(d, prof) / 60.0, 2)
        elif prev is None:
            # the first stub: the sample to the SEM from the NavCam (where a survey usually starts: its overview),
            # the vacuum and the first focus search (2026-12-03: 3.4 min)
            parts["start"] = START_MIN
        if setup.get("charge_reduction") and setup.get("charge_reduction") != prev_setup.get("charge_reduction"):
            parts["charge_reduction"] = 2.0          # 2026-12-03: ~2 min to Low and stable
        if setup.get("kv") is not None and setup.get("kv") != prev_setup.get("kv"):
            parts["kv_change"] = 0.3
        if _plan_of(st)["eds"] != "none":
            kv = setup.get("kv")
            if kv not in kvs:
                kvs.add(kv)
                parts["eds_calibration"] = 1.0
        per[code] = {"minutes": round(sum(parts.values()), 1), "parts": parts}
        prev, prev_setup = so or prev, setup
    total = sum(v["minutes"] for v in per.values()) + extra
    return {"minutes": round(total, 1), "per_stub": per,
            "note": "from phnt's per-study estimates and the profile's timing; updated as the survey runs "
                    "(survey_status)"}


# ---- the question --------------------------------------------------------------------------------------------------

def question(sid: str, sv: dict, prof: dict, est: dict) -> str:
    htype, h = holder_of(sv, prof)
    parts = []
    for code, st in (sv.get("stubs") or {}).items():
        s = st.get("setup") or {}
        bits = [f"{s['kv']} kV" if "kv" in s else "kV as found", f"spot {s['spot']}" if "spot" in s else None,
                s.get("detector"), f"charge reduction {s['charge_reduction']}" if "charge_reduction" in s else None]
        eds = _plan_of(st)["eds"]
        bits.append("no EDS" if eds == "none" else f"EDS {eds}")
        parts.append(f"{code} '{st.get('name') or '?'}' ({', '.join(b for b in bits if b)})")
    kinds = sv.get("kinds", list(KINDS))
    tl = sv.get("time_limit_min")
    rs = f" (resumes survey {sv['resumed_from']}: its stubs with no study done)" if sv.get("resumed_from") else ""
    return (f"phnt survey {sid} on the {profile.instrument_name(prof)}{rs}: {len(parts)} stub(s) on holder "
            f"{(h or {}).get('name') or htype}: "
            f"{'; '.join(parts)}. Study kinds: {', '.join(kinds)}. "
            f"{'It may run with nobody at the microscope. ' if sv.get('unsupervised') else ''}"
            f"Estimate ~{est['minutes']:.0f} min; {'no time limit' if tl is None else f'time limit {tl:g} min'}. "
            "The stage moves between these stubs and stays inside each stub's disc; each stub's settings are set "
            "on it. The steps inside this survey go ahead without asking again; STOP at any time ends it. "
            "Nothing is loaded, unloaded or opened. Go ahead?")


# ---- requests inside a survey ------------------------------------------------------------------------------------

def socket_centre(prof: dict, sv: dict, code: str) -> tuple[float, float, float]:
    """(x_m, y_m, usable radius µm) of a stub's socket."""
    _, h = holder_of(sv, prof)
    so = h["sockets"][code]
    d_mm = ((sv.get("stubs") or {}).get(code) or {}).get("d_mm") or so.get("d_mm") or profile.STUB_D_MM
    r_um = (float(d_mm) / 2.0 - MARGIN_MM) * 1000.0
    return so["x_mm"] / 1000.0, so["y_mm"] / 1000.0, r_um


def check_request(studies: dict, sid: str, prof: dict, warnings: list | None = None) -> tuple[list, dict]:
    """Errors for requests inside the active survey sid, and the studies with each stub's settings and name filled
    in. Every study names its stub; its kind is one the survey allows; its settings are the stub's; its positions
    stay inside the stub's disc."""
    from .runner import study_offsets
    act = active()
    errs = []
    if not act or act.get("id") != sid:
        return [f"survey {sid!r} is not the active survey ({act.get('id') or 'none'}): start_survey first"], studies
    if act.get("state") != "approved":
        return [f"survey {sid} is {act.get('state')}: start a new one (a new Yes) to go on"], studies
    from . import facility
    who = act.get("user")
    if who and facility.norm(who) != facility.norm(facility.current_user()):
        return [f"survey {sid} is another account's ({who}): start your own"], studies
    sv = act["survey"]
    tl = sv.get("time_limit_min")
    if tl is not None and act.get("used_s", 0.0) / 60.0 >= tl:
        return [f"survey {sid} has used its time limit ({tl:g} min)"], studies
    kinds = sv.get("kinds", list(KINDS))
    out = {}
    for name, s in studies.items():
        s = dict(s)
        code = s.get("stub")
        if code not in (sv.get("stubs") or {}):
            errs.append(f"{name}: stub {code!r} is not in survey {sid} ({', '.join(sv.get('stubs') or {})})")
            out[name] = s
            continue
        if s.get("kind") not in kinds:
            errs.append(f"{name}: kind {s.get('kind')} is not one survey {sid} allows ({', '.join(kinds)})")
        if s.get("kind") == "calibration" and (s.get("calibration") or {}).get("target") != "eds_energy":
            errs.append(f"{name}: inside a survey, calibration is eds_energy only")
        st = sv["stubs"][code]
        want = st.get("setup") or {}
        have = dict(s.get("setup") or {})
        for k in SETUP_KEYS:
            if k in have and k in want and have[k] != want[k]:
                errs.append(f"{name}: setup.{k} {have[k]!r} differs from stub {code}'s {want[k]!r} (the stub's "
                            "settings hold for every study on it)")
            elif k in have and k not in want:
                errs.append(f"{name}: setup.{k} is not set for stub {code} in the survey (the survey's Yes did not "
                            "include it)")
        # kV, spot and the detector go into each study; charge reduction is set once, on arriving at the stub
        have.update({k: v for k, v in want.items() if k != "charge_reduction"})
        # (a kind without a setup block, a move, takes none: see below)
        have.pop("charge_reduction", None)
        if have:
            s["setup"] = have
        from . import format as fmt
        blocks = (fmt.KINDS.get(s.get("kind")) or {}).get("blocks", ())
        if "sample" in blocks:
            smp = dict(s.get("sample") or {})
            smp.setdefault("name", st.get("name") or code)
            if st.get("sensitive"):
                smp["sensitive"] = True
            s["sample"] = smp
        if "setup" not in blocks:
            s.pop("setup", None)
        fr = (s.get("acquire") or {}).get("frames")
        kv_ = (st.get("setup") or {}).get("kv")
        low = (isinstance(kv_, (int, float)) and kv_ < 8) or (st.get("setup") or {}).get("charge_reduction") \
            or st.get("sensitive")
        if warnings is not None and low and s.get("kind") in ("image", "montage", "particles") and (fr or 1) < 8:
            # 2026-12-03: the paper at 5.3 kV, charge reduction Low, 2 frames a tile: only noise
            warnings.append(f"{name}: {fr or 'default'} frames on stub {code} ({kv_ or '?'} kV"
                            f"{', charge reduction' if (st.get('setup') or {}).get('charge_reduction') else ''}): "
                            "little signal there; 8-16 frames")
        cx_m, cy_m, r_um = socket_centre(prof, sv, code)
        try:
            offs = study_offsets(s, prof, (cx_m, cy_m))
        except Exception:  # noqa: BLE001 - the study's own validation says what is wrong
            offs = []
        far = [o for o in offs if math.hypot(*o) > r_um + 1e-6]
        if far:
            errs.append(f"{name}: position(s) {far[:3]} µm are outside stub {code} (within {r_um / 1000:.2f} mm "
                        "of its centre)")
        out[name] = s
    return errs, out


def record(sid: str, request: str, studies: dict, results: dict, seconds: float, final: str):
    """The runner's account of a request inside the survey: per stub, its studies and time."""
    act = active()
    if act.get("id") != sid:
        return
    act["used_s"] = round(float(act.get("used_s", 0.0)) + seconds, 1)
    rs = results.get("studies") or {}
    # each stub gets its share of the request's whole time (the arrival's WD search and autofocus, moves and saving
    # too: M10 at the XL, 2026-12-04, showed 0.0 min for a stub whose request took 0.7 min), by its studies' seconds
    own = {}
    for name, r in rs.items():
        code = (studies.get(name) or {}).get("stub")
        own[code] = own.get(code, 0.0) + float(r.get("seconds") or 0.0)
    tot = sum(own.values())
    for name, r in rs.items():
        code = (studies.get(name) or {}).get("stub")
        d = act.setdefault("stubs", {}).setdefault(code, {"studies": [], "seconds": 0.0})
        d["studies"].append({"request": request, "study": name, "kind": r.get("kind"), "ok": r.get("ok"),
                             "seconds": r.get("seconds")})
    for code, o in own.items():
        d = act["stubs"][code]
        share = (o / tot) if tot > 0 else 1.0 / len(own)
        d["seconds"] = round(d["seconds"] + max(float(seconds), tot) * share, 1)
    act.setdefault("requests", []).append({"request": request, "state": final, "seconds": round(seconds, 1)})
    if final == "stopped":
        act["state"] = "stopped"
        act["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        act["why"] = (results.get("stopped") or "stopped")
    store.write_json(active_path(), act)


def record_of(sid: str) -> dict:
    """A survey's record: the active one, or the summary its folder kept when it ended."""
    act = active()
    if act.get("id") == sid:
        return act
    return store.read_json(config.out_dir() / str(sid) / "survey_summary.json")


def done_stubs(rec: dict) -> list:
    """The stubs with at least one study done."""
    return [c for c, d in (rec.get("stubs") or {}).items() if any(x.get("ok") for x in d.get("studies") or [])]


def resumed(sv: dict) -> tuple[dict, list]:
    """A survey that goes on from a stopped or ended one (2026-12-04): its stubs with no study done yet (unless this
    one names its own), with their settings and plans, and its other keys unless given here. (survey, errors)."""
    sid = sv.get("resume")
    rec = record_of(sid) if isinstance(sid, str) and sid else {}
    if not rec or not rec.get("survey"):
        return sv, [f"resume: no survey {sid!r} here (its id, as survey_status or the start gave it)"]
    if rec.get("state") == "approved":
        return sv, [f"resume: survey {sid} is still active: run_studies inside it, or end_survey first"]
    old = rec["survey"]
    new = {k: v for k, v in old.items() if k != "stubs"}
    new.update({k: v for k, v in sv.items() if k != "resume"})
    if "stubs" not in sv:
        done = set(done_stubs(rec))
        new["stubs"] = {c: st for c, st in (old.get("stubs") or {}).items() if c not in done}
        if not new["stubs"]:
            return sv, [f"resume: every stub of survey {sid} has studies done: name the stubs to go on with"]
    new["notes"] = (str(new.get("notes") or "") + f" (resumes {sid})").strip()
    new["resumed_from"] = sid
    return new, []


def _caption(req: dict, name: str, r: dict) -> str:
    """One line for a study's image: kind, the sample, kV, detector, field, WD, frames, the time it took."""
    s = (req.get("studies") or {}).get(name) or {}
    m = r.get("meta") or {}
    px = (m.get("pixel_m") or [None])[0]
    w = ((s.get("acquire") or {}).get("size_px") or [None])[0]
    field = (r.get("setup") or {}).get("hfw_um") or (round(px * w * 1e6, 1) if px and w else None)
    bits = [r.get("kind") or s.get("kind"), (s.get("sample") or {}).get("name"),
            f"{m.get('kv'):g} kV" if isinstance(m.get("kv"), (int, float)) else None, m.get("detector"),
            f"field {field:g} µm" if isinstance(field, (int, float)) else None,
            f"WD {m['wd_m'] * 1e3:.2f} mm" if isinstance(m.get("wd_m"), (int, float)) else None,
            f"{float(m['frames']):g} frames" if m.get("frames") else None,
            f"{r['seconds']:g} s" if isinstance(r.get("seconds"), (int, float)) else None]
    return ", ".join(str(b) for b in bits if b)


def _setup_words(setup: dict) -> str:
    w = {"kv": lambda v: f"{v:g} kV" if isinstance(v, (int, float)) else f"kV {v}",
         "spot": lambda v: f"spot {v}", "detector": lambda v: f"detector {v}",
         "charge_reduction": lambda v: f"charge reduction {v}", "emission": lambda v: f"emission {v}"}
    return ", ".join(w.get(k, lambda v, k=k: f"{k} {v}")(v) for k, v in setup.items())


def chain_of(rec: dict) -> list:
    """The survey's parts, first to last: the surveys it resumed (resumed_from), then itself."""
    out, seen, cur = [rec], {rec.get("id")}, rec
    while (cur.get("survey") or {}).get("resumed_from") and len(out) < 20:
        sid = cur["survey"]["resumed_from"]
        if sid in seen:
            break
        prev = record_of(sid)
        if not prev:
            break
        out.insert(0, prev)
        seen.add(sid)
        cur = prev
    return out


_REPORT_CACHE: dict[str, tuple[str, dict]] = {}


def write_report(rec: dict) -> dict:
    """The survey's report material (2026-12-04): report.md and report.html in its folder, per stub every image of
    its studies with a caption (kind, sample, kV, detector, field, WD, frames, time) and its request and study, to
    choose from for a report; a resumed survey's report has its earlier parts too. The images stay in their
    requests' folders (linked: ../<request>/<file>); the HTML page also carries a small copy of each (M10 at the XL,
    2026-12-04: the page sent on its own showed no images)."""
    from pathlib import Path
    import base64
    import html as _h
    import json
    from . import render
    folder = Path(rec.get("folder") or (config.out_dir() / str(rec.get("id"))))
    parts = chain_of(rec)
    sig = json.dumps([(p.get("id"), p.get("state"), p.get("ended"), p.get("used_s"), p.get("stubs")) for p in parts],
                     sort_keys=True, default=str)
    hit = _REPORT_CACHE.get(str(folder))
    if hit is not None and hit[0] == sig and (folder / "report.html").exists() and (folder / "report.md").exists():
        return dict(hit[1])
    md = [f"# Survey {rec.get('id')}", ""]
    body = []
    n_img = 0
    for part in parts:
        sv = part.get("survey") or {}
        end = (f"ended {part['ended']}" if part.get("ended") else str(part.get("state") or "?"))
        line = (f"{'Survey ' + str(part.get('id')) + ': a' if len(parts) > 1 else 'A'}pproved "
                f"{part.get('approved') or '?'} by {part.get('by') or '?'}; {end}; "
                f"{round(float(part.get('used_s') or 0) / 60, 1)} min used.")
        md += [line, ""]
        body.append(f"<p>{_h.escape(line)}</p>")
        for code, st in (sv.get("stubs") or {}).items():
            studies = ((part.get("stubs") or {}).get(code) or {}).get("studies") or []
            if len(parts) > 1 and not studies:
                continue                       # a stub left for a later part: shown there
            head = f"{code}: {st.get('name') or '?'}"
            sub = _setup_words(st.get("setup") or {})
            md += [f"## {head}", "", sub, ""] if sub else [f"## {head}", ""]
            body.append(f"<h2>{_h.escape(head)}</h2>" + (f"<p>{_h.escape(sub)}</p>" if sub else ""))
            rows = []
            for x in studies:
                rq, nm = x.get("request"), x.get("study")
                req = store.read_json(config.out_dir() / str(rq) / "request.json")
                res = (store.read_json(config.out_dir() / str(rq) / "results.json").get("studies") or {}).get(nm) or {}
                pngs = [v for v in (res.get("files") or {}).values() if isinstance(v, str) and v.endswith(".png")]
                if not pngs:
                    pngs = sorted(p.name for p in (config.out_dir() / str(rq)).glob(f"{nm}*.png"))
                cap = _caption(req, nm, res) + ("" if x.get("ok") else " (not ok)")
                for p in pngs:
                    n_img += 1
                    rel = f"../{rq}/{p}"
                    src = rel
                    try:
                        small = render.thumbnail(render.read_png((config.out_dir() / str(rq) / p).read_bytes()),
                                                 480, 480)
                        src = "data:image/png;base64," + base64.b64encode(render.png_bytes(small)).decode("ascii")
                    except Exception:  # noqa: BLE001 - the link alone
                        pass
                    md += [f"![{cap}]({rel})", "", f"*{n_img}. {cap}* ({rq}/{nm})", ""]
                    rows.append(f'<figure><a href="{_h.escape(rel)}"><img src="{_h.escape(src)}"></a>'
                                f"<figcaption><b>{n_img}.</b> {_h.escape(cap)} <small>({_h.escape(str(rq))}/"
                                f"{_h.escape(str(nm))})</small></figcaption></figure>")
            if not rows:
                md += ["(no images)", ""]
            body.append("<div class=g>" + "".join(rows) + "</div>" if rows else "<p>(no images)</p>")
    (folder / "report.md").write_text("\n".join(md), encoding="utf-8")
    page = ("<!DOCTYPE html><html><head><meta charset=utf-8><title>Survey " + _h.escape(str(rec.get("id")))
            + "</title><style>body{font-family:system-ui,sans-serif;margin:1.5em}.g{display:grid;grid-template-columns:"
            "repeat(auto-fill,minmax(260px,1fr));gap:12px}figure{margin:0}img{width:100%;border:1px solid #ccc}"
            "figcaption{font-size:13px;margin-top:4px}</style></head><body>"
            + f"<h1>Survey {_h.escape(str(rec.get('id')))}</h1>" + "".join(body) + "</body></html>")
    (folder / "report.html").write_text(page, encoding="utf-8")
    res = {"report": str(folder / "report.html"), "markdown": str(folder / "report.md"), "images": n_img,
           "parts": [p.get("id") for p in parts]}
    _REPORT_CACHE[str(folder)] = (sig, res)
    return dict(res)


def status(prof: dict) -> dict:
    act = active()
    if not act:
        return {"ok": True, "survey": None, "note": "no survey: start_survey"}
    sv = act.get("survey") or {}
    est = act.get("estimate") or {}
    per = est.get("per_stub") or {}
    stubs, left = {}, 0.0
    for code in sv.get("stubs") or {}:
        d = (act.get("stubs") or {}).get(code) or {}
        e = (per.get(code) or {}).get("minutes", 0.0)
        used = d.get("seconds", 0.0) / 60.0
        stubs[code] = {"name": sv["stubs"][code].get("name"), "studies": len(d.get("studies") or []),
                       "ok": sum(1 for x in d.get("studies") or [] if x.get("ok")),
                       "minutes": round(used, 1), "estimate_min": e}
        left += max(0.0, e - used)
    used = act.get("used_s", 0.0) / 60.0
    return {"ok": True, "survey": act.get("id"), "state": act.get("state"), "approved": act.get("approved"),
            "by": act.get("by"), "unsupervised": sv.get("unsupervised", False), "stubs": stubs,
            "used_min": round(used, 1), "left_min": round(left, 1),
            "expected_end": time.strftime("%H:%M", time.localtime(time.time() + left * 60)),
            "time_limit_min": sv.get("time_limit_min"), "kinds": sv.get("kinds", list(KINDS)),
            "folder": act.get("folder"), **({"why": act["why"]} if act.get("why") else {})}
