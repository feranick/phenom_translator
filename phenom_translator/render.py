"""render.py — images to files, with numpy and the standard library only (no imaging package in the installer).

  png(path, a)          8-bit grey or RGB PNG (any numeric array: scaled to 0–255 when it is not 8-bit)
  preview(a, max_px)    a smaller copy for a look (block means), at most max_px on its longer side
  tiff(path, a)         an uncompressed grey (8/16-bit) or RGB TIFF: the fake XL's images. On the XL, PyPhenom
                        writes the TIFF itself (PyPhenom.Save, with the Phenom's metadata)
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def to_u8(a) -> np.ndarray:
    a = np.asarray(a)
    if a.dtype == np.uint8:
        return a
    a = a.astype(np.float64)
    lo, hi = np.nanpercentile(a, 0.5), np.nanpercentile(a, 99.5)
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
    raw = b"".join(b"\x00" + rows[i].tobytes() for i in range(h))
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


def read_png_size(data: bytes) -> tuple[int, int]:
    """(width, height) of PNG bytes (for tests and checks)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])
