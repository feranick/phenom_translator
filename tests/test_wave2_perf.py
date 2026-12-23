"""Wave 2 optimization tests: exact numerical equivalence, memory safety, and cache invariants across
render, analysis, relief, overlay, eds, images, and viewer."""
from __future__ import annotations

import math
import warnings

import numpy as np
from scipy.optimize import nnls

from phenom_translator import analysis, config, eds, fake, images, overlay, relief, render, store, viewer


# ---- Wave 2A: render, analysis, relief ------------------------------------------------------------------------------

def test_render_preview_zero_copy_matches_float_reference():
    rng = np.random.default_rng(101)
    for dtype, hi in ((np.uint8, 256), (np.uint16, 65536)):
        for shape in ((513, 777), (512, 512, 3)):
            arr = rng.integers(0, hi, shape, dtype=dtype)
            got = render.preview(arr, 200)
            n = int(math.ceil(max(shape[0], shape[1]) / 200))
            h, w = (shape[0] // n) * n, (shape[1] // n) * n
            ref = arr[:h, :w].astype(np.float64).reshape(h // n, n, w // n, n, *shape[2:]).mean(axis=(1, 3)).astype(dtype)
            assert got.dtype == dtype and np.array_equal(got, ref)


def test_tile_metrics_hist_median_matches_float_reference():
    rng = np.random.default_rng(102)
    yy, xx = np.mgrid[:192, :256]
    feat = 40.0 * np.sin(xx / 7.0) * np.cos(yy / 9.0)
    for dtype, hi in ((np.uint8, 255), (np.uint16, 65535)):
        scale = hi / 255.0
        img = np.clip(np.round((120.0 + feat + rng.normal(0.0, 6.0, (192, 256))) * scale), 0, hi).astype(dtype)
        m_fast = analysis.tile_metrics(img)
        m_ref = analysis.tile_metrics(img.astype(np.float64))
        for k in ("sharpness", "snr", "contrast", "coverage"):
            assert m_fast[k] == m_ref[k], (dtype, k, m_fast, m_ref)


def test_stitch_tarjan_bridges_matches_union_find():
    def uf_bridges(n: int, edges: list[tuple[int, int, int]]) -> set[int]:
        out = set()
        for skip, u0, v0 in edges:
            root = list(range(n))

            def find(x):
                while root[x] != x:
                    root[x] = root[root[x]]
                    x = root[x]
                return x

            for eid, u, v in edges:
                if eid != skip:
                    root[find(u)] = find(v)
            if find(u0) != find(v0):
                out.add(skip)
        return out

    graphs = [
        # Tree: every edge is a bridge
        (5, [(0, 0, 1), (1, 1, 2), (2, 1, 3), (3, 3, 4)]),
        # Simple cycle: no bridges
        (4, [(0, 0, 1), (1, 1, 2), (2, 2, 3), (3, 3, 0)]),
        # Two triangles joined by a bridge + pendant + disconnected component
        (9, [(10, 0, 1), (11, 1, 2), (12, 2, 0), (13, 2, 3), (14, 3, 4),
             (15, 4, 5), (16, 5, 3), (17, 5, 6), (18, 7, 8)]),
        # 3x3 grid missing one corner edge
        (9, [(0, 0, 1), (1, 1, 2), (2, 3, 4), (3, 4, 5), (4, 6, 7),
             (5, 0, 3), (6, 1, 4), (7, 2, 5), (8, 3, 6), (9, 4, 7), (10, 5, 8)]),
    ]
    for n, edges in graphs:
        assert analysis._bridges(n, edges) == uf_bridges(n, edges)


def test_lazy_stitch_and_blend_to_preserve_uint8_tiles_and_match_eager_pipeline():
    rng = np.random.default_rng(103)
    H, W = 520, 520
    canvas = 100.0 + rng.normal(0.0, 12.0, (H, W))
    yy, xx = np.mgrid[:H, :W]
    for _ in range(70):
        cx, cy = rng.uniform(25, W - 25), rng.uniform(25, H - 25)
        r = rng.uniform(6, 15)
        canvas += rng.uniform(25, 70) * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r))

    tw, th, step = 160, 160, 120
    tyy, txx = np.mgrid[:th, :tw]
    u, v = (txx / (tw - 1)) * 2 - 1, (tyy / (th - 1)) * 2 - 1
    shading = 1.0 - 0.22 * (u ** 2 + v ** 2) + 0.08 * u
    tile_scale = {(0, 0): 1.0, (1, 0): 0.85, (2, 0): 1.12,
                  (0, 1): 0.92, (1, 1): 1.08, (2, 1): 0.96}

    tiles, nominal = {}, {}
    for j in range(2):
        for i in range(3):
            tx, ty = 30 + i * step, 30 + j * step
            nominal[(i, j)] = (float(tx), float(ty))
            raw = canvas[ty:ty + th, tx:tx + tw] * shading * tile_scale[(i, j)]
            tiles[(i, j)] = np.clip(np.round(raw), 0, 255).astype(np.uint8)

    st = analysis.stitch(tiles, nominal, (th, tw), flat=True)
    # Native uint8 tiles preserved in memory (no float64 duplication)
    assert all(arr.dtype == np.uint8 for arr in st["tiles"].values())
    assert st["flat_field"] is True and st["flat_inv"] is not None
    assert st["gains"] is not None and st["tile_gains_map"] is not None

    # Compare lazy blend_to against explicitly materialized float tiles
    lo, hi = float(st["mosaic"].min()), float(st["mosaic"].max())
    lazy_full = analysis.blend_to(
        st["tiles"], st["pos"], (th, tw), lo, hi, np.uint8,
        inv_map=st["flat_inv"], gains=st["tile_gains_map"], clip_range=st["clip_range"],
    )
    eager_tiles = {}
    for k, arr in st["tiles"].items():
        g = arr.astype(np.float32) * st["flat_inv"] * st["tile_gains_map"][k]
        if st["clip_range"] is not None:
            g = np.clip(g, st["clip_range"][0], st["clip_range"][1])
        eager_tiles[k] = g
    eager_full = analysis.blend_to(eager_tiles, st["pos"], (th, tw), lo, hi, np.uint8)
    assert np.array_equal(lazy_full, eager_full)


