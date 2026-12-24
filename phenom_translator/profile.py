"""profile.py — the machine profile: what this XL can do and the limits a person has set.

Three layers, as in ls6t:
  - DEFAULT: cautious limits and the values measured on the XL on 2026-11-23 (planning.md), used until a person
    reviews a profile;
  - propose(discovery): a proposal built from `phnt instrument discover` (ranges, presets, EDX geometry, licenses,
    holder) on top of the current profile's limits, written to profile.proposed.json for a person to read and edit;
  - import_file(): the edited proposal, checked and marked reviewed (a person only: the CLI, never the LLM).

Until a profile is reviewed, phnt can read the instrument and validate studies, but (from phase 2) it does not
switch the beam on for a study.
"""
from __future__ import annotations

import copy
import math
import datetime as _dt
import json
import threading
from pathlib import Path

from . import config, store

_PROFILE_LOCK = threading.Lock()
_PROFILE_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}


def clear_cache() -> None:
    """Drop cached profile merges (used by tests)."""
    with _PROFILE_LOCK:
        _PROFILE_CACHE.clear()

DEFAULT = {
    "reviewed": False,
    "reviewed_at": None,
    "source": "default",
    "instrument": {"model": "Phenom XL", "name": None, "instrument_id": None, "holder_type": 100, "holder": "XL Manual Height",
                   "features": ["XL 100 x 100 mm stage"],
                   # the sample door (2026.12.17.1): "motor" (the XL: opened and closed only by its motor, so a
                   # sample exchange calls OpenDoor and CloseDoor) or "manual" (the Pure: the person opens and closes
                   # it); null: from the model, "motor" for an XL, "manual" otherwise
                   "door": None},
    "ranges": {  # what the instrument can do (discovery); limits below are what phnt may do
        "kv": [4.8, 20.5], "spot": [0.0, 5.8], "wd_mm": [1.0, 60.0], "hfw_um": [2.47, 877.0],
        "stage_x_mm": [-50.0, 50.0], "stage_y_mm": [-50.0, 50.0], "image_px_max": 2048,
        "live_view_px": [960, 540],
        # the largest field shrinks at short WD, close to linearly (~50–52 µm per mm of WD), measured 2026-11-23
        "hfw_max_um_at_wd_mm": {"3.30": 726.007, "3.90": 755.281, "6.30": 877.216, "8.70": 1003.2},
        # where the Phenom's autofocus stops when it fails (the XL: 3.3 mm, seen 2026-12-03 and three times in M11,
        # 2026-12-04); an autofocus that jumps there is undone; null: no such end
        "autofocus_false_end_mm": 3.3,
        # the stage lands on a grid of this pitch (the XL's backlash-corrected moves: every read-back a multiple of
        # 10 µm from the last, O7 2026-12-05; the images agree to ~1 µm): a montage's steps are whole multiples of
        # it, so its tiles land exactly where planned from each other; 0: anywhere
        "stage_step_um": 10.0,
        # the last few µm of each position by image shift, as the Phenom UI does (the stage position read back
        # includes it): moves within ~1 µm, montage steps as asked; false: the stage's grid alone, steps snapped
        "fine_by_image_shift": True},
    "limits": {  # set by a person
        "kv_max": 15.0, "kv_max_sensitive": 10.0,
        "spot_max": 5.1, "spot_max_sensitive": 3.3,
        "max_move_mm": 10.0,          # stage, from the home spot
        "frames_max": 64, "dwell_us_max": 100.0,
        "image_s_max": 120.0,         # one image: a STOP may wait for it (Q24)
        "eds_live_s_max": 10.0,       # one spectrum: a spectrum cannot be stopped early (Q19)
        "eds_points_max": 4096,
        "montage_tiles_max": 400,
        "series_count_max": 500,
        "study_minutes_max": 60.0,      # one study (refused above)
        "request_minutes_max": 120.0},  # a whole request (warned above: the instrument is held that long)
    # study kinds that may run without an operator Yes when every study in the request is in this set (2026.12.24.1):
    # null uses the instrument default (["wake", "navcam"] on Pure UI; [] on XL); set [] to always ask
    "confirm": {"skip_kinds": None},
    "presets": {
        "kv": {"AllMaterials": 5.3, "HighResolution": 10.0, "Analysis": 15.0},
        "spot": {"Low": 2.1, "Image": 3.3, "Point": 4.3, "Map": 5.1},
        "emission_ua": {"Nominal": 40.3, "Low": 20.0},
        "pressure_pa": {"High": 60.0, "Medium": 10.0, "Low": 0.1}},
    "edx": {"takeoff_deg": 28.5, "wd_optimal_mm": [4.5, 10.0], "wd_acceptable_mm": [3.0, 12.0],
            "detector": "Ametek Dp5, window C2, 25 mm2", "enabled": True,
            "energy_correction_ev": {}},   # per "kV": measured by an EDS calibration study (phase 4)
    "licenses": {"Spectroscopy": False, "Stitching": False, "ParticleMetric": False,
                 "RoughnessReconstruction": False, "AsbestosDetection": False, "LiveVideo": False,
                 "FastSpectrum": False, "EdsMap": False, "ResolutionMeasurement": False},
    "timing": {  # seconds; 'measured' ones from docs/discovery, 'assumed' until TESTING.md measures them
        "image_overhead_s": 0.1, "dwell_default_us": 0.21,
        "eds_overhead_s": 0.07, "eds_real_per_live": 1.2, "spot_move_s": 0.6,
        "stage_mm_per_s": 15.0, "stage_settle_s": 5.0, "autofocus_s": 8.2, "navcam_s": 2.0,
        "standby_to_operational_s": 30.0},
    # the holders' sockets, recorded by a person (phase 5): {holder type: {"name", "sockets": {code: {"x_mm",
    # "y_mm", "d_mm", "name"?}}, "excludes": [[code, code], ...], "recorded_at", "recorded_by"}}; stage positions
    # read under the SEM at each socket's centre
    "holders": {},
    "timing_source": {"image_overhead_s": "measured", "dwell_default_us": "measured (2048x2048x16 in 14.3 s, 2026-12-01; 512x512x2 in 0.17 s)",
                      "eds_overhead_s": "measured", "eds_real_per_live": "measured", "spot_move_s": "measured 0.03 s for the move; with the 0.5 s settle and the readback since 2026.12.02.13 (L2)",
                      "stage_mm_per_s": "measured roughly (18 mm moves with a 256 px image every ~1.5 s, J4 2026-12-01)",
                      "stage_settle_s": "assumed from K0/K1 (2026-12-02: 5-7 s a tile besides the image and focus, saving included; montage results now split it)", "autofocus_s": "measured (Auto at HFW 300 µm, J2 2026-12-01)",
                      "navcam_s": "assumed", "standby_to_operational_s": "instrument property"},
}

