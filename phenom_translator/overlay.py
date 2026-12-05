"""overlay.py — EDS element maps in colour over the SEM image of the same field (phase 7, step 1; planned 2026-12-04).

The maps of an `eds_grid` are on its own image's frame (same request, same field, no stage move): spot (i, j) sits at
x = xs[i], y = ys[j] in fractions of the field WIDTH from the centre (+y down), the cells aw / nx by ah / ny wide.

  choose(maps, n)                     the elements that change most across the field (at most n): a matrix everywhere
                                      (carbon tape, the substrate) says little in colour
  compose(base, maps, ...)            the RGB picture: the grey image, each element's colour over it with an opacity
                                      following its map (mode "blend"), or each cell in its strongest element's colour
                                      (mode "dominant"); cells drawn as blocks (honest about the grid) or smoothed
  legend(img, info, title)            a strip under it: a swatch, the element and its range in counts, the grid

Colours: Okabe & Ito's set, readable with the common colour-vision deficiencies (Nicola chose it, 2026-12-04).
numpy and render.py only.
"""
from __future__ import annotations

import numpy as np

from . import render

PALETTE = [(0, 114, 178), (230, 159, 0), (0, 158, 115), (213, 94, 0), (86, 180, 233), (204, 121, 167),
           (240, 228, 66)]
PALETTE_NAMES = ["blue", "orange", "bluish green", "vermillion", "sky blue", "reddish purple", "yellow"]
OPACITY = 0.6
MAX_ELEMENTS = 4
DOMINANT_MIN = 0.15      # a cell whose strongest element is under this share of its range: left grey
MIN_SHARE = 0.01         # an element chosen by itself only if its summed counts reach this share of the strongest's


def choose(maps: dict, n: int = MAX_ELEMENTS, given=None) -> list:
    """The elements to colour: those given (that have a map), else the n whose maps change most across the field:
    (high - median) / high, the 98th percentile for high, ties by the summed counts. On the fake XL first tried by
    summed counts: carbon, oxygen and silicon of the tape everywhere won over the particles' iron and nickel. Only
    elements whose summed counts
    reach MIN_SHARE of the strongest's: at the XL (O1, stub j, 2026-12-04) Pb and Cr at 0.2 % of the W crystals'
    counts, scattered by the fit on the W points, came first by their change and muddied the W."""
    if given:
        return [el for el in given if el in maps][:len(PALETTE)]
    tot = {el: float(np.nansum(np.clip(np.asarray(m, float), 0, None))) for el, m in maps.items()}
    top = max(tot.values()) if tot else 0.0
    score = {}
    for el, m in maps.items():
        m = np.clip(np.asarray(m, float), 0, None)
        hi, med = float(np.nanpercentile(m, 98)), float(np.nanmedian(m))
        if hi > 0 and tot[el] >= MIN_SHARE * top:
            score[el] = ((hi - med) / hi, tot[el])
    return [el for el, _ in sorted(score.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))][:n]


def _range(m) -> tuple[float, float]:
    m = np.asarray(m, float)
    lo, hi = (float(v) for v in np.nanpercentile(m, [2, 98]))
    if hi <= lo:
        lo, hi = float(np.nanmin(m)), float(np.nanmax(m))
    return lo, hi


def _cells(shape_hw, xs, ys, aw, ah):
    """For each pixel of an image of shape_hw: its cell (i, j) of the grid, -1 outside."""
    h, w = shape_hw
    nx, ny = len(xs), len(ys)
    fx = (np.arange(w) + 0.5) / w - 0.5
    fy = (np.arange(h) + 0.5 - h / 2.0) / w
    i = np.floor((fx + aw / 2.0) / (aw / nx)).astype(int)
    j = np.floor((fy + ah / 2.0) / (ah / ny)).astype(int)
    i[(i < 0) | (i >= nx)] = -1
    j[(j < 0) | (j >= ny)] = -1
    return i, j, fx, fy


def _smooth(v, xs, ys, fx, fy):
    """The map's values at each pixel by bilinear interpolation between the spots (edges held)."""
    gx = np.interp(fx, xs, np.arange(len(xs)))
    gy = np.interp(fy, ys, np.arange(len(ys)))
    x0 = np.clip(np.floor(gx).astype(int), 0, len(xs) - 1)
    y0 = np.clip(np.floor(gy).astype(int), 0, len(ys) - 1)
    x1, y1 = np.clip(x0 + 1, 0, len(xs) - 1), np.clip(y0 + 1, 0, len(ys) - 1)
    tx, ty = (gx - x0)[None, :], (gy - y0)[:, None]
    return ((v[y0][:, x0] * (1 - tx) + v[y0][:, x1] * tx) * (1 - ty)
            + (v[y1][:, x0] * (1 - tx) + v[y1][:, x1] * tx) * ty)


