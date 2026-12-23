"""relief.py — a montage in 3D: a height map, a shaded-relief picture, and a page that turns it in a browser.

The heights come from one of
  brightness   the mosaic's brightness, smoothed: a picture, not a measurement (backscatter brightness mixes the
               composition and the crust with the slope)
  topography   the BSD's NorthSouth and EastWest difference images, which follow the surface's slope, integrated
               over the whole mosaic (Frankot–Chellappa): relative heights, the scale is not calibrated

  from_brightness(mosaic)       heights 0–1 on a grid of at most GRID points a side
  from_slopes(ns, ew)           the same from the two difference mosaics
  shaded(texture, z)            the mosaic lit from the north-west by its heights (a PNG to look at)
  page(texture, z, ...)         one HTML file, with no other files and nothing loaded from the network (the
                                instrument PC may be offline): drag to turn, wheel to zoom, sliders for the height
                                and the light; with `layers` (an EDS grid's element maps, phase 7 step 2) a checkbox
                                per element and an opacity slider, the colours composed in the shader

numpy and scipy (smoothing, resampling), as the rest of phnt's image code.
"""
from __future__ import annotations

import base64
import json
import math

import numpy as np
from scipy import ndimage

from . import analysis, render
from .overlay import DOMINANT_MIN

GRID = 256            # height points a side in the page (256 x 256: 16-bit indices, WebGL 1 everywhere)
SHADE_GRID = 512      # for the shaded PNG
# the difference images' signs: NorthSouth is the top two BSD segments minus the bottom two, EastWest the right two
# minus the left two (PyPhenom's DetectorMode). A face tilted towards the top of the image sends more electrons up:
# NorthSouth follows +dz/dv (v down the image) and EastWest -dz/du. SIGN_EW checked on the XL (2026-12-03: four
# particles on the penny, 10-30 µm, all came out raised with it); SIGN_NS verified on the 4-segment Phenom Pure
# (BRKRSPC-SEM2, 2026-12-21: raised faceted crystals with BSD 0° = NorthSouth, BSD 270° = EastWest). A scan rotation
# does not give the other slope: the detector stays where it is over the sample
SIGN_NS = 1.0
SIGN_EW = -1.0

_gray = analysis.gray


def _fit(a, n: int) -> np.ndarray:
    """At most n points on the longer side (block means, without allocating a full-res float64 pre-copy)."""
    arr = np.asarray(a)
    f = int(math.ceil(max(arr.shape[0], arr.shape[1]) / n))
    if f <= 1:
        return _gray(arr)
    return analysis.shrink(arr, f)


def smooth(a, r: int) -> np.ndarray:
    """A box filter of half-width r, twice (close to a Gaussian), edges by reflection (scipy.ndimage)."""
    a = np.asarray(a, dtype=float)
    if r < 1:
        return a.copy()
    for _ in range(2):
        a = ndimage.uniform_filter(a, size=2 * r + 1, mode="mirror")
    return a


def _unit(z) -> np.ndarray:
    lo, hi = np.percentile(z, [0.5, 99.5])
    return np.clip((z - lo) / max(hi - lo, 1e-12), 0.0, 1.0)


def from_brightness(mosaic, n: int = GRID, r: int = 1) -> np.ndarray:
    return _unit(smooth(_fit(mosaic, n), r))


