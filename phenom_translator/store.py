"""store.py — the small JSON files phnt remembers between sessions.

One place for where they live (PHNT_HOME on the instrument; PHNT_OUT/sim_<name> with either simulator, so practice
runs never touch the instrument's records) and how they are written (a temporary file, then an atomic replace that
is retried while Windows holds the file for a moment). A missing or unreadable file reads as empty.
"""
from __future__ import annotations

from collections import OrderedDict
import copy
import json
import os
import threading
import time
from pathlib import Path

from . import config

_CACHE_LOCK = threading.Lock()
_CACHE: OrderedDict[str, tuple[tuple[int, int, int], dict]] = OrderedDict()
_CACHE_MAX = 64


def clear_cache() -> None:
    """Drop all cached JSON reads (used by tests or after external bulk changes)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def path(name: str) -> Path:
    """PHNT_HOME/<name> on the instrument; PHNT_OUT/sim_<name> with a simulator. On a facility PC the facility
    folder's live\\ for every account (sim_<name> there with a simulator), so that one lock and one record serve them
    all; live\\ is the only folder there that users may change."""
    if config.facility_active():
        return config.live_dir() / (f"sim_{name}" if config.simulated() else name)
    return (config.out_dir() / f"sim_{name}") if config.simulated() else (config.home() / name)


def read(name: str) -> dict:
    return read_json(path(name))


def read_json(p: Path) -> dict:
    """Read a JSON dict, cached by (ino, mtime_ns, size) and returned as a deep copy; {} when missing or
    unreadable (never cached: only a good read is)."""
    return read_json_checked(p)[0]


def read_json_checked(p: Path) -> tuple[dict, bool]:
    """(the JSON dict, read): read False when the file is there but could not be read or parsed (Windows holding
    it while it is replaced, an antivirus scan): then {} and nothing cached, so the next read tries again. A
    missing file is (={}, True). Only a good read is cached: the same bug in ls6t (2026-12-05) left a learned store
    empty until its file changed, after one failed read."""
    p = Path(p)
    key = str(p)
    try:
        st = p.stat()
    except OSError:
        with _CACHE_LOCK:
            _CACHE.pop(key, None)
        return {}, True
    sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit[0] == sig:
            _CACHE.move_to_end(key)
            return copy.deepcopy(hit[1]), True
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        out = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}, False                         # not cached: the next read tries again
    with _CACHE_LOCK:
        _CACHE[key] = (sig, copy.deepcopy(out))
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return out, True


def write(name: str, data: dict) -> dict:
    return write_json(path(name), data)


def write_json(p: Path, data: dict) -> dict:
    """Atomic: never a half-written file for a reader (the runner, the MCP server, another app)."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    # one temporary file per writer: the runner and its watchdog thread (and the panel) write state files at once
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        replace_retry(tmp, p)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    with _CACHE_LOCK:
        _CACHE.pop(str(p), None)
    return data


def replace_retry(src, dst, tries: int = 100, wait_s: float = 0.02):
    """os.replace, tried again while Windows refuses it (another process, e.g. a virus scanner or a reader, has
    one of the files open for a moment)."""
    for k in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if k == tries - 1:
                raise
            time.sleep(wait_s)


def tail_lines(p, n: int, *, chunk_size: int = 16384, skip_blank: bool = True) -> list[str]:
    """Read the last `n` lines from a UTF-8 text file by seeking backwards in bounded chunks (oldest first)."""
    if n <= 0:
        return []
    step_size = max(1, int(chunk_size))
    try:
        fh = open(Path(p), "rb")
    except OSError:
        return []
    with fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        if size == 0:
            return []
        pos = size
        chunks: list[bytes] = []
        nl_count = 0
        while pos > 0:
            step = min(step_size, pos)
            pos -= step
            fh.seek(pos)
            chunk = fh.read(step)
            chunks.append(chunk)
            nl_count += chunk.count(b"\n")
            if pos == 0 or nl_count > n:
                raw = b"".join(reversed(chunks))
                if pos > 0:
                    nl = raw.find(b"\n")
                    raw = raw[nl + 1:] if nl != -1 else b""
                text = raw.decode("utf-8-sig" if pos == 0 else "utf-8", errors="replace")
                lines = text.splitlines()
                if skip_blank:
                    lines = [ln for ln in lines if ln.strip()]
                if pos == 0 or len(lines) >= n:
                    return lines[-n:]
    return []


def tail_jsonl(p, n: int, *, chunk_size: int = 16384) -> list[dict]:
    """Read and JSON-decode the last `n` non-blank lines of a JSONL file (oldest first), skipping malformed lines."""
    out: list[dict] = []
    for ln in tail_lines(p, n, chunk_size=chunk_size, skip_blank=True):
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out
