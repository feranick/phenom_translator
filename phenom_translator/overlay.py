"""overlay.py — EDS element maps in colour over the SEM image of the same field (phase 7, step 1; planned 2026-12-04).

The maps of an `eds_grid` are on its own image's frame (same request, same field, no stage move): spot (i, j) sits at
x = xs[i], y = ys[j] in fractions of the field WIDTH from the centre (+y down), the cells aw / nx by ah / ny wide.

  choose(maps, n)                     the elements that change most across the field (at most n): a matrix everywhere
                                      (carbon tape, the substrate) says little in colour
  compose(base, maps, ...)            the RGB picture: the grey image, each element's colour over it with an opacity
                                      following its map (mode "blend"), or each cell in its strongest element's colour
                                      (mode "dominant"); cells drawn as blocks (honest about the grid) or smoothed
  legend(img, info, title)            a strip under it: a swatch, the element and its range in counts, the grid
  write(folder, prefix, ...)          the files: <prefix>_overlay.png (blend), _overlay_dominant.png, _overlay_<El>.png,
                                      _overlay.json and the 3D page _3d.html (relief.page with the elements as layers)
  montage_index, compose_index,       step 5: a montage's grids, a grid per tile, placed where the tiles were stitched
  write_montage
  again(folder, study, ...)           step 4: the same from a run's saved files, other choices, no instrument (written
                                      beside the run's own as <study>_r<N>_...; the run's files are kept)

Colours: Okabe & Ito's set, readable with the common colour-vision deficiencies (Nicola chose it, 2026-12-04).
numpy and render.py; write and again also relief.py and the run's files.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from . import render

PALETTE = [(0, 114, 178), (230, 159, 0), (0, 158, 115), (213, 94, 0), (86, 180, 233), (204, 121, 167),
           (240, 228, 66)]
PALETTE_NAMES = ["blue", "orange", "bluish green", "vermillion", "sky blue", "reddish purple", "yellow"]
# plain names a person may use besides the set (not chosen for colour-vision deficiencies: their choice)
NAMED = {"red": (228, 26, 28), "green": (44, 160, 44), "cyan": (23, 190, 207), "magenta": (214, 43, 214),
         "purple": (123, 63, 176), "pink": (247, 129, 191), "brown": (140, 86, 75), "grey": (153, 153, 153),
         "gray": (153, 153, 153), "white": (255, 255, 255), "black": (0, 0, 0)}
_OI = dict(zip(PALETTE_NAMES, PALETTE))
# each element its own colour in every picture of every run (Nicola, 2026-12-05: W was orange in one run, blue in
# the next, by the order the picture chose its elements); the set's seven colours, a few after the CPK convention (O
# vermillion, N blue, S yellow, Cl green, P orange); elements often found together kept apart (C, O, W; Al, Si, O;
# Fe, Cr, Ni; Cu, Zn; Na, Cl). Two chosen elements with the same colour: the later takes the first one free.
DEFAULT_COLORS = {el: _OI[c] for el, c in {
    "C": "yellow", "N": "blue", "O": "vermillion", "F": "reddish purple", "Na": "reddish purple",
    "Mg": "bluish green", "Al": "blue", "Si": "sky blue", "P": "orange", "S": "yellow", "Cl": "bluish green",
    "K": "reddish purple", "Ca": "bluish green", "Ti": "blue", "Cr": "bluish green", "Mn": "reddish purple",
    "Fe": "orange", "Co": "blue", "Ni": "bluish green", "Cu": "orange", "Zn": "sky blue", "Ag": "sky blue",
    "Sn": "reddish purple", "Au": "yellow", "W": "blue", "Pt": "sky blue", "Pb": "reddish purple"}.items()}
COLORS_FILE = "element_colors.json"
OPACITY = 0.6
MAX_ELEMENTS = 4
DOMINANT_MIN = 0.15      # a cell whose strongest element is under this share of its range: left grey
MIN_SHARE = 0.03         # an element chosen by itself only if its summed counts reach this share of the strongest's
LOCAL_SHARE = 0.10       # ... or, where it is (its 98th percentile), this share of the strongest's 98th percentile


def choose(maps: dict, n: int = MAX_ELEMENTS, given=None) -> list:
    """The elements to colour: those given (that have a map), else the n whose maps change most across the field:
    (high - median) / high, the 98th percentile for high, ties by the summed counts. On the fake XL first tried by
    summed counts: carbon, oxygen and silicon of the tape everywhere won over the particles' iron and nickel. Only
    elements whose summed counts
    reach MIN_SHARE of the strongest's: at the XL (O1, stub j, 2026-12-04) Pb and Cr at 0.2 % of the W crystals'
    counts, scattered by the fit on the W points, came first by their change and muddied the W; (O6, 2026-12-05) Ca
    at ~1 %, each map scaled to its own range, won the dominant picture's cells on the crystals' edges. 3 % since
    2026.12.05.6; a weaker element is drawn when asked for by name (phnt overlay --elements). Or, where it is, strong:
    its 98th percentile LOCAL_SHARE of the strongest element's (2026-12-07: a MoS2 flake on Si, Mo and S ~1 % of
    the field's summed counts, 13 and 18 % of Si where they were, were left out of both maps)."""
    if given:
        return [el for el in given if el in maps][:len(PALETTE)]
    stats = {}
    top = 0.0
    top98 = 0.0
    for el, m in maps.items():
        a = np.clip(np.asarray(m, float), 0, None)
        t = float(np.nansum(a))
        med, hi = (float(v) for v in np.nanpercentile(a, [50, 98]))
        stats[el] = (t, med, hi)
        if t > top:
            top = t
        if hi > top98:
            top98 = hi
    score = {}
    for el, (t, med, hi) in stats.items():
        if hi > 0 and (t >= MIN_SHARE * top or hi >= LOCAL_SHARE * top98):
            score[el] = ((hi - med) / hi, t)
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
    yy, xx = np.meshgrid(gy, gx, indexing="ij")
    return ndimage.map_coordinates(np.asarray(v, dtype=float), [yy, xx], order=1, mode="nearest")