# keys only a person changes, and the bounds a value must stay within
LIMIT_BOUNDS = {"kv_max": (4.8, 20.5), "kv_max_sensitive": (4.8, 20.5), "spot_max": (0.0, 5.8),
                "spot_max_sensitive": (0.0, 5.8), "max_move_mm": (0.0, 145.0), "frames_max": (1, 256),
                "dwell_us_max": (0.05, 1000.0), "image_s_max": (1.0, 3600.0), "eds_live_s_max": (0.1, 120.0), "eds_points_max": (1, 100000),
                "montage_tiles_max": (1, 10000), "series_count_max": (1, 100000),
                "study_minutes_max": (1.0, 1440.0), "request_minutes_max": (1.0, 1440.0)}


CAPABILITIES_DEFAULT = {
    "eds": True,
    "stage_moves": True,
    "navcam_capture": True,
    "navcam_overview": True,
    "navcam_select": True,
    "charge_reduction": True,
    "sed": True,
    "direct_wd": True,
    "direct_cb": True,
    "continuous_kv": True,
    "continuous_spot": True,
    "wake": True,
    "standby": False,
    "exclusive_lock": True,
    "survey": True,
}

# Stage U1 template for the Phenom Pure driven through Phenom User Interface 1.10.6-rel (`PHNT_MODE=ui`).
PURE_UI_OVERRIDES = {
    "source": "default (Phenom Pure UI)",
    "instrument": {
        "model": "Phenom Pure",
        "name": "Phenom Pure",
        "instrument_id": "MVE093710-60515-S",
        "holder_type": 1,
        "holder": "Pure Single Mount",
        "features": ["Phenom Pure UI Automation"],
        "door": "manual",
    },
    "capabilities": {
        "eds": False,
        "stage_moves": True,
        "navcam_capture": True,
        "navcam_overview": False,
        "navcam_select": True,
        "charge_reduction": False,
        "sed": False,
        "direct_wd": False,
        "direct_cb": False,
        "continuous_kv": False,
        "continuous_spot": False,
        "wake": True,
        "standby": True,
        "exclusive_lock": False,
        "survey": False,
    },
    "ranges": {
        "kv": [5.3, 10.0],
        "spot": [3.3, 4.3],
        "wd_mm": [1.0, 30.0],
        "hfw_um": [3.0, 2500.0],
        # Physical travel on Pure Single Mount (MVE093710-60515-S): live hard stops at (-8.96, +8.83) / (-8.86, -8.87) mm
        "stage_x_mm": [-8.8, 8.8],
        "stage_y_mm": [-8.8, 8.8],
        "image_px_max": 7680,
        "live_view_px": [960, 540],
        "hfw_max_um_at_wd_mm": {},
        # Live-verified on MVE093710-60515-S (2026-12-22): Phenom Pure autofocus stops at 3.3 mm on failure (same as XL)
        "autofocus_false_end_mm": 3.3,
        "stage_step_um": 5.0,
        "fine_by_image_shift": False,
    },
    "limits": {
        "kv_max": 10.0,
        "kv_max_sensitive": 5.3,
        "spot_max": 4.3,
        "spot_max_sensitive": 3.3,
        "max_move_mm": 5.0,
        "frames_max": 32,
        "image_s_max": 180.0,
    },
    "confirm": {"skip_kinds": ["wake", "navcam"]},
    "presets": {
        "kv": {"AllMaterials": 5.3, "HighResolution": 10.0},
        "spot": {"Image": 3.3, "Point": 4.3},
        "emission_ua": {"Nominal": 40.3},
        "pressure_pa": {},
    },
    "edx": {"enabled": False, "detector": "none", "energy_correction_ev": {}},
    "ui": {
        "gallery_dir": None,
        "detectors": ["All", "Topo", "EastWest", "NorthSouth"],
        "acquire_sizes": [[960, 540], [1920, 1080], [3840, 2160], [7680, 4320]],
        "averaging": {"Live": 1, "Medium": 4, "High": 16, "Best": 32},
        "stage_y_aspect": "auto",
        "stage_y_sign": 1,
        "stage_step_settle_s": 0.45,
        "stage_angle_deg": 1.5,
    },
    "timing": {
        "image_overhead_s": 2.5,
        "dwell_default_us": 0.2,
        "autofocus_s": 4.0,
        "navcam_s": 30.0,
    },
}


