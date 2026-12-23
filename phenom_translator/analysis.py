"""analysis.py — image analysis: phnt's methods on scipy and scikit-image (from 2026.12.08.8; numpy only before).

  phase_corr   the shift between two images (phase correlation, refined to a fraction of a pixel)
  stitch       a montage's tiles placed by their measured overlaps (pairwise shifts, then least squares) and
               blended into one image
  otsu, label  a threshold and connected components (particles)
  particles    sizes, shapes and centroids of the bright regions of a BSD image
  grid_period  the period and rotation of a square grid (calibration)

Image coordinates: x right, y down (rows). Stage coordinates: +x right, +y up in the image (TESTING J1), so a
stage position from an image position flips y.
"""
from __future__ import annotations

import functools
import math

import numpy as np
from scipy import ndimage


def gray(a) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    return a.mean(axis=-1) if a.ndim == 3 else a


# ---------------------------------------------------------------------------------------------- phase correlation

@functools.lru_cache(maxsize=32)
def _window(h: int, w: int) -> np.ndarray:
    win = np.outer(np.hanning(h), np.hanning(w))
    win.flags.writeable = False
    return win


def _upsampled_dft_rfft(R_half: np.ndarray, h: int, w: int, region: int, upsample: int,
                        offsets: tuple[float, float]) -> np.ndarray:
    """Real-valued Guizar-Sicairos (2008) upsampled inverse DFT over a `region x region` window around `offsets`
    directly from the `rfft2` half-spectrum (Hermitian folding, split real/imag dot to avoid Accelerate zgemm flags)."""
    im2pi = 1j * 2.0 * math.pi
    ky = np.fft.fftfreq(h) * h
    kx = np.arange(w // 2 + 1, dtype=float)
    y_out = (np.arange(region) - offsets[0])[None, :]
    x_out = (np.arange(region) - offsets[1])[None, :]
    ker_y = np.exp((im2pi / (h * upsample)) * (ky[:, None] * y_out))
    ker_x = np.exp((im2pi / (w * upsample)) * (kx[:, None] * x_out))
    w_x = np.full(w // 2 + 1, 2.0)
    w_x[0] = 1.0
    if w % 2 == 0:
        w_x[-1] = 1.0
    ker_x *= w_x[:, None]
    R_r = np.ascontiguousarray(R_half.real)
    R_i = np.ascontiguousarray(R_half.imag)
    ky_r = np.ascontiguousarray(ker_y.real.T)
    ky_i = np.ascontiguousarray(ker_y.imag.T)
    tmp_r = np.dot(ky_r, R_r) - np.dot(ky_i, R_i)
    tmp_i = np.dot(ky_r, R_i) + np.dot(ky_i, R_r)
    return np.dot(tmp_r, np.ascontiguousarray(ker_x.real)) - np.dot(tmp_i, np.ascontiguousarray(ker_x.imag))


def phase_corr(a, b) -> dict:
    """The shift (dx, dy) in pixels that moves image a onto image b (b(x) ≈ a(x - d)), and the peak's strength:
    its height over the correlation surface's spread (a z-score: ~4-5 for unrelated images, >10 for a match).
    Single-pass windowed rfft2/irfft2 phase correlation refined to 1/20 pixel by Guizar-Sicairos upsampled DFT."""
    a, b = gray(a), gray(b)
    h, w = a.shape
    win = _window(h, w)
    aw, bw = (a - a.mean()) * win, (b - b.mean()) * win
    A, B = np.fft.rfft2(aw), np.fft.rfft2(bw)
    R = B * np.conj(A)
    mag = np.abs(R)
    if not np.any(mag > 0):
        return {"dx": 0.0, "dy": 0.0, "strength": 0.0}
    R /= mag + 1e-12
    r = np.fft.irfft2(R, s=(h, w))
    strength = float((r.max() - r.mean()) / (r.std() + 1e-12))
    iy, ix = np.unravel_index(int(np.argmax(np.abs(r))), (h, w))
    sy = float(iy - h if iy > h // 2 else iy)
    sx = float(ix - w if ix > w // 2 else ix)
    up = 20
    region = int(math.ceil(up * 1.5))
    off = region // 2
    cc = _upsampled_dft_rfft(R, h, w, region, up, (off - sy * up, off - sx * up))
    uy, ux = np.unravel_index(int(np.argmax(np.abs(cc))), cc.shape)
    dy = sy + (float(uy) - off) / up
    dx = sx + (float(ux) - off) / up
    return {"dx": dx, "dy": dy, "strength": strength}


def _bin(a, f):
    h, w = a.shape
    return a[:(h // f) * f, :(w // f) * f].reshape(h // f, f, w // f, f).mean(axis=(1, 3), dtype=np.float64)


def _cross_spectrum(a, b, p):
    hh, ww = a.shape
    win = _window(hh, ww)
    A = np.fft.rfft2((a - a.mean()) * win)
    B = np.fft.rfft2((b - b.mean()) * win)
    R = B * np.conj(A)
    R /= (np.abs(R) + 1e-12) ** p
    fy = np.fft.fftfreq(hh)[:, None]
    fx = np.fft.rfftfreq(ww)[None, :]
    return R, fx ** 2 + fy ** 2


def _peak(r, iy, ix, half=2):
    """Sub-pixel position of the peak at (iy, ix): the centroid of the (2 half + 1)^2 neighbourhood above its
    minimum; and the peak's curvature along y and x (negative for a peak)."""
    hh, ww = r.shape
    ys = (np.arange(-half, half + 1) + iy) % hh
    xs = (np.arange(-half, half + 1) + ix) % ww
    m = r[np.ix_(ys, xs)]
    m = m - m.min()
    k = np.arange(-half, half + 1)
    oy = float((m.sum(axis=1) * k).sum() / m.sum()) if m.sum() > 0 else 0.0
    ox = float((m.sum(axis=0) * k).sum() / m.sum()) if m.sum() > 0 else 0.0
    c = r[iy, ix]
    cy = r[(iy - 1) % hh, ix] - 2 * c + r[(iy + 1) % hh, ix]
    cx = r[iy, (ix - 1) % ww] - 2 * c + r[iy, (ix + 1) % ww]
    return iy + oy, ix + ox, float(cy), float(cx)


def drift_shift(a, b, max_px: int = 256) -> dict:
    """The shift that moves image a onto image b (as phase_corr), for noisy and soft images: a series at high
    magnification (K2, 2026-12-02: phase_corr gave matches ~7 and drifts of several µm between nearly identical,
    slightly defocused frames: equal weight on every frequency lets the noise bury the sample). Both are binned to
    at most max_px on the long side; the correlation weights each frequency by the square root of its magnitude and
    is blurred 4 binned pixels (found over the whole field), then refined with a 1.5 pixel blur within 3 pixels of
    that. Returns {dx, dy, strength, bin}: shifts in the original pixels; strength: the peak's height over the
    surface away from it (unrelated images ~4-11; a match higher)."""
    a_arr, b_arr = np.asarray(a), np.asarray(b)
    f = max(1, int(math.ceil(max(a_arr.shape[:2]) / max_px)))
    a, b = shrink(a_arr, f), shrink(b_arr, f)
    hh, ww = a.shape
    R, f2 = _cross_spectrum(a, b, 0.5)
    r = np.fft.irfft2(R * np.exp(-2 * (math.pi * 4.0) ** 2 * f2), s=(hh, ww))
    iy, ix = np.unravel_index(int(np.argmax(r)), r.shape)
    yy, xx = np.mgrid[:hh, :ww]
    ddy = np.minimum(np.abs(yy - iy), hh - np.abs(yy - iy))
    ddx = np.minimum(np.abs(xx - ix), ww - np.abs(xx - ix))
    away = r[(ddy ** 2 + ddx ** 2) > 16 ** 2]
    strength = float((r[iy, ix] - away.mean()) / (away.std() + 1e-12))
    dy, dx, _, _ = _peak(r, iy, ix)
    rf = np.fft.irfft2(R * np.exp(-2 * (math.pi * 1.5) ** 2 * f2), s=(hh, ww))
    near = (ddy <= 3) & (ddx <= 3)
    jy, jx = np.unravel_index(int(np.argmax(np.where(near, rf, -np.inf))), rf.shape)
    fy_, fx_, cy, cx = _peak(rf, jy, jx)
    # the two peaks' distance on the wrapped surface (a shift near 0 sits at both ends: K2, 2026-12-02, 49.9 µm)
    wy = (fy_ - dy + hh / 2) % hh - hh / 2
    wx = (fx_ - dx + ww / 2) % ww - ww / 2
    spread = math.hypot(wy, wx)
    if cy < 0 and cx < 0 and spread < 1.0:
        dy, dx = dy + wy, dx + wx                  # the finer surface agrees: its sharper peak
    if dy > hh / 2:
        dy -= hh
    if dx > ww / 2:
        dx -= ww
    # how far the two surfaces' peaks are apart: a rough uncertainty (in original pixels)
    return {"dx": float(dx * f), "dy": float(dy * f), "strength": round(strength, 2), "bin": f,
            "spread_px": round(spread * f, 2)}


# ------------------------------------------------------------------------------------------------------ stitching

def _bridges(n: int, edges: list[tuple[int, int, int]]) -> set[int]:
    """Iterative Tarjan bridge-finding in O(n + |E|): returns the set of edge IDs whose removal disconnects their
    endpoints (an edge is checked by the remaining measured overlaps iff its ID is NOT a bridge)."""
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for eid, u, v in edges:
        adj[u].append((v, eid))
        adj[v].append((u, eid))
    disc = [-1] * n
    low = [0] * n
    bridges: set[int] = set()
    timer = 0
    for start in range(n):
        if disc[start] >= 0:
            continue
        disc[start] = low[start] = timer
        timer += 1
        stack = [[start, -1, 0]]
        while stack:
            frame = stack[-1]
            u, peid, ei = frame[0], frame[1], frame[2]
            if ei < len(adj[u]):
                v, eid = adj[u][ei]
                frame[2] = ei + 1
                if eid == peid:
                    continue
                if disc[v] == -1:
                    disc[v] = low[v] = timer
                    timer += 1
                    stack.append([v, eid, 0])
                else:
                    if disc[v] < low[u]:
                        low[u] = disc[v]
            else:
                stack.pop()
                if peid >= 0:
                    p = stack[-1][0]
                    if low[u] < low[p]:
                        low[p] = low[u]
                    if low[u] > disc[p]:
                        bridges.add(peid)
    return bridges


def _slice_tile(img, y0: int, y1: int, x0: int, x1: int, *, inv_map=None, gain: float = 1.0,
                clip_range: tuple[float, float] | None = None, dtype=np.float64) -> np.ndarray:
    """Slice a tile region first, then convert only that region to 2D float and apply optional shading/gain/clip."""
    sub = np.asarray(img)[y0:y1, x0:x1]
    g = sub.mean(axis=-1, dtype=dtype) if sub.ndim == 3 else np.asarray(sub, dtype=dtype)
    if inv_map is not None:
        g = g * inv_map[y0:y1, x0:x1]
    if gain != 1.0:
        g = g * gain
    if clip_range is not None:
        g = np.clip(g, clip_range[0], clip_range[1])
    return g


def stitch(tiles: dict, nominal: dict, tile_hw: tuple, min_strength: float = 12.0,
           blend_max_px: int | None = None, max_shift_px: float | None = None, flat: bool = True,
           tolerance_px: float = 3.0) -> dict:
    """tiles {(i, j): image}, nominal {(i, j): (x_px, y_px)} the tile's top-left from the stage positions (image
    axes). Each neighbouring pair's offset is measured on their overlap by phase correlation; positions are then
    the least-squares fit of all measured offsets (a measurement weaker than min_strength, or more than 45 % of the
    overlap away from the stage's, is replaced by the stage's own offset). Returns {positions, pairs, mosaic,
    residual_px}."""
    h, w = tile_hw
    keys = sorted(tiles)
    idx = {k: n for n, k in enumerate(keys)}
    pairs = []
    for k in keys:
        for nb in ((k[0] + 1, k[1]), (k[0], k[1] + 1)):
            if nb not in tiles:
                continue
            nx = nominal[nb][0] - nominal[k][0]
            ny = nominal[nb][1] - nominal[k][1]
            used, meas = (nx, ny), None
            ox, oy = int(round(nx)), int(round(ny))
            # the overlapping strips, cut so that they show the same area if the stage was right
            if abs(ox) > abs(oy):     # neighbours side by side
                ov = w - abs(ox)
                if ov >= 16:
                    a = tiles[k][:, w - ov:] if ox > 0 else tiles[k][:, :ov]
                    b = tiles[nb][:, :ov] if ox > 0 else tiles[nb][:, w - ov:]
                    sh = oy
                    a, b = _crop_pair(a, b, 0, sh)
                    meas = phase_corr(b, a) if a.size and b.size else None
                    lim = 0.45 * ov
            else:                     # one above the other
                ov = h - abs(oy)
                if ov >= 16:
                    a = tiles[k][h - ov:, :] if oy > 0 else tiles[k][:ov, :]
                    b = tiles[nb][:ov, :] if oy > 0 else tiles[nb][h - ov:, :]
                    sh = ox
                    a, b = _crop_pair(a, b, sh, 0)
                    meas = phase_corr(b, a) if a.size and b.size else None
                    lim = 0.45 * ov
            if max_shift_px is not None:
                lim = min(lim, max_shift_px) if meas else lim
            took = bool(meas and meas["strength"] >= min_strength and math.hypot(meas["dx"], meas["dy"]) <= lim)
            if took:
                used = (nx + meas["dx"], ny + meas["dy"])
            pairs.append({"a": list(k), "b": list(nb), "nominal": [round(nx, 2), round(ny, 2)],
                          "used": [round(used[0], 2), round(used[1], 2)],
                          "strength": round(meas["strength"], 4) if meas else None,
                          "measured": took})   # not used != nominal: an exact 0.0 px shift is a measurement too (2026-12-09)
    # least squares: p[b] - p[a] = used, with tile keys[0] fixed at its nominal position; a measured pair that
    # disagrees with the others by more than 3 px after the fit (a false match: brushed or periodic texture) is set
    # back to the stage's offset and the fit made again (K0, 2026-12-02: one such pair left 14.6 px)
    n = len(keys)

    pair_ij = [(idx[tuple(p["a"])], idx[tuple(p["b"])]) for p in pairs]

    def solve_system():
        G = np.zeros((n, n), dtype=float)
        B = np.zeros((n, 2), dtype=float)
        for (ia, ib), p in zip(pair_ij, pairs):
            w2 = 1.0 if p["measured"] else 0.04
            G[ia, ia] += w2
            G[ib, ib] += w2
            G[ia, ib] -= w2
            G[ib, ia] -= w2
            ux, uy = p["used"]
            B[ib, 0] += w2 * ux
            B[ia, 0] -= w2 * ux
            B[ib, 1] += w2 * uy
            B[ia, 1] -= w2 * uy
        G[0, 0] += 100.0
        B[0, 0] += 100.0 * nominal[keys[0]][0]
        B[0, 1] += 100.0 * nominal[keys[0]][1]
        Ginv = np.linalg.inv(G)
        P = Ginv @ B
        return P, Ginv

    def off(pos_, p):
        a_, b_ = pos_[tuple(p["a"])], pos_[tuple(p["b"])]
        return math.hypot(b_[0] - a_[0] - p["used"][0], b_[1] - a_[1] - p["used"][1])

    P, Ginv = solve_system()
    for _ in range(len(pairs)):
        # only an overlap the others can check (i.e. not a bridge in the measured-edge graph): exact leave-one-out
        # residual via leverage h_ii = m_i^T G^-1 m_i: r_(-i) = r_i / (1 - h_ii) (Sherman-Morrison), O(n^3 + P).
        meas_edges = [(i, pair_ij[i][0], pair_ij[i][1]) for i, p in enumerate(pairs) if p["measured"]]
        bridges = _bridges(n, meas_edges)
        devs = []
        for i, ia, ib in meas_edges:
            if i in bridges:
                continue
            p = pairs[i]
            h_ii = float(Ginv[ia, ia] + Ginv[ib, ib] - 2.0 * Ginv[ia, ib])
            dx_ = float(P[ib, 0] - P[ia, 0] - p["used"][0])
            dy_ = float(P[ib, 1] - P[ia, 1] - p["used"][1])
            devs.append((math.hypot(dx_, dy_) / max(1.0 - h_ii, 1e-12), i))
        if not devs:
            break
        worst = max(devs)[0]
        # tolerance_px: how far an honest overlap may sit from what the others give
        if worst <= tolerance_px:
            break
        # two overlaps that close one loop show the same disagreement: the one further from the stage is the false
        # one
        near = [i for d, i in devs if d > worst - tolerance_px]
        wi = max(near, key=lambda i: math.dist(pairs[i]["used"], pairs[i]["nominal"]))
        p = pairs[wi]
        p["used"], p["measured"], p["rejected"] = list(p["nominal"]), False, round(dict((i, d) for d, i in devs)[wi], 2)
        P, Ginv = solve_system()
    pos = {k: (float(P[idx[k], 0]), float(P[idx[k], 1])) for k in keys}
    res = [off(pos, p) for p in pairs]
    # the mosaic at most blend_max_px on its long side: the tiles shrunk by a whole factor (block means)
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    full = max(max(xs) - min(xs) + w, max(ys) - min(ys) + h)
    f = max(1, math.ceil(full / blend_max_px)) if blend_max_px else 1
    # Evaluate flat-field shading and gain-matching lazily on overlap strips so full-res float64 tile dicts are
    # never duplicated in memory (5x -> 1x peak RAM on large 4K/8K montages).
    base_seam = seam_mismatch(tiles, pos, (h, w)) if (flat or len(tiles) >= 2) else 0.0
    flat_inv = None
    flat_used = False
    if flat:
        cand_inv = flatten_map(tiles)
        if cand_inv is not None:
            after = seam_mismatch(tiles, pos, (h, w), inv_map=cand_inv)
            # kept only when the overlaps (the same sample seen by two tiles) agree better: a sample whose texture
            # repeats from tile to tile would otherwise pass for shading
            if after < 0.7 * base_seam:
                flat_inv, flat_used, base_seam = cand_inv, True, after
    # each tile's own brightness matched to its neighbours' where they overlap (2026-12-03: the 100-tile penny
    # mosaic showed tile-sized bright and dark patches after the flat field). Guard against runaway ramps when
    # intra-tile shading/charging biases every row overlap in one direction (2026-12-22, shale 3D: gains 0..148.9
    # clipped the top half solid white when seam_mismatch ran on unclipped floats).
    gains = None
    applied_gains = None
    applied_clip = None
    if len(tiles) >= 2:
        gm = gain_match(tiles, pos, (h, w), inv_map=flat_inv)
        if gm:
            g_lo, g_hi = min(gm.values()), max(gm.values())
            if g_lo >= 0.4 and g_hi <= 2.5:
                lo_t, hi_t = float("inf"), float("-inf")
                for v in tiles.values():
                    if flat_inv is not None:
                        tv = _slice_tile(v, 0, h, 0, w, inv_map=flat_inv, dtype=np.float32)
                        lo_t = min(lo_t, float(tv.min()))
                        hi_t = max(hi_t, float(tv.max()))
                    else:
                        arr = np.asarray(v)
                        tv = arr.mean(axis=-1, dtype=np.float32) if arr.ndim == 3 else arr
                        lo_t = min(lo_t, float(tv.min()))
                        hi_t = max(hi_t, float(tv.max()))
                clip_r = (lo_t, hi_t) if hi_t > lo_t else None
                sat_before = 0.0
                sat_after = 0.0
                if hi_t > lo_t:
                    n_t = len(tiles)
                    for k, v in tiles.items():
                        tv = _slice_tile(v, 0, h, 0, w, inv_map=flat_inv, dtype=np.float32) if flat_inv is not None else (
                            np.asarray(v).mean(axis=-1, dtype=np.float32) if np.asarray(v).ndim == 3 else np.asarray(v)
                        )
                        sat_before += float((tv >= hi_t).mean()) / n_t
                        gk = gm[k]
                        sat_after += float((tv >= (hi_t / max(gk, 1e-12))).mean()) / n_t
                after = seam_mismatch(tiles, pos, (h, w), inv_map=flat_inv, gains=gm, clip_range=clip_r)
                if after < 0.9 * base_seam and (sat_after - sat_before) <= 0.05:
                    applied_gains = gm
                    applied_clip = clip_r
                    gains = [round(g_lo, 3), round(g_hi, 3)]
    if f > 1:
        small = {}
        for k, v in tiles.items():
            if flat_inv is None and applied_gains is None:
                small[k] = shrink(v, f)
            else:
                tv = _slice_tile(v, 0, h, 0, w, inv_map=flat_inv,
                                 gain=applied_gains[k] if applied_gains else 1.0,
                                 clip_range=applied_clip, dtype=np.float32)
                small[k] = _bin(tv, f)
        mosaic = blend(small, {k: (v[0] / f, v[1] / f) for k, v in pos.items()}, small[keys[0]].shape)
    else:
        mosaic = blend(tiles, pos, (h, w), inv_map=flat_inv, gains=applied_gains, clip_range=applied_clip)
    return {"mosaic_scale": f, "flat_field": flat_used, "gains": gains, "tiles": tiles, "pos": pos,
            "flat_inv": flat_inv, "tile_gains_map": applied_gains, "clip_range": applied_clip,
            "rejected_pairs": sum(1 for p in pairs if p.get("rejected")),
            "positions": {f"{k[0]},{k[1]}": [round(v[0], 2), round(v[1], 2)] for k, v in pos.items()},
            "pairs": pairs, "mosaic": mosaic,
            "residual_px": round(max((r for r, p in zip(res, pairs) if p["measured"]), default=0.0), 3),
            "measured_pairs": sum(1 for p in pairs if p["measured"]), "all_pairs": len(pairs)}


def gain_match(tiles: dict, pos: dict, tile_hw: tuple, *, max_pair_ratio: float = 3.0,
               inv_map: np.ndarray | None = None) -> dict:
    """A brightness gain per tile that makes neighbouring tiles agree where they overlap: the log of each overlap's
    mean ratio, solved by least squares for all tiles together (their geometric mean held at 1). Skips near-black
    overlaps (< 2% of peak) and extreme ratio outliers (> max_pair_ratio) so dark/charging strips cannot inject
    runaway gains. {} when no two tiles overlap cleanly."""
    h, w = tile_hw
    keys = sorted(tiles)
    idx = {k: n for n, k in enumerate(keys)}
    if inv_map is not None:
        peak = max((float(_slice_tile(t, 0, h, 0, w, inv_map=inv_map, dtype=np.float32).max()) for t in tiles.values()), default=0.0)
    else:
        peak = max((float(np.asarray(t).max()) for t in tiles.values()), default=0.0)
    floor = max(1e-9, 0.02 * peak)
    rows, rhs = [], []
    touched = [False] * len(keys)
    for k in keys:
        for nb in ((k[0] + 1, k[1]), (k[0], k[1] + 1)):
            if nb not in tiles:
                continue
            dx, dy = int(round(pos[nb][0] - pos[k][0])), int(round(pos[nb][1] - pos[k][1]))
            x0, x1 = max(0, dx), min(w, w + dx)
            y0, y1 = max(0, dy), min(h, h + dy)
            if x1 - x0 < 8 or y1 - y0 < 8:
                continue
            sa = _slice_tile(tiles[k], y0, y1, x0, x1, inv_map=inv_map, dtype=np.float64)
            sb = _slice_tile(tiles[nb], y0 - dy, y1 - dy, x0 - dx, x1 - dx, inv_map=inv_map, dtype=np.float64)
            ma = float(sa.mean())
            mb = float(sb.mean())
            if ma < floor or mb < floor:
                continue
            ratio = mb / ma
            if ratio > max_pair_ratio or ratio < (1.0 / max_pair_ratio):
                continue
            r = np.zeros(len(keys))
            r[idx[k]], r[idx[nb]] = 1.0, -1.0       # g_a - g_b = log(mb / ma): a * e^g_a matches b * e^g_b
            rows.append(r)
            rhs.append(math.log(ratio))
            touched[idx[k]] = touched[idx[nb]] = True
    if not rows:
        return {}
    # Pin untouched tiles at gain 1.0 (g=0) and hold the geometric mean of participating tiles at 1.0
    for i, seen in enumerate(touched):
        if not seen:
            r = np.zeros(len(keys))
            r[i] = 1.0
            rows.append(r)
            rhs.append(0.0)
    rows.append(np.array([1.0 if seen else 0.0 for seen in touched]))
    rhs.append(0.0)
    g = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)[0]
    return {k: float(math.exp(g[idx[k]])) for k in keys}


def blend_to(tiles: dict, pos: dict, tile_hw: tuple, lo: float, hi: float, dtype=np.uint16,
             rows: int = 1024, *, inv_map: np.ndarray | None = None,
             gains: dict | None = None, clip_range: tuple[float, float] | None = None) -> np.ndarray:
    """The mosaic at the tiles' own resolution, as blend() makes it, scaled lo..hi to the range of dtype; built a
    band of rows at a time, so that the memory needed is the output and one band (a 100-tile mosaic of 1024 px
    tiles is about 9000 px square)."""
    h, w = tile_hw
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    x0, y0 = math.floor(min(xs)), math.floor(min(ys))
    W = int(math.ceil(max(xs) - x0)) + w
    H = int(math.ceil(max(ys) - y0)) + h
    top = float(np.iinfo(dtype).max)
    ramp = np.outer(np.minimum(np.arange(h) + 1, np.arange(h)[::-1] + 1),
                    np.minimum(np.arange(w) + 1, np.arange(w)[::-1] + 1)).astype(np.float32)
    at = {k: (int(round(pos[k][0] - x0)), int(round(pos[k][1] - y0))) for k in tiles}
    out = np.zeros((H, W), dtype)
    span = max(hi - lo, 1e-9)
    for s0 in range(0, H, rows):
        s1 = min(H, s0 + rows)
        acc = np.zeros((s1 - s0, W), np.float32)
        ws = np.zeros((s1 - s0, W), np.float32)
        for k, img in tiles.items():
            x, y = at[k]
            a0, a1 = max(y, s0), min(y + h, s1)
            if a0 >= a1:
                continue
            r0, r1 = a0 - y, a1 - y
            g = _slice_tile(img, r0, r1, 0, w, inv_map=inv_map,
                            gain=gains[k] if gains else 1.0,
                            clip_range=clip_range, dtype=np.float32)
            r_ = ramp[r0:r1]
            acc[a0 - s0:a1 - s0, x:x + w] += g * r_
            ws[a0 - s0:a1 - s0, x:x + w] += r_
        band = acc / np.maximum(ws, 1e-9)
        out[s0:s1] = np.clip((band - lo) / span * top, 0, top).astype(dtype)
    return out


def _crop_pair(a, b, sx, sy):
    """Two strips, cut by the stage's sideways offset so that they cover the same area."""
    sx, sy = int(sx), int(sy)
    h = min(a.shape[0], b.shape[0]) - abs(sy)
    w = min(a.shape[1], b.shape[1]) - abs(sx)
    if h < 8 or w < 8:
        return np.zeros((0, 0)), np.zeros((0, 0))
    ay, by = (sy, 0) if sy > 0 else (0, -sy)
    ax, bx = (sx, 0) if sx > 0 else (0, -sx)
    return a[ay:ay + h, ax:ax + w], b[by:by + h, bx:bx + w]


def seam_mismatch(tiles: dict, pos: dict, tile_hw: tuple, *, inv_map: np.ndarray | None = None,
                  gains: dict | None = None, clip_range: tuple[float, float] | None = None) -> float:
    """How much neighbouring tiles disagree in brightness where they overlap (the same sample seen twice): the ratio
    of the two tiles' profiles across the overlap (column means for neighbours side by side, row means for those one
    above the other), as the mean of |log ratio| plus its spread (a seam's step, and the gradient that radial shading
    leaves). 0: no seams."""
    h, w = tile_hw
    out = []
    for k in tiles:
        for nb in ((k[0] + 1, k[1]), (k[0], k[1] + 1)):
            if nb not in tiles:
                continue
            dx, dy = int(round(pos[nb][0] - pos[k][0])), int(round(pos[nb][1] - pos[k][1]))
            x0, x1 = max(0, dx), min(w, w + dx)
            y0, y1 = max(0, dy), min(h, h + dy)
            if x1 - x0 < 8 or y1 - y0 < 8:
                continue
            a = _slice_tile(tiles[k], y0, y1, x0, x1, inv_map=inv_map,
                            gain=gains[k] if gains else 1.0, clip_range=clip_range, dtype=np.float64)
            b = _slice_tile(tiles[nb], y0 - dy, y1 - dy, x0 - dx, x1 - dx, inv_map=inv_map,
                            gain=gains[nb] if gains else 1.0, clip_range=clip_range, dtype=np.float64)
            ax_ = 0 if nb[0] != k[0] else 1           # side by side: profile along x (column means)
            pa, pb = np.maximum(a.mean(axis=ax_), 1e-9), np.maximum(b.mean(axis=ax_), 1e-9)
            r = np.log(pa / pb)
            out.append(abs(float(r.mean())) + float(r.std()))
    return float(np.mean(out)) if out else 0.0


def flatten_map(tiles: dict) -> np.ndarray | None:
    """Estimate the inverse shading map (float32) across tiles without duplicating full-res tiles in memory.
    Returns None when there are fewer than 4 tiles, mismatched shapes, or shading is already flat (< 2%)."""
    if len(tiles) < 4:
        return None
    shape = np.asarray(next(iter(tiles.values()))).shape[:2]
    if any(np.asarray(v).shape[:2] != shape for v in tiles.values()):
        return None
    f = max(1, min(shape) // 64)
    small_norm = []
    for v in tiles.values():
        sv = shrink(v, f)
        small_norm.append(sv / max(float(sv.mean()), 1e-9))
    small = np.median(np.stack(small_norm), axis=0) if len(small_norm) <= 64 else np.mean(np.stack(small_norm), axis=0)
    hs, ws = small.shape
    yy, xx = np.mgrid[:hs, :ws]
    u, v = (xx / max(ws - 1, 1)) * 2 - 1, (yy / max(hs - 1, 1)) * 2 - 1
    exps = [(i, j) for i in range(4) for j in range(4 - i)]
    M = np.stack([(u ** i * v ** j).ravel() for i, j in exps], axis=1)
    coef, *_ = np.linalg.lstsq(M, small.ravel(), rcond=None)
    U = (np.arange(shape[1]) / max(shape[1] - 1, 1)) * 2 - 1
    V = (np.arange(shape[0]) / max(shape[0] - 1, 1)) * 2 - 1
    shade = np.zeros(shape, dtype=float)
    for c, (i, j) in zip(coef, exps):
        shade += c * (V ** j)[:, None] * (U ** i)[None, :]
    shade /= float(shade.mean())
    if float(shade.max() - shade.min()) < 0.02:
        return None
    return (1.0 / np.clip(shade, 0.2, None)).astype(np.float32)


def flatten(tiles: dict) -> dict:
    """The detector's shading taken out: each tile's brightness normalised, their mean over all tiles smoothed into
    a shading map (the sample's own features average out over tiles), and every tile divided by it. Few tiles or
    a flat shading: unchanged."""
    inv = flatten_map(tiles)
    if inv is None:
        return tiles
    return {k: gray(v) * inv for k, v in tiles.items()}


def shrink(a, f: int) -> np.ndarray:
    """An image f times smaller (block means)."""
    arr = np.asarray(a)
    if arr.ndim == 3:
        arr = arr.mean(axis=-1, dtype=np.float64)
    if f <= 1:
        return np.asarray(arr, dtype=np.float64)
    return _bin(arr, f)


def blend(tiles: dict, pos: dict, tile_hw: tuple, *, inv_map: np.ndarray | None = None,
          gains: dict | None = None, clip_range: tuple[float, float] | None = None) -> np.ndarray:
    """The tiles placed at their positions, overlaps feathered (weights falling to the tile edges)."""
    h, w = tile_hw
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    x0, y0 = math.floor(min(xs)), math.floor(min(ys))
    W = int(math.ceil(max(xs) - x0)) + w
    H = int(math.ceil(max(ys) - y0)) + h
    acc = np.zeros((H, W), dtype=np.float32)
    wsum = np.zeros((H, W), dtype=np.float32)
    ramp = np.outer(np.minimum(np.arange(h) + 1, np.arange(h)[::-1] + 1),
                    np.minimum(np.arange(w) + 1, np.arange(w)[::-1] + 1)).astype(np.float32)
    for k, img in tiles.items():
        x, y = int(round(pos[k][0] - x0)), int(round(pos[k][1] - y0))
        g = _slice_tile(img, 0, h, 0, w, inv_map=inv_map,
                        gain=gains[k] if gains else 1.0,
                        clip_range=clip_range, dtype=np.float32)
        acc[y:y + h, x:x + w] += g * ramp
        wsum[y:y + h, x:x + w] += ramp
    out = acc / np.maximum(wsum, 1e-9)
    return out


# ----------------------------------------------------------------------------------------------------- particles

def otsu(a) -> float:
    """Otsu's threshold of an image (in its own units): scikit-image's, on 256 bins."""
    a = gray(a)
    if float(a.max()) == float(a.min()):
        return float(a.flat[0])
    from skimage.filters import threshold_otsu
    return float(threshold_otsu(a, nbins=256))


def smooth(a, k: int = 3) -> np.ndarray:
    """A k x k box average (k odd), edges held."""
    return ndimage.uniform_filter(gray(a), size=k, mode="nearest")


def label(mask) -> tuple[np.ndarray, int]:
    """Connected components of a boolean mask (4-neighbours): labels 1..n in raster order of each component's first
    pixel, 0 for background (scipy.ndimage.label)."""
    lab, n = ndimage.label(np.asarray(mask, dtype=bool))
    return lab.astype(np.int64), int(n)


def regions(lab: np.ndarray, n: int) -> list[dict]:
    """Per label: area (px), centroid (x, y px), the second moments' axes (px) and angle, and the bounding box
    (scikit-image's region properties; each pixel counted as a unit square: 1/12 px² added to the variances)."""
    if n == 0 or not np.any(lab):
        return []
    from skimage.measure import regionprops_table
    t = regionprops_table(lab, properties=("label", "area", "centroid", "moments_central", "bbox"))
    out = []
    for k in range(len(t["label"])):
        a = float(t["area"][k])
        vyy = t["moments_central-2-0"][k] / a + 1 / 12
        vxx = t["moments_central-0-2"][k] / a + 1 / 12
        vxy = t["moments_central-1-1"][k] / a
        tr, det = vxx + vyy, vxx * vyy - vxy * vxy
        d = math.sqrt(max(tr * tr / 4 - det, 0.0))
        l1, l2 = tr / 2 + d, max(tr / 2 - d, 0.0)
        out.append({"label": int(t["label"][k]), "area_px": int(a),
                    "cx": float(t["centroid-1"][k]), "cy": float(t["centroid-0"][k]),
                    "major_px": 4 * math.sqrt(l1), "minor_px": 4 * math.sqrt(l2),
                    "angle_deg": math.degrees(0.5 * math.atan2(2 * vxy, vxx - vyy)),
                    "bbox": [int(t["bbox-1"][k]), int(t["bbox-0"][k]), int(t["bbox-3"][k]) - 1,
                             int(t["bbox-2"][k]) - 1]})
    return out


def _fill_holes(mask: np.ndarray, max_fraction: float = 0.01) -> np.ndarray:
    """The mask with its small holes filled: background regions that do not touch the image's edge and are under
    max_fraction of the image (a grid's cells are holes too, and stay open)."""
    lab, n = label(~mask)
    if n == 0:
        return mask
    edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    small = np.flatnonzero(sizes <= max_fraction * mask.size)
    fill = np.setdiff1d(small, np.concatenate([edge, [0]]))
    return mask | np.isin(lab, fill)


def separate(mask: np.ndarray, min_diameter_px: float) -> tuple[np.ndarray, int]:
    """Touching particles apart: a watershed of the distance to the background from one marker per bulge (the
    distance's maxima at least h = max(2, a quarter of the smallest particle's diameter) above their saddle, so a
    rough edge does not cut a particle in two). A connected region is split only if every piece is a blob, its
    inscribed radius at least BLOB_MIN of its equivalent radius (a 3:1 crystal ~0.5, a bar segment ~0.2): a grid or a
    scratch across the field stays one region (and touches the edge). Regions with no marker keep their own label.
    2026-12-09 at the XL: baking soda as a packed layer, its grains touching, counted 69 'particles' on 17 % of
    the image (the crystals cover most of it); scikit-image's watershed, as the common recipe."""
    from skimage.morphology import h_maxima
    from skimage.segmentation import watershed
    comp, nc = ndimage.label(mask)
    if nc == 0:
        return comp.astype(np.int64), 0
    dist = ndimage.distance_transform_edt(mask)
    h = max(2.0, 0.25 * float(min_diameter_px))
    # one marker per bulge: a disc's maximum can come as a few tied pixels apart (h_maxima on a float map), which cut
    # a round particle in two halves (the K5 test's scan-banded disc); joined over a few pixels, within its region
    pk = h_maxima(dist, h).astype(bool)
    peaks = ndimage.binary_dilation(pk, iterations=max(2, int(0.25 * h))) & mask
    markers, nm = ndimage.label(peaks)
    ws = watershed(-dist, markers, mask=mask)
    if nm:
        idx = np.arange(1, nm + 1)
        r_in = np.asarray(ndimage.maximum(dist, ws, idx), float)
        area = np.bincount(ws.ravel(), minlength=nm + 1)[1:nm + 1].astype(float)
        owner = np.asarray(ndimage.maximum(comp, ws, idx), int)
        r_eq = np.sqrt(np.maximum(area, 1.0) / math.pi)
        thin = (r_in / r_eq) < BLOB_MIN
        keep_whole = np.zeros(nc + 1, bool)
        keep_whole[owner[thin & (area > 0)]] = True
        whole = keep_whole[comp] & mask
        ws = np.where(whole, 0, ws)
    rest = mask & (ws == 0)
    out = np.where(rest, 0, ws)
    rl, nr = ndimage.label(rest)
    out = np.where(rl > 0, rl + nm, out)
    max_lbl = int(out.max())
    if max_lbl > 0:
        present = np.bincount(out.ravel(), minlength=max_lbl + 1) > 0
        present[0] = False
        lut = np.zeros(max_lbl + 1, dtype=np.int64)
        n_lbl = int(present.sum())
        lut[present] = np.arange(1, n_lbl + 1, dtype=np.int64)
        out = lut[out]
    else:
        n_lbl = 0
    return out.astype(np.int64, copy=False), n_lbl


BLOB_MIN = 0.35


def particles(img, pixel_um: float, threshold="auto", min_diameter_um: float = 1.0, exclude_edge: bool = True,
              max_particles: int = 200, split: bool = True) -> dict:
    """Bright particles of a BSD image (K5 at the XL, 2026-12-02: rough agglomerates on carbon, with bright scan
    bands across the background, came out as fragments). The image smoothed over about half the smallest particle;
    with "low", each row's background level (its 10th percentile, a running median over ~30 rows) taken out, which
    removes the bands; a threshold: "auto" Otsu's (bright, clean particles: tungsten, which a lower one merged into chains and
    joined to charging streaks), "low" halfway between the background's level and Otsu's (rough particles whose
    shaded sides sit between), "dim" Otsu's within the darker class (particles of different brightness on a dark
    substrate), or a fraction of the range; small holes filled; connected regions, touching ones split apart
    (separate(); split=False: not). Sizes: the equivalent circle diameter, the
    major and minor axes (from the second moments). Positions: pixels from the image centre (x right, y down). The
    largest first."""
    a = gray(img)
    k = max(3, min(15, int(0.5 * min_diameter_um / pixel_um) | 1))
    s = smooth(a, k)
    if threshold in ("low", "dim"):
        # the scan's bands out (a grid's bars running across the field would go too: only with "low")
        rp = np.percentile(s, 10, axis=1)
        rpm = running_median(rp, 15)
        s = s - rpm[:, None] + float(np.median(rpm))
    lo, hi = float(s.min()), float(s.max())
    if threshold in (None, "auto"):
        t = otsu(s)
    elif threshold == "low":
        t_o = otsu(s)
        b = s[s <= t_o]
        level = float(np.median(b)) if b.size else lo
        t = level + 0.5 * (t_o - level)
    elif threshold == "dim":
        # two-level: Otsu again within the darker class: dim material apart from the dark substrate (2026-12-03,
        # rock salt: crystals of different brightness, Otsu's kept only the brightest)
        t_o = otsu(s)
        b = s[s <= t_o]
        t = otsu(b) if b.size > 16 and float(b.max() - b.min()) > 1e-6 else t_o
    else:
        t = lo + float(threshold) * (hi - lo)
    raw = s > t
    mask = _fill_holes(raw)
    lab, n = (separate(mask, min_diameter_um / pixel_um) if split else label(mask))
    regs = regions(lab, n)
    h, w = a.shape
    out, edge, small = [], 0, 0
    for r in regs:
        d_um = 2 * math.sqrt(r["area_px"] / math.pi) * pixel_um
        x0, y0, x1, y1 = r["bbox"]
        if exclude_edge and (x0 == 0 or y0 == 0 or x1 == w - 1 or y1 == h - 1):
            edge += 1
            continue
        if d_um < min_diameter_um:
            small += 1
            continue
        out.append({"diameter_um": round(d_um, 3), "major_um": round(r["major_px"] * pixel_um, 3),
                    "minor_um": round(r["minor_px"] * pixel_um, 3),
                    "aspect": round(r["major_px"] / r["minor_px"], 3) if r["minor_px"] > 0 else None,
                    "angle_deg": round(r["angle_deg"], 1), "area_um2": round(r["area_px"] * pixel_um ** 2, 3),
                    "x_px": round(r["cx"], 2), "y_px": round(r["cy"], 2),
                    "dx_um": round((r["cx"] - (w - 1) / 2) * pixel_um, 3),
                    "dy_um": round((r["cy"] - (h - 1) / 2) * pixel_um, 3), "label": r["label"]})
    out.sort(key=lambda p: -p["diameter_um"])
    kept = out[:max_particles]
    byl = {r["label"]: r for r in regs}
    for p in kept:
        # where a spot spectrum should go: the point deepest inside the particle's own bright material, not the
        # centroid, which for an irregular cluster can fall on the substrate between its crystals (L5 at the XL,
        # 2026-12-02: a W cluster of aspect 1.8 gave C and O only at its centroid)
        x0, y0, x1, y1 = byl[p["label"]]["bbox"]
        m = raw[y0:y1 + 1, x0:x1 + 1] & (lab[y0:y1 + 1, x0:x1 + 1] == p["label"])
        ix, iy = _inside_point(m, p["x_px"] - x0, p["y_px"] - y0)
        p["spot_x_px"], p["spot_y_px"] = float(ix + x0), float(iy + y0)
        p["spot_dx_um"] = round((ix + x0 - (w - 1) / 2) * pixel_um, 3)
        p["spot_dy_um"] = round((iy + y0 - (h - 1) / 2) * pixel_um, 3)
    ds = np.array([p["diameter_um"] for p in kept]) if kept else np.array([])
    stats = ({"count": len(kept), "mean_um": round(float(ds.mean()), 3), "median_um": round(float(np.median(ds)), 3),
              "d10_um": round(float(np.percentile(ds, 10)), 3), "d90_um": round(float(np.percentile(ds, 90)), 3),
              "min_um": round(float(ds.min()), 3), "max_um": round(float(ds.max()), 3),
              "area_fraction": round(float(sum(p["area_um2"] for p in kept)) / (w * h * pixel_um ** 2), 4)}
             if kept else {"count": 0})
    return {"particles": kept, "stats": stats, "threshold": round(t, 4), "found": n, "edge_dropped": edge,
            "small_dropped": small, "more_than_max": max(0, len(out) - max_particles), "labels": lab}


def running_median(v, half: int):
    """The median of v over i-half..i+half at each i, the window shortened at the ends (not padded): scipy's filter
    inside, the ends' few windows one by one (2026.12.10.14: .12's mode "nearest" padded them with the end value)."""
    v = np.asarray(v, dtype=float)
    out = ndimage.median_filter(v, size=2 * half + 1, mode="nearest")
    for i in sorted({*range(min(half, len(v))), *range(max(0, len(v) - half), len(v))}):
        out[i] = np.median(v[max(0, i - half):i + half + 1])
    return out


def _inside_point(m: np.ndarray, cx: float, cy: float) -> tuple[int, int]:
    """The pixel of mask m furthest from its edge (4-neighbour erosion; of the deepest, the one nearest (cx, cy)).
    The centroid when m is empty."""
    if not m.any():
        return int(round(cx)), int(round(cy))
    padded = np.pad(m.astype(bool, copy=False), 1, mode="constant", constant_values=False)
    dist = ndimage.distance_transform_cdt(padded, metric="taxicab")[1:-1, 1:-1]
    ys, xs = np.nonzero(dist == dist.max())
    k = int(np.argmin((xs - cx) ** 2 + (ys - cy) ** 2))
    return int(xs[k]), int(ys[k])


def exposure(img) -> dict | None:
    """The share of an integer image's pixels at its full scale's top (saturated) and at 0 (black); None for an
    image that is not integer (no full scale to judge by)."""
    a = np.asarray(img)
    if a.dtype.kind not in "ui" or a.size == 0:
        return None
    top = np.iinfo(a.dtype).max
    g = a if a.ndim == 2 else a.max(axis=-1)
    return {"saturated": round(float(np.mean(g >= top)), 4), "black": round(float(np.mean(g <= 0)), 4)}


def _hist_median(d: np.ndarray, nbins: int) -> float:
    cnt = np.bincount(d.ravel(), minlength=nbins)
    cdf = np.cumsum(cnt)
    n = int(cdf[-1])
    if n == 0:
        return 0.0
    m1 = int(np.searchsorted(cdf, (n - 1) // 2 + 1))
    m2 = int(np.searchsorted(cdf, n // 2 + 1))
    return 0.5 * (m1 + m2)


def tile_metrics(img) -> dict:
    """Numbers that help choose among tiles (phase 5's contact sheet), each discounting the pixel noise (2026-12-03:
    the noise of an unfocused paper overview at 5.3 kV scored as sharp as crisp tiles):
    sharpness: the detail's gradient energy against the tile's own contrast, on 4 x 4 bins, with the noise's share
    taken out (0 noise or blur; ~0.3 some edges; ~1 dense crisp detail); snr: the contrast against the binned noise
    (under ~10: mostly noise); contrast ((p99 - p1) of the binned tile / the full scale); coverage (the fraction above
    Otsu's threshold: bright material on a dark substrate)."""
    raw = np.asarray(img)
    integer = raw.dtype.kind in "ui"
    if raw.size == 0 or raw.ndim < 2 or min(raw.shape[:2]) < 16:
        return {"sharpness": 0.0, "snr": 0.0, "contrast": 0.0, "coverage": 0.0}
    fast_u = integer and raw.ndim == 2 and raw.dtype in (np.uint8, np.uint16)
    a = raw if fast_u else gray(raw)
    a_max = float(a.max())
    a_min = float(a.min())
    full = 255.0 if a_max <= 255 else 65535.0
    # analysis.gray() returns float64 even for uint8/uint16 tiles; whole-count arrays > 1 still have 1-count rounding
    # and hard 0/full clipping, so apply the same quantization floor and clipping guard (2026.12.22.6).
    is_counts = integer or (a_max > 1.0 and bool(np.all(a == np.floor(a))))
    k = 4
    h, w = a.shape
    hk, wk = h // k * k, w // k * k
    if h // k >= 2 and w // k >= 2:
        # Single scan of a: even/odd line bins give both binned noise and exact 4x4 block mean b = 0.5 * (ev + od)
        ev = a[0:hk:2, :wk].reshape(h // k, k // 2, w // k, k).mean(axis=(1, 3), dtype=np.float64)
        od = a[1:hk:2, :wk].reshape(h // k, k // 2, w // k, k).mean(axis=(1, 3), dtype=np.float64)
        b = 0.5 * (ev + od)
    else:
        ev = od = None
        b = a[:hk, :wk].reshape(h // k, k, w // k, k).mean(axis=(1, 3), dtype=np.float64)
    # the noise from neighbours on both axes, the larger: along a scan line neighbours share noise (M11 at the XL,
    # 2026-12-04: pure noise at WD 3.3 mm, correlated 0.27 along the line, scored sharpness 1.7, sharper than the
    # carbon it left; between lines it is independent)
    if fast_u:
        nbins = 256 if a.dtype == np.uint8 else 65536
        dx = np.maximum(a[:, 1:], a[:, :-1]) - np.minimum(a[:, 1:], a[:, :-1])
        dy = np.maximum(a[1:, :], a[:-1, :]) - np.minimum(a[1:, :], a[:-1, :])
        med_d = max(_hist_median(dx, nbins), _hist_median(dy, nbins))
    else:
        med_d = max(float(np.median(np.abs(np.diff(a, axis=1)))),
                    float(np.median(np.abs(np.diff(a, axis=0)))))
    sig = 1.4826 * med_d / math.sqrt(2.0)
    if is_counts:
        # at least the rounding to whole counts (2026-12-03: 8-frame W images, most neighbours equal: noise 0, snr 1e11)
        sig = max(sig, 1.0 / math.sqrt(12.0))
    sb = sig / k
    if ev is not None:
        sb = max(sb, 1.4826 * float(np.median(np.abs(ev - od))) / 2.0)
    lo, hi = np.percentile(b, [1, 99])
    spread = max(float(hi - lo), 1e-9)
    g2 = float((np.diff(b, axis=1) ** 2).mean() + (np.diff(b, axis=0) ** 2).mean())
    detail = math.sqrt(max(0.0, g2 - 4.4 * sb * sb))       # 10% over the noise's own share: its scatter
    t = otsu(b)
    # an image mostly at its top or bottom value says nothing about focus (M11 at the XL with .12, 2026-12-04: the
    # check at the Phenom's false end was 62 % white; with most neighbours equal there the noise read as none and the
    # noise as detail: 0.91); scored 0, the share said
    if integer:
        clipped = float(max((a >= a_max).mean(), (a <= a_min).mean()))
    elif is_counts:
        clipped = float(max((a >= full).mean(), (a <= 0.0).mean()))
    else:
        clipped = 0.0
    if clipped > 0.25 or hi - lo <= 1e-3 * full:
        # nothing between the 1st and 99th percentile: a blank tile (2026-12-09 at the XL: a black first tile scored
        # sharpness 7 657 781, its spread ~0)
        blank = hi - lo <= 1e-3 * full
        return {"sharpness": 0.0, "snr": 0.0 if blank else round(spread / max(sb, 1e-9), 1),
                "contrast": round(spread / full, 3), "coverage": 0.0, "clipped": round(clipped, 3)}
    return {"sharpness": round(7.0 * detail / spread, 3), "snr": round(spread / max(sb, 1e-9), 1),
            "contrast": round(spread / full, 3),
            "coverage": round(float((b > t).mean()), 3) if hi - lo > 0.02 * full else 0.0}


def outline(img, lab: np.ndarray, keep: set) -> np.ndarray:
    """An RGB copy of the image with the kept particles' outlines in colour."""
    a = gray(img)
    g8 = np.clip((a - a.min()) / max(float(np.ptp(a)), 1e-9) * 255.0, 0, 255).astype(np.uint8)
    rgb = np.stack([g8, g8, g8], axis=-1)
    m = np.isin(lab, list(keep)) if keep else np.zeros(lab.shape, bool)
    edge = m & ~(np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1))
    rgb[edge] = [255, 89, 0]
    return rgb


# ----------------------------------------------------------------------------------------------------- grid period

def _highpass(prof: np.ndarray, expect: float) -> np.ndarray:
    k = max(3, int(round(expect)) | 1)
    hp = prof - ndimage.uniform_filter1d(np.asarray(prof, dtype=float), k, mode="nearest")
    return -hp if -hp.min() > hp.max() else hp


def _midway(prof: np.ndarray, per: float, off: float, expect: float) -> float:
    """How strong the profile is midway between the fitted lines, against the lines themselves (a grid twice as
    fine as the pitch given shows lines there too: ~1; a true fit: ~0)."""
    hp = _highpass(prof, min(expect, per))
    n = len(hp)
    w = max(1, int(0.1 * per))
    at, mid = [], []
    for k in range(-1, int(n / per) + 2):
        for lst, c in ((at, off + k * per), (mid, off + (k + 0.5) * per)):
            i = int(round(c))
            if w <= i < n - w:
                lst.append(float(hp[i - w:i + w + 1].max()))
    if not at or not mid or np.median(at) <= 0:
        return 0.0
    return float(max(np.median(mid), 0.0) / np.median(at))


def _line_positions(prof: np.ndarray, expect: float) -> np.ndarray:
    """Sub-pixel centres of a grid's lines in a 1-D profile: the profile less its running mean over one period
    (bright or dark lines, whichever stands out more), local maxima at least 0.6 periods apart, each refined by the
    centroid of its top."""
    n = len(prof)
    k = max(3, int(round(expect)) | 1)
    pad = np.pad(prof, k // 2, mode="edge")
    run = np.convolve(pad, np.ones(k) / k, mode="valid")[:n]
    hp = prof - run
    if -hp.min() > hp.max():
        hp = -hp
    thr = hp.mean() + 1.0 * hp.std()
    cand = [i for i in range(1, n - 1) if hp[i] >= hp[i - 1] and hp[i] > hp[i + 1] and hp[i] > thr]
    cand.sort(key=lambda i: -hp[i])
    keep = []
    for i in cand:
        if all(abs(i - j) >= 0.6 * expect for j in keep):
            keep.append(i)
    out = []
    half = max(1, int(expect * 0.08))
    for i in sorted(keep):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        wts = np.clip(hp[lo:hi] - thr, 0, None)
        if wts.sum() > 0 and i - half >= 0 and i + half < n:
            out.append(float((np.arange(lo, hi) * wts).sum() / wts.sum()))
    return np.array(out)


def _fit_period(pos: np.ndarray, expect: float) -> tuple[float, float, int, float, float]:
    """The period from line positions, robust to a stray line (a row of particles, a scratch): a first period from
    the median spacing of neighbouring lines that are about a period apart; each line numbered by it; a straight-line
    fit; lines more than 10 % of a period off the fit dropped, and the fit again. Returns (period, offset, lines
    used, their scatter as a fraction of the period, the share of neighbouring lines one period apart: a grid
    fitted at half its pitch has every other line missing)."""
    if len(pos) < 2:
        return float("nan"), float("nan"), len(pos), float("nan"), 0.0
    d = np.diff(pos)
    near = d[(d > 0.6 * expect) & (d < 1.4 * expect)]
    per = float(np.median(near)) if len(near) else float(expect)
    # the grid's phase: the circular mean of the positions modulo the period (one stray line hardly moves it);
    # lines far from it are dropped before the first fit
    ph = np.angle(np.mean(np.exp(2j * np.pi * pos / per))) / (2 * np.pi) * per
    k0 = np.round((pos - ph) / per)
    keep = np.abs(pos - ph - k0 * per) < 0.1 * per
    if keep.sum() < 2:
        keep = np.ones(len(pos), bool)
    off = float(pos[0])
    for _ in range(3):
        k = np.round((pos - ph) / per)
        A_ = np.vstack([k[keep], np.ones(keep.sum())]).T
        (per, off), *_ = np.linalg.lstsq(A_, pos[keep], rcond=None)
        res = np.abs(pos - (k * per + off))
        new = res < 0.1 * per
        # one line per number: the closest
        for kk in np.unique(k[new]):
            sel = np.flatnonzero(new & (k == kk))
            if len(sel) > 1:
                best = sel[np.argmin(res[sel])]
                new[sel] = False
                new[best] = True
        if new.sum() < 2 or np.array_equal(new, keep):
            keep = new if new.sum() >= 2 else keep
            break
        keep = new
    k = np.round((pos - ph) / per)
    rms = float(np.sqrt(np.mean((pos[keep] - (k[keep] * per + off)) ** 2))) / per if keep.sum() else float("nan")
    steps = np.diff(np.sort(k[keep]))
    ones = float(np.mean(steps == 1)) if len(steps) else 0.0
    return float(per), float(off), int(keep.sum()), rms, ones


def grid_period(img, expect_px: float, tol: float = 0.25) -> dict:
    """A square grid's period (px) along x and y and its rotation (degrees), from the positions of its lines:
    the column and row averages give the vertical and horizontal lines; their positions, numbered by the expected
    period (the grid's pitch over the pixel size the Phenom reports), fit a straight line whose slope is the period.
    Rotation: the vertical lines' shift between the image's top and bottom halves."""
    a = gray(img)
    h, w = a.shape
    cx, cy = a.mean(axis=0), a.mean(axis=1)
    lx = _line_positions(cx, expect_px)
    ly = _line_positions(cy, expect_px)
    px_x, off_t, nx, rx, ox = _fit_period(lx, expect_px)
    px_y, off_y, ny, ry, oy = _fit_period(ly, expect_px)
    mid = max(_midway(cx, px_x, off_t, expect_px), _midway(cy, px_y, off_y, expect_px)) \
        if np.isfinite(px_x) and np.isfinite(px_y) else 0.0
    top = _line_positions(a[: h // 2].mean(axis=0), expect_px)
    bot = _line_positions(a[h // 2:].mean(axis=0), expect_px)
    shifts = []
    for t in top:
        d = bot - t
        j = int(np.argmin(np.abs(d))) if len(d) else None
        if j is not None and abs(d[j]) < 0.3 * expect_px:
            shifts.append(float(d[j]))
    dx = float(np.median(shifts)) if shifts else 0.0
    ang = math.degrees(math.atan2(-dx, h / 2))
    # a grid: at least 3 lines each way, most of the lines found on the period, little scatter, the two axes alike
    ok = (nx >= 3 and ny >= 3 and abs(px_x / expect_px - 1) < tol and abs(px_y / expect_px - 1) < tol
          and nx >= 0.7 * len(lx) and ny >= 0.7 * len(ly) and rx < 0.02 and ry < 0.02
          and abs(px_x / px_y - 1) < 0.05 and ox >= 0.7 and oy >= 0.7 and mid < 0.5)
    return {"period_x_px": round(px_x, 4), "period_y_px": round(px_y, 4),
            "period_px": round((px_x + px_y) / 2, 4), "angle_deg": round(ang, 3),
            "lines": [nx, ny], "lines_found": [len(lx), len(ly)], "scatter": [round(rx, 4), round(ry, 4)],
            "midway": round(mid, 3), "ok": bool(ok)}
