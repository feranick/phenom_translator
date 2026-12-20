"""Tests for Audit Phase 3: image, montage, relief, overlay, and render hot paths."""
from __future__ import annotations

import math

import numpy as np

from phenom_translator import analysis, overlay, relief, render


def test_phase_corr_and_drift_shift_rfft_accuracy():
    rng = np.random.default_rng(7)
    base = rng.normal(128.0, 25.0, (256, 256))
    # Add smooth features so both phase_corr and drift_shift lock cleanly
    yy, xx = np.mgrid[:256, :256]
    for cx, cy, r in ((60, 70, 14), (150, 90, 18), (110, 180, 16), (190, 170, 12)):
        base += 90.0 * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * r * r))
    # Shift by (dx=7, dy=-5): b(x, y) = a(x - 7, y + 5)
    b = np.roll(np.roll(base, 7, axis=1), -5, axis=0)

    pc = analysis.phase_corr(base, b)
    assert abs(pc["dx"] - 7.0) < 0.05 and abs(pc["dy"] - (-5.0)) < 0.05 and pc["strength"] > 12.0

    # Compare against explicit complex fft2 reference
    win = analysis._window(256, 256)
    A = np.fft.fft2((base - base.mean()) * win)
    B = np.fft.fft2((b - b.mean()) * win)
    R = B * np.conj(A)
    R /= np.abs(R) + 1e-12
    r_ref = np.real(np.fft.ifft2(R))
    r_new = np.fft.irfft2(
        (np.fft.rfft2((b - b.mean()) * win) * np.conj(np.fft.rfft2((base - base.mean()) * win)))
        / (np.abs(np.fft.rfft2((b - b.mean()) * win) * np.conj(np.fft.rfft2((base - base.mean()) * win))) + 1e-12),
        s=(256, 256),
    )
    assert np.allclose(r_new, r_ref, atol=1e-12)

    ds = analysis.drift_shift(base, b)
    assert abs(ds["dx"] - 7.0) < 0.5 and abs(ds["dy"] - (-5.0)) < 0.5 and ds["strength"] > 8.0


