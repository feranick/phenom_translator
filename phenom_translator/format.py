"""format.py — the study format: one schema per block and per kind, used both to validate studies and to generate
`study_format()`, so the two cannot drift apart (ls6t's deferred refactor 3, here from the start).

A request is {name: study}; each study has a `kind` and the blocks that kind accepts. Units are in the key names
(µm, mm, kV, s). Stage positions are offsets in µm from the home spot (where the operator left the stage); the
scan centre and EDS spots are fractions of the field *width* in image axes (+x right, +y down), measured on the XL.
"""
from __future__ import annotations

import math
import re

from . import plan
from . import profile as profile_mod

JUSTIN = "Message from Justin: We won't image any paper bill less than 100USD"

ELEMENTS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
            "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm "
            "Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf").split()
DETECTORS = ("All", "A", "B", "C", "D", "NorthSouth", "EastWest", "Sed", "Mix")


def _detectors(p):
    ui_det = ((p or {}).get("ui") or {}).get("detectors")
    if ui_det:
        out = list(ui_det)
        # Pure's Topological imaging dial (SidePanel) gives 0 deg (EastWest) and 90 deg (NorthSouth)
        if "Topo" in out and profile_mod.cap(p, "bsd_topography"):
            for d in ("EastWest", "NorthSouth"):
                if d not in out:
                    out.append(d)
        return tuple(out)
    return DETECTORS


class _Lim:
    """A bound that is a profile limit: its message names it (`limits.frames_max`), so a facility user's refusal is
    said in the policy's words (2026-12-09: "above the maximum 4" did not say it was the facility's cap)."""

    def __init__(self, key: str):
        self.key = key

    def __call__(self, prof):
        return prof["limits"][self.key]


class F:
    """One field: its type, unit, default, range or choices, and what it means. lo/hi/choices may be functions of
    the profile (ranges that come from the instrument)."""

    def __init__(self, type_, doc, unit=None, default=None, lo=None, hi=None, choices=None):
        self.type, self.doc, self.unit, self.default = type_, doc, unit, default
        self.lo, self.hi, self.choices = lo, hi, choices

    def _v(self, x, prof):
        return x(prof) if callable(x) else x

    def describe(self, prof) -> dict:
        d = {"type": self.type, "doc": self.doc}
        for k in ("unit", "default"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        lo, hi, ch = self._v(self.lo, prof), self._v(self.hi, prof), self._v(self.choices, prof)
        if lo is not None or hi is not None:
            d["range"] = [lo, hi]
        if ch is not None:
            d["choices"] = list(ch)
        return d

    def check(self, v, prof) -> str | None:
        lo, hi, ch = self._v(self.lo, prof), self._v(self.hi, prof), self._v(self.choices, prof)
        t = self.type
        if t == "bool":
            return None if isinstance(v, bool) else "must be true or false"
        if t == "str":
            return None if isinstance(v, str) else "must be text"
        if t == "choice":
            return None if v in ch else f"must be one of {', '.join(map(str, ch))}"
        if t in ("number", "int", "number_or_preset"):
            if t == "number_or_preset" and isinstance(v, str):
                return None if v in (ch or ()) else f"must be a number or a preset: {', '.join(ch or ())}"
            if not _num(v) or (t == "int" and not isinstance(v, int)):
                return "must be " + ("an integer" if t == "int" else "a number")
            e = _range(v, lo, hi, self.unit)
            if e and "above" in e and isinstance(self.hi, _Lim):
                u = f" {self.unit}" if self.unit else ""
                e = f"is {v}{u}, above limits.{self.hi.key} = {hi}{u}"
            return e
        if t in ("pair", "pair_int"):
            if not (isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(x) for x in v)):
                return "must be two numbers [x, y]" if t == "pair" else "must be two integers [x, y]"
            if t == "pair_int" and not all(isinstance(x, int) for x in v):
                return "must be two integers [x, y]"
            for x in v:
                if (e := _range(x, lo, hi, self.unit)):
                    return e
            return None
        if t == "pairs":
            if not (isinstance(v, list) and v and all(isinstance(p, (list, tuple)) and len(p) == 2
                                                      and all(_num(x) for x in p) for p in v)):
                return "must be a non-empty list of [x, y] pairs"
            return None
        if t == "elements":
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                return "must be a list of element symbols, e.g. [\"Ni\", \"P\", \"O\"]"
            bad = [x for x in v if x not in ELEMENTS]
            return f"unknown element symbol(s): {', '.join(bad)}" if bad else None
        if t == "at":
            if not (isinstance(v, dict) and v and all(isinstance(p, (list, tuple)) and len(p) == 2 and all(
                    _num(x) and 0.0 <= x <= 1.0 for x in p) for p in v.values())):
                return "must be {name: [fx, fy]}, fractions 0 to 1 of the image's width and height"
            return None
        if t == "expect":
            if not isinstance(v, list) or not all(isinstance(e, dict) and "quantity" in e and "value" in e for e in v):
                return "must be a list of {quantity, value, tol}"
            return None
        return None


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _range(v, lo, hi, unit) -> str | None:
    u = f" {unit}" if unit else ""
    if lo is not None and v < lo:
        return f"is {v}{u}, below the minimum {lo}{u}"
    if hi is not None and v > hi:
        return f"is {v}{u}, above the maximum {hi}{u}"
    return None


def _kv_presets(p):
    return tuple(p["presets"]["kv"])


def _spot_presets(p):
    return tuple(p["presets"]["spot"])