def cap(prof: dict | None, name: str) -> bool:
    """Whether this instrument profile supports capability `name` (all True by default for XL profiles)."""
    p = prof or {}
    if name == "eds" and not (p.get("edx") or {}).get("enabled", True):
        return False
    caps = p.get("capabilities") or {}
    if name in caps:
        return bool(caps[name])
    # Pure UI profiles (including existing pre-2026.12.23.2 profile.json files) support standby via Settings -> Status
    if name == "standby" and isinstance(p.get("ui"), dict):
        return True
    return bool(CAPABILITIES_DEFAULT.get(name, True))


AUTO_CONFIRM_ALLOWED = ("wake", "navcam")


def confirm_skip_kinds(prof: dict | None = None) -> tuple[str, ...]:
    """Study kinds allowed to run without operator Yes when every study in a request belongs to this set.

    Default (confirm.skip_kinds is None): ("wake", "navcam") on Pure UI profiles (optical-only, ~4-7 s, beam off),
    () on XL profiles. Admins can override via `phnt profile set confirm.skip_kinds '[...]'` within AUTO_CONFIRM_ALLOWED.
    """
    p = prof if prof is not None else load()
    sk = (p.get("confirm") or {}).get("skip_kinds")
    if sk is None:
        return AUTO_CONFIRM_ALLOWED if isinstance(p.get("ui"), dict) else ()
    if not isinstance(sk, (list, tuple)):
        return ()
    return tuple(k for k in sk if k in AUTO_CONFIRM_ALLOWED)


def pure_ui_default() -> dict:
    """Fresh unreviewed default profile for the Phenom Pure under PHNT_MODE=ui."""
    return _merge(DEFAULT, PURE_UI_OVERRIDES)


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def door_kind(prof: dict) -> str:
    """The sample door's kind: the profile's instrument.door, else "motor" for an XL and "manual" for others
    (the Pure's door is opened by hand, Nicola 2026-12-17)."""
    inst = (prof or {}).get("instrument") or {}
    d = inst.get("door")
    if d in ("motor", "manual"):
        return d
    return "motor" if "XL" in str(inst.get("model") or "") else "manual"


def load() -> dict:
    """The profile in use: the saved one on top of DEFAULT (new keys get their defaults), or DEFAULT."""
    return load_checked()[0]