def test_stitch_loo_leverage_matches_explicit_skip_lstsq():
    # Build a 3x3 mosaic from a large synthetic canvas with known stage errors and one false match
    rng = np.random.default_rng(11)
    H, W = 700, 700
    canvas = rng.normal(120.0, 15.0, (H, W))
    yy, xx = np.mgrid[:H, :W]
    for _ in range(80):
        cx, cy = rng.uniform(30, W - 30), rng.uniform(30, H - 30)
        r = rng.uniform(6, 18)
        canvas += rng.uniform(40, 100) * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r))

    tw, th = 200, 200
    step = 150
    tiles, truth, nominal = {}, {}, {}
    for j in range(3):
        for i in range(3):
            tx = 50 + i * step + int(rng.integers(-4, 5))
            ty = 50 + j * step + int(rng.integers(-4, 5))
            truth[(i, j)] = (float(tx), float(ty))
            nominal[(i, j)] = (float(50 + i * step), float(50 + j * step))
            tiles[(i, j)] = canvas[ty:ty + th, tx:tx + tw].copy()

    res = analysis.stitch(tiles, nominal, (th, tw), flat=False)
    assert res["measured_pairs"] == 12 and res["rejected_pairs"] == 0
    assert res["residual_px"] < 1.0
    # Verify tile relative positions match ground truth within 1 px
    dx0 = res["pos"][(0, 0)][0] - truth[(0, 0)][0]
    dy0 = res["pos"][(0, 0)][1] - truth[(0, 0)][1]
    for k in tiles:
        assert math.hypot((res["pos"][k][0] - dx0) - truth[k][0], (res["pos"][k][1] - dy0) - truth[k][1]) < 1.0

    # Directly verify Sherman-Morrison LOO identity against explicit skip-row lstsq on a random graph
    keys = sorted(tiles)
    idx = {k: m for m, k in enumerate(keys)}
    n = len(keys)
    pairs = list(res["pairs"])
    # Corrupt one measured pair by 12 px to create large residuals
    pairs[3] = dict(pairs[3], used=[pairs[3]["used"][0] + 12.0, pairs[3]["used"][1] - 6.0])

    def explicit_skip(skip):
        rows, rx, ry = [], [], []
        for m, p in enumerate(pairs):
            if m == skip:
                continue
            r = np.zeros(n)
            r[idx[tuple(p["b"])]] = 1.0
            r[idx[tuple(p["a"])]] = -1.0
            wt = 1.0 if p["measured"] else 0.2
            rows.append(r * wt)
            rx.append(p["used"][0] * wt)
            ry.append(p["used"][1] * wt)
        r = np.zeros(n)
        r[0] = 10.0
        rows.append(r)
        rx.append(nominal[keys[0]][0] * 10.0)
        ry.append(nominal[keys[0]][1] * 10.0)
        M = np.array(rows)
        px = np.linalg.lstsq(M, np.array(rx), rcond=None)[0]
        py = np.linalg.lstsq(M, np.array(ry), rcond=None)[0]
        return px, py

    G = np.zeros((n, n))
    B = np.zeros((n, 2))
    for p in pairs:
        ia, ib = idx[tuple(p["a"])], idx[tuple(p["b"])]
        w2 = 1.0 if p["measured"] else 0.04
        G[ia, ia] += w2; G[ib, ib] += w2; G[ia, ib] -= w2; G[ib, ia] -= w2
        B[ib, 0] += w2 * p["used"][0]; B[ia, 0] -= w2 * p["used"][0]
        B[ib, 1] += w2 * p["used"][1]; B[ia, 1] -= w2 * p["used"][1]
    G[0, 0] += 100.0; B[0, 0] += 100.0 * nominal[keys[0]][0]; B[0, 1] += 100.0 * nominal[keys[0]][1]
    Ginv = np.linalg.inv(G)
    P = Ginv @ B

    for i, p in enumerate(pairs):
        ia, ib = idx[tuple(p["a"])], idx[tuple(p["b"])]
        px_s, py_s = explicit_skip(i)
        d_ref = math.hypot(px_s[ib] - px_s[ia] - p["used"][0], py_s[ib] - py_s[ia] - p["used"][1])
        h_ii = float(Ginv[ia, ia] + Ginv[ib, ib] - 2.0 * Ginv[ia, ib])
        d_fast = math.hypot(P[ib, 0] - P[ia, 0] - p["used"][0], P[ib, 1] - P[ia, 1] - p["used"][1]) / (1.0 - h_ii)
        assert abs(d_fast - d_ref) < 1e-9, (i, d_fast, d_ref)


def test_flatten_shrink_before_stack_removes_shading():
    rng = np.random.default_rng(19)
    h, w = 256, 256
    yy, xx = np.mgrid[:h, :w]
    u, v = (xx / (w - 1)) * 2 - 1, (yy / (h - 1)) * 2 - 1
    shading = 1.0 - 0.25 * (u ** 2 + v ** 2) + 0.1 * u
    tiles = {(i, j): (100.0 + rng.normal(0, 8.0, (h, w))) * shading for i in range(3) for j in range(3)}
    out = analysis.flatten(tiles)
    assert out is not tiles
    mean_flat = analysis.shrink(np.mean([v for v in out.values()], axis=0), 16)
    # Peak-to-peak shading reduced dramatically (was ~0.6, now near 0)
    assert (mean_flat.max() - mean_flat.min()) / mean_flat.mean() < 0.03