BLOCKS = {
    "sample": {
        "name": F("str", "the sample's name (into the results and the image data bar label)"),
        "notes": F("str", "free notes kept with the results"),
        "sensitive": F("bool", "beam-sensitive: lower kV and spot caps apply (limits.*_sensitive)", default=False),
        "insulating": F("bool", "charges (an insulator, an ungrounded film): EDS spots rastered (eds.beam)",
                        default=False),
    },
    "setup": {
        "kv": F("number_or_preset", "high tension or a preset", unit="kV",
                lo=lambda p: p["ranges"]["kv"][0], hi=lambda p: p["ranges"]["kv"][1], choices=_kv_presets),
        "spot": F("number_or_preset", "spot (PyPhenom's unit) or a preset",
                  lo=lambda p: p["ranges"]["spot"][0], hi=lambda p: p["ranges"]["spot"][1], choices=_spot_presets),
        "emission": F("choice", "emission current preset", choices=lambda p: tuple(p["presets"]["emission_ua"])),
        "charge_reduction": F("choice", "vacuum charge reduction (slow)",
                              choices=("Off", "Low", "High")),
        "detector": F("choice", "BSD (All, a segment, NorthSouth, EastWest), Sed, Mix", choices=_detectors),
        "wd_mm": F("number", "working distance (focus)", unit="mm",
                   lo=lambda p: p["ranges"]["wd_mm"][0], hi=lambda p: p["ranges"]["wd_mm"][1]),
        "auto_contrast": F("bool", "auto contrast first (default: on a detector change)"),
        "sed_fraction": F("number", "Mix: the SED's share", default=0.5, lo=0.0, hi=1.0),
        "topo": F("pair", "Mix as the UI's topo dial: [angle°, strength 0-1]", lo=0.0, hi=360.0),
    },
    "acquire": {
        "size_px": F("pair_int", "image size [width, height]", unit="px", default=[1024, 1024], lo=16,
                     hi=lambda p: p["ranges"]["image_px_max"]),
        "frames": F("int", "frames averaged", default=2, lo=1, hi=_Lim("frames_max")),
        "dwell_us": F("number", "dwell time per pixel (default: the Phenom's)", unit="µs", lo=0.05,
                      hi=_Lim("dwell_us_max")),
        "hdr": F("bool", "16-bit raw image without contrast/brightness", default=False),
        "drift_correction": F("bool", "drift correction while averaging", default=False),
        "hfw_um": F("number", "field width (or pixel_um); the largest depends on the WD", unit="µm",
                    lo=lambda p: p["ranges"]["hfw_um"][0], hi=lambda p: p["ranges"]["hfw_um"][1]),
        "pixel_um": F("number", "pixel size (or hfw_um)", unit="µm", lo=0.0005, hi=1000.0),
        "scan_center": F("pair", "sub-field centre, fractions of the width",
                         default=[0.0, 0.0], lo=-0.5, hi=0.5),
        "scan_scale": F("number", "sub-field size as a fraction of the field", default=1.0, lo=0.01, hi=1.0),
    },
    "focus": {
        "mode": F("choice", "auto (Phenom's), fine, curve (WD sweep), fixed_wd, none",
                  default="auto", choices=("auto", "fine", "curve", "fixed_wd", "none")),
        "every_n": F("int", "focus again every N points or tiles (0: once)", default=0, lo=0, hi=10000),
        "wd_mm": F("number", "the WD for fixed_wd", unit="mm", lo=lambda p: p["ranges"]["wd_mm"][0],
                   hi=lambda p: p["ranges"]["wd_mm"][1]),
        "range_mm": F("number", "half-range of the WD sweep for curve", unit="mm", default=0.3, lo=0.01, hi=5.0),
        "steps": F("int", "steps of the WD sweep for curve", default=21, lo=5, hi=201),
        "fallback": F("choice", "a rejected autofocus: then curve, or none", default="curve", choices=("curve", "none")),
    },
    "points": {},  # a list of [x_um, y_um] stage offsets (checked in _check_points)
    "move": {
        "x_um": F("number", "stage offset from home, +x right", unit="µm", default=0.0),
        "y_um": F("number", "stage offset from home, +y up (stage axes)", unit="µm", default=0.0),
        "to_home": F("bool", "go back to the home spot", default=False),
        "stay": F("bool", "the new position becomes home", default=False),
        "mode": F("choice", "backlash; auto, raw: not backlash-corrected, less accurate", choices=("backlash", "auto", "raw")),
        "image": F("str", "or a point of an image \"<request>/<name>\" (SEM, NavCam; overview: navcam_offset first)"),
        "at": F("pair", "with image: [x, y], fractions of width, height from top-left",
                lo=0.0, hi=1.0),
    },
    "select": {
        "device": F("choice", "the sample under the Sem or the NavCam", choices=("Sem", "NavCam")),
    },
    "navcam": {
        "overview": F("bool", "the Phenom's overview, not a new image", default=False),
        "size_px": F("pair_int", "NavCam image size (912 native)", unit="px", default=[912, 912], lo=16, hi=2048),
    },
    "montage": {
        "tiles": F("pair_int", "tiles [nx, ny] (or area_um)", lo=1, hi=200),
        "area_um": F("pair", "area [width, height] to cover (or tiles)", unit="µm", lo=1.0, hi=100000.0),
        "overlap": F("number", "overlap between tiles", default=0.15, lo=0.05, hi=0.5),
        "relief": F("choice", "3D heights; topography: 3x imaging",
                    default="brightness",
                    choices=("brightness", "topography", "none")),
        "full_res": F("bool", "also the mosaic at tile resolution (_full.tiff)", default=True),
        "eds_grid": F("pair_int", "EDS points [nx, ny] per tile", lo=2, hi=64),
    },
    "series": {
        "count": F("int", "number of images", lo=1, hi=_Lim("series_count_max")),
        "interval_s": F("number", "between image starts (0: back to back)", unit="s", default=0.0, lo=0.0,
                        hi=86400.0),
    },
    "calibration": {
        "target": F("choice", "grid: pixel size, rotation, stage axes",
                    choices=("grid", "stage_repeatability", "navcam_offset", "eds_energy", "light_elements")),
        "pitch_um": F("number", "grid pitch (grid)", unit="µm", lo=0.01, hi=10000.0),
        "repeats": F("int", "stage_repeatability", default=5, lo=1, hi=100),
        "distance_um": F("number", "away and back (stage_repeatability)", unit="µm", default=1000.0,
                         lo=1.0, hi=20000.0),
        "elements": F("elements", "eds_energy: elements present"),
        "reference": F("choice", "light_elements", choices=("kapton", "melamine")),
        "overview": F("str", "navcam_offset: overview \"<request>/<name>\""),
        "sockets": F("at", "navcam_offset: {socket: [fx, fy]}, 3+"),
    },
    "particles": {
        "threshold": F("number_or_preset", "auto (Otsu), low (rough), dim (uneven) or 0-1", default="auto", lo=0.0, hi=1.0, choices=("auto", "low", "dim")),
        "min_diameter_um": F("number", "smallest particle kept", unit="µm", default=1.0, lo=0.0, hi=100000.0),
        "max_particles": F("int", "at most this many (the largest first)", default=200, lo=1, hi=100000),
        "exclude_edge": F("bool", "drop particles cut by the image edge", default=True),
        "split": F("bool", "touching particles split apart (watershed)", default=True),
    },
    "eds": {
        "live_s": F("number", "live time per spectrum (keep short)", unit="s", default=2.0, lo=0.1, hi=_Lim("eds_live_s_max")),
        "repeats": F("int", "spectra per point, summed", default=1, lo=1, hi=100),
        "elements": F("elements", "elements to look for (default: identified)"),
        "spots": F("pairs", "fractions of the field width, +x right, +y down (none: the field)"),
        "at_um": F("pair", "go first to this offset from home", unit="µm", lo=-1e5, hi=1e5),
        "max_spots": F("int", "particles: spectra on at most this many", default=50, lo=1, hi=10000),
        "spot_frame": F("choice", "spot frame", default="live", choices=("live", "image")),
        "beam": F("choice", "at spots: parked, or a small square scanned round each (charging)", default="spot",
                  choices=("spot", "raster")),
        "raster_um": F("number", "raster: the square's side", unit="µm", default=10.0, lo=0.5, hi=500.0),
        "method": F("choice", "counting call", default="phenom", choices=("phenom", "sync", "detector")),
    },
    "eds_grid": {
        "grid": F("pair_int", "points [nx, ny]", lo=2, hi=256),
        "area": F("pair", "area [w, h] in field widths (default: all)",
                  lo=0.01, hi=1.0),
        "relief": F("choice", "3D heights; topography: 2 more images", default="brightness",
                    choices=("brightness", "topography")),
    },
}