def integrate(gx, gy) -> np.ndarray:
    """The surface whose slopes are gx = dz/du (along the rows) and gy = dz/dv (down the columns), least squares in
    Fourier space (Frankot–Chellappa), the slopes mirrored first so that the edges do not wrap round."""
    gx, gy = np.asarray(gx, float), np.asarray(gy, float)
    h, w = gx.shape
    GX = np.block([[gx, -gx[:, ::-1]], [gx[::-1, :], -gx[::-1, ::-1]]])
    GY = np.block([[gy, gy[:, ::-1]], [-gy[::-1, :], -gy[::-1, ::-1]]])
    H, W = GX.shape
    wx = 2 * np.pi * np.fft.rfftfreq(W)[None, :]
    wy = 2 * np.pi * np.fft.fftfreq(H)[:, None]
    d = wx ** 2 + wy ** 2
    d[0, 0] = 1.0
    # Zero the anti-Hermitian Nyquist derivative bins so irfft2 matches real(ifft2) to machine precision.
    wx_num = wx.copy()
    wx_num[0, -1] = 0.0
    wy_num = wy.copy()
    wy_num[H // 2, 0] = 0.0
    Z = (-1j * wx_num * np.fft.rfft2(GX) - 1j * wy_num * np.fft.rfft2(GY)) / d
    Z[0, 0] = 0.0
    return np.fft.irfft2(Z, s=(H, W))[:h, :w]


DEAD_PAIR_LIKENESS = 0.7   # a difference image this like the normal one (correlation of their detail) follows no slope
# (the XL, 2026-12-03: EastWest -0.02 to -0.10; NorthSouth with C and D dead 0.90 on a 3 x 3 mosaic, 0.99 on single
# tiles: 0.9 let the 0.899 one into the heights)


def from_slopes(ns, ew, n: int = GRID) -> np.ndarray:
    """Heights 0–1 from the NorthSouth and EastWest mosaics (same size), or from one of them (the other None: its
    slope taken as zero, so relief along that direction is smoothed): each made zero-mean and brought to a common
    scale (the Phenom sets each one's contrast itself), then integrated."""
    a = _fit(ns, n) if ns is not None else None
    b = _fit(ew, n) if ew is not None else None
    ref = a if a is not None else b
    s = max(float(np.std(a)) if a is not None else 0.0, float(np.std(b)) if b is not None else 0.0, 1e-12)
    gy = SIGN_NS * (a - np.median(a)) / s if a is not None else np.zeros_like(ref)
    gx = SIGN_EW * (b - np.median(b)) / s if b is not None else np.zeros_like(ref)
    return _unit(integrate(gx, gy))


def detrend(a) -> np.ndarray:
    """An image less its best-fitting plane (a tile's own offset and tilt)."""
    a = _gray(a)
    h, w = a.shape
    # Centered grid coordinates u, v are mutually orthogonal: exact closed-form least-squares plane without SVD.
    u = np.arange(w, dtype=float) - 0.5 * (w - 1)
    v = np.arange(h, dtype=float) - 0.5 * (h - 1)
    c0 = float(a.mean())
    cx = float(np.dot(u, a.mean(axis=0)) / np.dot(u, u)) if w > 1 else 0.0
    cy = float(np.dot(v, a.mean(axis=1)) / np.dot(v, v)) if h > 1 else 0.0
    return a - (c0 + cx * u[None, :] + cy * v[:, None])


def _normal_grads(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute smoothed gradients (gy, gx, |grad|) once per normal tile for both EastWest and NorthSouth."""
    n = np.asarray(normal, dtype=float)
    gy, gx = np.gradient(ndimage.gaussian_filter(n, 1.0))
    return gy, gx, np.hypot(gx, gy)


def align_slope(slope: np.ndarray, normal: np.ndarray, det: str, *,
                min_strength: float = 8.0,
                normal_grads: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, tuple[float, float] | None]:
    """Align a detrended BSD slope tile (`EastWest`/`NorthSouth`) back onto its matching normal tile's frame.

    Between multi-tile montage passes, stage backlash or keyboard-step quantization can shift a difference tile
    relative to its normal tile. Correlates the slope against the normal tile's gradient (signed `-dz/du` or `+dz/dv`
    and unsigned `|grad|`) and applies the sub-pixel shift when a sharp peak is found (`strength >= min_strength`).
    """
    s = np.asarray(slope, dtype=float)
    if normal_grads is not None:
        gy, gx, gmag = normal_grads
        if s.shape != gy.shape or min(s.shape) < 32:
            return s, None
    else:
        n = np.asarray(normal, dtype=float)
        if s.shape != n.shape or min(s.shape) < 32:
            return s, None
        gy, gx, gmag = _normal_grads(n)
    signed_ref = (-gx) if det == "EastWest" else (gy if det == "NorthSouth" else None)
    best = analysis.phase_corr(signed_ref, s) if signed_ref is not None else None
    r_mag = analysis.phase_corr(gmag, np.abs(s))
    if best is None or r_mag["strength"] > best["strength"]:
        best = r_mag
    dx, dy, strength = float(best["dx"]), float(best["dy"]), float(best["strength"])
    if strength < min_strength or math.hypot(dx, dy) > 0.25 * min(s.shape):
        return s, None
    if math.hypot(dx, dy) < 0.25:
        return s, (0.0, 0.0)
    shifted = ndimage.shift(s, (-dy, -dx), order=1, mode="constant", cval=0.0)
    return shifted, (round(dx, 2), round(dy, 2))


def likeness(a, b) -> float:
    """How alike two images of the same field are in their detail (correlation after their broad shading is taken
    out): ~1 the same picture, ~0 unrelated."""
    a, b = _gray(a), _gray(b)
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    # a band of detail: finer than r (the broad shading out), coarser than r1 (the pixel noise out: two noisy
    # images of the same field read ~0.7 alike without it, ~0.98 with it)
    r, r1 = max(3, min(h, w) // 40), max(2, min(h, w) // 300)
    da, db = smooth(a, r1) - smooth(a, r), smooth(b, r1) - smooth(b, r)
    sa, sb = float(da.std()), float(db.std())
    if sa < 1e-12 or sb < 1e-12:
        return 0.0
    return float(np.mean((da - da.mean()) * (db - db.mean())) / (sa * sb))


def height_image(z) -> np.ndarray:
    """Heights 0–1 as an 8-bit grey picture (white high), to look at."""
    return np.clip(np.round(_unit(z) * 255), 0, 255).astype(np.uint8)


def _resample(z, shape) -> np.ndarray:
    """Bilinear, to shape (rows, cols), corners on corners (scipy.ndimage.map_coordinates)."""
    h, w = z.shape
    yi, xi = np.meshgrid(np.linspace(0, h - 1, shape[0]), np.linspace(0, w - 1, shape[1]), indexing="ij")
    return ndimage.map_coordinates(np.asarray(z, dtype=float), [yi, xi], order=1, mode="nearest")


def hillshade(z, extent_um, exaggeration: float = 0.08, az_deg: float = 315.0, alt_deg: float = 40.0) -> np.ndarray:
    """Lambert shading 0–1 of heights z (0–1) spread over extent_um, z's full range standing exaggeration x the
    width; the light from az_deg (clockwise from the top of the image) at alt_deg above the surface."""
    h, w = z.shape
    du, dv = extent_um[0] / max(w - 1, 1), extent_um[1] / max(h - 1, 1)
    zz = z * exaggeration * extent_um[0]
    gv, gu = np.gradient(zz, dv, du)
    az, alt = math.radians(az_deg), math.radians(alt_deg)
    lx, ly, lz = math.sin(az) * math.cos(alt), -math.cos(az) * math.cos(alt), math.sin(alt)    # ly: v points down
    nrm = np.sqrt(gu ** 2 + gv ** 2 + 1.0)
    return np.clip((-gu * lx - gv * ly + lz) / nrm, 0.0, 1.0)


class _Texture(np.ndarray):
    """A texture _texture_u8 already made (grey, stretched, at most its max_px): passed back in, it is used as is."""


def _texture_u8(texture, max_px: int = 1536) -> np.ndarray:
    """The 3D view's and the shaded picture's texture: block means of the grey image (whole factor, so the longer
    side is at most max_px) stretched to 8 bits between its 0.5 and 99.5 percentiles, as before 2026.12.22.9 (whose
    uint8 fast path, and preview() keeping uint8, left an 8-bit mosaic unstretched: 97 % of the relief picture's
    pixels changed, by up to 73 levels). Block means by analysis.shrink: no full-resolution float copy. A texture made
    here and passed again (the runner makes it once for shaded() and page()) is returned as it is."""
    if isinstance(texture, _Texture) and max(texture.shape[:2]) <= max_px:
        return texture
    arr = np.asarray(texture)
    f = int(math.ceil(max(arr.shape[0], arr.shape[1]) / max_px))
    g = analysis.shrink(arr, f) if f > 1 else _gray(arr)
    return render.to_u8(g).view(_Texture)


def shaded(texture, z, extent_um, max_px: int = 1536) -> np.ndarray:
    """The mosaic (8-bit grey) multiplied by its relief's shading: a picture of the 3D view from above."""
    t = np.asarray(_texture_u8(texture, max_px), dtype=float)
    # gentle: the heights' small bumps (noise, for brightness heights) are not to emboss the picture
    sh = _resample(hillshade(smooth(z, 2), extent_um, exaggeration=0.03), t.shape)
    sh = sh / max(float(np.median(sh)), 1e-6)
    return np.clip(t * (0.45 + 0.55 * sh), 0, 255).astype(np.uint8)


def page(texture, z, extent_um, title: str, source: str, note: str = "", layers: dict | None = None) -> str:
    """The viewer: one HTML page, the mosaic and the heights inside it. layers (overlay.layers): up to four element
    maps (each 0-1, the grid's own size), their colours and where the grid lies on the texture (rect: u0, v0, u1, v1),
    packed into one RGBA texture (an element a channel) that the shader colours as overlay.compose does."""
    t = np.asarray(_texture_u8(texture, 1536))
    png = base64.b64encode(render.png_bytes(t)).decode("ascii")
    zg = _fit(z, GRID) if max(z.shape) > GRID else np.asarray(z, float)
    zh, zw = zg.shape
    hb = base64.b64encode(np.clip(np.round(_unit(zg) * 255), 0, 255).astype(np.uint8).tobytes()).decode("ascii")
    cfg = {"w_mm": extent_um[0] / 1000.0, "h_mm": extent_um[1] / 1000.0, "zw": zw, "zh": zh, "source": source,
           "dark_high": False}
    lb, panel = "", ""
    esc0 = (lambda s_: str(s_).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    if layers and layers.get("names"):
        names = list(layers["names"])[:4]
        ny, nx = np.asarray(layers["maps01"][0]).shape
        pack = np.zeros((ny, nx, 4), np.uint8)
        for k, m in enumerate(layers["maps01"][:4]):
            pack[..., k] = np.clip(np.round(np.asarray(m, float) * 255), 0, 255).astype(np.uint8)
        lb = base64.b64encode(pack.tobytes()).decode("ascii")
        cols = [list(c) for c in layers["colors"][:4]] + [[0, 0, 0]] * (4 - len(names))
        cfg["layers"] = {"names": names, "colors": cols, "nx": nx, "ny": ny, "rect": layers["rect"],
                         "nearest": layers.get("cells", "blocks") == "blocks", "opacity": layers.get("opacity", 0.6)}
        pts = layers.get("points")
        if pts and pts.get("elements"):
            # the units (2026.12.07.6): each point's net counts for every element mapped and the physics to turn them
            # into counts per second and an approximate weight %; a montage's texels name their point (65535: none)
            cfg["layers"]["points"] = pts
            cfg["layers"]["ranges_num"] = {n: layers.get("ranges_num", {}).get(n) for n in names}
            ix = layers.get("index")
            if ix is not None:
                ix = np.asarray(ix)
                cfg["layers"]["index"] = base64.b64encode(
                    np.where(ix >= 0, np.clip(ix, 0, 65534), 65535).astype("<u2").tobytes()).decode("ascii")
        rows = "".join(
            f'<label class="el"><span><input type="checkbox" data-l="{k}" checked> '
            f'<i style="background:rgb({c[0]},{c[1]},{c[2]})"></i>{esc0(n)}</span>'
            f'<output>{esc0(layers.get("ranges", {}).get(n, ""))}</output></label>'
            for k, (n, c) in enumerate(zip(names, cols)))
        units = ('<div class="row" id="units"><button data-u="counts" aria-pressed="true">Counts</button>'
                 '<button data-u="pct" aria-pressed="false" title="Where each point lies in its element\'s colour '
                 'range">% of range</button><button data-u="cps" aria-pressed="false">Counts/s</button>'
                 '<button data-u="wt" aria-pressed="false" title="An estimate from the counts by each line\'s '
                 'sensitivity, normalised over the elements mapped, the absorption in the sample corrected (PDH); '
                 'standardless, no atomic-number or fluorescence correction">≈ wt %</button></div>') if cfg["layers"].get("points") else ""
        panel = ('<div class="els"><label id="elh">Elements (net counts per point)</label>' + units + rows
                 + '<label>Opacity <output id="opo"></output></label>'
                 '<input type="range" id="op" min="0" max="100" value="'
                 + str(int(round(100 * cfg["layers"]["opacity"]))) + '">'
                 '<div class="row"><button id="lmix" aria-pressed="false" title="Off: each cell in its strongest '
                 'element\'s colour. On: colours mixed by each element\'s share">Mix colours</button>'
                 '<button id="lsm" aria-pressed="' + ("false" if cfg["layers"]["nearest"] else "true")
                 + '" title="Off: one block per grid point">Smooth cells</button></div></div>')
    what = ("Height from the BSD's NorthSouth and EastWest images (relative, not calibrated)."
            if source == "topography" else
            "Height from the image's brightness, smoothed: a shaded-relief picture, not a measurement.")
    esc = (lambda s_: s_.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return (_PAGE.replace("__TITLE__", esc(title)).replace("__WHAT__", esc(what + (" " + note if note else "")))
            .replace("__SIZE__", f"{extent_um[0] / 1000:.2f} x {extent_um[1] / 1000:.2f} mm")
            .replace("__CFG__", json.dumps(cfg)).replace("__TEX__", png).replace("__H__", hb)
            .replace("__LB__", lb).replace("__LAYERS__", panel).replace("__DMIN__", f"{DOMINANT_MIN:.3f}"))


_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ in 3D</title>
<style>
:root{color-scheme:dark}*{box-sizing:border-box}
body{margin:0;background:#0e0f11;color:#e9e6e1;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:14px 18px 6px}h1{font-size:22px;margin:0 0 4px}p{margin:0;color:#a29d96;max-width:80ch}
main{display:grid;grid-template-columns:minmax(0,1fr) 270px;gap:16px;padding:10px 18px 18px}
#st{position:relative;background:#0b0c0e;border-radius:8px;height:min(80vh,860px);min-height:340px;overflow:hidden}
canvas{width:100%;height:100%;display:block;touch-action:none}
.tag{position:absolute;left:10px;bottom:8px;color:#8d8880;font-size:13px;pointer-events:none}
aside{display:flex;flex-direction:column;gap:12px}
label{display:flex;justify-content:space-between;color:#a29d96;font-size:14px}output{color:#e9e6e1}
input[type=range]{width:100%;accent-color:#c8794a;height:32px;margin:0}
.row{display:flex;flex-wrap:wrap;gap:6px}
button{flex:1 1 auto;min-height:38px;font:600 14px system-ui,sans-serif;border:1px solid #2a2b2f;background:#16171a;
color:#e9e6e1;border-radius:6px;cursor:pointer}button[aria-pressed=true]{background:#c8794a;border-color:#c8794a}
.els{display:flex;flex-direction:column;gap:6px}#units{flex-wrap:nowrap}#units button{flex:1 1 0;font-size:13px;padding:0 3px}.el span{display:flex;align-items:center;gap:8px;color:#e9e6e1}
.el i{display:inline-block;width:14px;height:14px;border-radius:3px}.el input{width:18px;height:18px;margin:0}
@media(max-width:720px){main{grid-template-columns:1fr}#st{height:60vh}}
</style></head><body>
<header><h1>__TITLE__</h1><p>__SIZE__. __WHAT__ Drag to turn, wheel or pinch to zoom, right-drag or shift-drag to pan.</p></header>
<main><div id="st"><canvas id="c"></canvas><div class="tag" id="tag"></div></div>
<aside>
<label>Height <output id="exo"></output></label><input type="range" id="ex" min="0" max="100" value="30">
<label>Smoothing <output id="smo"></output></label><input type="range" id="sm" min="0" max="6" value="1">
<div class="row"><button id="up" aria-pressed="false">Dark is high</button></div>
__LAYERS__
<div class="row"><button data-c="0" aria-pressed="true">SEM</button><button data-c="1" aria-pressed="false">Copper</button><button data-c="2" aria-pressed="false">Height</button><button data-c="3" aria-pressed="false">Clay</button></div>
<label>Light from <output id="azo"></output></label><input type="range" id="az" min="0" max="359" value="315">
<label>Light height <output id="elo"></output></label><input type="range" id="el" min="5" max="90" value="40">
<div class="row"><button id="vo">Oblique</button><button id="vt">Top</button><button id="vl">Low</button><button id="sp" aria-pressed="false">Spin</button></div>
</aside></main>
<script>
{
const C=__CFG__, TEX="data:image/png;base64,__TEX__", HB="__H__", LB="__LB__";
const $=i=>document.getElementById(i), cv=$('c'), tag=$('tag');
const gl=cv.getContext('webgl',{antialias:true});
if(!gl){tag.textContent='This browser has no WebGL.';throw 0}
const raw=Uint8Array.from(atob(HB),c=>c.charCodeAt(0)), N=C.zw, M=C.zh, NV=N*M;
const pos=new Float32Array(NV*3), nrm=new Float32Array(NV*3), uv=new Float32Array(NV*2), hv=new Float32Array(NV);
for(let j=0;j<M;j++)for(let i=0;i<N;i++){const k=j*N+i;pos[k*3]=(i/(N-1)-.5)*C.w_mm;pos[k*3+2]=(j/(M-1)-.5)*C.h_mm;uv[k*2]=i/(N-1);uv[k*2+1]=j/(M-1)}
const idx=new Uint16Array((N-1)*(M-1)*6);let q=0;
for(let j=0;j<M-1;j++)for(let i=0;i<N-1;i++){const a=j*N+i,b=a+1,c=a+N,d=c+1;idx.set([a,c,b,b,c,d],q);q+=6}
function sh(t,s){const o=gl.createShader(t);gl.shaderSource(o,s);gl.compileShader(o);return o}
const pr=gl.createProgram();
gl.attachShader(pr,sh(gl.VERTEX_SHADER,`attribute vec3 p;attribute vec3 n;attribute vec2 u;attribute float h;uniform mat4 m;varying vec3 vn;varying vec2 vu;varying float vh;
void main(){vn=n;vu=u;vh=h;gl_Position=m*vec4(p,1.0);}`));
gl.attachShader(pr,sh(gl.FRAGMENT_SHADER,`#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform int pick;varying vec3 vn;varying vec2 vu;varying float vh;uniform sampler2D t;uniform vec3 L;uniform int mode;
uniform sampler2D e;uniform int has;uniform vec4 rect;uniform vec4 on;uniform float op;uniform int mixc;uniform vec3 c0;uniform vec3 c1;uniform vec3 c2;uniform vec3 c3;
vec3 ramp(float x){vec3 a=vec3(.07,.05,.2),b=vec3(.35,.1,.45),c=vec3(.8,.25,.3),d=vec3(.98,.6,.2),e=vec3(.99,.95,.6);
x=clamp(x,0.,1.)*4.;if(x<1.)return mix(a,b,x);if(x<2.)return mix(b,c,x-1.);if(x<3.)return mix(c,d,x-2.);return mix(d,e,x-3.);}
void main(){if(pick==1){vec2 s=vu*255.;gl_FragColor=vec4(floor(s.x)/255.,fract(s.x),floor(s.y)/255.,fract(s.y));return;}
float g=texture2D(t,vu).r;vec3 base=mode==3?vec3(.78):(mode==2?ramp(vh):(mode==1?vec3(.95,.6,.42)*(.25+.9*g):vec3(g)));
if(has==1){vec2 q=(vu-rect.xy)/(rect.zw-rect.xy);if(q.x>=0.&&q.x<=1.&&q.y>=0.&&q.y<=1.){vec4 w=texture2D(e,q)*on;
if(mixc==1){float tot=w.r+w.g+w.b+w.a;if(tot>.001){vec3 mx=(w.r*c0+w.g*c1+w.b*c2+w.a*c3)/tot;base=mix(base,mx,min(op,tot));}}
else{float a=w.r;vec3 cc=c0;if(w.g>a){a=w.g;cc=c1;}if(w.b>a){a=w.b;cc=c2;}if(w.a>a){a=w.a;cc=c3;}if(a>=__DMIN__)base=mix(base,cc,op);}}}
float l=.35+.8*max(dot(normalize(vn),normalize(L)),0.);gl_FragColor=vec4(base*l,1.0);}`));
gl.linkProgram(pr);gl.useProgram(pr);
function buf(data,name,size){const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,data,gl.DYNAMIC_DRAW);
const l=gl.getAttribLocation(pr,name);gl.enableVertexAttribArray(l);gl.vertexAttribPointer(l,size,gl.FLOAT,false,0,0);return b}
const bp=buf(pos,'p',3),bn=buf(nrm,'n',3);buf(uv,'u',2);const bh=buf(hv,'h',1);
const ib=gl.createBuffer();gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ib);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,idx,gl.STATIC_DRAW);
const tx=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,tx);
gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,new Uint8Array([128,128,128,255]));
for(const [k,v] of [[gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE],[gl.TEXTURE_MIN_FILTER,gl.LINEAR],[gl.TEXTURE_MAG_FILTER,gl.LINEAR]])gl.texParameteri(gl.TEXTURE_2D,k,v);
let raf=0;function needDraw(){if(!raf)raf=requestAnimationFrame(draw)}
const im=new Image();im.onload=()=>{gl.bindTexture(gl.TEXTURE_2D,tx);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,im);needDraw()};im.src=TEX;
const U={m:gl.getUniformLocation(pr,'m'),L:gl.getUniformLocation(pr,'L'),mode:gl.getUniformLocation(pr,'mode')};
const G=n=>gl.getUniformLocation(pr,n);gl.uniform1i(G('t'),0);gl.uniform1i(G('e'),1);gl.uniform1i(G('has'),0);gl.uniform1i(G('pick'),0);
const LY=C.layers;
const LR0=LY?Uint8Array.from(atob(LB),c=>c.charCodeAt(0)):null;
function layers(){if(!LY)return;const on=[0,0,0,0];document.querySelectorAll('[data-l]').forEach(b=>{on[+b.dataset.l]=b.checked?1:0});
gl.uniform4f(G('on'),on[0],on[1],on[2],on[3]);const o=+$('op').value/100;$('opo').textContent=Math.round(o*100)+' %';gl.uniform1f(G('op'),o);
gl.uniform1i(G('mixc'),$('lmix').getAttribute('aria-pressed')==='true'?1:0);
const fl=$('lsm').getAttribute('aria-pressed')==='true'?gl.LINEAR:gl.NEAREST;gl.activeTexture(gl.TEXTURE1);
gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,fl);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,fl);gl.activeTexture(gl.TEXTURE0);needDraw()}
if(LY){const te=gl.createTexture();gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,te);
gl.pixelStorei(gl.UNPACK_ALIGNMENT,1);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,LY.nx,LY.ny,0,gl.RGBA,gl.UNSIGNED_BYTE,LR0);
const fl=LY.nearest?gl.NEAREST:gl.LINEAR;
for(const [k,v] of [[gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE],[gl.TEXTURE_MIN_FILTER,fl],[gl.TEXTURE_MAG_FILTER,fl]])gl.texParameteri(gl.TEXTURE_2D,k,v);
gl.activeTexture(gl.TEXTURE0);gl.uniform1i(G('has'),1);gl.uniform4f(G('rect'),...LY.rect);
['c0','c1','c2','c3'].forEach((n,k)=>gl.uniform3f(G(n),LY.colors[k][0]/255,LY.colors[k][1]/255,LY.colors[k][2]/255));
document.querySelectorAll('[data-l]').forEach(b=>b.onchange=layers);$('op').oninput=layers;
['lmix','lsm'].forEach(i=>$(i).onclick=()=>{const b=$(i);b.setAttribute('aria-pressed',b.getAttribute('aria-pressed')==='true'?'false':'true');layers()});layers()}
// the units (2026.12.07.6): counts, % of each colour range, counts per second, an approximate weight % (and atomic %
// in the readout); the cell under the pointer read from an off-screen pass that draws each pixel's texture position
const PT=LY&&LY.points?LY.points:null,OUT=[...document.querySelectorAll('.el output')],R0=OUT.map(o=>o.textContent);
let unit='counts',pickAt=null,WT=null,AT=null,NP=0;
const IX=PT&&LY.index?new Uint16Array(Uint8Array.from(atob(LY.index),c=>c.charCodeAt(0)).buffer):null;
function qtl(a,p){const s=Float64Array.from(a).sort();if(!s.length)return 0;const x=(s.length-1)*p,i=Math.floor(x);return s[i]+(s[Math.min(i+1,s.length-1)]-s[i])*(x-i)}
function fmt(x){return x===0?'0':Math.abs(x)>=100?x.toFixed(0):Math.abs(x)>=10?x.toFixed(1):x.toFixed(2)}
if(PT){const E=PT.elements,els=Object.keys(E);NP=E[els[0]].v.length;WT={};AT={};
els.forEach(e=>{WT[e]=new Float64Array(NP);AT[e]=new Float64Array(NP)});
for(let p=0;p<NP;p++){let tk=0;const k={};for(const e of els){if(E[e].sens>0){k[e]=Math.max(E[e].v[p],0)/E[e].sens;tk+=k[e]}}
if(tk>0){let w={};for(const e in k)w[e]=k[e]/tk;
// the absorption in the sample (2026.12.07.11): Philibert-Duncumb-Heinrich, iterated as eds.approx_composition does
if(PT.csc){for(let it=0;it<60;it++){let h=0;for(const j in w)h+=w[j]*E[j].ab.hA;const nw={};let t=0;
for(const e in k){const a=E[e].ab;let f=0;for(const [wl,mu] of a.lines){let s=0;for(const j in w)s+=w[j]*(mu[j]||0);const x=PT.csc*s/a.sigma;f+=wl/((1+x)*(1+h/(1+h)*x))}
nw[e]=k[e]/(f>0?f:1);t+=nw[e]}let d=0;for(const e in nw){nw[e]/=t;d=Math.max(d,Math.abs(nw[e]-w[e]))}w=nw;if(d<1e-8)break}}
let tn=0;const n={};for(const e in w){WT[e][p]=100*w[e];n[e]=WT[e][p]/E[e].A;tn+=n[e]}for(const e in n)AT[e][p]=100*n[e]/tn}}}
function upload(b){gl.activeTexture(gl.TEXTURE1);gl.pixelStorei(gl.UNPACK_ALIGNMENT,1);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,LY.nx,LY.ny,0,gl.RGBA,gl.UNSIGNED_BYTE,b);gl.activeTexture(gl.TEXTURE0)}
function setUnit(u){unit=u;document.querySelectorAll('[data-u]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.u===u?'true':'false'));
const live=PT.live_s||1;$('elh').textContent={counts:'Elements (net counts per point)',pct:'Elements (% of each colour range)',cps:'Elements (net counts per second)',wt:'Elements (≈ weight %, absorption corrected)'}[u];
if(u==='wt'){const pk=new Uint8Array(LY.nx*LY.ny*4);
LY.names.forEach((e,k)=>{const a=WT[e]||new Float64Array(NP),lo=qtl(a,.02),hi=qtl(a,.98),d=hi>lo?hi-lo:1;OUT[k].textContent=fmt(lo)+'-'+fmt(hi)+' %';
for(let x=0;x<LY.nx*LY.ny;x++){const p=IX?IX[x]:x;if(p>=NP)continue;pk[x*4+k]=Math.round(255*Math.min(1,Math.max(0,(a[p]-lo)/d)))}});upload(pk)}
else{upload(LR0);LY.names.forEach((e,k)=>{const r=LY.ranges_num&&LY.ranges_num[e];
OUT[k].textContent=u==='pct'?'0-100 %':u==='cps'&&r?fmt(r[0]/live)+'-'+fmt(r[1]/live)+' /s':R0[k]})}
if(last>=0)readout(last);needDraw()}
let last=-1;
function readout(p){last=p;if(!PT||p<0||p>=NP){tag.textContent='';return}
const E=PT.elements,live=PT.live_s||1;let s;
if(unit==='wt'){const els=Object.keys(E).filter(e=>WT[e][p]>=.5).sort((a,b)=>WT[b][p]-WT[a][p]);
s=els.map(e=>e+' '+WT[e][p].toFixed(1)).join(' · ')+' wt %  (atomic: '+els.map(e=>e+' '+AT[e][p].toFixed(1)).join(' · ')+')'}
else s=LY.names.map(e=>{const v=E[e]?E[e].v[p]:0,r=LY.ranges_num&&LY.ranges_num[e];
return e+' '+(unit==='counts'?fmt(v):unit==='cps'?fmt(v/live)+' /s':r?Math.round(Math.min(100,Math.max(0,100*(v-r[0])/((r[1]-r[0])||1))))+' %':'')}).join(' · ');
tag.textContent=(IX?'point '+(p+1):'point ('+(p%LY.nx+1)+', '+(Math.floor(p/LY.nx)+1)+')')+': '+s}
let fb=null,fbt=null,fbr=null,fw=0,fh=0;
function pickPass(w,h){if(!fb||fw!==w||fh!==h){fb=fb||gl.createFramebuffer();fbt=fbt||gl.createTexture();fbr=fbr||gl.createRenderbuffer();
gl.activeTexture(gl.TEXTURE2);gl.bindTexture(gl.TEXTURE_2D,fbt);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
for(const [k,v] of [[gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE],[gl.TEXTURE_MIN_FILTER,gl.NEAREST],[gl.TEXTURE_MAG_FILTER,gl.NEAREST]])gl.texParameteri(gl.TEXTURE_2D,k,v);
gl.activeTexture(gl.TEXTURE0);gl.bindRenderbuffer(gl.RENDERBUFFER,fbr);gl.renderbufferStorage(gl.RENDERBUFFER,gl.DEPTH_COMPONENT16,w,h);
gl.bindFramebuffer(gl.FRAMEBUFFER,fb);gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,fbt,0);
gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.RENDERBUFFER,fbr);fw=w;fh=h}
gl.bindFramebuffer(gl.FRAMEBUFFER,fb);gl.viewport(0,0,w,h);gl.clearColor(1,1,1,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
gl.uniform1i(G('pick'),1);gl.drawElements(gl.TRIANGLES,idx.length,gl.UNSIGNED_SHORT,0);
const px=new Uint8Array(4),d=w/cv.clientWidth;gl.readPixels(Math.min(w-1,Math.round(pickAt[0]*d)),Math.max(0,Math.round(h-1-pickAt[1]*d)),1,1,gl.RGBA,gl.UNSIGNED_BYTE,px);
gl.uniform1i(G('pick'),0);gl.bindFramebuffer(gl.FRAMEBUFFER,null);pickAt=null;
const u=(px[0]+px[1]/255)/255,v=(px[2]+px[3]/255)/255;if(u>1||v>1){readout(-1);return}
const r=LY.rect,qx=(u-r[0])/(r[2]-r[0]),qy=(v-r[1])/(r[3]-r[1]);if(qx<0||qx>1||qy<0||qy>1){readout(-1);return}
const x=Math.min(LY.nx-1,Math.floor(qx*LY.nx)),y=Math.min(LY.ny-1,Math.floor(qy*LY.ny)),t=y*LY.nx+x;readout(IX?(IX[t]<65535?IX[t]:-1):t)}
if(PT){document.querySelectorAll('[data-u]').forEach(b=>b.onclick=()=>setUnit(b.dataset.u));
cv.addEventListener('pointermove',e=>{if(!drag){const b=cv.getBoundingClientRect();pickAt=[e.clientX-b.left,e.clientY-b.top];needDraw()}});
cv.addEventListener('pointerleave',()=>readout(-1))}
gl.enable(gl.DEPTH_TEST);
let dark=C.dark_high,mode=0;
function blur(a,r){if(r<1)return Float32Array.from(a);let x=Float32Array.from(a),y=new Float32Array(NV);
for(let p=0;p<2;p++){for(let j=0;j<M;j++)for(let i=0;i<N;i++){let s=0,c=0;for(let d=-r;d<=r;d++){const ii=i+d;if(ii>=0&&ii<N){s+=x[j*N+ii];c++}}y[j*N+i]=s/c}
for(let j=0;j<M;j++)for(let i=0;i<N;i++){let s=0,c=0;for(let d=-r;d<=r;d++){const jj=j+d;if(jj>=0&&jj<M){s+=y[jj*N+i];c++}}x[j*N+i]=s/c}}return x}
function build(){const ex=+$('ex').value/100,r=+$('sm').value;$('exo').textContent=(ex*100).toFixed(0)+' %';$('smo').textContent=r?r:'off';
const b=blur(raw,r);let lo=1e9,hi=-1e9;for(const v of b){lo=Math.min(lo,v);hi=Math.max(hi,v)}
const amp=Math.max(C.w_mm,C.h_mm)*(.01+ex*.3);
for(let k=0;k<NV;k++){let t=(b[k]-lo)/(hi-lo||1);if(dark)t=1-t;hv[k]=t;pos[k*3+1]=(t-.5)*amp}
const dx=C.w_mm/(N-1),dz=C.h_mm/(M-1);
for(let j=0;j<M;j++)for(let i=0;i<N;i++){const k=j*N+i,l=pos[(j*N+Math.max(i-1,0))*3+1],rr=pos[(j*N+Math.min(i+1,N-1))*3+1],
u=pos[(Math.max(j-1,0)*N+i)*3+1],d=pos[(Math.min(j+1,M-1)*N+i)*3+1];
let nx=-(rr-l)/(2*dx),nz=-(d-u)/(2*dz),ny=1,s=Math.hypot(nx,ny,nz);nrm[k*3]=nx/s;nrm[k*3+1]=ny/s;nrm[k*3+2]=nz/s}
for(const [b_,a_] of [[bp,pos],[bn,nrm],[bh,hv]]){gl.bindBuffer(gl.ARRAY_BUFFER,b_);gl.bufferSubData(gl.ARRAY_BUFFER,0,a_)}needDraw()}
let yaw=.6,pitch=.75,dist=Math.max(C.w_mm,C.h_mm)*1.9,cx=0,cz=0,spin=false;
function mat(){const w=cv.clientWidth,h=cv.clientHeight,a=w/h,f=1/Math.tan(.3),n=dist*.02,F=dist*10;
const P=[f/a,0,0,0,0,f,0,0,0,0,(F+n)/(n-F),-1,0,0,2*F*n/(n-F),0];
const ex=cx+dist*Math.cos(pitch)*Math.sin(yaw),ey=dist*Math.sin(pitch),ez=cz+dist*Math.cos(pitch)*Math.cos(yaw);
let zx=ex-cx,zy=ey,zz=ez-cz,s=Math.hypot(zx,zy,zz);zx/=s;zy/=s;zz/=s;let xx=zz,xy=0,xz=-zx;s=Math.hypot(xx,xz)||1;xx/=s;xz/=s;
const yx=zy*xz-zz*xy,yy=zz*xx-zx*xz,yz=zx*xy-zy*xx;
const V=[xx,yx,zx,0,xy,yy,zy,0,xz,yz,zz,0,-(xx*ex+xy*ey+xz*ez),-(yx*ex+yy*ey+yz*ez),-(zx*ex+zy*ey+zz*ez),1];
const R=new Array(16).fill(0);for(let i=0;i<4;i++)for(let j=0;j<4;j++)for(let k=0;k<4;k++)R[j*4+i]+=P[k*4+i]*V[j*4+k];return R}
function light(){const az=+$('az').value*Math.PI/180,el=+$('el').value*Math.PI/180;$('azo').textContent=$('az').value+'°';$('elo').textContent=$('el').value+'°';
gl.uniform3f(U.L,Math.sin(az)*Math.cos(el),Math.sin(el),-Math.cos(az)*Math.cos(el));needDraw()}
function draw(){raf=0;const d=Math.min(devicePixelRatio,2),w=Math.round(cv.clientWidth*d),h=Math.round(cv.clientHeight*d);
if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h}gl.viewport(0,0,w,h);gl.clearColor(.043,.047,.055,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
if(spin)yaw+=.004;gl.uniformMatrix4fv(U.m,false,new Float32Array(mat()));gl.uniform1i(U.mode,mode);
if(pickAt&&PT){pickPass(w,h);gl.viewport(0,0,w,h);gl.clearColor(.043,.047,.055,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT)}
gl.drawElements(gl.TRIANGLES,idx.length,gl.UNSIGNED_SHORT,0);if(spin)needDraw()}
let drag=null;const pts=new Map();
cv.addEventListener('contextmenu',e=>e.preventDefault());
cv.addEventListener('pointerdown',e=>{cv.setPointerCapture(e.pointerId);pts.set(e.pointerId,[e.clientX,e.clientY]);drag={x:e.clientX,y:e.clientY,pan:e.button===2||e.shiftKey}});
cv.addEventListener('pointerup',e=>{pts.delete(e.pointerId);drag=null});
cv.addEventListener('pointermove',e=>{if(!drag)return;const p=pts.get(e.pointerId);
if(pts.size===2&&p){const o=[...pts.entries()].find(([k])=>k!==e.pointerId)[1],d0=Math.hypot(p[0]-o[0],p[1]-o[1]),d1=Math.hypot(e.clientX-o[0],e.clientY-o[1]);dist*=d0/Math.max(d1,1);pts.set(e.pointerId,[e.clientX,e.clientY]);needDraw();return}
const dx=e.clientX-drag.x,dy=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;if(p)pts.set(e.pointerId,[e.clientX,e.clientY]);
if(drag.pan){const s=dist/cv.clientHeight;cx-=dx*Math.cos(yaw)*s;cz+=dx*Math.sin(yaw)*s;cz-=dy*Math.cos(yaw)*s;cx-=dy*Math.sin(yaw)*s}
else{yaw-=dx*.006;pitch=Math.min(1.55,Math.max(.05,pitch+dy*.006))}needDraw()});
cv.addEventListener('wheel',e=>{e.preventDefault();dist*=Math.exp(e.deltaY*.001);needDraw()},{passive:false});
window.addEventListener('resize',needDraw);
$('ex').oninput=build;$('sm').oninput=build;$('az').oninput=light;$('el').oninput=light;
$('up').onclick=()=>{dark=!dark;$('up').setAttribute('aria-pressed',dark);build()};
document.querySelectorAll('[data-c]').forEach(b=>b.onclick=()=>{mode=+b.dataset.c;document.querySelectorAll('[data-c]').forEach(x=>x.setAttribute('aria-pressed',x===b));needDraw()});
const D=Math.max(C.w_mm,C.h_mm);
$('vo').onclick=()=>{yaw=.6;pitch=.75;dist=D*1.9;cx=cz=0;needDraw()};$('vt').onclick=()=>{yaw=0;pitch=1.55;dist=D*2;cx=cz=0;needDraw()};$('vl').onclick=()=>{yaw=0;pitch=.2;dist=D*1.8;cx=cz=0;needDraw()};
$('sp').onclick=()=>{spin=!spin;$('sp').setAttribute('aria-pressed',spin);needDraw()};
tag.textContent=C.w_mm.toFixed(2)+' x '+C.h_mm.toFixed(2)+' mm';
$('up').setAttribute('aria-pressed',dark);build();light();needDraw();
}
</script></body></html>
"""