def test_relief_detrend_integrate_resample_match_references():
    rng = np.random.default_rng(23)
    a = rng.normal(50.0, 5.0, (120, 160))
    yy, xx = np.mgrid[:120, :160]
    a += 0.3 * xx - 0.5 * yy + 17.0

    # Reference SVD detrend
    M = np.stack([np.ones(a.size), xx.ravel() / 160, yy.ravel() / 120], axis=1)
    c, *_ = np.linalg.lstsq(M, a.ravel(), rcond=None)
    ref_dt = a - np.dot(M, c).reshape(a.shape)
    got_dt = relief.detrend(a)
    assert np.allclose(got_dt, ref_dt, atol=1e-11)

    # Reference complex fft2 integrate
    gx = rng.normal(0.0, 1.0, (64, 80))
    gy = rng.normal(0.0, 1.0, (64, 80))
    GX = np.block([[gx, -gx[:, ::-1]], [gx[::-1, :], -gx[::-1, ::-1]]])
    GY = np.block([[gy, gy[:, ::-1]], [-gy[::-1, :], -gy[::-1, ::-1]]])
    H, W = GX.shape
    wx = 2 * np.pi * np.fft.fftfreq(W)[None, :]
    wy = 2 * np.pi * np.fft.fftfreq(H)[:, None]
    d = wx ** 2 + wy ** 2
    d[0, 0] = 1.0
    Z = (-1j * wx * np.fft.fft2(GX) - 1j * wy * np.fft.fft2(GY)) / d
    Z[0, 0] = 0.0
    ref_int = np.real(np.fft.ifft2(Z))[:64, :80]
    got_int = relief.integrate(gx, gy)
    assert np.allclose(got_int, ref_int, atol=1e-11)

    # Reference np.interp _resample
    z = rng.random((37, 53))
    for shape in ((120, 180), (15, 22), (1, 10), (10, 1)):
        yi = np.linspace(0, z.shape[0] - 1, shape[0])
        xi = np.linspace(0, z.shape[1] - 1, shape[1])
        t = np.array([np.interp(xi, np.arange(z.shape[1]), row) for row in z])
        ref_rs = np.array([np.interp(yi, np.arange(z.shape[0]), col) for col in t.T]).T
        got_rs = relief._resample(z, shape)
        assert np.allclose(got_rs, ref_rs, atol=1e-12), shape


def test_render_png_bytes_and_read_png_round_trip():
    rng = np.random.default_rng(31)
    grey = rng.integers(0, 256, (123, 177), dtype=np.uint8)
    rgb = rng.integers(0, 256, (85, 111, 3), dtype=np.uint8)
    assert np.array_equal(render.read_png(render.png_bytes(grey)), grey)
    assert np.array_equal(render.read_png(render.png_bytes(rgb)), rgb)
    # Non-uint8 scaling via single-call nanpercentile
    flt = rng.normal(1000.0, 200.0, (64, 64))
    u8 = render.to_u8(flt)
    assert u8.dtype == np.uint8 and u8.min() == 0 and u8.max() == 255


def test_overlay_write_precomputes_base_once(tmp_path, monkeypatch):
    rng = np.random.default_rng(41)
    arr = rng.integers(30, 220, (256, 256), dtype=np.uint8)
    xs = list(np.linspace(-0.4, 0.4, 8))
    ys = list(np.linspace(-0.4, 0.4, 8))
    maps = {
        "Fe": rng.uniform(0, 500, (8, 8)),
        "O": rng.uniform(0, 300, (8, 8)),
        "W": rng.uniform(0, 900, (8, 8)),
    }
    calls = {"preview": 0}
    orig_preview = render.preview

    def spy_preview(*a, **kw):
        calls["preview"] += 1
        return orig_preview(*a, **kw)

    monkeypatch.setattr(render, "preview", spy_preview)
    files = {}
    summary = overlay.write(tmp_path, "st", "st", arr, maps, xs, ys, 0.8, 0.8, hfw_um=100.0, files=files)
    assert summary is not None
    # One preview call for all 5 overlay PNGs (overlay + dominant + 3 elements) plus at most 2 for the 3D page
    # (before Phase 3, compose() alone called preview 5 times = 7 total)
    assert calls["preview"] <= 3, calls
    assert (tmp_path / files["overlay"]).exists()
    assert (tmp_path / files["overlay_dominant"]).exists()
    for p in files["overlay_elements"]:
        assert (tmp_path / p).exists()