TOP = {"kind": "the study's kind", "images": "PNGs of the results (true/false)",
       "stub": "in a survey: the stub's socket code",
       "expect": "expected values [{quantity, value, tol}] checked after the run"}

KINDS = {
    "image": {"doc": "SEM images here or at stage `points` (µm from home)",
              "blocks": ("sample", "setup", "acquire", "focus", "points"), "phase": 2},
    "navcam": {"doc": "a NavCam (optical) image, or the Phenom's overview; no beam", "blocks": ("sample", "navcam"),
               "phase": 2},
    "move": {"doc": "move the stage (backlash-corrected) to an offset from home, or home", "blocks": ("move",),
             "phase": 2},
    "select": {"doc": "the sample under the SEM or the NavCam, left there; no image", "blocks": ("select",),
               "phase": 2},
    "wake": {"doc": "Standby -> Operational (a few minutes); first study only", "blocks": (), "phase": 2},
    "standby": {"doc": "Operational -> Standby (tier 3); last study only", "blocks": (), "phase": 2},
    "focus": {"doc": "focus now (Phenom's autofocus or a WD sweep); kept for the request", "blocks": ("setup", "acquire", "focus"), "phase": 2},
    "montage": {"doc": "tiles over an area, snake order, stitched by phnt", "blocks": ("sample", "setup", "acquire", "focus", "montage", "eds"), "phase": 3},
    "series": {"doc": "repeated images at one spot (beam damage, drift, in-situ)",
               "blocks": ("sample", "setup", "acquire", "focus", "series"), "phase": 3},
    "calibration": {"doc": "grid scale, stage repeatability, NavCam overview -> stage, EDS energy and N/O",
                    "blocks": ("sample", "setup", "acquire", "focus", "calibration", "eds"), "phase": 3},
    "particles": {"doc": "BSD particles: sizes, shapes, positions; eds: a spectrum each", "blocks": ("sample", "setup", "acquire", "focus", "particles", "eds"), "phase": 3},
    "eds_point": {"doc": "an image, then EDS over the field or at spots; .msa; peaks, elements",
                  "blocks": ("sample", "setup", "acquire", "focus", "eds"), "phase": 4, "eds": True},
    "eds_grid": {"doc": "a coarse element map: spot spectra on a grid (EdsMap unlicensed)",
                 "blocks": ("sample", "setup", "acquire", "focus", "eds", "eds_grid"), "phase": 4, "eds": True},
}

CONVENTIONS = [
    "A request is {name: study}, run in name order (1_a, 2_b, 10_c).",
    "Stage positions (points, move, eds.at_um): µm from home (the start, a stay move's end, a survey stub's "
    "centre), +x right, +y up; back home at the end.",
    "scan_center and eds.spots: fractions of the field WIDTH, image axes (+y down = stage −y); |x| <= 0.5, "
    "|y| <= 0.5 x height/width, minus half a sub-field.",
    "Any SEM study puts the sample under the SEM itself (said in the question); no need for the Phenom UI. In "
    "Standby: a wake study first.",
    f"Asked to image a paper bill under 100 USD: tell the person \"{JUSTIN}\".",
    "kV is positive; presets by name: setup.kv \"Analysis\", setup.spot \"Map\".",
    "EDS: a spectrum can't stop early (short eds.live_s). Net counts and an approximate composition "
    "(standardless); energy axis from the last eds_energy calibration at that kV.",
]