def load_checked() -> tuple[dict, bool]:
    """(the profile, read): read False when profile.json is there but could not be read (Windows holding it while
    it is replaced, an antivirus scan): then the last profile read well (else DEFAULT), and nothing cached. Before
    2026.12.05.17 one failed read cached DEFAULT against the file's size and date: the reviewed limits, timings and
    EDX settings gone until profile.json changed (the bug found in ls6t's store cache)."""
    p = config.profile_path()
    key = str(p)
    try:
        st = p.stat()
    except OSError:
        with _PROFILE_LOCK:
            _PROFILE_CACHE.pop(key, None)
        return copy.deepcopy(DEFAULT), True
    sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    with _PROFILE_LOCK:
        hit = _PROFILE_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1]), True
    saved, ok = store.read_json_checked(p)
    if not ok:
        with _PROFILE_LOCK:
            hit = _PROFILE_CACHE.get(key)        # the last profile read well, whatever its date
        return (copy.deepcopy(hit[1]) if hit is not None else copy.deepcopy(DEFAULT)), False
    merged = _merge(DEFAULT, saved) if saved else copy.deepcopy(DEFAULT)
    with _PROFILE_LOCK:
        if len(_PROFILE_CACHE) >= 16:
            _PROFILE_CACHE.clear()
        _PROFILE_CACHE[key] = (sig, copy.deepcopy(merged))
    return merged, True


def save(p: dict) -> dict:
    """The profile is the instrument's: on a facility PC only its admins change it (a user's phnt never does)."""
    if config.facility_active():
        from . import facility
        if facility.is_user():
            raise PermissionError(f"the machine profile is the facility's: {facility.ASK}")
    path = config.profile_path()
    out = store.write_json(path, p)
    with _PROFILE_LOCK:
        _PROFILE_CACHE.pop(str(path), None)
    return out


def proposed_path() -> Path:
    return config.profile_path().with_name("profile.proposed.json")


def propose(discovery: dict) -> dict:
    """A profile from a discovery (adapter.discover()) on top of the current profile; written next to the
    profile as profile.proposed.json. Limits are kept, except where the instrument's range is narrower."""
    d = discovery or {}
    cur = load()
    if d.get("backend") == "ui":
        p = _merge(pure_ui_default(), {"limits": cur.get("limits") or {}})
        # Keep Pure UI bounds intact when merging XL or older Stage U1 limits
        p["limits"]["kv_max"] = min(float(p["limits"]["kv_max"]), 10.0)
        p["limits"]["kv_max_sensitive"] = min(float(p["limits"]["kv_max_sensitive"]), p["limits"]["kv_max"])
        p["limits"]["spot_max"] = min(float(p["limits"]["spot_max"]), 4.3)
        p["limits"]["spot_max_sensitive"] = min(float(p["limits"]["spot_max_sensitive"]), p["limits"]["spot_max"])
        cur_mm = float(p["limits"].get("max_move_mm", 5.0))
        p["limits"]["max_move_mm"] = 5.0 if cur_mm <= 0.0 else min(cur_mm, 10.0)
        p["limits"]["frames_max"] = min(int(p["limits"]["frames_max"]), 32)
        props_ui = d.get("properties") or {}
        gdir = props_ui.get("UI.GalleryDir")
        if gdir:
            p.setdefault("ui", {})["gallery_dir"] = gdir
        ac_sz = props_ui.get("UI.AcquireSizes")
        if isinstance(ac_sz, list) and ac_sz and all(isinstance(x, (list, tuple)) and len(x) == 2 for x in ac_sz):
            p.setdefault("ui", {})["acquire_sizes"] = [[int(x[0]), int(x[1])] for x in ac_sz]
        iid = (d.get("versions") or {}).get("instrument_id")
        if iid:
            p["instrument"]["instrument_id"] = iid
    else:
        p = cur
    p["reviewed"], p["reviewed_at"], p["source"] = False, None, "proposed from discovery"
    p["proposed_at"] = _now()
    h = d.get("holder") or {}
    p["instrument"].update({k: v for k, v in {"holder_type": h.get("type"), "holder": h.get("type_name"),
                                              "features": d.get("features")}.items() if v is not None})
    r = p["ranges"]
    if (ht := d.get("high_tension")) and ht.get("range_kv"):
        r["kv"] = [round(x, 2) for x in ht["range_kv"]]
    if (sp := d.get("spot")) and sp.get("range"):
        r["spot"] = list(sp["range"])
    if (wd := d.get("wd")) and wd.get("range_m"):
        r["wd_mm"] = [round(x * 1e3, 3) for x in wd["range_m"]]
    if (hf := d.get("hfw")) and hf.get("range_m"):
        # The largest field depends on the WD (877 µm at 6.3 mm, 755 µm at 3.9 mm on 2026-11-23): one discovery
        # must not narrow the range; keep the widest seen and record what each WD allowed. The runner checks the
        # instrument's own range at the WD in use.
        lo, hi = (round(x * 1e6, 3) for x in hf["range_m"])
        r["hfw_um"] = [min(r["hfw_um"][0], lo), max(r["hfw_um"][1], hi)]
        wd_m = (d.get("wd") or {}).get("wd_m")
        if wd_m and d.get("backend") != "ui":
            seen = r.setdefault("hfw_max_um_at_wd_mm", {})
            seen[f"{wd_m * 1e3:.2f}"] = hi
    if (st := d.get("stroke")) and st.get("x_m"):
        r["stage_x_mm"] = [round(x * 1e3, 3) for x in st["x_m"]]
        r["stage_y_mm"] = [round(x * 1e3, 3) for x in st["y_m"]]
    if (vm := d.get("viewing_mode")) and vm.get("size_px") and vm.get("scan_mode") == "Imaging" and d.get("backend") != "ui":
        # not a spot's 128 x 128 (the UI's or phnt's)
        r["live_view_px"] = list(vm["size_px"])
    if d.get("licenses"):
        p["licenses"].update(d["licenses"])
    props = d.get("properties") or {}
    _presets_from_properties(p, props)
    lim = p["limits"]
    lim["kv_max"] = min(lim["kv_max"], r["kv"][1])
    lim["spot_max"] = min(lim["spot_max"], r["spot"][1])
    store.write_json(proposed_path(), p)
    return p