def _base_u8(base, max_px: int) -> np.ndarray:
    g = render.to_u8(render.preview(base, max_px))
    if g.ndim == 3:
        g = g[..., :3].mean(axis=-1).astype(np.uint8)
    return g


def _paint_lut(g_f32: np.ndarray, pidx: np.ndarray, norm_pts: dict, names, cols: dict,
               mode: str, opacity: float) -> np.ndarray:
    """Compose element colours in point space (one LUT row per point, index 0 = outside) and map onto float32 grey."""
    if not names:
        u8 = np.clip(g_f32, 0, 255).astype(np.uint8)
        return np.stack([u8, u8, u8], axis=-1)
    n_pts = next(iter(norm_pts.values())).size
    keep = np.ones(n_pts + 1, dtype=np.float64)
    tint = np.zeros((n_pts + 1, 3), dtype=np.float64)
    col_arr = np.asarray([cols[el] for el in names], dtype=np.float64)
    if mode == "dominant":
        stack = np.stack([norm_pts[el] for el in names])
        k = stack.argmax(axis=0)
        top = stack.max(axis=0)
        alpha = np.where(top >= DOMINANT_MIN, opacity, 0.0)
        keep[1:] = 1.0 - alpha
        tint[1:] = col_arr[k] * alpha[:, None]
    elif len(names) == 1:
        alpha = np.minimum(opacity, opacity * norm_pts[names[0]])
        keep[1:] = 1.0 - alpha
        tint[1:] = alpha[:, None] * col_arr[0]
    else:
        # the colours mixed by their weights, the opacity from the strongest: the same whatever the order (layered
        # one over the other, the last elements hid the first)
        a = np.stack([opacity * norm_pts[el] for el in names])
        tot = a.sum(axis=0)
        mix = np.dot(a.T, col_arr) / np.maximum(tot, 1e-9)[:, None]
        alpha = np.minimum(opacity, tot)
        keep[1:] = 1.0 - alpha
        tint[1:] = mix * alpha[:, None]
    keep32 = keep.astype(np.float32)
    tint32 = tint.astype(np.float32)
    g_kept = g_f32 * keep32[pidx]
    out = tint32[pidx]
    out += g_kept[..., None]
    np.clip(out, 0, 255, out=out)
    return out.astype(np.uint8)


def _paint_smooth(g_f32: np.ndarray, norm: dict, names, cols: dict, mode: str, opacity: float) -> np.ndarray:
    """Pixel-space float32 composition for smoothed (interpolated) grids."""
    if not names:
        u8 = np.clip(g_f32, 0, 255).astype(np.uint8)
        return np.stack([u8, u8, u8], axis=-1)
    op = np.float32(opacity)
    if mode == "dominant":
        stack = np.stack([norm[el] for el in names])
        k = stack.argmax(axis=0)
        top = stack.max(axis=0)
        a = np.where(top >= DOMINANT_MIN, op, np.float32(0.0))
        col = np.asarray([cols[el] for el in names], dtype=np.float32)[k]
        out = col * a[..., None]
        out += (g_f32 * (np.float32(1.0) - a))[..., None]
    elif len(names) == 1:
        alpha = np.minimum(op, op * norm[names[0]])
        col0 = np.asarray(cols[names[0]], dtype=np.float32)
        out = alpha[..., None] * col0
        out += (g_f32 * (np.float32(1.0) - alpha))[..., None]
    else:
        a = np.stack([op * norm[el] for el in names])
        tot = a.sum(axis=0)
        col_arr = np.asarray([cols[el] for el in names], dtype=np.float32)
        out = np.tensordot(a, col_arr, axes=(0, 0))
        out /= np.maximum(tot, np.float32(1e-9))[..., None]
        alpha = np.minimum(op, tot)
        out *= alpha[..., None]
        out += (g_f32 * (np.float32(1.0) - alpha))[..., None]
    np.clip(out, 0, 255, out=out)
    return out.astype(np.uint8)


def _render_prep(prep: dict, names, cols: dict, mode: str, opacity: float) -> np.ndarray:
    if prep["smooth"]:
        return _paint_smooth(prep["g_f32"], prep["norm"], names, cols, mode, opacity)
    return _paint_lut(prep["g_f32"], prep["pidx"], prep["norm"], names, cols, mode, opacity)