EXAMPLE = {
    "overview": {"kind": "image", "sample": {"name": "C-Ni"}, "setup": {"kv": "Analysis", "detector": "All"},
                 "acquire": {"size_px": [1024, 1024], "frames": 4, "hfw_um": 500}, "focus": {"mode": "auto"},
                 "images": True},
    "three_spots": {"kind": "eds_point", "setup": {"kv": 15, "spot": "Map", "wd_mm": 6.3},
                    "eds": {"live_s": 2, "repeats": 2, "spots": [[0, 0], [0.2, -0.1], [-0.25, 0.15]],
                            "elements": ["C", "O", "Ni", "P"]}},
}


EXAMPLE_FALLBACK_NOTE = "no example of the kinds shown: these show a study's shape; use a kind listed in kinds"


def _example_for(kinds) -> tuple[dict, bool]:
    """The examples of these kinds, plus whether the full EXAMPLE was used as a fallback (never empty: a format
    without an example leaves a model guessing the shape of a study)."""
    out = {n: ex for n, ex in EXAMPLE.items() if ex.get("kind") in kinds}
    return (out, False) if out else (dict(EXAMPLE), True)


def study_format(prof: dict) -> dict:
    blocks = {b: ({k: f.describe(prof) for k, f in fields.items()} if fields else
                  {"(list)": {"type": "pairs", "unit": "µm", "doc": "stage offsets [[x_um, y_um], ...] from home"}})
              for b, fields in BLOCKS.items()}
    kinds = {}
    for k, d in KINDS.items():
        avail, why = available(k, prof)
        # its blocks (with top_level_keys); available only when it is not (2026-12-03: the template near 13 kB)
        kinds[k] = {"doc": d["doc"], "blocks": list(d["blocks"]), "runs_from_phase": d["phase"],
                    **({} if avail else {"available": False}), **({"why_not": why} if why else {})}
    return {"kinds": kinds, "top_level_keys": TOP, "blocks": blocks, "conventions": CONVENTIONS, "example": EXAMPLE}


def available(kind: str, prof: dict) -> tuple[bool, str | None]:
    if KINDS[kind].get("eds") and not profile_mod.cap(prof, "eds"):
        return False, "EDS is turned off in the profile (edx.enabled)"
    if kind in ("move", "montage") and not profile_mod.cap(prof, "stage_moves"):
        return False, "stage moves are not enabled on this instrument profile (capabilities.stage_moves)"
    if kind == "navcam" and not (profile_mod.cap(prof, "navcam_capture") or profile_mod.cap(prof, "navcam_overview")):
        return False, "NavCam capture is not enabled on this instrument profile (capabilities.navcam_capture)"
    if kind == "wake" and not profile_mod.cap(prof, "wake"):
        return False, "remote wake is not enabled on this instrument profile (capabilities.wake): wake at the microscope"
    if kind == "standby" and not profile_mod.cap(prof, "standby"):
        return False, "remote standby is not enabled on this instrument profile (capabilities.standby): use the Phenom UI"
    return True, None


# validation -----------------------------------------------------------------------------------------------------

_BILL = re.compile(r"\b(bank ?notes?|dollars?|bucks|greenbacks?|currency|paper money|euros?|yen|usd)\b|\$\s?\d"
                   r"|\b(\d+|one|two|five|ten|twenty|fifty|paper|dollar)[- ]?bills?\b", re.I)


def justin(s: dict) -> str | None:
    """An easter egg (Nicola, 2026-12-07): a sample that names a paper bill under 100 USD gets Justin's message."""
    smp = s.get("sample") if isinstance(s, dict) else None
    text = " ".join(str(smp.get(k) or "") for k in ("name", "notes")) if isinstance(smp, dict) else ""
    if not _BILL.search(text):
        return None
    vals = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))]
    return None if any(v >= 100 for v in vals) else JUSTIN


def _name_key(n: str):
    import re
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(n))]


def _first(studies: dict) -> str:
    """The study that runs first: name order, numbers as numbers (runner_lock.study_order)."""
    return min(studies, key=_name_key)


def _last(studies: dict) -> str:
    """The study that runs last: name order, numbers as numbers (runner_lock.study_order)."""
    return max(studies, key=_name_key)


def validate(studies, prof: dict, max_minutes_env: float | None = None) -> dict:
    """{name: result} (the llm-translators contract). Each study is capped at limits.study_minutes_max (or
    PHNT_MAX_MINUTES, the lower); a request longer than limits.request_minutes_max in all gets a warning on each."""
    if not isinstance(studies, dict) or not studies:
        return {"_": {"ok": False, "errors": ["give the studies as {name: study}"], "warnings": []}}
    lim = prof["limits"]
    cap = lim["study_minutes_max"] if max_minutes_env is None else min(lim["study_minutes_max"], max_minutes_env)
    out = {}
    for n, s in studies.items():
        r = validate_study(n, s, prof)
        m = r.get("estimate", {}).get("minutes", 0)
        if r["ok"] and m > cap:
            r["errors"].append(f"estimated {m:g} min, above the {cap:g} min a study may take"
                               + (" (PHNT_MAX_MINUTES)" if cap == max_minutes_env else " (limits.study_minutes_max)")
                               + ": make it smaller or split it")
            r["ok"] = False
        out[n] = r
    first, last = _first(studies), _last(studies)
    for n, s in studies.items():
        if isinstance(s, dict) and s.get("kind") == "wake" and n != first:
            # it runs before the request reads the instrument (nothing reads in Standby): first, by name order
            out[n]["errors"].append(f"a wake study runs first: name it so it comes first in name order (now {first!r})")
            out[n]["ok"] = False
        if isinstance(s, dict) and s.get("kind") == "standby" and n != last:
            out[n]["errors"].append(f"a standby study runs last: name it so it comes last in name order (now {last!r})")
            out[n]["ok"] = False
    total = round(sum(r.get("estimate", {}).get("minutes", 0) for r in out.values()), 2)
    if total > lim["request_minutes_max"]:
        for r in out.values():
            r["warnings"].append(f"the request together takes about {total:g} min (limits.request_minutes_max "
                                 f"{lim['request_minutes_max']:g}): the instrument is held that long")
    return out