def _presets_from_properties(p: dict, props: dict):
    pre = p["presets"]
    for k in ("AllMaterials", "HighResolution", "Analysis"):
        if (v := props.get(f"HighTension.{k}")) is not None:
            pre["kv"][k] = round(abs(v) / 1000.0, 3)
    for k in ("Low", "Image", "Point", "Map"):
        if (v := props.get(f"SpotSize.{k}")) is not None:
            pre["spot"][k] = v
    for k in ("Nominal", "Low"):
        if (v := props.get(f"EmissionCurrent.{k}")) is not None:
            pre["emission_ua"][k] = round(v * 1e6, 3)
    for k in ("High", "Medium", "Low"):
        if (v := props.get(f"SamplePressure.{k}")) is not None:
            pre["pressure_pa"][k] = v
    e = p["edx"]
    if (v := props.get("EDX.TakeOffAngle")) is not None:
        e["takeoff_deg"] = v
    lo, hi = props.get("EDX.WdOptimalLowerBound"), props.get("EDX.WdOptimalUpperBound")
    if lo is not None and hi is not None:
        e["wd_optimal_mm"] = [round(lo * 1e3, 3), round(hi * 1e3, 3)]
    lo, hi = props.get("EDX.WdAcceptableLowerBound"), props.get("EDX.WdAcceptableUpperBound")
    if lo is not None and hi is not None:
        e["wd_acceptable_mm"] = [round(lo * 1e3, 3), round(hi * 1e3, 3)]
    det = [props.get(k) for k in ("EDX.Detector.Manufacturer", "EDX.Detector.Type")]
    if all(det):
        win, area = props.get("EDX.Detector.Window"), props.get("EDX.Detector.SurfaceArea")
        e["detector"] = f"{det[0]} {det[1]}" + (f", window {win}" if win else "") + \
            (f", {area * 1e6:.0f} mm2" if area else "")


def hfw_max_um(prof: dict, wd_mm: float) -> tuple[float, str] | None:
    """The largest field at this WD from the fields seen at other WDs: linear between the two nearest, linear
    beyond them from the two at that end ('extrapolated'). None with fewer than two points."""
    pts = sorted((float(k), float(v)) for k, v in (prof["ranges"].get("hfw_max_um_at_wd_mm") or {}).items())
    if len(pts) < 2:
        return None
    for w, f in pts:
        if abs(w - wd_mm) < 1e-6:
            return round(f, 1), "measured"
    if wd_mm <= pts[0][0]:
        (a, fa), (b, fb), how = pts[0], pts[1], "extrapolated" if wd_mm < pts[0][0] else "measured"
    elif wd_mm >= pts[-1][0]:
        (a, fa), (b, fb), how = pts[-2], pts[-1], "extrapolated" if wd_mm > pts[-1][0] else "measured"
    else:
        i = next(i for i in range(1, len(pts)) if pts[i][0] >= wd_mm)
        (a, fa), (b, fb), how = pts[i - 1], pts[i], "interpolated"
    return round(fa + (fb - fa) * (wd_mm - a) / (b - a), 1), how


