"""render.py — images to files and simple drawing: Pillow (PNG, resizing, text, lines) and tifffile (TIFF).

  png(path, a)          8-bit grey or RGB PNG (any numeric array: scaled to 0–255 when it is not 8-bit)
  preview(a, max_px)    a smaller copy for a look (block means), at most max_px on its longer side
  tiff(path, a)         a grey (8/16-bit) or RGB TIFF: the fake XL's images. On the XL, PyPhenom writes the TIFF
                        itself (PyPhenom.Save, with the Phenom's metadata)

Until 2026.12.08.7 phnt carried its own PNG and TIFF codecs and a 5 x 7 bitmap font (no imaging package was in the
installer); from 2026.12.08.8 the installer bundles Pillow and tifffile.
"""
from __future__ import annotations

import functools
import io
import math
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def to_u8(a) -> np.ndarray:
    a = np.asarray(a)
    if a.dtype == np.uint8:
        return a
    a = a.astype(np.float64)
    lo, hi = np.nanpercentile(a, [0.5, 99.5])
    if hi <= lo:
        hi = lo + 1.0
    return np.clip((a - lo) / (hi - lo) * 255.0 + 0.5, 0, 255).astype(np.uint8)


def preview(a, max_px: int = 1024) -> np.ndarray:
    """Block means by a whole factor, so that the longer side is at most max_px (the edge rows and columns that do
    not fill a block are dropped)."""
    a = np.asarray(a)
    n = int(np.ceil(max(a.shape[0], a.shape[1]) / max_px))
    if n <= 1:
        return a
    h, w = (a.shape[0] // n) * n, (a.shape[1] // n) * n
    b = a[:h, :w].astype(np.float64).reshape(h // n, n, w // n, n, *a.shape[2:]).mean(axis=(1, 3))
    return b.astype(a.dtype) if a.dtype.kind in "ui" else b


def _image(a) -> Image.Image:
    a = to_u8(a)
    if a.ndim == 3 and a.shape[2] == 4:
        a = a[:, :, :3]
    return Image.fromarray(np.ascontiguousarray(a), "RGB" if a.ndim == 3 else "L")


def png_bytes(a) -> bytes:
    buf = io.BytesIO()
    _image(a).save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def png(path, a) -> Path:
    p = Path(path)
    p.write_bytes(png_bytes(a))
    return p


def tiff(path, a) -> Path:
    """Grey uint8/uint16 or RGB uint8, uncompressed (any other array is scaled to 8 bits first)."""
    import tifffile
    a = np.asarray(a)
    if a.dtype not in (np.uint8, np.uint16):
        a = to_u8(a)
    p = Path(path)
    tifffile.imwrite(p, a, photometric="rgb" if a.ndim == 3 else "minisblack")
    return p


def _grey_or_rgb(a: np.ndarray) -> np.ndarray:
    if a.ndim == 3 and a.shape[2] == 4:
        return a[..., :3]
    if a.ndim == 3 and a.shape[2] == 1:
        return a[..., 0]
    return a


def read_png(data: bytes) -> np.ndarray:
    """PNG bytes -> an array: grey (h, w) or RGB (h, w, 3), 8-bit (palette and alpha images come back as RGB)."""
    try:
        im = Image.open(io.BytesIO(data))
        if im.format != "PNG":
            raise ValueError(f"not a PNG ({im.format})")
        if im.mode not in ("L", "RGB"):
            im = im.convert("RGB")
        return np.asarray(im).copy()
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 - Pillow's own errors, as ValueError for the callers
        raise ValueError(f"not a readable PNG: {e}") from e


def read_tiff(data: bytes) -> np.ndarray:
    """TIFF bytes -> an array (the first image): grey 8/16-bit or RGB, any layout tifffile reads (strips, tiles,
    compression it decodes); ValueError for anything that is not a TIFF it can read."""
    import tifffile
    try:
        with tifffile.TiffFile(io.BytesIO(data)) as tf:
            return _grey_or_rgb(tf.pages[0].asarray())
    except Exception as e:  # noqa: BLE001 - tifffile's own errors, as ValueError for the callers
        raise ValueError(f"not a readable TIFF: {e}") from e


def thumbnail(a, max_w: int = 640, max_h: int = 300) -> np.ndarray:
    """A copy that fits max_w x max_h (block means by a whole factor)."""
    a = np.asarray(a)
    n = int(np.ceil(max(a.shape[0] / max_h, a.shape[1] / max_w, 1.0)))
    return preview(a, int(np.ceil(max(a.shape[0], a.shape[1]) / n))) if n > 1 else a


def read_png_size(data: bytes) -> tuple[int, int]:
    """(width, height) of PNG bytes (for tests and checks)."""
    im = Image.open(io.BytesIO(data))
    assert im.format == "PNG"
    return im.size


# ---- drawing: text and lines into RGB arrays (spectra, element maps, legends, scale bars) ---------------------------

def _font_candidates() -> tuple[str, ...]:
    """System sans-serif fonts with µ, Å, ±, ° glyphs (Windows, macOS, Linux; no matplotlib needed)."""
    windir = os.environ.get("WINDIR", r"C:\Windows")
    return (
        os.path.join(windir, "Fonts", "segoeui.ttf"),
        os.path.join(windir, "Fonts", "arial.ttf"),
        os.path.join(windir, "Fonts", "calibri.ttf"),
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    )


@functools.lru_cache(maxsize=16)
def font(scale: int = 2) -> ImageFont.FreeTypeFont:
    """A system Unicode sans-serif font (it has µ, Å, ±, °: Pillow's default font draws µ as an empty box, the
    XL's scale bars, 2026-12-09), sized as the old 5 x 7 font was at this scale: a capital about 7 x scale pixels
    high. Pillow's own font if none is found."""
    size = max(8, int(round(9.5 * scale)))
    for path in _font_candidates():
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def text_size(s: str, scale: int = 2) -> tuple[int, int]:
    """(width, height) of s drawn with text(): its ink box from the drawing point."""
    if not s:
        return 0, 0
    x0, y0, x1, y1 = font(scale).getbbox(s)
    return int(x1), int(y1)


class _Canvas:
    """Batch Pillow drawing calls onto an RGB uint8 array with a single round-trip."""

    def __init__(self, img: np.ndarray):
        self._img = img
        self._im = None
        self._d = None

    def __enter__(self):
        self._im = Image.fromarray(self._img)
        self._d = ImageDraw.Draw(self._im)
        return self

    def __exit__(self, *exc):
        self._img[...] = np.asarray(self._im)
        return False

    def text(self, x: int, y: int, s: str, color=(0, 0, 0), scale: int = 2) -> None:
        self._d.text((x, y), s, fill=tuple(int(c) for c in color), font=font(scale))

    def line(self, x0: float, y0: float, x1: float, y1: float, color=(0, 0, 0), width: int = 1) -> None:
        self._d.line([(x0, y0), (x1, y1)], fill=tuple(int(c) for c in color), width=int(width))


def canvas(img: np.ndarray) -> _Canvas:
    """Context manager to batch multiple text/line draws onto img in one PIL round-trip."""
    return _Canvas(img)


def _draw(img: np.ndarray, fn) -> None:
    """Draw on img (an RGB uint8 array) in place with Pillow."""
    im = Image.fromarray(img)
    fn(ImageDraw.Draw(im))
    img[...] = np.asarray(im)


def text(img: np.ndarray, x: int, y: int, s: str, color=(0, 0, 0), scale: int = 2) -> None:
    """Draws s with its top left at (x, y) into an RGB uint8 image."""
    _draw(img, lambda d: d.text((x, y), s, fill=tuple(int(c) for c in color), font=font(scale)))


def line(img: np.ndarray, x0: float, y0: float, x1: float, y1: float, color=(0, 0, 0), width: int = 1) -> None:
    _draw(img, lambda d: d.line([(x0, y0), (x1, y1)], fill=tuple(int(c) for c in color), width=int(width)))


def _nice(x: float) -> float:
    """1, 2 or 5 times a power of ten, at most x."""
    if x <= 0:
        return 0.0
    e = 10 ** math.floor(math.log10(x))
    for m in (5, 2, 1):
        if m * e <= x:
            return m * e
    return e


def scale_bar(img, pixel_um: float) -> np.ndarray:
    """An RGB copy with a scale bar at the bottom left: about a fifth of the width, a round length, in µm or mm,
    white on a dark band (readable on any image)."""
    a = to_u8(img)
    rgb = np.stack([a] * 3, axis=-1) if a.ndim == 2 else a[..., :3].copy()
    h, w = rgb.shape[:2]
    if not pixel_um or pixel_um <= 0 or w < 64:
        return rgb
    length_um = _nice(0.2 * w * pixel_um)
    n = int(round(length_um / pixel_um))
    if n < 4:
        return rgb
    label = (f"{length_um / 1000:g} mm" if length_um >= 1000 else f"{length_um:g} µm")
    sc = 2 if w >= 400 else 1
    tw, th = text_size(label, sc)
    pad = 4 * sc
    bh = 3 * sc
    x0, y1 = pad * 2, h - pad * 2
    box = (max(0, y1 - th - bh - 3 * pad), min(h, y1 + pad), max(0, x0 - pad), min(w, x0 + max(n, tw) + pad))
    rgb[box[0]:box[1], box[2]:box[3]] = (rgb[box[0]:box[1], box[2]:box[3]] * 0.35).astype(np.uint8)
    rgb[y1 - bh:y1, x0:x0 + n] = (255, 255, 255)
    text(rgb, x0, y1 - bh - pad - th, label, (255, 255, 255), sc)
    return rgb


def contact_sheet(tiles: dict, nx: int, ny: int, labels: dict, tile_px: int = 240) -> np.ndarray:
    """One RGB image of a montage's tiles, laid out as on the sample (i left to right, j top to bottom), each tile
    shrunk to tile_px wide with its number and its line of numbers (labels[(i, j)] = (number, text))."""
    first = next(iter(tiles.values()))
    th0, tw0 = first.shape[:2]
    f = max(1, int(tw0 // tile_px))
    cw, ch = tw0 // f, th0 // f
    gap, bar = 4, 22
    out = np.full((ny * (ch + bar + gap) + gap, nx * (cw + gap) + gap, 3), 30, np.uint8)
    draws = []
    for (i, j), t in tiles.items():
        p = to_u8(preview(t, max(cw, ch)))
        p = p[:ch, :cw]
        if p.ndim == 2:
            p = np.stack([p] * 3, axis=-1)
        y, x = gap + j * (ch + bar + gap), gap + i * (cw + gap)
        out[y:y + p.shape[0], x:x + p.shape[1]] = p[..., :3]
        num, line_ = labels.get((i, j), ("", ""))
        tw, th = text_size(str(num), 2)
        out[y:y + th + 6, x:x + tw + 6] = (0, 0, 0)
        draws.append((x, y, str(num), str(line_)[: max(1, (cw - 4) // 6)]))
    with canvas(out) as c:
        for x, y, num_s, line_s in draws:
            c.text(x + 3, y + 3, num_s, (255, 220, 40), 2)
            c.text(x + 2, y + ch + 6, line_s, (220, 220, 220), 1)
    return out