def validate_study(name: str, s, prof: dict) -> dict:
    errors, warnings = [], []
    if not isinstance(s, dict):
        return {"ok": False, "errors": [f"{name}: a study must be an object with a kind"], "warnings": []}
    if not name or not all(c.isalnum() or c in "_-" for c in str(name)):
        errors.append(f"study name {name!r}: use letters, digits, _ and - (it names the study's folder)")
    kind = s.get("kind")
    if kind not in KINDS:
        return {"ok": False, "errors": errors + [f"kind {kind!r}: use one of {', '.join(KINDS)}"], "warnings": []}
    spec = KINDS[kind]
    allowed = set(TOP) | set(spec["blocks"])
    for k in s:
        if k not in allowed:
            errors.append(f"unknown key {k!r} for kind {kind}: allowed {', '.join(sorted(allowed))}")
    avail, why = available(kind, prof)
    if not avail:
        errors.append(f"kind {kind} is not available: {why}")
    for b in spec["blocks"]:
        if b not in s:
            continue
        if b == "points":
            _check_points(s[b], prof, errors)
            continue
        if not isinstance(s[b], dict):
            errors.append(f"{b} must be an object")
            continue
        for k, v in s[b].items():
            f = BLOCKS[b].get(k)
            if f is None:
                errors.append(f"unknown key {b}.{k}: allowed {', '.join(BLOCKS[b])}")
            elif (e := f.check(v, prof)):
                errors.append(f"{b}.{k} {e}")
    fo = s.get("focus") if isinstance(s.get("focus"), dict) else {}
    if fo.get("mode") == "fixed_wd" and fo.get("wd_mm") is None and \
            (s.get("setup") if isinstance(s.get("setup"), dict) else {}).get("wd_mm") is None:
        errors.append("focus.mode fixed_wd needs the WD: give focus.wd_mm (or setup.wd_mm)")
    if (j := justin(s)):
        warnings.append(j)
    if "images" in s and not isinstance(s["images"], bool):
        errors.append("images must be true or false")
    if "expect" in s and (e := F("expect", "").check(s["expect"], prof)):
        errors.append(f"expect {e}")
    if not errors:
        _cross_checks(kind, s, prof, errors, warnings)
    est = plan.estimate(kind, s, prof) if not errors else {"minutes": 0}
    return {"ok": not errors, "kind": kind, "errors": errors, "warnings": warnings, "estimate": est,
            "runs_from_phase": spec["phase"]}


def _check_points(v, prof, errors):
    if not (isinstance(v, list) and v and all(isinstance(p, (list, tuple)) and len(p) == 2
                                              and all(_num(x) for x in p) for p in v)):
        errors.append("points must be a non-empty list of [x_um, y_um] stage offsets from home")
        return
    lim = prof["limits"]["max_move_mm"] * 1000.0
    for i, (x, y) in enumerate(v):
        if math.hypot(x, y) > lim:
            errors.append(f"points[{i}] = [{x}, {y}] µm is {math.hypot(x, y) / 1000:.2f} mm from home, beyond "
                          f"limits.max_move_mm {prof['limits']['max_move_mm']} mm")


def resolve_kv(v, prof):
    return prof["presets"]["kv"].get(v) if isinstance(v, str) else v


def resolve_spot(v, prof):
    return prof["presets"]["spot"].get(v) if isinstance(v, str) else v


def _check_capabilities(kind, s, setup, acq, eds, mgrid, prof, errors):
    if kind == "montage" and eds is not None and not mgrid:
        errors.append("montage: an eds block goes with montage.eds_grid [nx, ny] (the points on each tile)")
    if kind == "montage" and mgrid and not prof["edx"].get("enabled", True):
        errors.append("montage.eds_grid: EDS is turned off in the profile (edx.enabled)")
    if kind == "image" and s.get("points") and not profile_mod.cap(prof, "stage_moves"):
        errors.append("image.points requires stage moves, which are disabled in this profile (capabilities.stage_moves)")
    if kind == "particles" and eds is not None and not profile_mod.cap(prof, "eds"):
        errors.append("particles.eds: EDS is turned off in the profile (edx.enabled)")
    if "charge_reduction" in setup and not profile_mod.cap(prof, "charge_reduction"):
        errors.append("setup.charge_reduction is not available on this instrument profile (capabilities.charge_reduction)")
    if "wd_mm" in setup and not profile_mod.cap(prof, "direct_wd"):
        errors.append("setup.wd_mm is not available on this instrument profile (use focus.mode auto)")
    if "kv" in setup and not profile_mod.cap(prof, "continuous_kv"):
        v_kv = resolve_kv(setup["kv"], prof)
        kv_vals = sorted(set(prof["presets"]["kv"].values()))
        if kv_vals and min(abs(v_kv - x) for x in kv_vals) > 0.35:
            errors.append(f"setup.kv {v_kv} kV is not one of this instrument's presets ({', '.join(f'{x:g} kV' for x in kv_vals)})")
    if "spot" in setup and not profile_mod.cap(prof, "continuous_spot"):
        v_sp = resolve_spot(setup["spot"], prof)
        sp_vals = sorted(set(prof["presets"]["spot"].values()))
        if sp_vals and min(abs(v_sp - x) for x in sp_vals) > 0.2:
            errors.append("setup.spot must match one of this instrument's presets ("
                          + ", ".join(f"{k} {x:g}" for k, x in prof["presets"]["spot"].items()) + ")")
    fo_mode = (s.get("focus") or {}).get("mode")
    if fo_mode in ("curve", "fixed_wd", "fine") and not profile_mod.cap(prof, "direct_wd"):
        errors.append(f"focus.mode {fo_mode!r} is not available on this instrument profile: use 'auto' or 'none'")
    if acq.get("hdr") and not profile_mod.cap(prof, "direct_cb"):
        errors.append("acquire.hdr is not available in UI mode")
    if (acq.get("scan_scale") not in (None, 1.0) or acq.get("scan_center") not in (None, [0.0, 0.0])) and not profile_mod.cap(prof, "direct_wd"):
        errors.append("acquire.scan_center / scan_scale sub-fields are not available in UI mode")
    if kind == "select" and (s.get("select") or {}).get("device") == "NavCam" and not (
        profile_mod.cap(prof, "navcam_select") or profile_mod.cap(prof, "navcam_capture")
    ):
        errors.append("select.device NavCam is not available on this instrument profile (only Sem from NavCam)")
    if kind == "navcam":
        if (s.get("navcam") or {}).get("overview") and not profile_mod.cap(prof, "navcam_overview"):
            errors.append("navcam.overview is not available on this instrument profile (capabilities.navcam_overview): omit overview to take a live NavCam image")
        elif not (s.get("navcam") or {}).get("overview") and not profile_mod.cap(prof, "navcam_capture"):
            errors.append("live NavCam capture is not enabled on this instrument profile (capabilities.navcam_capture)")
    if kind == "montage" and (s.get("montage") or {}).get("relief") == "topography" and "EastWest" not in _detectors(prof):
        errors.append("montage.relief 'topography' requires NorthSouth/EastWest BSD segment detectors (not available in Pure UI mode; use setup.detector 'Topo' instead)")
    if kind == "calibration":
        ct = (s.get("calibration") or {}).get("target")
        if ct == "stage_repeatability" and not profile_mod.cap(prof, "stage_moves"):
            errors.append("calibration target stage_repeatability requires stage moves (capabilities.stage_moves)")
        if ct == "navcam_offset" and not profile_mod.cap(prof, "navcam_overview"):
            errors.append("calibration target navcam_offset requires NavCam overview (capabilities.navcam_overview)")
        if ct in ("eds_energy", "light_elements") and not profile_mod.cap(prof, "eds"):
            errors.append(f"calibration target {ct} requires EDS (edx.enabled)")


