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
  socket_geometry(img, ...)   a plain NavCam image's mapping to the stage, from the holder's socket holes found on it
                              (find_holes, fit_sockets): no calibration needed (2026.12.07.12)

A NavCam overview (2026.12.04.1): the Phenom's overview of the whole holder, which does not move with the stage. Its
fractions map to the stage by an affine fit (scale, rotation, offset) of three or more sockets whose centres are
picked on it and known from the holder map: the `navcam_offset` calibration, kept per holder type
(navcam_map.json). Then a point picked on any later overview of that holder is gone to like one on an SEM image.
M9 at the XL (2026-12-04): fitted to five sockets' holes, within 0.05 mm; on a stub's top too (stub j's rims, found
under the SEM, were both ~0.6 mm outside where the overview shows them, in opposite directions: the centre within
0.05 mm, no height shift). An edge on the overview shows ~0.6 mm inside the real one (the stub's bevel, the blur).

A plain NavCam image (2026.12.07.12): taken under the NavCam (navcam study), it shows the whole holder, its open
sockets as dark round holes. phnt finds the holes (a dark disk in a brighter ring, by FFT convolution), matches them
to the holder map's sockets from a first guess (the image's pixel size; its centre at the stage's reading under the
NavCam) and fits an affine (fractions -> stage mm), dropping matches off by more than 0.6 mm (or 3x the median). Done
when the image is taken (its side file then has the geometry) and, for older images, when a move first names one.
2026-12-07, the two carbon films on the 36-stub holder (912 px): 29 holes, rms 0.27 mm, the worst 0.62 mm (an affine
cannot follow the camera's distortion); a fit by hand on 31 sockets, rms 0.3 mm, was within 0.3-0.5 mm of it.
"""
from __future__ import annotations

import math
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
        # a plain NavCam image from before 2026.12.07.12: its sockets fitted now, kept in its side file
        try:
            g = socket_geometry(_load(f, stem, d), d.get("meta"), _sockets(),
                                size_px=(d.get("navcam") or {}).get("size_px"))
        except ValueError as e:
            raise ValueError(f"{f.name}/{stem} is a NavCam image whose holder sockets could not be fitted ({e}): pick "
                             "the point on the NavCam overview (navcam study with overview true) once it is "
                             "calibrated (navcam_offset), or on an SEM image") from None
        d["geometry"] = g
        store.write_json(side, d)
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
    return {"affine": m["affine"], "holder_type": t, "calibrated": m.get("when"), "residual_mm": m.get("residual_mm")}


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
        return a * fx + b * fy + c, d * fx + e * fy + f
    x0, y0 = geom["top_left_mm"]
    w, h = geom["extent_um"]
    return x0 + fx * w / 1000.0, y0 - fy * h / 1000.0


def describe(geom: dict) -> str:
    if geom.get("fitted") == "sockets":
        return (f"a NavCam image, mapped to the stage by the {geom.get('sockets_used')} socket holes found on it (rms "
                f"{geom.get('rms_mm')} mm, the worst {geom.get('residual_mm')} mm). To go to a point on it, give move "
                "{\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fractions of its width and height from its "
                "top-left (the stage moves under the SEM)")
    if "affine" in geom:
        return (f"a NavCam overview, mapped to the stage by the navcam_offset calibration of {geom.get('calibrated')} "
                f"(within {geom.get('residual_mm')} mm at the sockets"
                + "; an edge seen on it is ~0.6 mm inside the real one). To go to a point on it, give move "
                "{\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fractions of its width and height from its "
                "top-left (the stage moves under the SEM)")
    w, h = geom["extent_um"]
    return (f"{w:.1f} x {h:.1f} µm, top-left at stage ({geom['top_left_mm'][0]:.4f}, {geom['top_left_mm'][1]:.4f}) "
            "mm. To go to a point on it, give move {\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fx and fy "
            "the point's fractions of the image's width and height from its top-left, whatever size it is shown at")


# ---- a plain NavCam image's sockets (2026.12.07.12) ----------------------------------------------------------------

HOLE_D_MM = 3.0            # a socket's hole on the holder face as the NavCam shows it (2026-12-07: ~28 px at 0.109 mm)
NAVCAM_FIELD_MM = 99.6     # a plain NavCam image's width on the holder, when its meta gives no pixel size (2026-12-07)
MIN_SOCKETS = 6


def _disk_ring_diff(g, r: float):
    """Mean over the ring 1.4r-2.2r minus mean over the disk of radius r around each pixel, in one FFT convolution."""
    import numpy as np
    from scipy.signal import fftconvolve
    R = int(math.ceil(2.2 * r))
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    d = np.hypot(xx, yy)
    kd = (d <= r).astype(float)
    kr = ((d >= 1.4 * r) & (d <= 2.2 * r)).astype(float)
    k = kr / kr.sum() - kd / kd.sum()
    return fftconvolve(np.asarray(g, dtype=float), k, mode="same")


def find_holes(img, mm_per_px: float, hole_d_mm: float = HOLE_D_MM, max_n: int = 200) -> list:
    """Dark round holes about hole_d_mm across: [(x, y, score)] in pixels (sub-pixel), strongest first. The score is
    how much darker the disk is than the ring round it; the grooves and labels give weaker ones, which the socket
    match leaves out."""
    import numpy as np
    from scipy import ndimage
    g = np.asarray(img, float)
    if g.ndim == 3:
        g = g[..., :3].mean(axis=2)
    r = max(2.0, hole_d_mm / 2.0 / mm_per_px)
    score = _disk_ring_diff(g, r)
    flat = score.ravel()
    n_top = min(int(10 * r * r), flat.size)
    top = np.partition(flat, flat.size - n_top)[-n_top:]
    thr = max(8.0, 0.35 * float(np.median(top)))
    ys, xs = np.nonzero((score > thr) & (score == ndimage.maximum_filter(score, size=3)))
    taken, sep2 = [], (3.0 * r) ** 2
    for i in np.argsort(-score[ys, xs]):
        x, y = int(xs[i]), int(ys[i])
        if all((x - a) ** 2 + (y - b) ** 2 > sep2 for a, b, _ in taken):
            taken.append((x, y, float(score[y, x])))
            if len(taken) >= max_n:
                break
    out, k, (h, w) = [], int(math.ceil(r)), g.shape
    for x, y, s in taken:
        x0, x1, y0, y1 = max(0, x - k), min(w, x + k + 1), max(0, y - k), min(h, y + k + 1)
        sw = np.clip(score[y0:y1, x0:x1] - 0.5 * s, 0, None)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        t = float(sw.sum())
        out.append(((float((xx * sw).sum()) / t) if t else float(x), (float((yy * sw).sum()) / t) if t else float(y), s))
    return out


def fit_sockets(holes, sockets: dict, prior, min_n: int = MIN_SOCKETS) -> dict:
    """holes [(x, y, score)] in pixels, sockets {code: (X_mm, Y_mm)}, prior(x, y) -> (X_mm, Y_mm) a first guess. Each
    hole goes to the nearest socket (each socket to one hole), at 0.4 then 0.25 of the sockets' spacing from the
    guess, then within 1.2 and 0.8 mm of the fit; an affine (pixels -> mm) is fitted each time, matches off by more
    than 0.6 mm (or 3x the median) dropped. {"M": 3x2 ([x y 1] @ M = [X Y]), "matched": {code: (x, y)}, "rms_mm",
    "max_mm", "n"}; ValueError with fewer than min_n sockets matched."""
    import numpy as np
    P = np.array([(x, y) for x, y, _ in holes], float).reshape(-1, 2)
    codes = list(sockets)
    S = np.array([sockets[c] for c in codes], float)
    if len(S) < min_n or len(P) < min_n:
        raise ValueError(f"{len(P)} holes found, {len(S)} sockets in the holder map: {min_n} of each needed")
    dS = np.hypot(*(S[:, None, :] - S[None, :, :]).transpose(2, 0, 1))
    spacing = float(np.min(dS[dS > 0]))
    guess = np.array([prior(x, y) for x, y in P], float)
    A = np.c_[P, np.ones(len(P))]
    M = None
    for tol in (0.4 * spacing, 0.25 * spacing, 1.2, 0.8):
        cur = guess if M is None else A @ M
        d = np.hypot(*(cur[:, None, :] - S[None, :, :]).transpose(2, 0, 1))
        j = d.argmin(axis=1)
        dmin = d[np.arange(len(P)), j]
        pairs = {}
        for i in np.argsort(dmin):
            if dmin[i] <= tol and int(j[i]) not in pairs:
                pairs[int(j[i])] = int(i)
        if len(pairs) < min_n:
            raise ValueError(f"{len(pairs)} socket holes matched within {tol:.1f} mm of where they were expected, "
                             f"{min_n} needed (sockets covered by stubs or samples do not show)")
        si = list(pairs)
        hi = [pairs[k] for k in si]
        M, *_ = np.linalg.lstsq(A[hi], S[si], rcond=None)
        res = np.hypot(*(A[hi] @ M - S[si]).T)
        keep = res <= max(0.6, 3.0 * float(np.median(res)))
        if not keep.all() and int(keep.sum()) >= min_n:
            si = [s for s, k in zip(si, keep) if k]
            hi = [h for h, k in zip(hi, keep) if k]
            M, *_ = np.linalg.lstsq(A[hi], S[si], rcond=None)
            res = np.hypot(*(A[hi] @ M - S[si]).T)
    return {"M": M, "matched": {codes[s]: (float(P[h][0]), float(P[h][1])) for s, h in zip(si, hi)},
            "rms_mm": float(np.sqrt((res ** 2).mean())), "max_mm": float(res.max()), "n": len(si)}


def _sockets(prof=None) -> dict:
    from . import profile
    prof = prof or profile.load()
    h = profile.holder(prof) or {}
    s = {k: (float(v["x_mm"]), float(v["y_mm"])) for k, v in (h.get("sockets") or {}).items()}
    if not s:
        raise ValueError(f"no holder map for holder type {prof['instrument'].get('holder_type')} (holder set)")
    return s


def socket_geometry(img, meta: dict | None, sockets: dict, size_px=None) -> dict:
    """A plain NavCam image's geometry from its socket holes: {"affine" (fractions -> stage mm), "fitted": "sockets",
    "sockets_used", "rms_mm", "residual_mm" (the worst), "matched"}. The first guess: the pixel size from meta
    (pixel_m, of an image size_px wide; else NAVCAM_FIELD_MM across) and the image's centre at the stage's reading."""
    import numpy as np
    img = np.asarray(img)
    h, w = img.shape[:2]
    meta = meta or {}
    pm = (meta.get("pixel_m") or [None])[0]
    full_w = float((size_px or [w])[0] or w)
    mmpp = (float(pm) * 1e3 * full_w / w) if pm else NAVCAM_FIELD_MM / w
    st = meta.get("stage_m") or [0.0, 0.0]
    cx, cy = float(st[0]) * 1e3, float(st[1]) * 1e3
    holes = find_holes(img, mmpp)
    fit = fit_sockets(holes, sockets, lambda x, y: (cx + (x + 0.5 - w / 2.0) * mmpp, cy - (y + 0.5 - h / 2.0) * mmpp))
    M = fit["M"]
    # pixels -> fractions: x = fx w - 0.5, y = fy h - 0.5
    aff = [[float(M[0][k]) * w, float(M[1][k]) * h, float(M[2][k] - 0.5 * M[0][k] - 0.5 * M[1][k])] for k in (0, 1)]
    return {"affine": [[round(v, 6) for v in row] for row in aff], "fitted": "sockets", "sockets_used": fit["n"],
            "rms_mm": round(fit["rms_mm"], 3), "residual_mm": round(fit["max_mm"], 3),
            "matched": {k: [round((x + 0.5) / w, 5), round((y + 0.5) / h, 5)] for k, (x, y) in fit["matched"].items()}}


def _load(f: Path, stem: str, side: dict):
    """An image's pixels: its TIFF, else its PNG preview."""
    from . import render
    for ext, rd in (("tiff", render.read_tiff), ("png", render.read_png)):
        p = f / f"{stem}.{ext}"
        if p.exists():
            try:
                return rd(p.read_bytes())
            except Exception:  # noqa: BLE001 - try the other
                continue
    raise ValueError("neither its TIFF nor its PNG could be read")
