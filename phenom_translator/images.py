"""images.py — where an image lies on the stage, so that a point picked on it can be gone to.

A study's side file (<name>.json) carries `geometry`: the stage position (mm, the stage's own frame) of the
image's top-left corner and its extent (µm); image x is stage +x, image y down is stage -y. A point on an image is
given as fractions of its width and height from the top-left: the same on the PNG, the TIFF, a full-resolution
mosaic or a copy of any size (2026-12-03: positions read in pixels off a smaller copy of a mosaic missed the penny's
date by 1.2 mm).

  geometry(request, name)     {top_left_mm, extent_um}, or for a NavCam overview {affine} (the navcam_offset
                              calibration); ValueError when the image or its geometry is not there
  point_mm(geom, at)          the stage position (mm) of fractions at = [fx, fy]
  describe(geom)              one line for a person or a chat

A NavCam overview (2026.12.04.1): the Phenom's overview of the whole holder, which does not move with the stage. Its
fractions map to the stage by an affine fit (scale, rotation, offset) of three or more sockets whose centres are
picked on it and known from the holder map: the `navcam_offset` calibration, kept per holder type
(navcam_map.json). Then a point picked on any later overview of that holder is gone to like one on an SEM image.
The NavCam looks at the holder obliquely (M9 at the XL, 2026-12-04: a corner on a stub's top landed ~0.8 mm off in y,
x right): what stands higher than the holder's face shows shifted. With `stubs` (the centres of loaded stubs' discs
picked on the overview, their true centres from the holder map) the shift at the stubs' height is measured and
added to every point picked on the overview: points are taken to be on the stubs' tops.
"""
from __future__ import annotations

from pathlib import Path

from . import config, store

# names that show the same area as their study's main image
SAME_AREA = ("_relief", "_full", "_3d")


def folder(request: str) -> Path:
    f = config.out_dir() / Path(str(request)).name
    if not (f / "request.json").exists():
        raise ValueError(f"no request {request!r}")
    return f


def geometry(request: str, name: str) -> dict:
    f = folder(request)
    stem = Path(name).stem
    for suf in SAME_AREA:
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
            break
    side = f / f"{stem}.json"
    if not side.exists():
        have = sorted(p.stem for p in f.glob("*.json") if p.stem not in ("request", "state", "results"))
        raise ValueError(f"no image {name!r} in {f.name}: {', '.join(have[:20]) or 'none'}")
    d = store.read_json(side)
    g = d.get("geometry") or (d.get("montage") or {}).get("geometry")
    if not g and (d.get("navcam") or {}).get("overview"):
        g = navcam_geometry()
    elif not g and "navcam" in d:
        raise ValueError(f"{f.name}/{stem} is a NavCam image taken at the stage's position: points are picked on the "
                         "NavCam overview (navcam study with overview true), once it is calibrated (navcam_offset)")
    if not g:
        raise ValueError(f"{f.name}/{stem} has no stage geometry (images from 2026.12.03.5 on have it)")
    return g


MAP = "navcam_map.json"


def navcam_geometry(htype=None) -> dict:
    """The overview's mapping to the stage for this holder type, from the navcam_offset calibration."""
    from . import profile
    t = str(htype if htype is not None else profile.load()["instrument"].get("holder_type"))
    m = store.read(MAP).get(t)
    if not m:
        raise ValueError(f"the NavCam overview is not mapped to the stage for holder type {t} yet: a calibration "
                         "study with target navcam_offset first (calibration.overview: the overview, "
                         "calibration.sockets: three or more sockets' centres picked on it, as [fx, fy])")
    return {"affine": m["affine"], "holder_type": t, "calibrated": m.get("when"), "residual_mm": m.get("residual_mm"),
            **({"shift_mm": m["stub_shift_mm"]} if m.get("stub_shift_mm") else {})}