def _prepare_grid(base, maps: dict, xs, ys, aw, ah, names, smooth: bool, max_px: int) -> dict:
    g_u8 = _base_u8(base, max_px)
    h, w = g_u8.shape
    g_f32 = g_u8.astype(np.float32)
    i, j, fx, fy = _cells((h, w), xs, ys, aw, ah)
    inside = (j[:, None] >= 0) & (i[None, :] >= 0)
    xs_l, ys_l = (list(xs), list(ys)) if smooth else (None, None)
    pidx = None if smooth else np.where(inside, j[:, None] * len(xs) + i[None, :] + 1, 0).astype(np.int32)
    ranges, norm = {}, {}
    for el in names:
        lo, hi = _range(maps[el])
        ranges[el] = [round(lo, 1), round(hi, 1)]
        v = np.clip((np.asarray(maps[el], float) - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
        if smooth:
            norm[el] = np.where(inside, _smooth(v, xs_l, ys_l, fx, fy), 0.0).astype(np.float32)
        else:
            norm[el] = v.reshape(-1)
    return {"g_u8": g_u8, "g_f32": g_f32, "pidx": pidx, "norm": norm, "smooth": smooth,
            "ranges": ranges, "h": h, "w": w}


def compose(base, maps: dict, xs, ys, aw, ah, elements=None, mode: str = "blend", opacity: float = OPACITY,
            smooth: bool = False, colors=None, max_px: int = 1024):
    """(rgb uint8, info). base: the grid's SEM image (any dtype); maps: {element: (ny, nx) net counts}."""
    names = choose(maps, given=elements) if elements else choose(maps)
    prep = _prepare_grid(base, maps, xs, ys, aw, ah, names, smooth, max_px)
    cols = {el: tuple(colors[k]) if colors and k < len(colors) else PALETTE[k % len(PALETTE)]
            for k, el in enumerate(names)}
    img = _render_prep(prep, names, cols, mode, opacity)
    info = {"elements": names, "colors": {el: list(cols[el]) for el in names}, "ranges_counts": prep["ranges"],
            "mode": mode, "opacity": opacity, "cells": "smoothed (interpolated)" if smooth else "blocks",
            "grid": [len(xs), len(ys)], "area": [round(aw, 4), round(ah, 4)], "image_px": [prep["w"], prep["h"]]}
    return img, info


def point_values(maps: dict, quant: dict | None) -> dict | None:
    """What the 3D page needs for its units (2026.12.07.6: counts, % of each colour range, counts per second, an
    approximate weight and atomic %): each point's net counts for every element mapped (flat, the grid row by row or
    the montage's point order), and per element its family, sensitivity and atomic weight; the live time a point."""
    if not quant or not maps:
        return None
    from . import eds
    kv = float(quant.get("kv") or 15.0)
    fams = quant.get("families") or {}
    eff = light_eff(kv)
    out = {"kv": kv, "live_s": float(quant.get("live_s") or 0.0) or None, "elements": {}}
    for el, m in maps.items():
        fam = fams.get(el) or eds.main_family(el, kv)
        out["elements"][el] = {"family": fam, "sens": eds.sensitivity(el, fam, kv) * eff.get(el, 1.0),
                               "A": eds.ATOMIC_WEIGHT.get(el),
                               "v": [round(float(v), 1) for v in np.asarray(m, float).reshape(-1)]}
    # the absorption in the sample (2026.12.07.11), for the page to iterate as eds.approx_composition does: per
    # element, sigma (Lenard), 1.2 A / Z^2, and its family's lines (weight as the detector sees them, mu/rho in each
    # element mapped)
    ab = {el: absorption_terms(el, d["family"], kv, list(maps)) for el, d in out["elements"].items()}
    if all(ab.values()):
        for el, a in ab.items():
            out["elements"][el]["ab"] = a
        out["csc"] = round(1.0 / math.sin(math.radians(eds.TAKEOFF_DEG)), 6)
    if eff:
        out["efficiency"] = eff
    return out


def light_eff(kv: float) -> dict:
    """The light_elements calibration's factors at this kV ({el: factor}), where this machine keeps one."""
    try:
        from . import store
        c = (store.read("eds_light.json") or {}).get(f"{float(kv):.1f}") or {}
        return {el: float(d["factor"]) for el, d in c.items() if isinstance(d, dict) and d.get("factor")}
    except Exception:  # noqa: BLE001
        return {}


def absorption_terms(el: str, fam: str, kv: float, absorbers) -> dict | None:
    """What eds.absorption needs for el's family, for a page to compute it: {"sigma", "hA", "lines": [[w, {absorber:
    mu/rho}]]} (w normalised); None when the family is not excited or an absorber is not in the table."""
    from . import eds
    d = eds.lines_for(el).get(fam)
    if not d or el not in eds.ATOMIC_WEIGHT:
        return None
    ec = d["edge_ev"] / 1000.0
    if kv <= ec:
        return None
    lines, tot = [], 0.0
    for _, le, w in d["lines"]:
        mus = {ab: eds.mac(ab, le / 1000.0) for ab in absorbers}
        if any(v is None for v in mus.values()):
            return None
        wd = w * float(eds.detector_eff(le / 1000.0))
        tot += wd
        lines.append([wd, {ab: round(v, 2) for ab, v in mus.items()}])
    for ln in lines:
        ln[0] = round(ln[0] / tot, 6)
    return {"sigma": round(4.5e5 / (kv ** 1.65 - ec ** 1.65), 2),
            "hA": round(1.2 * eds.ATOMIC_WEIGHT[el] / eds.Z[el] ** 2, 6), "lines": lines}


def layers(maps: dict, info: dict, xs, ys, aw, ah, image_hw, quant: dict | None = None) -> dict:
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
                       for el in info["elements"]},
            "ranges_num": {el: list(info["ranges_counts"][el]) for el in info["elements"]},
            "points": point_values(maps, quant)}