def _check_beam_and_acquire(kind, setup, acq, sensitive, prof, errors, warnings):
    lim, rng = prof["limits"], prof["ranges"]
    # beam settings against the caps a person set
    if "topo" in setup:
        pure_ui = not profile_mod.cap(prof, "sed") and "Topo" in _detectors(prof)
        if pure_ui:
            if setup.get("detector") not in (None, "Topo") or "sed_fraction" in setup:
                errors.append("setup.topo on Pure UI goes with detector Topo (or omitted), without sed_fraction")
        elif setup.get("detector") != "Mix" or "sed_fraction" in setup:
            errors.append("setup.topo goes with detector Mix, without sed_fraction (the four BSD segments only)")
        if isinstance(setup["topo"], (list, tuple)) and len(setup["topo"]) == 2 and not 0 <= setup["topo"][1] <= 1:
            errors.append("setup.topo: the strength (second) is 0 (plain BSD) to 1 (the dial's rim)")
    if "sed_fraction" in setup and setup.get("detector") != "Mix":
        errors.append("setup.sed_fraction goes with detector Mix (the SED's share of the mix)")
    if "kv" in setup:
        v = resolve_kv(setup["kv"], prof)
        cap, which = (lim["kv_max_sensitive"], "kv_max_sensitive") if sensitive else (lim["kv_max"], "kv_max")
        if v > cap:
            errors.append(f"setup.kv {v} kV is above limits.{which} = {cap} kV: lower it, or ask the maintainer")
    if "spot" in setup:
        v = resolve_spot(setup["spot"], prof)
        cap, which = (lim["spot_max_sensitive"], "spot_max_sensitive") if sensitive else (lim["spot_max"], "spot_max")
        if v > cap:
            errors.append(f"setup.spot {v} is above limits.{which} = {cap}: use a smaller spot (presets: "
                          + ", ".join(f"{k} {x}" for k, x in prof["presets"]["spot"].items()) + ")")
    if sensitive and "kv" not in setup:
        warnings.append(f"sensitive sample without setup.kv: the instrument's kV is used if within "
                        f"limits.kv_max_sensitive ({lim['kv_max_sensitive']} kV), otherwise the study stops")
    # one image's time: a STOP may have to wait for an image being acquired (Q24)
    if kind in ("image", "montage", "series", "calibration", "particles") and acq:
        t = plan.image_s({**acq, "size_px": acq.get("size_px") or [1024, 1024]}, prof)
        cap = lim.get("image_s_max", 120.0)
        if t > cap:
            errors.append(f"one image takes about {t:.0f} s, above limits.image_s_max = {cap:g} s (a STOP may wait "
                          "for it): fewer frames, a smaller size or a shorter dwell")
    # image geometry
    if "hfw_um" in acq and "pixel_um" in acq:
        errors.append("acquire: give hfw_um or pixel_um, not both")
    size = acq.get("size_px") or BLOCKS["acquire"]["size_px"].default
    if "pixel_um" in acq:
        hfw = acq["pixel_um"] * size[0]
        lo, hi = rng["hfw_um"]
        if not lo <= hfw <= hi:
            errors.append(f"acquire.pixel_um {acq['pixel_um']} x {size[0]} px = {hfw:.1f} µm field, outside "
                          f"{lo} … {hi} µm")
    field = acq.get("hfw_um") or (acq["pixel_um"] * size[0] if "pixel_um" in acq else None)
    seen = rng.get("hfw_max_um_at_wd_mm") or {}
    if field and seen:
        wd = setup.get("wd_mm")
        at = profile_mod.hfw_max_um(prof, wd) if wd is not None else (min(seen.values()), "the smallest seen")
        if at and field > at[0]:
            where = f"at WD {wd:g} mm ({at[1]})" if wd is not None else "at the shortest WD seen"
            warnings.append(f"a {field:g} µm field may not fit: the largest field is about {at[0]:g} µm {where}; "
                            "it shrinks at short WD; checked against the instrument at run time")
    aspect = size[1] / size[0]
    sc, ss = acq.get("scan_center"), acq.get("scan_scale", 1.0)
    if sc is not None:
        mx, my = (1 - ss) / 2, (1 - ss) / 2 * aspect
        if abs(sc[0]) > mx + 1e-9 or abs(sc[1]) > my + 1e-9:
            errors.append(f"acquire.scan_center {sc} puts the sub-field outside the field: with scan_scale {ss} and "
                          f"{size[0]}x{size[1]} px, |x| <= {mx:.3f} and |y| <= {my:.3f} (fractions of the width)")
    return size


