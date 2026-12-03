"""images.py — where an image lies on the stage, so that a point picked on it can be gone to.

A study's side file (<name>.json) carries `geometry`: the stage position (mm, the stage's own frame) of the
image's top-left corner and its extent (µm); image x is stage +x, image y down is stage -y. A point on an image is
given as fractions of its width and height from the top-left: the same on the PNG, the TIFF, a full-resolution
mosaic or a copy of any size (2026-12-03: positions read in pixels off a smaller copy of a mosaic missed the penny's
date by 1.2 mm).

  geometry(request, name)     {top_left_mm, extent_um}; ValueError when the image or its geometry is not there
  point_mm(geom, at)          the stage position (mm) of fractions at = [fx, fy]
  describe(geom)              one line for a person or a chat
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
    if not g:
        raise ValueError(f"{f.name}/{stem} has no stage geometry (images from 2026.12.03.5 on have it)")
    return g


def point_mm(geom: dict, at) -> tuple[float, float]:
    fx, fy = float(at[0]), float(at[1])
    x0, y0 = geom["top_left_mm"]
    w, h = geom["extent_um"]
    return x0 + fx * w / 1000.0, y0 - fy * h / 1000.0


def describe(geom: dict) -> str:
    w, h = geom["extent_um"]
    return (f"{w:.1f} x {h:.1f} µm, top-left at stage ({geom['top_left_mm'][0]:.4f}, {geom['top_left_mm'][1]:.4f}) "
            "mm. To go to a point on it, give move {\"image\": \"<request>/<name>\", \"at\": [fx, fy]}: fx and fy "
            "the point's fractions of the image's width and height from its top-left, whatever size it is shown at")