def compose(base, maps: dict, xs, ys, aw, ah, elements=None, mode: str = "blend", opacity: float = OPACITY,
            smooth: bool = False, colors=None, max_px: int = 1024):
    """(rgb uint8, info). base: the grid's SEM image (any dtype); maps: {element: (ny, nx) net counts}."""
    g = render.to_u8(render.preview(base, max_px))
    if g.ndim == 3:
        g = g[..., :3].mean(axis=-1).astype(np.uint8)
    h, w = g.shape
    out = np.stack([g] * 3, axis=-1).astype(float)
    names = choose(maps, given=elements) if elements else choose(maps)
    cols = {el: tuple(colors[k]) if colors and k < len(colors) else PALETTE[k % len(PALETTE)]
            for k, el in enumerate(names)}
    i, j, fx, fy = _cells((h, w), xs, ys, aw, ah)
    inside = (j[:, None] >= 0) & (i[None, :] >= 0)
    ranges, norm = {}, {}
    for el in names:
        lo, hi = _range(maps[el])
        ranges[el] = [round(lo, 1), round(hi, 1)]
        v = np.clip((np.asarray(maps[el], float) - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
        if smooth:
            pix = _smooth(v, list(xs), list(ys), fx, fy)
        else:
            pix = v[np.clip(j, 0, None)][:, np.clip(i, 0, None)]
        norm[el] = np.where(inside, pix, 0.0)
    if names and mode == "dominant":
        stack = np.stack([norm[el] for el in names])
        k = stack.argmax(axis=0)
        top = stack.max(axis=0)
        a = np.where(top >= DOMINANT_MIN, opacity, 0.0)[..., None]
        col = np.asarray([cols[el] for el in names], float)[k]
        out = out * (1 - a) + col * a
    elif names:
        # the colours mixed by their weights, the opacity from the strongest: the same whatever the order (layered
        # one over the other, the last elements hid the first)
        a = np.stack([opacity * norm[el] for el in names])
        tot = a.sum(axis=0)
        mix = np.tensordot(a, np.asarray([cols[el] for el in names], float), axes=(0, 0)) / np.maximum(tot, 1e-9)[..., None]
        alpha = np.minimum(opacity, tot)[..., None]
        out = out * (1 - alpha) + mix * alpha
    info = {"elements": names, "colors": {el: list(cols[el]) for el in names}, "ranges_counts": ranges,
            "mode": mode, "opacity": opacity, "cells": "smoothed (interpolated)" if smooth else "blocks",
            "grid": [len(xs), len(ys)], "area": [round(aw, 4), round(ah, 4)], "image_px": [w, h]}
    return np.clip(out, 0, 255).astype(np.uint8), info


def layers(maps: dict, info: dict, xs, ys, aw, ah, image_hw) -> dict:
    """What the 3D page needs to colour the same elements (relief.page's layers): each map scaled to the range the
    picture used (0-1), the colours, and where the grid lies on the image (u0, v0, u1, v1 in its width and height)."""
    h, w = image_hw
    r = h / w
    rect = [0.5 - aw / 2.0, 0.5 - (ah / 2.0) / r, 0.5 + aw / 2.0, 0.5 + (ah / 2.0) / r]
    m01 = []
    for el in info["elements"]:
        lo, hi = info["ranges_counts"][el]
        m01.append(np.clip((np.asarray(maps[el], float) - lo) / (hi - lo if hi > lo else 1.0), 0, 1))
    return {"names": list(info["elements"]), "colors": [info["colors"][el] for el in info["elements"]],
            "maps01": m01, "rect": [round(v, 6) for v in rect], "opacity": info["opacity"],
            "cells": "blocks" if info["cells"] == "blocks" else "smooth",
            "ranges": {el: f"{info['ranges_counts'][el][0]:g}-{info['ranges_counts'][el][1]:g}"
                       for el in info["elements"]}}


def legend(img, info: dict, title: str = "", cell_um=None) -> np.ndarray:
    """The picture with a white strip under it: the title, then a swatch, the element and its range per element."""
    h, w = img.shape[:2]
    sc = 2 if w >= 900 else 1
    line = 12 * sc
    names = info["elements"]
    per_row = max(1, min(len(names), w // (150 * sc))) if names else 1
    rows = -(-len(names) // per_row) if names else 0
    strip = np.full((line * (rows + 2) + 8 * sc, w, 3), 255, np.uint8)
    grid = f"{info['grid'][0]} x {info['grid'][1]} points" + (f", cell {cell_um:.3g} µm" if cell_um else "")
    head = (title + "  " if title else "") + f"{info['mode']}, {info['cells']}, {grid}"
    render.text(strip, 6 * sc, 4 * sc, head[: max(10, w // (6 * sc) - 2)], (40, 40, 40), sc)
    for k, el in enumerate(names):
        r, c = divmod(k, per_row)
        x0, y0 = 6 * sc + c * (w // per_row), 4 * sc + line * (r + 1)
        strip[y0:y0 + 7 * sc, x0:x0 + 10 * sc] = info["colors"][el]
        lo, hi = info["ranges_counts"][el]
        render.text(strip, x0 + 14 * sc, y0, f"{el} {lo:g}-{hi:g} counts", (20, 20, 20), sc)
    note = "net counts at each point (no quantification)"
    render.text(strip, 6 * sc, 4 * sc + line * (rows + 1), note, (110, 110, 110), sc)
    return np.concatenate([img, strip], axis=0)