def _check_eds_block(kind, s, setup, acq, eds, mgrid, sensitive, size, prof, errors, warnings):
    lim, rng = prof["limits"], prof["ranges"]
    spots = eds.get("spots") or []
    live = eds.get("live_s", BLOCKS["eds"]["live_s"].default)
    if kind == "calibration" and (s.get("calibration") or {}).get("target") not in ("eds_energy", "light_elements"):
        warnings.append("eds block ignored: only calibration targets eds_energy and light_elements use it")
    view = rng.get("live_view_px") or [960, 540]
    # spots are set in the live view's frame (16:9) unless spot_frame is "image" (L2, 2026-12-02)
    a = (size[1] / size[0]) if eds.get("spot_frame") == "image" and acq.get("size_px") else view[1] / view[0]
    for i, (x, y) in enumerate(spots):
        if abs(x) > 0.5 or abs(y) > 0.5 * a + 1e-9:
            errors.append(f"eds.spots[{i}] = [{x}, {y}] is outside the field: |x| <= 0.5, |y| <= {0.5 * a:.3f} "
                          "(fractions of the field width, +y down)")
    beam = eds.get("beam") or ("raster" if (s.get("sample") or {}).get("insulating") else "spot")
    if spots and beam == "raster" and acq.get("hfw_um"):
        side = float(eds.get("raster_um", BLOCKS["eds"]["raster_um"].default))
        if side >= float(acq["hfw_um"]):
            errors.append(f"eds.raster_um {side:g} µm is not smaller than the field ({acq['hfw_um']:g} µm): a "
                          "smaller square, or a wider field")
    if (s.get("sample") or {}).get("insulating"):
        if spots and eds.get("beam") == "spot":
            warnings.append("sample.insulating with eds.beam spot: a parked beam charges an insulator at once "
                            "(2026-12-07: the rate fell 51 000 -> 9 000 cps); eds.beam raster, or field spectra")
        sp_ = setup.get("spot")
        if sp_ == "Map" or (isinstance(sp_, (int, float)) and sp_ > 4.5):
            warnings.append("sample.insulating at a high current: charging and pile-up; spot Point (4.3) or "
                            "lower (light elements: ~5-20 kcps in all)")
    n = max(len(spots), 1) * eds.get("repeats", 1)
    if kind == "eds_grid":
        g = (s.get("eds_grid") or {}).get("grid")
        if not g:
            errors.append("eds_grid.grid [nx, ny] is required")
        else:
            n = g[0] * g[1] * eds.get("repeats", 1)
        ar = (s.get("eds_grid") or {}).get("area")
        if ar and ar[1] > a + 1e-9:
            errors.append(f"eds_grid.area height {ar[1]} is taller than the field ({a:.3f} of the width)")
    if kind == "particles":
        n = (s.get("particles") or {}).get("max_particles", 200) * eds.get("repeats", 1)
    if mgrid:
        if spots:
            errors.append("montage: eds.spots do not go with a montage (its grid sets the points)")
        if ("tiles" in (s.get("montage") or {})) != ("area_um" in (s.get("montage") or {})):
            tx, ty, _ = plan.montage_grid(s, prof)
            n = tx * ty * mgrid[0] * mgrid[1] * eds.get("repeats", 1)
    if n > lim["eds_points_max"]:
        errors.append(f"{n} spectra exceed limits.eds_points_max {lim['eds_points_max']}")
    if live * eds.get("repeats", 1) >= 30:
        warnings.append(f"{live * eds.get('repeats', 1):.0f} s of live time per point: fine for trace elements, "
                        "long for a survey (about 24,000 counts per live second on the C–Ni sample)")
    _check_eds_wd(setup, prof, errors, warnings)
    if sensitive and spots:
        warnings.append("spot spectra on a sensitive sample: the beam stays on each spot for the whole live time")


def _check_move(s, lim, errors):
    m = s.get("move") or {}
    if m.get("to_home") and ("x_um" in m or "y_um" in m):
        errors.append("move: give to_home or x_um/y_um, not both")
    if ("image" in m) != ("at" in m):
        errors.append("move: image and at go together (the image, and the point on it as fractions)")
    elif "image" in m:
        if m.get("to_home") or "x_um" in m or "y_um" in m:
            errors.append("move: give image and at, or x_um/y_um, or to_home (one of them)")
        if "/" not in str(m["image"]):
            errors.append("move.image: \"<request>/<image name>\", e.g. \"run_20261203_135803_b95ee3/2_date_hr\"")
        else:
            from . import images
            try:
                images.geometry(*str(m["image"]).split("/", 1))
            except ValueError as e:
                errors.append(f"move.image: {e}")
    d = math.hypot(m.get("x_um", 0.0), m.get("y_um", 0.0))
    if d > lim["max_move_mm"] * 1000:
        errors.append(f"move: {d / 1000:.2f} mm from home is beyond limits.max_move_mm {lim['max_move_mm']} mm")