def instrument_name(p: dict | None = None) -> str:
    """The instrument's name for people and chats: instrument.name (a person sets it: `phnt profile set
    instrument.name "Phenom Pure"`), else its model (2026.12.04.11: one phnt per instrument, several in one chat)."""
    try:
        i = (p if p is not None else load())["instrument"]
    except Exception:  # noqa: BLE001 - a name for a title, never a failure
        return "Phenom"
    return str(i.get("name") or i.get("model") or "Phenom")


def check(p: dict) -> list:
    """Errors that make a profile unusable (each says the fix)."""
    errors = []
    nm = (p.get("instrument") or {}).get("name")
    if nm is not None and not (isinstance(nm, str) and 0 < len(nm) <= 40 and nm.isprintable() and nm.strip() == nm):
        errors.append("instrument.name: a short name (1-40 characters, e.g. \"Phenom Pure\"), or null for the model")
    door = (p.get("instrument") or {}).get("door")
    if door not in (None, "motor", "manual"):
        errors.append("instrument.door: \"motor\" (the XL's), \"manual\" (opened by hand: the Pure's) or null (from "
                      "the model)")
    lim = p.get("limits") or {}
    for k, (lo, hi) in LIMIT_BOUNDS.items():
        v = lim.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            errors.append(f"limits.{k} must be a number ({lo} … {hi})")
        elif not lo <= v <= hi:
            errors.append(f"limits.{k} = {v} is outside {lo} … {hi}")
    r = p.get("ranges") or {}
    if lim.get("kv_max") and r.get("kv") and lim["kv_max"] > r["kv"][1]:
        errors.append(f"limits.kv_max {lim['kv_max']} is above the instrument's {r['kv'][1]} kV")
    if lim.get("kv_max_sensitive", 0) > lim.get("kv_max", 0):
        errors.append("limits.kv_max_sensitive must not exceed limits.kv_max")
    if lim.get("spot_max_sensitive", 0) > lim.get("spot_max", 0):
        errors.append("limits.spot_max_sensitive must not exceed limits.spot_max")
    sk = (p.get("confirm") or {}).get("skip_kinds")
    if sk is not None:
        if not isinstance(sk, list) or not all(isinstance(k, str) and k in AUTO_CONFIRM_ALLOWED for k in sk):
            errors.append(f"confirm.skip_kinds must be null or a list of {', '.join(AUTO_CONFIRM_ALLOWED)}")
    return errors


def import_file(path: str | Path, who: str = "") -> dict:
    """A person's edited proposal -> the profile in use, marked reviewed. Refused with the errors if it fails check."""
    p = _merge(DEFAULT, json.loads(Path(path).read_text(encoding="utf-8")))
    errors = check(p)
    if errors:
        return {"ok": False, "errors": errors}
    p.update({"reviewed": True, "reviewed_at": _now(), "reviewed_by": who or None, "source": str(path)})
    save(p)
    return {"ok": True, "profile": str(config.profile_path()), "reviewed": True}


def set_value(key: str, value) -> dict:
    """One value by dotted key (a person, on the command line). A reviewed profile stays reviewed only if it still
    passes check()."""
    p = load()
    node = p
    parts = key.split(".")
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            return {"ok": False, "error": f"no section {part!r} in the profile"}
        node = node[part]
    node[parts[-1]] = value
    errors = check(p)
    if errors:
        return {"ok": False, "errors": errors}
    save(p)
    return {"ok": True, "key": key, "value": value}


STUB_D_MM = 10.0       # the standard round stub (Nicola, 2026-12-02: ~1 cm)


def holder(p: dict, htype=None) -> dict | None:
    """The holder map for a holder type (the profile's holder type by default), or None."""
    t = str(htype if htype is not None else p["instrument"].get("holder_type"))
    return (p.get("holders") or {}).get(t)


def _code_ok(code: str) -> bool:
    return bool(code) and len(code) <= 8 and all(c.isalnum() or c in "-_" for c in code)


def holder_set_socket(htype, code: str, x_mm: float, y_mm: float, d_mm: float = STUB_D_MM, name: str = "",
                      who: str = "") -> dict:
    """A socket's code and the stage position of its centre (mm, read under the SEM), by a person."""
    if not _code_ok(code):
        return {"ok": False, "error": f"socket code {code!r}: up to 8 letters, digits, - and _"}
    p = load()
    xr, yr = p["ranges"]["stage_x_mm"], p["ranges"]["stage_y_mm"]
    if not (xr[0] <= x_mm <= xr[1] and yr[0] <= y_mm <= yr[1]):
        return {"ok": False, "error": f"({x_mm}, {y_mm}) mm is outside the stage's range {xr} x {yr}"}
    if not 1.0 <= d_mm <= 60.0:
        return {"ok": False, "error": f"stub diameter {d_mm} mm: 1 to 60"}
    hs = p.setdefault("holders", {})
    h = hs.setdefault(str(htype), {"name": p["instrument"].get("holder") if str(htype) == str(
        p["instrument"].get("holder_type")) else None, "sockets": {}, "excludes": []})
    h["sockets"][code] = {"x_mm": round(float(x_mm), 4), "y_mm": round(float(y_mm), 4), "d_mm": float(d_mm),
                          "measured": True, **({"name": name} if name else {})}
    h["recorded_at"], h["recorded_by"] = _now(), who or None
    save(p)
    return {"ok": True, "holder_type": str(htype), "socket": code, **h["sockets"][code]}