def offset_errors(c: dict, prof: dict) -> list:
    """What stops a navcam_offset calibration (validate_studies says it)."""
    from . import profile
    if not c.get("overview") or not c.get("sockets"):
        return ["calibration navcam_offset needs calibration.overview (a NavCam overview, \"<request>/<name>\") and "
                "calibration.sockets ({socket: [fx, fy]}: three or more sockets' centres picked on it)"]
    errs = []
    known = (profile.holder(prof) or {}).get("sockets") or {}
    if len(c["sockets"]) < 3:
        errs.append("calibration.sockets: three or more sockets (scale, rotation and offset)")
    bad = [k for k in c["sockets"] if k not in known]
    if bad:
        errs.append(f"calibration.sockets {', '.join(bad)} not in the holder map ({', '.join(sorted(known)) or 'none'})")
    bad = [k for k in (c.get("stubs") or {}) if k not in known]
    if bad:
        errs.append(f"calibration.stubs {', '.join(bad)} not in the holder map")
    req, _, nm = str(c["overview"]).partition("/")
    try:
        side = folder(req) / f"{Path(nm).stem}.json"
        if not side.exists():
            errs.append(f"calibration.overview: no image {nm!r} in {req}")
        elif not (store.read_json(side).get("navcam") or {}).get("overview"):
            errs.append(f"calibration.overview {c['overview']} is not a NavCam overview (navcam study, overview true)")
    except ValueError as e:
        errs.append(f"calibration.overview: {e}")
    return errs


def fit_affine(pairs: list) -> dict:
    """[(fx, fy, X_mm, Y_mm), ...] (3 or more) -> {affine [[a, b, c], [d, e, f]]: X = a fx + b fy + c, Y = d fx + e fy +
    f; residual_mm (the largest); scale_mm (the image's width on the stage); rotation_deg}."""
    import numpy as np
    A = np.array([[p[0], p[1], 1.0] for p in pairs])
    B = np.array([[p[2], p[3]] for p in pairs])
    M, *_ = np.linalg.lstsq(A, B, rcond=None)
    res = np.hypot(*(A @ M - B).T)
    aff = M.T
    return {"affine": [[round(float(x), 6) for x in row] for row in aff],
            "residual_mm": round(float(res.max()), 4), "residuals_mm": [round(float(r), 4) for r in res],
            "scale_mm": round(float(np.hypot(aff[0][0], aff[1][0])), 3),
            "rotation_deg": round(float(np.degrees(np.arctan2(aff[1][0], aff[0][0]))), 2)}


def point_mm(geom: dict, at) -> tuple[float, float]:
    fx, fy = float(at[0]), float(at[1])
    if "affine" in geom:
        (a, b, c), (d, e, f) = geom["affine"]
        sx, sy = geom.get("shift_mm") or (0.0, 0.0)
        return a * fx + b * fy + c + sx, d * fx + e * fy + f + sy
    x0, y0 = geom["top_left_mm"]
    w, h = geom["extent_um"]
    return x0 + fx * w / 1000.0, y0 - fy * h / 1000.0


def describe(geom: dict) -> str:
    if "affine" in geom:
        return (f"a NavCam overview, mapped to the stage by the navcam_offset calibration of {geom.get('calibrated')} "
                f"(within {geom.get('residual_mm')} mm at the sockets"
                + (f"; points taken on the stubs' tops, shifted {geom['shift_mm']} mm" if geom.get("shift_mm") else
                   "; no stub height measured: a point on a stub's top may be up to ~1 mm off")
                + "). To go to a point on it, give move "
                "{\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fractions of its width and height from its "
                "top-left (the stage moves under the SEM)")
    w, h = geom["extent_um"]
    return (f"{w:.1f} x {h:.1f} µm, top-left at stage ({geom['top_left_mm'][0]:.4f}, {geom['top_left_mm'][1]:.4f}) "
            "mm. To go to a point on it, give move {\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fx and fy "
            "the point's fractions of the image's width and height from its top-left, whatever size it is shown at")