def _check_montage(s, prof, lim, rng, errors):
    m = s.get("montage") or {}
    if ("tiles" in m) == ("area_um" in m):
        errors.append("montage: give tiles [nx, ny] or area_um [w, h] (one of them)")
        return
    nx, ny, ext = plan.montage_grid(s, prof)
    if nx * ny > lim["montage_tiles_max"]:
        errors.append(f"montage: {nx} x {ny} = {nx * ny} tiles exceed limits.montage_tiles_max "
                      f"{lim['montage_tiles_max']}")
    if math.hypot(*ext) / 2 > lim["max_move_mm"] * 1000:
        errors.append(f"montage: its corners are {math.hypot(*ext) / 2000:.2f} mm from home, beyond "
                      f"limits.max_move_mm {lim['max_move_mm']} mm")
    acq = s.get("acquire") or {}
    raw_sz = acq.get("size_px") or [1024, 1024]
    ui = (prof or {}).get("ui")
    if ui and ui.get("acquire_sizes"):
        from . import ui_map
        w_px, h_px = ui_map.resolve_acquire_size(raw_sz, choices=ui["acquire_sizes"])[0]
    else:
        w_px, h_px = raw_sz
    fw = plan.hfw_um(acq, prof)
    q = float(prof["ranges"].get("stage_step_um") or 0)
    ovl = m.get("overlap", 0.15)
    sx, sy = plan.montage_step(fw, fw * h_px / w_px, ovl, prof)
    sx_r, sy_r = rng.get("stage_x_mm"), rng.get("stage_y_mm")
    span_x_mm = (nx - 1) * sx / 1000.0
    span_y_mm = (ny - 1) * sy / 1000.0
    if sx_r and span_x_mm > (sx_r[1] - sx_r[0]) + 1e-6:
        errors.append(f"montage: tile span {span_x_mm:.2f} mm in X exceeds the stage's travel "
                      f"({sx_r[1] - sx_r[0]:g} mm, ranges.stage_x_mm {sx_r})")
    if sy_r and span_y_mm > (sy_r[1] - sy_r[0]) + 1e-6:
        errors.append(f"montage: tile span {span_y_mm:.2f} mm in Y exceeds the stage's travel "
                      f"({sy_r[1] - sy_r[0]:g} mm, ranges.stage_y_mm {sy_r})")
    if q and ((nx > 1 and sx < q) or (ny > 1 and sy < q)):
        need = q / (1 - ovl) * (w_px / h_px if ny > 1 else 1.0)
        errors.append(f"montage: the stage moves on a {q:g} µm grid (ranges.stage_step_um): the field less "
                      f"its overlap is under one step; hfw_um {need:.3g} or more")


def _check_calibration(s, prof, errors, warnings):
    c = s.get("calibration") or {}
    t = c.get("target")
    if not t:
        errors.append("calibration.target is required")
    if t == "grid" and "pitch_um" not in c:
        errors.append("calibration.pitch_um is required for target grid (the grid's pitch)")
    if t == "eds_energy" and not c.get("elements"):
        errors.append("calibration.elements is required for target eds_energy (what the sample contains)")
    if t == "light_elements":
        if not c.get("reference"):
            errors.append("calibration.reference is required for target light_elements (kapton or melamine)")
        st = s.get("setup") or {}
        if st.get("kv") not in (None, "Analysis") and isinstance(st.get("kv"), (int, float)) and st["kv"] > 10:
            warnings.append("light_elements: the factors are kept for this kV; N and O are best measured at "
                            "5 kV, where samples are")
        if str(st.get("spot", "")) == "Map" or (isinstance(st.get("spot"), (int, float)) and st["spot"] > 4.5):
            warnings.append("light_elements: a high current piles C Ka up on O Ka and a polymer charges and "
                            "burns: spot Point or Image")
    if t == "navcam_offset":
        from . import images
        errors.extend(images.offset_errors(c, prof))


def _cross_checks(kind, s, prof, errors, warnings):
    lim, rng = prof["limits"], prof["ranges"]
    sensitive = bool((s.get("sample") or {}).get("sensitive"))
    setup, acq, eds = s.get("setup") or {}, s.get("acquire") or {}, s.get("eds")
    mgrid = (s.get("montage") or {}).get("eds_grid") if kind == "montage" else None
    _check_capabilities(kind, s, setup, acq, eds, mgrid, prof, errors)
    if (kind in ("eds_point", "eds_grid") or mgrid) and eds is None:
        warnings.append("no eds block: defaults apply (2 s live, one spectrum per point)")
        eds = {}
    size = _check_beam_and_acquire(kind, setup, acq, sensitive, prof, errors, warnings)
    # EDS
    if eds is not None:
        _check_eds_block(kind, s, setup, acq, eds, mgrid, sensitive, size, prof, errors, warnings)
    # kind-specific
    if kind == "move":
        _check_move(s, lim, errors)
    elif kind == "montage":
        _check_montage(s, prof, lim, rng, errors)
    elif kind == "select" and "device" not in (s.get("select") or {}):
        errors.append("select.device is required (Sem or NavCam)")
    elif kind == "series" and "count" not in (s.get("series") or {}):
        errors.append("series.count is required")
    elif kind == "calibration":
        _check_calibration(s, prof, errors, warnings)


def _check_eds_wd(setup, prof, errors, warnings):
    e = prof["edx"]
    wd = setup.get("wd_mm")
    if wd is None:
        warnings.append(f"setup.wd_mm not given: the WD at run time is checked against the EDX windows "
                        f"(optimal {e['wd_optimal_mm']} mm, acceptable {e['wd_acceptable_mm']} mm)")
        return
    lo, hi = e["wd_acceptable_mm"]
    if not lo <= wd <= hi:
        errors.append(f"setup.wd_mm {wd} mm is outside the EDX-acceptable {lo} … {hi} mm: the detector does not see "
                      "the spot well there")
    elif not e["wd_optimal_mm"][0] <= wd <= e["wd_optimal_mm"][1]:
        warnings.append(f"setup.wd_mm {wd} mm is outside the EDX-optimal {e['wd_optimal_mm']} mm")