def test_separate_bincount_lut_produces_contiguous_int64_labels():
    yy, xx = np.mgrid[:120, :120]
    mask = ((xx - 35) ** 2 + (yy - 40) ** 2 < 20 ** 2) | ((xx - 65) ** 2 + (yy - 40) ** 2 < 20 ** 2)
    mask |= ((xx - 90) ** 2 + (yy - 90) ** 2 < 14 ** 2)
    lab, n = analysis.separate(mask, min_diameter_px=12.0)
    assert lab.dtype == np.int64 and n >= 2
    assert list(np.unique(lab)) == list(range(n + 1))


def test_relief_normal_grads_reuse_and_event_driven_webgl():
    rng = np.random.default_rng(104)
    yy, xx = np.mgrid[:128, :128]
    normal = 120.0 + 40.0 * np.exp(-((xx - 64) ** 2 + (yy - 64) ** 2) / 180.0) + rng.normal(0, 2, (128, 128))
    gy, gx = np.gradient(normal)
    ew = np.roll(np.roll(-gx, 3, axis=1), -2, axis=0)
    ns = np.roll(np.roll(gy, -2, axis=1), 4, axis=0)

    grads = relief._normal_grads(normal)
    s1, sh1 = relief.align_slope(ew, normal, "EastWest")
    s2, sh2 = relief.align_slope(ew, None, "EastWest", normal_grads=grads)
    assert sh1 == sh2 and np.array_equal(s1, s2)
    s3, sh3 = relief.align_slope(ns, normal, "NorthSouth")
    s4, sh4 = relief.align_slope(ns, None, "NorthSouth", normal_grads=grads)
    assert sh3 == sh4 and np.array_equal(s3, s4)

    u8 = np.clip(normal, 0, 255).astype(np.uint8)
    # 2026.12.22.10: an 8-bit image is stretched like a float one (not passed through); a texture made once is
    tex = relief._texture_u8(u8, 1536)
    assert relief._texture_u8(tex, 1536) is tex
    assert np.array_equal(tex, relief._texture_u8(u8.astype(float), 1536))

    html = relief.page(u8, np.linspace(0, 1, 64 * 64).reshape(64, 64), [100.0, 100.0], "t", "topography")
    assert "function needDraw()" in html and "LR0=" in html and "Math.sin(yaw)*0" not in html


# ---- Wave 2B: overlay point-space LUT & single-pass choose ----------------------------------------------------------