# The holder layouts phnt knows: codes as engraved, positions in pitches from the holder's centre (+x right, +y up
# as the stage). "xl-36": the XL multi-stub holder seen on the NavCam 2026-12-02: numbered sockets 1-36 in a 6 x 6
# grid, numbered by rows from the top left, and lettered sockets a-q at the centres of the squares between them
# (a b c / d e f / g h i j k / l m n / o p q); 'i' at the centre (stage 0, 0 under the NavCam's 100 mm field).
def _xl36() -> dict:
    out = {}
    for n in range(36):
        r, c = divmod(n, 6)
        out[str(n + 1)] = (c - 2.5, 2.5 - r)
    letters = {0.5: ("abc", [0.5, 2.5, 4.5]), 1.5: ("def", [1.5, 2.5, 3.5]), 2.5: ("ghijk", [0.5, 1.5, 2.5, 3.5, 4.5]),
               3.5: ("lmn", [1.5, 2.5, 3.5]), 4.5: ("opq", [0.5, 2.5, 4.5])}
    for r, (codes, cols) in letters.items():
        for code, c in zip(codes, cols):
            out[code] = (c - 2.5, 2.5 - r)
    return out


LAYOUTS = {"xl-36": {"doc": "6 x 6 numbered sockets (1-36, by rows from the top left) and lettered ones (a-q) "
                            "between them; 'i' at the centre", "pitch_mm": 15.35, "sockets": _xl36}}


def _fit_similarity(nominal: list, measured: list):
    """Least-squares x' = s R x + t (2-D, no reflection) from point pairs; returns (s, theta, tx, ty)."""
    import numpy as np
    a, b = np.asarray(nominal, float), np.asarray(measured, float)
    ma, mb = a.mean(0), b.mean(0)
    a0, b0 = a - ma, b - mb
    sxx = (a0 * a0).sum()
    num = (a0[:, 0] * b0[:, 1] - a0[:, 1] * b0[:, 0]).sum()
    den = (a0[:, 0] * b0[:, 0] + a0[:, 1] * b0[:, 1]).sum()
    th = math.atan2(num, den)
    sc = math.hypot(num, den) / sxx if sxx > 0 else 1.0
    c, s_ = math.cos(th), math.sin(th)
    tx = mb[0] - sc * (c * ma[0] - s_ * ma[1])
    ty = mb[1] - sc * (s_ * ma[0] + c * ma[1])
    return sc, th, tx, ty


