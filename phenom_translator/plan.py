"""plan.py — time estimates for studies, from the profile's timing (measured on the XL where marked, assumed
elsewhere until TESTING.md measures them). From phase 2 it also turns a study into the adapter's calls.

Measured on 2026-11-23 (docs/discovery): a 512x512 image of 2 frames in ~0.17 s (dwell ~0.32 µs); an EDS spectrum
on the clear-start-poll-get path takes ~1.2 s of wall time per live second asked (the live time overshoots by ~9 %,
dead time ~9 %) plus ~0.07 s (1.26–1.28 s for 1 s; 0.66–0.70 s for 0.5 s with the spot move); moving the EDS spot
0.01–0.03 s.
"""
from __future__ import annotations

import math


def _t(prof, k):
    return float(prof["timing"][k])


def point_extra_s() -> float | None:
    """An eds_grid point's time beyond its live time, as the last grids took it (the runner keeps the last five in
    point_times.json; the median), or None before any: then the profile's spot_move_s."""
    from . import store
    v = store.read("point_times.json").get("eds_grid_extra_s") or []
    try:
        v = sorted(float(x) for x in v)
    except (TypeError, ValueError):
        return None
    return v[len(v) // 2] if v else None


def image_s(acq: dict, prof: dict) -> float:
    w, h = acq.get("size_px") or [1024, 1024]
    frames = acq.get("frames", 2)
    dwell = acq.get("dwell_us", _t(prof, "dwell_default_us")) * 1e-6
    return _t(prof, "image_overhead_s") + frames * w * h * dwell


def spectrum_s(eds: dict, prof: dict) -> float:
    live = eds.get("live_s", 2.0)
    return eds.get("repeats", 1) * (live * _t(prof, "eds_real_per_live") + _t(prof, "eds_overhead_s"))


def move_s(dist_um: float, prof: dict) -> float:
    return dist_um / 1000.0 / _t(prof, "stage_mm_per_s") + _t(prof, "stage_settle_s")


def focus_s(focus: dict, acq: dict, prof: dict) -> float:
    mode = (focus or {}).get("mode", "auto")
    if mode in ("none", "fixed_wd"):
        return 0.2
    if mode == "curve":
        steps = focus.get("steps", 21)
        return steps * (image_s({"size_px": [256, 256], "frames": 1}, prof) + 0.1)
    return _t(prof, "autofocus_s")


def hfw_um(acq: dict, prof: dict) -> float:
    if "hfw_um" in acq:
        return acq["hfw_um"]
    if "pixel_um" in acq:
        return acq["pixel_um"] * (acq.get("size_px") or [1024, 1024])[0]
    return prof["ranges"]["hfw_um"][1] / 2  # unknown until run time: a mid-range guess


def montage_step(fw: float, fh: float, overlap: float, prof: dict, *,
                 step_y_aspect: float | None = None) -> tuple[float, float]:
    """A montage's steps (µm): the field less the overlap, down to a whole multiple of ranges.stage_step_um (the
    stage's grid: the tiles then land exactly where planned from each other, the overlap a little larger); 0 where
    the field less the overlap is under one pitch (validation refuses that). In Pure UI mode (keyboard steps of
    10% FW / 10% FH), steps snap to whole multiples of 10% so montages run with zero temporary FW changes. When
    `step_y_aspect` is given (e.g. OperationalSettings reports 960x600 while saved TIFFs are 960x540), row steps snap
    to Phenom UI's live `Ctrl+Down` pitch (`0.10 * fw * step_y_aspect`) while respecting `fh * (1 - overlap)`."""
    sx, sy = fw * (1 - overlap), fh * (1 - overlap)
    ui = (prof or {}).get("ui")
    if ui and not (prof.get("capabilities") or {}).get("direct_wd", True):
        raw_ya = ui.get("stage_y_aspect")
        if ui.get("stage_y_aspect_fixed") and isinstance(raw_ya, (int, float)):
            qy = 0.10 * fw * float(raw_ya)
        elif step_y_aspect is not None and float(step_y_aspect) > 0:
            qy = 0.10 * fw * float(step_y_aspect)
        else:
            qy = 0.10 * fh
        qx = 0.10 * fw
        sx = qx * math.floor(sx / qx + 1e-6) if qx > 0 else sx
        sy = qy * math.floor(sy / qy + 1e-6) if qy > 0 else sy
        return sx, sy
    q = float(prof["ranges"].get("stage_step_um") or 0)
    if prof["ranges"].get("fine_by_image_shift", True):
        q = 0.0                     # the last few µm by image shift: any step (2026.12.05.10)
    if q > 0:
        sx, sy = q * math.floor(sx / q + 1e-6), q * math.floor(sy / q + 1e-6)
    return sx, sy


def montage_grid(s: dict, prof: dict, *, live_size_px=None) -> tuple[int, int, tuple[float, float]]:
    """(nx, ny, (width_um, height_um)) of a montage."""
    m, acq = s.get("montage") or {}, s.get("acquire") or {}
    if live_size_px is not None:
        w_px, h_px = int(live_size_px[0]), int(live_size_px[1])
    else:
        raw_sz = acq.get("size_px") or [1024, 1024]
        ui = (prof or {}).get("ui")
        if ui and ui.get("acquire_sizes"):
            from . import ui_map
            w_px, h_px = ui_map.resolve_acquire_size(raw_sz, choices=ui["acquire_sizes"])[0]
        else:
            w_px, h_px = raw_sz
    fw = hfw_um(acq, prof)
    fh = fw * h_px / w_px
    step_x, step_y = montage_step(fw, fh, m.get("overlap", 0.15), prof)
    step_x, step_y = step_x or fw, step_y or fh
    if "tiles" in m:
        nx, ny = m["tiles"]
    else:
        aw, ah = m["area_um"]
        nx, ny = max(1, math.ceil((aw - fw) / step_x) + 1), max(1, math.ceil((ah - fh) / step_y) + 1)
    return nx, ny, (fw + (nx - 1) * step_x, fh + (ny - 1) * step_y)


def estimate(kind: str, s: dict, prof: dict) -> dict:
    acq, focus, eds = s.get("acquire") or {}, s.get("focus") or {}, s.get("eds") or {}
    parts = {}
    if kind == "image":
        pts = s.get("points") or [[0.0, 0.0]]
        prev, travel = (0.0, 0.0), 0.0
        for p in pts:
            travel += math.dist(prev, p)
            prev = p
        travel += math.dist(prev, (0.0, 0.0))
        parts["moves"] = (len(pts) + 1) * _t(prof, "stage_settle_s") + travel / 1000 / _t(prof, "stage_mm_per_s") \
            if s.get("points") else 0.0
        # an image without a focus block keeps the focus as it is (2026-12-01: the estimate counted an autofocus 2a
        # does not do)
        parts["focus"] = _n_focus(focus, len(pts)) * focus_s(focus, acq, prof) if "focus" in s else 0.0
        parts["images"] = len(pts) * image_s(acq, prof)
    elif kind == "navcam":
        parts["navcam"] = _t(prof, "navcam_s")
    elif kind == "select":
        parts["select"] = 20.0                     # the sample travelling, and the SEM's first signal (assumed)
    elif kind == "wake":
        # the instrument's own figure, then the chamber's pump-down and the device (assumed until Q4 times it)
        parts["wake"] = _t(prof, "standby_to_operational_s") + 90.0
    elif kind == "standby":
        parts["standby"] = 30.0
    elif kind == "move":
        m = s.get("move") or {}
        parts["move"] = move_s(math.hypot(m.get("x_um", 0.0), m.get("y_um", 0.0)), prof)
    elif kind == "focus":
        parts["focus"] = focus_s(focus, acq, prof)
    elif kind == "montage":
        nx, ny, ext = montage_grid(s, prof)
        n = nx * ny
        step = ext[0] / max(nx, 1)
        passes = 3 if (s.get("montage") or {}).get("relief") == "topography" else 1
        parts["moves"] = passes * n * move_s(step, prof) + move_s(math.hypot(*ext) / 2, prof)
        parts["focus"] = _n_focus(focus, n) * focus_s(focus, acq, prof)
        # topography: each tile also as the BSD's NorthSouth and EastWest images
        parts["images"] = passes * n * image_s(acq, prof)
        parts["stitching"] = 0.05 * n
        g = (s.get("montage") or {}).get("eds_grid")
        if g:                                               # a grid on each tile (phase 7 step 5)
            learned = point_extra_s()
            parts["spectra"] = n * g[0] * g[1] * (spectrum_s(eds, prof) + (learned if learned is not None
                                                                           else _t(prof, "spot_move_s")))
    elif kind == "series":
        sr = s.get("series") or {}
        cnt = sr.get("count", 1)
        parts["focus"] = focus_s(focus, acq, prof) if focus.get("mode", "auto") != "none" else 0.0
        parts["images"] = cnt * max(image_s(acq, prof), sr.get("interval_s", 0.0))
    elif kind == "calibration":
        c = s.get("calibration") or {}
        t = c.get("target")
        if t == "stage_repeatability":
            dist = float(c.get("distance_um", 1000.0))     # the study's own field and default (format, runner)
            parts["moves"] = 2 * c.get("repeats", 5) * move_s(dist, prof)
            parts["images"] = (2 * c.get("repeats", 5) + 1) * image_s(acq, prof)
        elif t in ("eds_energy", "light_elements"):
            parts["spectra"] = spectrum_s(eds or {"live_s": 10, "repeats": 3}, prof)
        elif t == "navcam_offset":
            parts["fit"] = 0.1                    # a fit of picked points: nothing moves or is imaged (M9, 2026-12-04)
        else:
            parts["images"] = 3 * image_s(acq, prof)
            parts["moves"] = 2 * move_s(200.0, prof)
        if t != "navcam_offset":
            parts["focus"] = focus_s(focus, acq, prof)
    elif kind == "particles":
        parts["focus"] = focus_s(focus, acq, prof)
        parts["images"] = image_s(acq, prof)
        parts["analysis"] = 2.0
        if s.get("eds") is not None:
            n = min((s.get("particles") or {}).get("max_particles", 200), (s.get("eds") or {}).get("max_spots", 50))
            parts["spectra"] = n * (spectrum_s(eds, prof) + _t(prof, "spot_move_s"))
    elif kind == "eds_point":
        n = max(len(eds.get("spots") or []), 1)
        parts["focus"] = focus_s(focus, acq, prof)
        parts["image"] = image_s(acq, prof)
        parts["spectra"] = n * (spectrum_s(eds, prof) + _t(prof, "spot_move_s"))
    elif kind == "eds_grid":
        nx, ny = (s.get("eds_grid") or {}).get("grid", [1, 1])
        parts["focus"] = focus_s(focus, acq, prof)
        parts["image"] = image_s(acq, prof)
        learned = point_extra_s()
        parts["spectra"] = nx * ny * (spectrum_s(eds, prof) + (learned if learned is not None
                                                                else _t(prof, "spot_move_s")))
        if (s.get("eds_grid") or {}).get("relief") == "topography":
            parts["relief"] = 2 * image_s(acq, prof)       # the NorthSouth and EastWest images
    total = sum(parts.values())
    assumed = sorted({k for k, v in prof.get("timing_source", {}).items() if str(v).startswith("assumed")})
    out = {"minutes": round(total / 60.0, 2), "seconds": round(total, 1),
           "parts_s": {k: round(v, 1) for k, v in parts.items()}, "assumed_timing": assumed}
    if kind in ("eds_grid", "montage") and parts.get("spectra") and learned is not None:
        out["point_s"] = f"{spectrum_s(eds, prof) + learned:.2f} s a point, as the last grids took (point_times.json)"
    return out


def _n_focus(focus: dict, n: int) -> int:
    mode = (focus or {}).get("mode", "auto")
    if mode in ("none",):
        return 0
    every = (focus or {}).get("every_n", 0)
    return 1 + ((n - 1) // every if every else 0)
