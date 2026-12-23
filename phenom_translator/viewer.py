"""viewer.py: what `phnt view` draws, the newest EDS spectrum of this account's requests (labt's view window,
lab_translator.viewer; phnt 2026.12.17.4 on labt 2026.12.17.5).

The window is labt's, beside the session window (Start > phnt > phnt view): each second it calls collect() and draws
what it returns, with the plot page's tools (a readout on a crosshair, zoom, marks with dx, dy and y2/y1, peaks above
a threshold, the legend's toggles).

collect() -> {"title", "unit" (y), "x_label", "series": [{"name", "x", "y"}], "points", "expected", "live", "time",
              "note"?, "file"?}

**Files only**, never the Phenom or PyPhenom (as the session window's Panel.view): the spectra this account's requests
wrote (config.out_dir(), the newest requests first). Each spectrum is an .msa with, since phnt 2026.12.17.4, its plot
page beside it (`<tag>.html`, eds.plot_series: counts, background and fit in keV): the window draws the page's own
series, so it shows what the chat's page shows; without a page (an older request) the .msa's counts. A spectrum
cannot be read while it counts (the Phenom keeps it until it ends: adapter, Q19), so "live" says only that an EDS
request is counting and its spectra will appear here as each one ends.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import config, store

NEWEST_REQUESTS = 10                  # the request folders looked at, the newest first
LIVE_STATES = ("queued", "running", "awaiting_confirmation")
NO_DATA = {"title": "phnt view: no EDS spectrum yet", "unit": "counts", "x_label": "keV", "series": [], "points": 0,
           "expected": None, "live": False}

_pages: dict = {}                     # (path, mtime_ns, size) -> the page's data (a page is parsed once)
_msas: dict = {}                      # (path, mtime_ns, size) -> legacy .msa series (parsed once)
_folder_msa: dict = {}                # folder_str -> (dir_sig, newest_msa_path_or_None)
_last_collect: tuple | None = None    # (signature, payload_dict) — returned by identity when nothing changed


def _stat_key(path: Path) -> tuple | None:
    try:
        st = path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _requests(base: Path) -> list[Path]:
    """This account's newest request folders (run_ and survey_), the newest first (their names hold their time)."""
    try:
        found = [Path(e.path) for e in os.scandir(base) if e.is_dir() and e.name.startswith(("run_", "survey_"))]
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name.split("_", 1)[1], reverse=True)[:NEWEST_REQUESTS]


def _is_eds(study) -> bool:
    return isinstance(study, dict) and (str(study.get("kind") or "").startswith("eds") or bool(study.get("eds")))


def _counting(folders: list[Path]) -> str | None:
    """The newest request when it is an EDS request that has not ended: its id, else None."""
    if not folders:
        return None
    f = folders[0]
    st = store.read_json(f / "state.json")
    if st.get("state") not in LIVE_STATES:
        return None
    studies = store.read_json(f / "request.json").get("studies") or {}
    return f.name if any(_is_eds(s) for s in studies.values()) else None


def _folder_newest_msa(f: Path) -> tuple[Path | None, os.stat_result | None]:
    f_str = str(f)
    dir_sig = _stat_key(f)
    if dir_sig is None:
        _folder_msa.pop(f_str, None)
        return None, None
    cached = _folder_msa.get(f_str)
    if cached is not None and cached[0] == dir_sig:
        cand = cached[1]
        if cand is None:
            return None, None
        try:
            return cand, cand.stat()
        except OSError:
            pass
    best, best_st, when = None, None, -1.0
    try:
        with os.scandir(f) as it:
            for entry in it:
                if not entry.name.lower().endswith(".msa"):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                if st.st_mtime > when:
                    best, best_st, when = Path(entry.path), st, st.st_mtime
    except OSError:
        return None, None
    if len(_folder_msa) >= 64:
        _folder_msa.clear()
    _folder_msa[f_str] = (dir_sig, best)
    return best, best_st


def _newest_msa(folders: list[Path]) -> tuple[Path | None, os.stat_result | None]:
    best, best_st, when = None, None, -1.0
    for f in folders:
        p, st = _folder_newest_msa(f)
        if p is not None and st is not None and st.st_mtime > when:
            best, best_st, when = p, st, st.st_mtime
    return best, best_st


def _page(path: Path) -> dict | None:
    """The plot page's data (lab_translator.plotpage), parsed once per version of the file; None without one."""
    from lab_translator import plotpage
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if key not in _pages:
        _pages.clear()
        try:
            _pages[key] = plotpage.data_of(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _pages[key] = None
    return _pages[key]


def _msa_series(path: Path, st: os.stat_result | None = None) -> list:
    """Legacy .msa fallback (a request from before 2026.12.17.4), parsed once per (path, mtime_ns, size)."""
    try:
        st = st or path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    if key not in _msas:
        _msas.clear()
        from . import eds
        _msas[key] = eds.plot_series(eds.read_msa(path))
    return _msas[key]


def collect() -> dict:
    """What the view window draws now: the newest spectrum of this account's requests (its page's series, else the
    .msa's counts), and whether an EDS request is counting. Returns the exact same dict object when nothing on disk
    changed, hitting lab_translator.viewer's identity fast path without re-parsing or re-comparing points."""
    global _last_collect
    base = config.out_dir()
    folders = _requests(base)
    msa, msa_st = _newest_msa(folders)
    live_sig = (folders[0].name, _stat_key(folders[0] / "state.json"),
                _stat_key(folders[0] / "request.json")) if folders else None
    msa_sig = (str(msa), msa_st.st_ino, msa_st.st_mtime_ns, msa_st.st_size,
               _stat_key(msa.with_suffix(".html"))) if (msa is not None and msa_st is not None) else None
    sig = (str(base), live_sig, msa_sig)
    if _last_collect is not None and _last_collect[0] == sig:
        return _last_collect[1]
    live = _counting(folders)
    if msa is None or msa_st is None:
        out = dict(NO_DATA)
    else:
        when = time.strftime("%H:%M:%S", time.localtime(msa_st.st_mtime))
        page = _page(msa.with_suffix(".html"))
        if page and page.get("series"):
            out = {"title": page.get("title") or msa.stem, "unit": page.get("unit") or "counts",
                   "x_label": page.get("x_label") or "keV", "series": page["series"],
                   "file": str(msa.with_suffix(".html")), "note": f"{msa.parent.name}"}
        else:
            out = {"title": msa.stem, "unit": "counts", "x_label": "keV", "series": _msa_series(msa, msa_st),
                   "file": str(msa), "note": f"{msa.parent.name}: no plot page (a request from before phnt "
                                             "2026.12.17.4): the counts alone"}
        out.update(points=len(out["series"][0]["x"]) if out["series"] else 0, expected=None, live=False, time=when)
    if live:
        out["live"] = True
        out["note"] = (f"{live} is counting: its spectra appear here as each one ends"
                       + (f" · {out['note']}" if out.get("note") else ""))
    _last_collect = (sig, out)
    return out