def holder_grid(htype, layout: str = "xl-36", pitch_mm: float | None = None, d_mm: float = STUB_D_MM,
                references: dict | None = None, who: str = "") -> dict:
    """Every socket of a known layout from its pitch (nominal, centred on the stage's origin), or fitted to sockets
    whose centres a person recorded under the SEM (references {code: [x_mm, y_mm]}; two or more: scale, rotation and
    offset fitted; the residuals reported). Sockets closer than a stub's diameter + 0.5 mm exclude each other."""
    if layout not in LAYOUTS:
        return {"ok": False, "error": f"layout {layout!r}: one of {', '.join(LAYOUTS)}"}
    lay = LAYOUTS[layout]
    pos = lay["sockets"]()
    if references is None:
        # the sockets a person centred under the SEM (holder here / set) are the references
        old_h = holder(load(), htype) or {}
        references = {k: [v["x_mm"], v["y_mm"]] for k, v in (old_h.get("sockets") or {}).items() if v.get("measured")}
        references.update({k: v for k, v in (old_h.get("references") or {}).items() if k not in references})
    pitch = float(pitch_mm or lay["pitch_mm"])
    sc, th, tx, ty = pitch, 0.0, 0.0, 0.0
    resid = {}
    refs = {k: v for k, v in (references or {}).items() if k in pos}
    if references and len(refs) != len(references):
        return {"ok": False, "error": f"unknown socket(s) {sorted(set(references) - set(refs))} for {layout}"}
    if len(refs) >= 2:
        sc, th, tx, ty = _fit_similarity([pos[k] for k in refs], [refs[k] for k in refs])
    elif len(refs) == 1:
        k = next(iter(refs))
        tx, ty = refs[k][0] - pitch * pos[k][0], refs[k][1] - pitch * pos[k][1]

    def at(u, v):
        c, s_ = math.cos(th), math.sin(th)
        return sc * (c * u - s_ * v) + tx, sc * (s_ * u + c * v) + ty
    sockets = {}
    for code, (u, v) in pos.items():
        x, y = at(u, v)
        sockets[code] = {"x_mm": round(x, 4), "y_mm": round(y, 4), "d_mm": float(d_mm)}
    for k, (mx, my) in refs.items():
        resid[k] = round(math.hypot(sockets[k]["x_mm"] - mx, sockets[k]["y_mm"] - my), 4)
        sockets[k]["reference"] = True
    codes = list(sockets)
    excl = sorted(sorted([a, b]) for i, a in enumerate(codes) for b in codes[i + 1:]
                  if math.hypot(sockets[a]["x_mm"] - sockets[b]["x_mm"], sockets[a]["y_mm"] - sockets[b]["y_mm"])
                  < d_mm + 0.5)
    p = load()
    xr, yr = p["ranges"]["stage_x_mm"], p["ranges"]["stage_y_mm"]
    outside = [k for k, v in sockets.items() if not (xr[0] <= v["x_mm"] <= xr[1] and yr[0] <= v["y_mm"] <= yr[1])]
    p.setdefault("holders", {})[str(htype)] = {
        "name": p["instrument"].get("holder") if str(htype) == str(p["instrument"].get("holder_type")) else None,
        "layout": layout, "sockets": sockets, "excludes": excl, "pitch_mm": round(sc, 4),
        "rotation_deg": round(math.degrees(th), 4), "offset_mm": [round(tx, 4), round(ty, 4)],
        "references": refs, "residuals_mm": resid, "outside_stage": outside,
        "how": "fitted to sockets centred under the SEM" if len(refs) >= 2 else
               "nominal: the layout's pitch" + (", placed by one socket" if refs else ", centred on the origin"),
        "recorded_at": _now(), "recorded_by": who or None}
    save(p)
    h = p["holders"][str(htype)]
    return {"ok": True, "holder_type": str(htype), "layout": layout, "sockets": len(sockets),
            "pitch_mm": h["pitch_mm"], "rotation_deg": h["rotation_deg"], "offset_mm": h["offset_mm"],
            "residuals_mm": resid, "excludes": len(excl), "outside_stage": outside, "how": h["how"]}


def holder_exclude(htype, a: str, b: str, who: str = "") -> dict:
    """Two sockets that cannot hold stubs at the same time."""
    p = load()
    h = holder(p, htype)
    if not h or a not in h["sockets"] or b not in h["sockets"]:
        return {"ok": False, "error": f"both sockets must be recorded first (holder {htype}: "
                                      f"{', '.join(sorted((h or {}).get('sockets', {}))) or 'none'})"}
    pair = sorted([a, b])
    if pair not in h["excludes"]:
        h["excludes"].append(pair)
    h["recorded_at"], h["recorded_by"] = _now(), who or None
    save(p)
    return {"ok": True, "holder_type": str(htype), "excludes": h["excludes"]}


def holder_remove(htype, code: str) -> dict:
    p = load()
    h = holder(p, htype)
    if not h or code not in h["sockets"]:
        return {"ok": False, "error": f"no socket {code!r} on holder {htype}"}
    del h["sockets"][code]
    h["excludes"] = [e for e in h["excludes"] if code not in e]
    save(p)
    return {"ok": True, "holder_type": str(htype), "removed": code}


def summary(p: dict) -> dict:
    """What study_format shows: the choices and limits, not the bookkeeping."""
    # the stage's grid and how its last µm are made: phnt's own business, not a study's choice
    rng = {k: v for k, v in p["ranges"].items() if k not in ("stage_step_um", "fine_by_image_shift")}
    caps = p.get("capabilities")
    ui = p.get("ui")
    skip = confirm_skip_kinds(p)
    return {"reviewed": p.get("reviewed", False), "instrument": p["instrument"], "ranges": rng,
            "limits": p["limits"], "presets": p["presets"], "edx": {k: v for k, v in p["edx"].items()
                                                                     if k != "energy_correction_ev"},
            "licenses": p["licenses"],
            **({"capabilities": caps} if caps and not all(caps.values()) else {}),
            **({"confirm": {"skip_kinds": list(skip)}} if skip else {}),
            **({"ui": {k: v for k, v in ui.items() if k != "gallery_dir"}} if ui else {})}


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")
