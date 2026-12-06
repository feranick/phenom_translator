"""render.py — images to files, with numpy and the standard library only (no imaging package in the installer).

  png(path, a)          8-bit grey or RGB PNG (any numeric array: scaled to 0–255 when it is not 8-bit)
  preview(a, max_px)    a smaller copy for a look (block means), at most max_px on its longer side
  tiff(path, a)         an uncompressed grey (8/16-bit) or RGB TIFF: the fake XL's images. On the XL, PyPhenom
                        writes the TIFF itself (PyPhenom.Save, with the Phenom's metadata)
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

import numpy as np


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
    a = np.asarray(a)
    n = int(np.ceil(max(a.shape[0], a.shape[1]) / max_px))
    if n <= 1:
        return a
    h, w = (a.shape[0] // n) * n, (a.shape[1] // n) * n
    b = a[:h, :w].astype(np.float64)
    b = b.reshape(h // n, n, w // n, n, *a.shape[2:]).mean(axis=(1, 3))
    return b.astype(a.dtype) if a.dtype.kind in "ui" else b


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_bytes(a) -> bytes:
    a = to_u8(a)
    if a.ndim == 3 and a.shape[2] == 4:
        a = a[:, :, :3]
    color = 2 if a.ndim == 3 else 0
    h, w = a.shape[:2]
    rows = a.reshape(h, -1)
    buf = np.empty((h, 1 + rows.shape[1]), dtype=np.uint8)
    buf[:, 0] = 0
    buf[:, 1:] = rows
    raw = buf.tobytes()
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b""))


def png(path, a) -> Path:
    p = Path(path)
    p.write_bytes(png_bytes(a))
    return p


def tiff(path, a) -> Path:
    """Baseline TIFF, little-endian, one strip, no compression: grey uint8/uint16 or RGB uint8."""
    a = np.asarray(a)
    if a.dtype not in (np.uint8, np.uint16):
        a = to_u8(a)
    rgb = a.ndim == 3
    h, w = a.shape[:2]
    spp, bps = (3, 8) if rgb else (1, 8 * a.dtype.itemsize)
    data = np.ascontiguousarray(a.astype(a.dtype.newbyteorder("<"))).tobytes()
    entries = []

    def tag(code, typ, count, value):
        entries.append((code, typ, count, value))
    n_tags = 10 if rgb else 9
    ifd_at = 8
    extra_at = ifd_at + 2 + 12 * n_tags + 4
    bps_at = extra_at
    data_at = extra_at + (6 if rgb else 0)
    tag(256, 4, 1, w)
    tag(257, 4, 1, h)
    tag(258, 3, spp, bps_at if rgb else bps)
    tag(259, 3, 1, 1)
    tag(262, 3, 1, 2 if rgb else 1)
    tag(273, 4, 1, data_at)
    tag(277, 3, 1, spp)
    tag(278, 4, 1, h)
    tag(279, 4, 1, len(data))
    if rgb:
        tag(284, 3, 1, 1)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_at) + struct.pack("<H", len(entries)))
    for code, typ, count, value in entries:
        if typ == 3 and count == 1:
            out += struct.pack("<HHIHH", code, typ, count, value, 0)
        else:
            out += struct.pack("<HHII", code, typ, count, value)
    out += struct.pack("<I", 0)
    if rgb:
        out += struct.pack("<HHH", 8, 8, 8)
    out += data
    p = Path(path)
    p.write_bytes(bytes(out))
    return p


def read_png(data: bytes) -> np.ndarray:
    """PNG bytes as written by png_bytes (8-bit grey or RGB, filters None or Up) -> an array; ValueError for
    anything else (phnt reads back only its own PNGs: the panel's latest image)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idats, w = 8, [], 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or color not in (0, 2) or interlace:
                raise ValueError(f"PNG depth {depth}, colour type {color}, interlace {interlace}: not phnt's")
            ch = 3 if color == 2 else 1
        elif kind == b"IDAT":
            idats.append(body)
        pos += 12 + n
    if not w:
        raise ValueError("PNG without IHDR")
    raw = np.frombuffer(zlib.decompress(b"".join(idats)), dtype=np.uint8).reshape(h, 1 + w * ch)
    filt, px = raw[:, 0], raw[:, 1:].copy()
    for i in range(h):
        if filt[i] == 2 and i:
            px[i] = (px[i].astype(np.uint16) + px[i - 1]).astype(np.uint8)
        elif filt[i] not in (0, 2):
            raise ValueError(f"PNG filter {filt[i]}: not phnt's")
    return px.reshape(h, w, ch) if ch == 3 else px.reshape(h, w)


def read_tiff(data: bytes) -> np.ndarray:
    """An uncompressed TIFF -> an array (the first image): grey 8/16-bit or RGB 8-bit, in strips, either byte order;
    phnt's own (render.tiff) and other uncompressed ones. ValueError for compressed, tiled or other kinds (phnt
    installs no Pillow: planned 2026-12-05, written for `phnt overlay` on montages)."""
    if data[:4] == b"II*\x00":
        e = "<"
    elif data[:4] == b"MM\x00*":
        e = ">"
    else:
        raise ValueError("not a TIFF")
    ifd = struct.unpack(e + "I", data[4:8])[0]
    n = struct.unpack(e + "H", data[ifd:ifd + 2])[0]
    size = {1: 1, 2: 1, 3: 2, 4: 4, 16: 8}
    tags = {}
    for k in range(n):
        code, typ, count = struct.unpack(e + "HHI", data[ifd + 2 + 12 * k:ifd + 10 + 12 * k])
        raw = data[ifd + 10 + 12 * k:ifd + 14 + 12 * k]
        nb = size.get(typ, 1) * count
        if nb > 4:
            raw = data[struct.unpack(e + "I", raw)[0]:][:nb]
        fmt = {3: "H", 4: "I"}.get(typ)
        tags[code] = list(struct.unpack(e + fmt * count, raw[:nb])) if fmt else None
    w, h = tags[256][0], tags[257][0]
    comp = (tags.get(259) or [1])[0]
    if comp != 1:
        raise ValueError(f"TIFF compression {comp}: only uncompressed TIFFs are read here")
    if 322 in tags or 273 not in tags:
        raise ValueError("a tiled TIFF: only strips are read here")
    spp = (tags.get(277) or [1])[0]
    bps = (tags.get(258) or [8])[0]
    if bps not in (8, 16) or spp not in (1, 3, 4):
        raise ValueError(f"TIFF with {spp} samples of {bps} bits: grey or RGB, 8 or 16 bits")
    offs, counts = tags[273], tags.get(279) or [w * h * spp * bps // 8]
    buf = b"".join(data[o:o + c] for o, c in zip(offs, counts))
    dt = np.dtype(np.uint8) if bps == 8 else np.dtype(e + "u2")
    a = np.frombuffer(buf, dtype=dt, count=w * h * spp).reshape(h, w, spp) if spp > 1 else \
        np.frombuffer(buf, dtype=dt, count=w * h).reshape(h, w)
    return a[..., :3] if spp == 4 else a


def thumbnail(a, max_w: int = 640, max_h: int = 300) -> np.ndarray:
    """A copy that fits max_w x max_h (block means by a whole factor)."""
    a = np.asarray(a)
    n = int(np.ceil(max(a.shape[0] / max_h, a.shape[1] / max_w, 1.0)))
    return preview(a, int(np.ceil(max(a.shape[0], a.shape[1]) / n))) if n > 1 else a


def read_png_size(data: bytes) -> tuple[int, int]:
    """(width, height) of PNG bytes (for tests and checks)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


# ---- drawing: a 5 x 7 bitmap font and lines, for plots without matplotlib (spectra, element maps) ---------------
_FONT = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "10001", "11001", "10101", "10011", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "a": ("00000", "00000", "01110", "00001", "01111", "10001", "01111"),
    "b": ("10000", "10000", "10110", "11001", "10001", "10001", "11110"),
    "c": ("00000", "00000", "01110", "10000", "10000", "10001", "01110"),
    "d": ("00001", "00001", "01101", "10011", "10001", "10001", "01111"),
    "e": ("00000", "00000", "01110", "10001", "11111", "10000", "01110"),
    "f": ("00110", "01001", "01000", "11100", "01000", "01000", "01000"),
    "g": ("00000", "01111", "10001", "10001", "01111", "00001", "01110"),
    "h": ("10000", "10000", "10110", "11001", "10001", "10001", "10001"),
    "i": ("00100", "00000", "01100", "00100", "00100", "00100", "01110"),
    "j": ("00010", "00000", "00110", "00010", "00010", "10010", "01100"),
    "k": ("10000", "10000", "10010", "10100", "11000", "10100", "10010"),
    "l": ("01100", "00100", "00100", "00100", "00100", "00100", "01110"),
    "m": ("00000", "00000", "11010", "10101", "10101", "10001", "10001"),
    "n": ("00000", "00000", "10110", "11001", "10001", "10001", "10001"),
    "o": ("00000", "00000", "01110", "10001", "10001", "10001", "01110"),
    "p": ("00000", "00000", "11110", "10001", "11110", "10000", "10000"),
    "q": ("00000", "00000", "01101", "10011", "01111", "00001", "00001"),
    "r": ("00000", "00000", "10110", "11001", "10000", "10000", "10000"),
    "s": ("00000", "00000", "01110", "10000", "01110", "00001", "11110"),
    "t": ("01000", "01000", "11100", "01000", "01000", "01001", "00110"),
    "u": ("00000", "00000", "10001", "10001", "10001", "10011", "01101"),
    "v": ("00000", "00000", "10001", "10001", "10001", "01010", "00100"),
    "w": ("00000", "00000", "10001", "10001", "10101", "10101", "01010"),
    "x": ("00000", "00000", "10001", "01010", "00100", "01010", "10001"),
    "y": ("00000", "00000", "10001", "10001", "01111", "00001", "01110"),
    "z": ("00000", "00000", "11111", "00010", "00100", "01000", "11111"),
    " ": ("00000",) * 7,
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "01100", "00100", "01000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "?": ("01110", "10001", "00001", "00010", "00100", "00000", "00100"),
}
_FONT["µ"] = ("00000", "00000", "10001", "10001", "10011", "11101", "10000")


def text_size(s: str, scale: int = 2) -> tuple[int, int]:
    return (len(s) * 6 - 1) * scale, 7 * scale


def text(img: np.ndarray, x: int, y: int, s: str, color=(0, 0, 0), scale: int = 2) -> None:
    """Draws s with its top left at (x, y) into an RGB uint8 image; characters outside the font print as '?'."""
    h, w = img.shape[:2]
    for k, ch in enumerate(s):
        g = _FONT.get(ch, _FONT["?"])
        for r, row in enumerate(g):
            for c, bit in enumerate(row):
                if bit == "1":
                    y0, x0 = y + r * scale, x + (k * 6 + c) * scale
                    if 0 <= y0 < h and 0 <= x0 < w:
                        img[y0:min(h, y0 + scale), x0:min(w, x0 + scale)] = color


def line(img: np.ndarray, x0: float, y0: float, x1: float, y1: float, color=(0, 0, 0), width: int = 1) -> None:
    n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    xs = np.clip(np.round(np.linspace(x0, x1, n)).astype(int), 0, img.shape[1] - 1)
    ys = np.clip(np.round(np.linspace(y0, y1, n)).astype(int), 0, img.shape[0] - 1)
    for d in range(width):
        img[np.clip(ys + d - width // 2, 0, img.shape[0] - 1), xs] = color


def polyline(img: np.ndarray, xs, ys, color=(0, 0, 0), width: int = 1) -> None:
    for i in range(len(xs) - 1):
        line(img, xs[i], ys[i], xs[i + 1], ys[i + 1], color, width)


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
        text(out, x + 3, y + 3, str(num), (255, 220, 40), 2)
        text(out, x + 2, y + ch + 6, str(line_)[: max(1, (cw - 4) // 6)], (220, 220, 220), 1)
    return out