def legend(img, info: dict, title: str = "", cell_um=None, note: str | None = None) -> np.ndarray:
    """The picture with a white strip under it: the title, then a swatch, the element and its range per element."""
    h, w = img.shape[:2]
    sc = 2 if w >= 900 else 1
    line = 12 * sc
    names = info["elements"]
    per_row = max(1, min(len(names), w // (150 * sc))) if names else 1
    rows = -(-len(names) // per_row) if names else 0
    strip = np.full((line * (rows + 2) + 8 * sc, w, 3), 255, np.uint8)
    grid = (info.get("grid_text") or f"{info['grid'][0]} x {info['grid'][1]} points") + \
        (f", cell {cell_um:.3g} µm" if cell_um else "")
    head = (title + "  " if title else "") + f"{info['mode']}, {info['cells']}, {grid}"
    for k, el in enumerate(names):
        r, c = divmod(k, per_row)
        x0, y0 = 6 * sc + c * (w // per_row), 4 * sc + line * (r + 1)
        strip[y0:y0 + 7 * sc, x0:x0 + 10 * sc] = info["colors"][el]
    note = note or "net counts at each point (no quantification)"
    with render.canvas(strip) as cv:
        cv.text(6 * sc, 4 * sc, head[: max(10, w // (6 * sc) - 2)], (40, 40, 40), sc)
        for k, el in enumerate(names):
            r, c = divmod(k, per_row)
            x0, y0 = 6 * sc + c * (w // per_row), 4 * sc + line * (r + 1)
            lo, hi = info["ranges_counts"][el]
            cv.text(x0 + 14 * sc, y0, f"{el} {lo:g}-{hi:g} counts", (20, 20, 20), sc)
        cv.text(6 * sc, 4 * sc + line * (rows + 1), note, (110, 110, 110), sc)
    return np.concatenate([img, strip], axis=0)


def colour(c) -> tuple:
    """A colour given as [r, g, b] (0-255), "#rrggbb", one of PALETTE_NAMES or of NAMED."""
    if isinstance(c, str):
        t = c.strip().lower()
        if t in PALETTE_NAMES:
            return PALETTE[PALETTE_NAMES.index(t)]
        if t in NAMED:
            return NAMED[t]
        if len(t) == 7 and t[0] == "#":
            try:
                return tuple(int(t[k:k + 2], 16) for k in (1, 3, 5))
            except ValueError:
                pass
    elif isinstance(c, (list, tuple)) and len(c) == 3 and all(isinstance(v, (int, float)) and 0 <= v <= 255 for v in c):
        return tuple(int(round(v)) for v in c)
    raise ValueError(f"colour {c!r}: [r, g, b] (0-255), '#rrggbb', an Okabe-Ito name (" + ", ".join(PALETTE_NAMES)
                     + ") or " + ", ".join(k for k in NAMED if k != "gray"))


def colors_path():
    """The person's own element colours: element_colors.json in their runs folder (PHNT_OUT; on a facility PC each
    account's own)."""
    from . import config
    return config.out_dir() / COLORS_FILE


def element_colors() -> dict:
    """{element: (r, g, b)}: DEFAULT_COLORS with the person's own on top."""
    from . import store
    own = store.read_json(colors_path()).get("colors") or {}
    out = dict(DEFAULT_COLORS)
    for el, c in own.items():
        try:
            out[el] = colour(c)
        except ValueError:
            continue                    # a hand-edited value that is not a colour: the default stays
    return out


def _element(el: str) -> str:
    from . import eds
    e = str(el).strip()
    e = e[:1].upper() + e[1:].lower()
    if e not in eds.Z:
        raise ValueError(f"{el!r} is not an element symbol phnt knows (e.g. O, Fe, W)")
    return e


def set_colors(changes: dict | None = None, reset=None) -> dict:
    """The person's element colours changed: changes {element: colour}, reset [elements] back to the default (or
    "all"). Returns the table: {element: {"color": "#rrggbb", "own": bool}} for the defaults and the person's."""
    from . import store
    p = colors_path()
    own = dict(store.read_json(p).get("colors") or {})
    if reset:
        if reset == "all" or reset == ["all"]:
            own = {}
        else:
            for el in reset:
                own.pop(_element(el), None)
    for el, c in (changes or {}).items():
        rgb = colour(c)
        own[_element(el)] = "#%02x%02x%02x" % rgb
    if changes or reset:
        store.write_json(p, {"colors": own, "note": "element colours for phnt's overlays (phnt colors; the "
                                                     "overlay pictures and 3D pages); the rest from phnt's defaults"})
    table = element_colors()
    return {"ok": True, "file": str(p), "colors": {el: {"color": "#%02x%02x%02x" % table[el], "own": el in own}
                                                   for el in sorted(table, key=lambda e: (e not in own, e))},
            "names": PALETTE_NAMES + [k for k in NAMED if k != "gray"],
            "note": "each element keeps its colour in every picture; two shown at once with the same colour: the "
                    "later takes the first free one of the set"}


def assign(names, given=None, keep=None) -> list:
    """Each element's colour: the one given, else its own (keep: element_colors(), the defaults with the person's
    own), else the first of PALETTE not yet used. At the XL (O4, 2026-12-05) W given vermillion and O, by its place,
    took orange: two neighbours of the set side by side, where O had been bluish green in every picture of the run."""
    cols, used = {}, set()
    for el in names:
        if given and el in given:
            cols[el] = colour(given[el])
            used.add(cols[el])
    for el in names:
        if el not in cols and keep and el in keep and tuple(keep[el]) not in used:
            cols[el] = tuple(keep[el])
            used.add(cols[el])
    free = [c for c in PALETTE if c not in used]
    for el in names:
        if el not in cols:
            cols[el] = free.pop(0) if free else PALETTE[len(cols) % len(PALETTE)]
            used.add(cols[el])
    return [cols[el] for el in names]


def _write_set(folder, prefix: str, title: str, prep: dict, names, col_map: dict, opacity: float,
               extra_info: dict, scale_um, cell_um, files: dict) -> dict:
    """Write the standard overlay PNG suite (blend, dominant, per-element) and JSON from a prepared overlay."""
    from . import store

    def one(tag, els, mode="blend"):
        sub_cols = {el: col_map[el] for el in els}
        img = _render_prep(prep, els, sub_cols, mode, opacity)
        info = {"elements": list(els), "colors": {el: list(col_map[el]) for el in els},
                "ranges_counts": {el: prep["ranges"][el] for el in els}, "mode": mode, "opacity": opacity,
                **extra_info, "image_px": [prep["w"], prep["h"]]}
        if scale_um:
            img = render.scale_bar(img, scale_um / img.shape[1])
        render.png(folder / f"{prefix}_{tag}.png", legend(img, info, title, cell_um))
        return info

    info = one("overlay", names)
    files["overlay"] = f"{prefix}_overlay.png"
    one("overlay_dominant", info["elements"], "dominant")
    files["overlay_dominant"] = f"{prefix}_overlay_dominant.png"
    for el in info["elements"]:
        one(f"overlay_{el}", [el])                                # its colour in the others too (O1)
    files["overlay_elements"] = [f"{prefix}_overlay_{el}.png" for el in info["elements"]]
    store.write_json(folder / f"{prefix}_overlay.json", {"study": title, **info, "cell_um": cell_um,
                                                         "palette": "Okabe-Ito"})
    files["overlay_json"] = f"{prefix}_overlay.json"
    return info


def write(folder, prefix: str, title: str, arr, maps: dict, xs, ys, aw, ah, hfw_um=None, files=None, topo=None,
          elements=None, colors=None, opacity: float = OPACITY, smooth: bool = False, log=None,
          keep=None, quant: dict | None = None) -> dict | None:
    """The overlay pictures, their JSON and the 3D page in folder, named <prefix>_...; files gets their names.
    colors: {element: colour} for any of the elements; keep: {element: colour} the run gave them (assign). Returns the summary (elements, colours, ranges, cells), or None
    when no map has counts."""
    from pathlib import Path
    folder = Path(folder)
    files = {} if files is None else files
    if not maps or not any(np.nansum(m) > 0 for m in maps.values()):
        return None
    cell_um = hfw_um * aw / len(xs) if hfw_um else None
    names = choose(maps, given=elements) if elements else choose(maps)
    cols = assign(names, colors, element_colors() if keep is None else keep)
    prep = _prepare_grid(arr, maps, xs, ys, aw, ah, names, smooth, 1024)
    col_map = {el: tuple(cols[k]) if cols and k < len(cols) else PALETTE[k % len(PALETTE)]
               for k, el in enumerate(names)}
    extra = {"cells": "smoothed (interpolated)" if smooth else "blocks",
             "grid": [len(xs), len(ys)], "area": [round(aw, 4), round(ah, 4)]}
    info = _write_set(folder, prefix, title, prep, names, col_map, opacity, extra, hfw_um, cell_um, files)
    # the 3D page (phase 7 step 2): heights from the image's brightness (a picture, not a measurement) or the
    # field's topography; the same elements as layers to turn on and off
    try:
        from . import relief
        arr_a = np.asarray(arr)
        shape_hw = arr_a.shape[:2]
        ext = [hfw_um or float(shape_hw[1]), (hfw_um or float(shape_hw[1])) * shape_hw[0] / shape_hw[1]]
        src = "topography" if topo and topo.get("z") is not None else "brightness"
        z = topo["z"] if src == "topography" else relief.from_brightness(arr_a)
        lay = layers(maps, info, xs, ys, aw, ah, shape_hw, quant=quant)
        note = ("Colours: EDS per point (" + ", ".join(info["elements"]) + "): net counts, % of each colour range, "
                "counts per second, or an approximate weight % (no matrix correction)."
                + (" " + topo["one_direction"][0].upper() + topo["one_direction"][1:] + "."
                   if src == "topography" and topo.get("one_direction") else ""))
        # the image itself (2026.12.22.10): relief.page makes its stretched texture from it, as before 2026.12.22.9
        # (prep's g_u8 is the overlay's unstretched base, and an 8-bit image went to the page unstretched)
        html = relief.page(arr_a, z, ext, title, src, note=note, layers=lay)
        (folder / f"{prefix}_3d.html").write_text(html, encoding="utf-8")
        files["html"] = f"{prefix}_3d.html"
    except Exception as ex:  # noqa: BLE001 - the pictures stand without the page
        if log:
            log(f"3D page: {type(ex).__name__}: {ex}")
    return {k: info[k] for k in ("elements", "colors", "ranges_counts", "cells")}


def _read_image(p):
    """An image file as a grey array: PNG with Pillow, TIFF with tifffile (render.read_png / read_tiff), whatever
    their compression."""
    data = p.read_bytes()
    a = render.read_png(data) if p.suffix.lower() == ".png" else render.read_tiff(data)
    return a if a.ndim == 2 else a[..., :3].mean(axis=-1)


def _base_image(folder, files: dict):
    """The grid's image: its TIFF (full size) where it can be read, else its preview PNG (up to 1024 px, as the pictures and the 3D page's texture are drawn anyway)."""
    for key in ("tiff", "png"):
        p = folder / files[key] if files.get(key) else None
        if p is not None and p.exists():
            try:
                return _read_image(p)
            except (ImportError, OSError, ValueError):
                continue
    raise ValueError("the grid's image is not readable in the run's folder (neither its TIFF nor its PNG)")


def _topography(folder, study: str, r: dict):
    """The field's heights again: <study>_heights.npy (since 2026.12.05.1), else from the EastWest and NorthSouth
    previews, a pair the run found to be the normal image over again left out as it was."""
    from . import relief
    p = folder / f"{study}_heights.npy"
    rel = r.get("relief") or {}
    out = {"one_direction": rel.get("one_direction")}
    if p.exists():
        out["z"] = np.load(p)
        return out
    use = {}
    for det in ("EastWest", "NorthSouth"):
        like = (rel.get("likeness_to_normal") or {}).get(det)
        f = folder / f"{study}_{det.lower()}.png"
        if f.exists() and (like is None or like <= relief.DEAD_PAIR_LIKENESS):
            use[det] = _read_image(f).astype(float)
    if not use:
        return None
    out["z"] = relief.from_slopes(use.get("NorthSouth"), use.get("EastWest"), n=relief.SHADE_GRID)
    if len(use) == 1 and not out["one_direction"]:
        out["one_direction"] = (f"heights from the {next(iter(use))} slope only: relief across it is seen, relief "
                                "along it is smoothed")
    return out


def _quant_for(folder, study: str, r: dict, mj: dict) -> dict | None:
    """The kV, live time a point and each element's family for the page's units: saved with the maps since
    2026.12.07.6; for maps before, from the run's results (kV, the sum's families, e.g. "Mo L") and its request (the
    live time asked)."""
    from . import store
    if mj.get("kv"):
        return {k: mj.get(k) for k in ("kv", "live_s", "families")}
    e = r.get("eds") if r.get("kind") == "montage" else r
    kv = (e or {}).get("kv") or r.get("kv") or (r.get("setup") or {}).get("kv")
    msa = ((e or {}).get("files") or r.get("files") or {}).get("sum_msa")
    if not kv and msa:
        # a montage's results do not keep the kV; its sum spectrum does (#BEAMKV)
        try:
            for line in (folder / msa).read_text(encoding="utf-8", errors="replace").splitlines():
                if line.upper().startswith("#BEAMKV"):
                    kv = float(line.split(":", 1)[1].strip())
                    break
        except (OSError, ValueError, IndexError):
            pass
    if not kv:
        return None
    fams, best = {}, {}
    for key, v in (((e or {}).get("sum") or {}).get("net_cps") or {}).items():
        el, _, fam = str(key).partition(" ")
        if fam in ("K", "L", "M") and float(v or 0) > best.get(el, -1.0):      # the strongest (Cu K over Cu L)
            fams[el], best[el] = fam, float(v or 0)
    live = (e or {}).get("live_s")
    if not live:
        req = store.read_json(folder / "request.json")
        live = (((req.get("studies") or {}).get(study) or {}).get("eds") or {}).get("live_s", 2.0)
    return {"kv": float(kv), "live_s": float(live), "families": fams}


def again(folder, study: str, elements=None, colors=None, opacity=None, cells=None, relief_from=None) -> dict:
    """An eds_grid's overlays and 3D page drawn again from its saved files (results.json, <study>_maps.npy/.json,
    its image, its topography), with other elements, colours, opacity, cells or heights; nothing from the instrument.
    Written as <study>_r<N>_..., N the next free number: the run's own files stay as they were."""
    from pathlib import Path
    from . import store
    folder = Path(folder)
    res = store.read_json(folder / "results.json")
    r = (res.get("studies") or {}).get(study)
    if r is None:
        have = [n for n, x in (res.get("studies") or {}).items() if x.get("kind") == "eds_grid"]
        have += [n for n, x in (res.get("studies") or {}).items() if x.get("kind") == "montage" and x.get("eds")]
        raise ValueError(f"no study {study!r} in {folder.name}" + (f": its studies with EDS maps: {', '.join(have)}"
                                                                     if have else ": it has no EDS maps"))
    if r.get("kind") == "montage" and r.get("eds") and r.get("ok"):
        return _again_montage(folder, study, r, elements, colors, opacity, cells, relief_from)
    if r.get("kind") != "eds_grid" or not r.get("ok"):
        raise ValueError(f"{study} is a {r.get('kind')} study{'' if r.get('ok') else ' that did not finish'}: "
                         "only a finished eds_grid or montage with EDS grids has maps to draw")
    files = r.get("files") or {}
    mj = store.read_json(folder / files.get("maps_json", f"{study}_maps.json"))
    names = list(mj.get("elements") or [])
    try:
        stack = np.load(folder / files.get("maps_npy", f"{study}_maps.npy"))
        maps = {el: stack[k] for k, el in enumerate(names)}
    except (OSError, ValueError, IndexError):
        maps = {el: np.asarray(v, float) for el, v in (mj.get("maps") or {}).items()}
    if not maps:
        raise ValueError(f"{study}: no element maps saved")
    elements = _checked_choices(maps, names, study, elements, colors, opacity)
    cells = cells or "blocks"
    if cells not in ("blocks", "smooth"):
        raise ValueError("cells: blocks or smooth")
    had = (r.get("relief") or {}).get("source", "brightness")
    relief_from = relief_from or had
    if relief_from not in ("brightness", "topography"):
        raise ValueError("relief: brightness or topography")
    topo = None
    if relief_from == "topography":
        topo = _topography(folder, study, r)
        if not topo:
            raise ValueError(f"{study} has no topography images (its eds_grid ran without relief: topography)")
    xs, ys = mj.get("spots_x"), mj.get("spots_y")
    aw, ah = r.get("area") or [1.0, 0.625]
    arr = _base_image(folder, files)
    k = 1
    while (folder / f"{study}_r{k}_overlay.json").exists():
        k += 1
    prefix = f"{study}_r{k}"
    out_files: dict = {}
    ov = write(folder, prefix, f"{prefix} ({folder.name})", arr, maps, xs, ys, float(aw), float(ah),
               (r.get("setup") or {}).get("hfw_um"), out_files, topo, elements=elements, colors=colors,
               opacity=OPACITY if opacity is None else float(opacity), smooth=cells == "smooth",
               quant=_quant_for(folder, study, r, mj))
    if ov is None:
        raise ValueError(f"{study}: every map is empty")
    return {"ok": True, "request": folder.name, "study": study, "as": prefix, "folder": str(folder),
            "maps": names, "relief": "topography" if topo else "brightness", "overlay": ov, "files": out_files}


# ------------------------------------------------------------------------------------------- montages (phase 7, step 5)

def montage_index(shape_hw, pos: dict, order, tile_hw, scale: float, xs, ys, aw, ah) -> np.ndarray:
    """For each pixel of the mosaic (shape_hw, at 1/scale of the tiles' pixels): the point it shows, as an index
    into the montage's points (tile n of order, then row j, column i: n*nx*ny + j*nx + i), -1 where none. pos: each
    tile's top-left in tile pixels, as stitched (analysis.stitch); each tile's grid lies on its own frame, xs, ys in
    fractions of the tile's width from its centre, the cells aw/nx by ah/ny. A pixel two tiles' cells claim (the
    stitched step a little shorter than the nominal one) shows the later tile's."""
    H, W = shape_hw
    h, w = tile_hw
    nx, ny = len(xs), len(ys)
    x0 = min(p[0] for p in pos.values())
    y0 = min(p[1] for p in pos.values())
    idx = np.full((H, W), -1, np.int32)
    ex = (-aw / 2.0 + np.arange(nx + 1) * aw / nx)              # cell edges, fractions of the width
    ey = (-ah / 2.0 + np.arange(ny + 1) * ah / ny)
    for n, k in enumerate(order):
        if k not in pos:
            continue
        cx, cy = pos[k][0] - x0 + w / 2.0, pos[k][1] - y0 + h / 2.0
        px = np.clip(np.round((cx + ex * w) / scale).astype(int), 0, W)
        py = np.clip(np.round((cy + ey * w) / scale).astype(int), 0, H)
        for j in range(ny):
            for i in range(nx):
                idx[py[j]:py[j + 1], px[i]:px[i + 1]] = n * nx * ny + j * nx + i
    return idx


def _resample_index(idx, h: int, w: int) -> np.ndarray:
    """The index at another size (nearest)."""
    H, W = idx.shape
    if (H, W) == (h, w):
        return idx
    rows = np.minimum((np.arange(h) * H / h).astype(int), H - 1)
    cols = np.minimum((np.arange(w) * W / w).astype(int), W - 1)
    return idx[rows][:, cols]


def _prepare_index(base, values: dict, idx, names, max_px: int, ranges=None) -> dict:
    g_u8 = _base_u8(base, max_px)
    h, w = g_u8.shape
    g_f32 = g_u8.astype(np.float32)
    ix = _resample_index(idx, h, w)
    given, out_ranges, norm_pts = ranges or {}, {}, {}
    for el in names:
        lo, hi = given.get(el) or _range(values[el])
        out_ranges[el] = [round(lo, 1), round(hi, 1)]
        norm_pts[el] = np.clip((np.asarray(values[el], float).reshape(-1) - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
    n_pts = next(iter(norm_pts.values())).size if norm_pts else 0
    pidx = np.where((ix >= 0) & (ix < n_pts), ix + 1, 0).astype(np.int32) if n_pts else np.zeros((h, w), np.int32)
    return {"g_u8": g_u8, "g_f32": g_f32, "pidx": pidx, "norm": norm_pts, "smooth": False,
            "ranges": out_ranges, "h": h, "w": w}


def compose_index(base, values: dict, idx, elements=None, mode: str = "blend", opacity: float = OPACITY,
                  colors=None, max_px: int = 2048, ranges=None):
    """compose for points that are not one grid (a montage's tiles): values {element: (n_points,) net counts},
    idx the mosaic's point per pixel (montage_index). Cells as blocks."""
    names = choose(values, given=elements) if elements else choose(values)
    prep = _prepare_index(base, values, idx, names, max_px, ranges)
    cols = {el: tuple(colors[k]) if colors and k < len(colors) else PALETTE[k % len(PALETTE)]
            for k, el in enumerate(names)}
    img = _render_prep(prep, names, cols, mode, opacity)
    info = {"elements": names, "colors": {el: list(cols[el]) for el in names}, "ranges_counts": prep["ranges"],
            "mode": mode, "opacity": opacity, "cells": "blocks", "image_px": [prep["w"], prep["h"]]}
    return img, info


def montage_layers(values: dict, info: dict, idx, max_px: int = 512, quant: dict | None = None) -> dict:
    """The 3D page's layers for a montage: each element's 0-1 map drawn over the whole mosaic (at most max_px on
    its long side, nearest: the cells stay blocks), 0 where no point."""
    H, W = idx.shape
    f = max(1.0, max(H, W) / max_px)
    ix = _resample_index(idx, max(1, int(round(H / f))), max(1, int(round(W / f))))
    m01 = []
    for el in info["elements"]:
        lo, hi = info["ranges_counts"][el]
        v = np.clip((np.asarray(values[el], float) - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
        m01.append(np.where(ix >= 0, v[np.clip(ix, 0, None)], 0.0))
    return {"names": list(info["elements"]), "colors": [info["colors"][el] for el in info["elements"]],
            "maps01": m01, "rect": [0.0, 0.0, 1.0, 1.0], "opacity": info["opacity"], "cells": "blocks",
            "ranges": {el: f"{info['ranges_counts'][el][0]:g}-{info['ranges_counts'][el][1]:g}"
                       for el in info["elements"]},
            "ranges_num": {el: list(info["ranges_counts"][el]) for el in info["elements"]},
            "points": point_values(values, quant), "index": ix}


def write_montage(folder, prefix: str, title: str, mosaic, values: dict, idx, grid_text: str, extent_um,
                  files=None, elements=None, colors=None, keep=None, opacity: float = OPACITY, cell_um=None,
                  quant: dict | None = None):
    """A montage's overlays (the pictures and their JSON, as write's) over its mosaic; returns (summary, layers for
    its 3D page) or (None, None) when no map has counts."""
    from pathlib import Path
    folder = Path(folder)
    files = {} if files is None else files
    if not values or not any(np.nansum(v) > 0 for v in values.values()):
        return None, None
    names = choose(values, given=elements) if elements else choose(values)
    cols = assign(names, colors, element_colors() if keep is None else keep)
    prep = _prepare_index(mosaic, values, idx, names, 2048)
    col_map = {el: tuple(cols[k]) if cols and k < len(cols) else PALETTE[k % len(PALETTE)]
               for k, el in enumerate(names)}
    info = _write_set(folder, prefix, title, prep, names, col_map, opacity,
                      {"cells": "blocks", "grid_text": grid_text}, extent_um[0], cell_um, files)
    return ({k: info[k] for k in ("elements", "colors", "ranges_counts", "cells")},
            montage_layers(values, info, idx, quant=quant))


COUNTS_COLOR = (204, 121, 167)


def write_counts(folder, prefix: str, title: str, mosaic, counts, idx, grid_text: str, extent_um, files=None):
    """<prefix>_counts.png: each point's total counts over the mosaic, in one colour (reddish purple, light where
    few): where the EDS detector saw little, whatever the element."""
    from pathlib import Path
    folder = Path(folder)
    c = np.asarray(counts, float)
    # from zero (not the 2-98 % range: the points' few per cent of Poisson spread would fill the scale): a point
    # the detector saw well is coloured fully, one it hardly saw is left grey
    img, info = compose_index(mosaic, {"counts": c}, idx, elements=["counts"], colors=[COUNTS_COLOR],
                              opacity=0.75, ranges={"counts": (0.0, float(np.percentile(c, 98)) if c.size else 1.0)})
    info["grid_text"] = grid_text
    img = render.scale_bar(img, extent_um[0] / img.shape[1])
    render.png(folder / f"{prefix}_counts.png",
               legend(img, info, title, note="total counts at each point: fewer on light elements (carbon gives few "
                                             "X-rays), grey where they were blocked on the way to the detector"))
    if files is not None:
        files["counts_png"] = f"{prefix}_counts.png"


LOW_COUNTS = 0.25        # a point under this share of the median total counts: its spectrum was blocked
LOW_COUNTS_SHARE = 0.05  # warned when more of the points than this are low


def low_counts(counts, values=None) -> tuple[dict, str | None]:
    """Each point's total counts against those of the points with the same main element (the largest net counts:
    values {element: per point}), so that a light element's fewer X-rays are not taken for a block: under LOW_COUNTS
    of its group's median, or of the lowest group's median whatever its own, a point came back nearly empty; a
    warning when more than LOW_COUNTS_SHARE of them did. At the XL (O5, 2026-12-05) the tape between the crystal piles
    showed little of any element: the X-rays cut off on their way to the EDS detector by taller features (it looks at
    the sample from one side), not an absence of the elements. Against the median of all points (2026.12.05.5) the
    carbon tape, a tenth of the tungsten crystals' counts, was itself called blocked (O6: 31 % of the points)."""
    c = np.asarray(counts, float).ravel()
    if not c.size:
        return {}, None
    groups = {}
    if values:
        names = list(values)
        v = np.stack([np.asarray(values[el], float).ravel() for el in names])
        main = np.asarray(names, dtype=object)[v.argmax(axis=0)]
        for el in names:
            sel = main == el
            if sel.sum() >= 5:
                groups[el] = (sel, float(np.median(c[sel])))
    if not groups:
        groups = {"all": (np.ones(c.size, bool), float(np.median(c)))}
    floor = min(m for _, m in groups.values())
    low = c < LOW_COUNTS * floor
    for sel, med in groups.values():
        low |= sel & (c < LOW_COUNTS * med)
    n = int(low.sum())
    info = {"median": round(float(np.median(c))), "min": round(float(c.min())), "max": round(float(c.max())),
            "low_points": n, "low_share": round(n / c.size, 3)}
    if values and "all" not in groups:
        info["median_by_main_element"] = {el: round(m) for el, (_, m) in groups.items()}
    warn = None
    if n > LOW_COUNTS_SHARE * c.size:
        by = info.get("median_by_main_element")
        warn = (f"{n} of {c.size} points ({n / c.size:.0%}) gave under a quarter of the counts typical for their main "
                "element" + (" (median " + ", ".join(f"{m} with {el}" for el, m in by.items()) + ")" if by else "")
                + ": there the X-rays were most likely blocked on their way to the EDS detector (taller features "
                "between the spot and the detector, which looks from one side), so their maps show little of any "
                "element")
    return info, warn


def _checked_choices(maps, names, study, elements, colors, opacity):
    if elements:
        elements = [str(e).strip() for e in elements if str(e).strip()]
        bad = [e for e in elements if e not in maps]
        if bad:
            raise ValueError(f"{', '.join(bad)} not mapped in {study}: its maps are {', '.join(names)}")
        if len(elements) > MAX_ELEMENTS:
            raise ValueError(f"at most {MAX_ELEMENTS} elements (the 3D page has four layers)")
    if colors:
        bad = [e for e in colors if e not in maps]
        if bad:
            raise ValueError(f"colours for {', '.join(bad)}, not mapped in {study}: its maps are {', '.join(names)}")
        for c in colors.values():
            colour(c)
    if opacity is not None and not 0.05 <= float(opacity) <= 1.0:
        raise ValueError("opacity: 0.05-1")
    return elements or None


def _again_montage(folder, study, r, elements, colors, opacity, cells, relief_from) -> dict:
    """A montage's grids drawn again (2026.12.05.5): its mosaic (<study>.tiff, phnt's own), the stitched positions
    (<study>.json), the maps (<study>_maps.npy/.json), its heights (<study>_heights.npy, since .5; else from the
    mosaic's brightness)."""
    from . import relief, store
    files = r.get("files") or {}
    mj = store.read_json(folder / files.get("maps_json", f"{study}_maps.json"))
    side = store.read_json(folder / files.get("json", f"{study}.json")).get("montage") or {}
    names = list(mj.get("elements") or [])
    order = [tuple(k) for k in mj.get("tile_order") or []]
    gx, gy = mj.get("grid") or [0, 0]
    stack = np.load(folder / files.get("maps_npy", f"{study}_maps.npy"))
    maps = {el: stack[k].reshape(-1) for k, el in enumerate(names)}
    if not maps or not order:
        raise ValueError(f"{study}: no element maps saved")
    elements = _checked_choices(maps, names, study, elements, colors, opacity)
    if cells and cells != "blocks":
        raise ValueError("cells: a montage's grids are drawn as blocks")
    had = (r.get("relief") or {}).get("source", "brightness")
    relief_from = relief_from or had
    if relief_from not in ("brightness", "topography"):
        raise ValueError("relief: brightness or topography")
    pos = {tuple(int(v) for v in k.split(",")): tuple(p) for k, p in (side.get("positions") or {}).items()}
    scale = float(side.get("mosaic_scale") or 1)
    fw, fh = r.get("field_um") or [0, 0]
    px = float(r.get("pixel_um") or 0)
    if not pos or not px:
        raise ValueError(f"{study}: its stitched positions are not in {study}.json")
    tile_hw = (int(round(fh / px)), int(round(fw / px)))
    mosaic = _read_image(folder / files.get("tiff", f"{study}.tiff"))
    xs, ys = mj.get("spots_x"), mj.get("spots_y")
    aw, ah = mj.get("area") or [0.85, 0.53]
    idx = montage_index(mosaic.shape, pos, order, tile_hw, scale, xs, ys, float(aw), float(ah))
    ext = (r.get("geometry") or {}).get("extent_um") or [fw, fh]
    k = 1
    while (folder / f"{study}_r{k}_overlay.json").exists():
        k += 1
    prefix = f"{study}_r{k}"
    out_files: dict = {}
    tx, ty = mj.get("tiles") or [0, 0]
    ov, lay = write_montage(folder, prefix, f"{prefix} ({folder.name})", mosaic, maps, idx,
                            f"{tx} x {ty} tiles of {gx} x {gy} points", ext, out_files, elements=elements,
                            colors=colors, opacity=OPACITY if opacity is None else float(opacity),
                            cell_um=fw * float(aw) / gx if gx else None, quant=_quant_for(folder, study, r, mj))
    if ov is None:
        raise ValueError(f"{study}: every map is empty")
    hp = folder / f"{study}_heights.npy"
    note_h = None
    if relief_from == "topography" and had != "topography":
        raise ValueError(f"{study} has no topography (its montage ran with relief: {had})")
    if relief_from == "topography" and not hp.exists():
        relief_from, note_h = "brightness", "its topography heights were not kept (before 2026.12.05.5): from the brightness"
    z = np.load(hp) if (hp.exists() and relief_from == had) else relief.from_brightness(mosaic, n=relief.SHADE_GRID)
    note = ("Colours: EDS per point (" + ", ".join(ov["elements"]) + "), a grid on each tile: net counts, % of each "
            "colour range, counts per second, or an approximate weight % (no matrix correction).")
    html = relief.page(mosaic, z, ext, f"{prefix} ({folder.name})", relief_from, note=note, layers=lay)
    (folder / f"{prefix}_3d.html").write_text(html, encoding="utf-8")
    out_files["html"] = f"{prefix}_3d.html"
    out = {"ok": True, "request": folder.name, "study": study, "as": prefix, "folder": str(folder), "maps": names,
           "relief": relief_from, "overlay": ov, "files": out_files}
    if note_h:
        out["note"] = note_h
    return out