def _ref_paint_f64(base_u8, norm_maps, names, cols, mode, opacity):
    out = np.stack([base_u8] * 3, axis=-1).astype(np.float64)
    if names and mode == "dominant":
        stack = np.stack([norm_maps[el] for el in names])
        k = stack.argmax(axis=0)
        top = stack.max(axis=0)
        a = np.where(top >= overlay.DOMINANT_MIN, opacity, 0.0)[..., None]
        col = np.asarray([cols[el] for el in names], float)[k]
        out = out * (1.0 - a) + col * a
    elif names:
        a = np.stack([opacity * norm_maps[el] for el in names])
        tot = a.sum(axis=0)
        mix = np.tensordot(a, np.asarray([cols[el] for el in names], float), axes=(0, 0)) / np.maximum(tot, 1e-9)[..., None]
        alpha = np.minimum(opacity, tot)[..., None]
        out = out * (1.0 - alpha) + mix * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def test_overlay_point_lut_matches_pixel_reference_grid_and_montage():
    rng = np.random.default_rng(105)
    base = rng.integers(20, 230, (180, 240), dtype=np.uint8)
    xs = list(np.linspace(-0.35, 0.35, 6))
    ys = list(np.linspace(-0.25, 0.25, 5))
    maps = {
        "Fe": rng.uniform(0, 600, (5, 6)),
        "O": rng.uniform(0, 400, (5, 6)),
        "W": rng.uniform(0, 900, (5, 6)),
    }
    cols_list = [overlay.PALETTE[0], overlay.PALETTE[1], overlay.PALETTE[2]]
    cols_map = dict(zip(["Fe", "O", "W"], cols_list))
    i, j, fx, fy = overlay._cells(base.shape, xs, ys, 0.8, 0.6)
    inside = (j[:, None] >= 0) & (i[None, :] >= 0)
    ic, jc = np.clip(i, 0, None), np.clip(j, 0, None)

    for smooth in (False, True):
        ref_norm = {}
        for el in ("Fe", "O", "W"):
            lo, hi = overlay._range(maps[el])
            v = np.clip((maps[el] - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
            pix = overlay._smooth(v, xs, ys, fx, fy) if smooth else v[jc][:, ic]
            ref_norm[el] = np.where(inside, pix, 0.0)
        for mode in ("blend", "dominant"):
            for els in (["Fe", "O", "W"], ["W"]):
                sub_cols = [cols_map[e] for e in els]
                got, _ = overlay.compose(base, maps, xs, ys, 0.8, 0.6, elements=els, mode=mode,
                                         smooth=smooth, colors=sub_cols, opacity=0.6)
                ref = _ref_paint_f64(base, ref_norm, els, cols_map, mode, 0.6)
                diff = np.abs(got.astype(int) - ref.astype(int))
                assert int(diff.max()) <= 1 and float(diff.mean()) < 0.05
                # Pixels outside grid must be bit-identical grey
                assert np.array_equal(got[~inside], ref[~inside])

    # Montage compose_index path
    idx = np.full(base.shape, -1, dtype=np.int32)
    idx[20:160, 30:210] = rng.integers(0, 30, (140, 180), dtype=np.int32)
    vals = {el: m.reshape(-1) for el, m in maps.items()}
    ref_m_norm = {}
    for el in ("Fe", "O", "W"):
        lo, hi = overlay._range(vals[el])
        v = np.clip((vals[el] - lo) / (hi - lo if hi > lo else 1.0), 0, 1)
        ref_m_norm[el] = np.where(idx >= 0, v[np.clip(idx, 0, None)], 0.0)
    for mode in ("blend", "dominant"):
        got, _ = overlay.compose_index(base, vals, idx, elements=["Fe", "O", "W"], mode=mode,
                                       colors=cols_list, opacity=0.6)
        ref = _ref_paint_f64(base, ref_m_norm, ["Fe", "O", "W"], cols_map, mode, 0.6)
        diff = np.abs(got.astype(int) - ref.astype(int))
        assert int(diff.max()) <= 1 and float(diff.mean()) < 0.05
        assert np.array_equal(got[idx < 0], ref[idx < 0])


def test_overlay_write_calls_choose_once(tmp_path, monkeypatch):
    rng = np.random.default_rng(106)
    arr = rng.integers(30, 210, (128, 128), dtype=np.uint8)
    xs, ys = list(np.linspace(-0.4, 0.4, 4)), list(np.linspace(-0.4, 0.4, 4))
    maps = {"Fe": rng.uniform(0, 400, (4, 4)), "O": rng.uniform(0, 200, (4, 4))}
    calls = {"n": 0}
    orig = overlay.choose

    def spy(*a, **kw):
        calls["n"] += 1
        return orig(*a, **kw)

    monkeypatch.setattr(overlay, "choose", spy)
    overlay.write(tmp_path, "ov", "ov", arr, maps, xs, ys, 0.8, 0.8, hfw_um=50.0)
    assert calls["n"] == 1


# ---- Wave 2C: eds, images, viewer -----------------------------------------------------------------------------------

def test_eds_background_vectorized_matches_loop_reference():
    sp = fake.eds_spectrum({"Fe": 0.4, "Cr": 0.2, "Ni": 0.2, "O": 0.2}, 15.0, 4.0, seed=7)
    y = np.asarray(sp["counts"], dtype=float)
    e = eds.energies(sp)
    mn = float(sp["mn_fwhm_ev"])

    got = eds.background(y, e, mn)

    # Exact reference loop for the running quiet-channel median lift
    disp = float(e[1] - e[0])
    v = np.log(np.log(np.sqrt(eds._smooth(y, 7) + 1.0) + 1.0) + 1.0)
    m = np.maximum(1, np.round(1.5 * eds.fwhm(e, mn) / disp)).astype(int)
    n = len(v)
    for p in range(1, int(m.max()) + 1):
        mid = v[p:n - p]
        mask = m[p:n - p] >= p
        if mask.any():
            avg = 0.5 * (v[:n - 2 * p] + v[2 * p:])
            v[p:n - p] = np.where(mask, np.minimum(mid, avg), mid)
    bg = np.maximum((np.exp(np.exp(v) - 1.0) - 1.0) ** 2 - 1.0, 0.0)
    r = y - bg
    quiet = r < 3.0 * np.sqrt(bg + 1.0)
    half = np.maximum(2, np.round(2.0 * eds.fwhm(e, mn) / disp)).astype(int)
    grid = np.arange(0, n, 4)
    med = np.array([
        float(np.median(r[max(0, i - half[i]):min(n, i + half[i] + 1)][quiet[max(0, i - half[i]):min(n, i + half[i] + 1)]]))
        if quiet[max(0, i - half[i]):min(n, i + half[i] + 1)].sum() >= 3 else 0.0
        for i in grid
    ])
    ref = bg + np.clip(np.interp(np.arange(n), grid, med), 0.0, 1.5 * np.sqrt(bg + 1.0))
    assert np.allclose(got, ref, atol=1e-12)


def test_eds_fit_batch_gram_cholesky_matches_direct_nnls_and_no_warnings():
    names = ["C", "O", "Mo", "S", "Fe", "W"]  # includes overlapping Mo L / S K + absent elements per point
    corr = {"offset_ev": 12.0, "gain": 1.0}
    cube = {
        (0, 0): fake.eds_spectrum({"Mo": 0.6, "S": 0.4}, 15.0, 2.0, seed=11)["counts"],
        (1, 0): fake.eds_spectrum({"Fe": 0.7, "O": 0.3}, 15.0, 2.0, seed=12)["counts"],
        (0, 1): fake.eds_spectrum({"W": 0.8, "C": 0.2}, 15.0, 2.0, seed=13)["counts"],
        (1, 1): np.zeros(2048, dtype=float),
    }
    total_counts = sum(cube.values())
    total = {"counts": total_counts, "offset_ev": -12.0, "ev_per_ch": 10.0, "kv": 15.0,
             "live_s": 8.0, "real_s": 8.8, "mn_fwhm_ev": 130.0, "meta": {}}
    e = eds.energies(total)
    bg_sum = eds.background(total_counts, e, 130.0)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        got = eds.fit_batch(cube, total, names, bg_sum, corr=corr)
        cal = eds.calibrate(fake.eds_spectrum({"Cu": 0.5, "Al": 0.5}, 15.0, 8.0, seed=14), ["Cu", "Al"])
        assert cal["ok"]

    # Compare directly against unreduced scipy.optimize.nnls(A, b)
    fams, sel, cols_T = eds._basis(e, 10.0, 15.0, 130.0, names, corr, 200.0)
    G = cols_T[sel]
    tot_sum = float(total_counts.sum())
    for key, c in cube.items():
        y = np.asarray(c, dtype=float)
        wts = 1.0 / np.sqrt(np.maximum(y[sel], 1.0))
        scale = float(y.sum()) / tot_sum
        coef_ref, _ = nnls(G * wts[:, None], (y - bg_sum * scale)[sel] * wts, maxiter=50 * G.shape[1])
        best_ref: dict[str, float] = {}
        for (el, _, _), val in zip(fams, coef_ref):
            v = round(float(val), 1)
            if v > best_ref.get(el, 0.0):
                best_ref[el] = v
        for el in names:
            assert got[el][key] == best_ref.get(el, 0.0), (el, key, got[el][key], best_ref.get(el, 0.0))


def test_eds_locate_qr_projection_matches_lstsq_reference():
    sp = fake.eds_spectrum({"Cu": 0.6, "Al": 0.4}, 15.0, 10.0, seed=21)
    y = np.asarray(sp["counts"], dtype=float)
    e = eds.energies(sp)
    mn = float(sp["mn_fwhm_ev"])
    lines = eds.lines_for("Cu")["K"]["lines"]
    ref_ev = lines[0][1]
    got = eds._locate(y, e, ref_ev, lines, mn)

    # Reference 58-lstsq evaluation
    f = float(eds.fwhm(ref_ev, mn))
    sel = (e >= ref_ev - 1.5 * f - 50.0) & (e <= ref_ev + 1.5 * f + 50.0)
    ee, yy = e[sel], y[sel]
    wt = 1.0 / np.sqrt(np.maximum(yy, 1.0))
    ywt = yy * wt
    ls = [(x, w, float(eds.fwhm(x, mn)) / 2.3548) for _, x, w in lines if abs(x - ref_ev) <= 2.0 * f]

    def eval_ref(shifts):
        chi = np.empty(len(shifts), dtype=float)
        A = np.empty((len(ee), 3), dtype=float)
        A[:, 1] = wt
        A[:, 2] = (ee - ref_ev) * wt
        for idx, d in enumerate(shifts):
            g = np.zeros_like(ee)
            for x, w, s in ls:
                g += w * np.exp(-0.5 * ((ee - (x + d)) / s) ** 2)
            A[:, 0] = g * wt
            coef, *_ = np.linalg.lstsq(A, ywt, rcond=None)
            r = ywt - np.dot(A, coef)
            chi[idx] = float(np.dot(r, r))
        return chi

    coarse = np.arange(-50.0, 50.25, 2.5)
    c0 = float(coarse[int(np.argmin(eval_ref(coarse)))])
    shifts = np.arange(max(-50.0, c0 - 4.0), min(50.0, c0 + 4.0) + 0.25, 0.5)
    chi = eval_ref(shifts)
    k = int(np.argmin(chi))
    d = float(shifts[k])
    if 0 < k < len(chi) - 1:
        den = chi[k - 1] - 2 * chi[k] + chi[k + 1]
        if den > 0:
            d += 0.5 * (chi[k - 1] - chi[k + 1]) / den * 0.5
    assert abs(got - (ref_ev + d)) < 1e-10


def test_images_find_holes_local_maxima_recovers_all_centers():
    rng = np.random.default_rng(107)
    w = 320
    mmpp = 0.25
    yy, xx = np.mgrid[0:w, 0:w].astype(float)
    img = 170.0 + rng.normal(0, 4.0, (w, w))
    truth = [(70.3, 80.7), (160.2, 85.4), (245.8, 78.1), (75.5, 210.6), (170.1, 215.2), (240.4, 220.9)]
    r_px = 1.5 / mmpp
    for cx, cy in truth:
        img[(xx - cx) ** 2 + (yy - cy) ** 2 <= r_px ** 2] = 20.0
    holes = images.find_holes(np.clip(img, 0, 255).astype(np.uint8), mmpp)
    assert len(holes) >= len(truth)
    for tx, ty in truth:
        d = min(math.hypot(hx - tx, hy - ty) for hx, hy, _ in holes)
        assert d < 0.35, (tx, ty, d)


def test_viewer_collect_caches_by_identity_and_invalidates_on_change():
    # Empty directory -> repeated calls return exact same dict object
    d0 = viewer.collect()
    d0b = viewer.collect()
    assert d0b is d0 and d0["series"] == []

    # Create a run with an .msa spectrum and live state
    f = config.out_dir() / "run_20990101_000001_0001"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"id": f.name, "studies": {"pt": {"kind": "eds_point"}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "running"})
    sp = fake.eds_spectrum({"Fe": 0.7, "O": 0.3}, 15.0, 1.0, seed=1)
    eds.write_msa(f / "pt_01.msa", sp)

    d1 = viewer.collect()
    d2 = viewer.collect()
    assert d1 is not d0 and d2 is d1
    assert d1["live"] is True and d1["points"] > 0

    # State finishes -> invalidates cache immediately
    store.write_json(f / "state.json", {"request": f.name, "state": "done"})
    d3 = viewer.collect()
    assert d3 is not d2 and d3["live"] is False
    assert viewer.collect() is d3
