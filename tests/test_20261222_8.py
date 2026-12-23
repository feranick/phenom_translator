"""2026.12.22.8: the review of 2026.12.22.7's Wave 1.

(1) UiAdapter.quick() trusts the heartbeat's instrument by the reading's own time (instrument['as_of']), not the
heartbeat's ('time', rewritten every second). (2) acquire_sem clicks the AcquireButton where a shallow read of the
LiveToolbar finds it now, never at a remembered position; set_presets(trust_cached) trusts a reading at most
TRUST_STATE_S old. (3) move_stage sends Esc before its reading and before every pass. (4) A TIFF that cannot be read
yet is read again. (5) A series' clipping check takes float images. (6) Run.state writes under its lock."""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from phenom_translator import fei_tiff, runner, store, ui_adapter, ui_win


# ---- (1) the heartbeat's reading by its own age ---------------------------------------------------------------------
class _Client:
    def __init__(self, hb):
        self.hb = hb

    def heartbeat(self):
        return dict(self.hb)

    def alive(self, hb):
        return True, ""


def _adapter(hb):
    a = object.__new__(ui_adapter.UiAdapter)
    a.client = _Client(hb)
    a._cache, a._cache_at, a._cache_lock = None, 0.0, threading.Lock()
    return a


def test_quick_trusts_a_reading_by_its_own_age_not_the_heartbeats():
    now = time.time()
    inst = {"instrument_mode": "Operational", "operational_mode": "LiveSem"}
    old = _adapter({"present": True, "state": "idle", "time": now, "instrument": {**inst, "as_of": now - 30.0}})
    assert old._fresh_heartbeat_state(max_age_s=2.0) is None          # a fresh heartbeat, a 30 s old reading
    fresh = _adapter({"present": True, "state": "idle", "time": now, "instrument": {**inst, "as_of": now - 0.5}})
    assert fresh._fresh_heartbeat_state(max_age_s=2.0)["operational_mode"] == "LiveSem"
    none = _adapter({"present": True, "state": "idle", "time": now, "instrument": dict(inst)})
    assert none._fresh_heartbeat_state(max_age_s=2.0) is None         # no time of its own: not trusted


# ---- (2) the AcquireButton where it is now; a trusted state at most TRUST_STATE_S old ------------------------------
class _Win:
    def __init__(self):
        self.keys, self.clicks = [], []

    def focus_window(self, _h):
        return True

    def send_key(self, vk, extended=False):
        self.keys.append(vk)
        return 2

    def send_ctrl_key(self, vk, extended=False):
        self.keys.append(("ctrl", vk))
        return 4

    def click_screen(self, x, y, **_kw):
        self.clicks.append((x, y))
        return {"ok": True}


class _Uia:
    def __init__(self, poll):
        self.poll = poll
        self.snapshots = 0

    def fast_busy_poll(self, _hwnd):
        return dict(self.poll)

    def snapshot(self, _hwnd):
        self.snapshots += 1
        btn = {"type": "Button", "name": "", "id": "", "class": "AcquireButton_QMLTYPE_201",
               "class_base": "AcquireButton", "offscreen": False, "rect": [500, 900, 60, 60], "ancestry": ""}
        return [btn], [None]


def _backend(tmp_path, uia):
    bk = object.__new__(ui_win.WinPureBackend)
    bk.gallery_dir = tmp_path
    bk._pos_m = [0.0, 0.0]
    bk._has_fei_anchor = False
    bk._last_beam_shift_m = None
    bk._last_fei_size_px = None
    bk._last_snap = None
    bk._acquire_btn_cache = None
    bk._last_state = None
    bk._last_state_at = float("-inf")
    bk.win = _Win()
    bk._window = lambda: {"hwnd": 1, "pid": 7, "title": "Phenom"}
    bk._get_uia = lambda: uia
    return bk


def test_the_acquire_button_is_taken_from_a_shallow_read_now(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    uia = _Uia({"busy": None, "acquire_visible": True, "acquire_rect": [100, 200, 40, 40]})
    bk = _backend(tmp_path, uia)
    w, btn, _ = bk._find_toolbar_button("AcquireButton", use_cache=True)
    assert btn["rect"] == [100, 200, 40, 40] and btn["from_poll"] and uia.snapshots == 0


def test_no_acquire_button_in_the_toolbar_means_a_full_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    # NavCam, a switch made at the PC, or the button hidden: no rectangle from the shallow read, so no blind click
    uia = _Uia({"busy": None, "acquire_visible": False, "acquire_rect": None})
    bk = _backend(tmp_path, uia)
    w, btn, _ = bk._find_toolbar_button("AcquireButton", use_cache=True)
    assert uia.snapshots == 1 and btn["rect"] == [500, 900, 60, 60] and not btn.get("from_poll")


def test_no_remembered_acquire_position_is_clicked(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    uia = _Uia({"busy": None, "acquire_visible": False, "acquire_rect": None})
    bk = _backend(tmp_path, uia)
    bk._acquire_btn_cache = (1, None, [10, 10, 40, 40])          # what 2026.12.22.7 kept and clicked
    w, btn, _ = bk._find_toolbar_button("AcquireButton", use_cache=True)
    assert btn["rect"] != [10, 10, 40, 40]


def test_set_presets_trusts_only_a_recent_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    bk = _backend(tmp_path, _Uia({}))
    state = {"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": None, "detector": "All",
             "averaging": "High", "acquire_size_px": [1920, 1080],
             "presets": {"acquire_size_choices": [[960, 540], [1920, 1080]]}}
    reads = []
    bk.read_state = lambda: reads.append(1) or dict(state)
    bk._last_state = dict(state)
    bk._last_state_at = time.monotonic() - (ui_win.WinPureBackend.TRUST_STATE_S + 5.0)
    bk.set_presets(detector="All", size_px=[1920, 1080], averaging=16, trust_cached=True)
    assert len(reads) >= 1                                          # too old: read again
    reads.clear()
    bk._last_state_at = time.monotonic()
    bk.set_presets(detector="All", size_px=[1920, 1080], averaging=16, trust_cached=True)
    assert reads == []                                              # recent: trusted


# ---- (3) Esc before the reading and before every pass ---------------------------------------------------------------
def test_move_stage_sends_esc_before_reading_and_before_each_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    bk = _backend(tmp_path, _Uia({}))
    order = []
    bk.win.send_key = lambda vk, extended=False: order.append(("key", vk)) or 2
    bk.win.send_ctrl_key = lambda vk, extended=False: order.append(("ctrl", vk)) or 4
    bk.read_state = lambda: order.append(("read",)) or {
        "instrument_mode": "Operational", "operational_mode": "LiveSem", "hfw_m": 500e-6, "drawer_open": False,
        "acquire_size_px": [960, 540], "wd_m": 7.1e-3}
    bk.move_stage(400e-6, 0.0, y_aspect=0.5625, settle_s=0.0)
    assert order[0] == ("key", ui_win.VK_ESCAPE) and order[1] == ("read",)
    first_arrow = next(n for n, o in enumerate(order) if o[0] in ("key", "ctrl") and o[1] != ui_win.VK_ESCAPE)
    assert order[first_arrow - 1] == ("key", ui_win.VK_ESCAPE)


# ---- (4) a TIFF not readable yet is read again ------------------------------------------------------------------------
def test_a_tiff_still_being_written_is_read_again(monkeypatch):
    a = object.__new__(ui_adapter.UiAdapter)
    tries = []

    def read(path, crop=True, meta=None):
        tries.append(path)
        if len(tries) < 3:
            raise OSError("image file is truncated")
        return {"kind": "sem", "array": np.zeros((4, 4), np.uint8), "meta": {}}

    monkeypatch.setattr(fei_tiff, "read_fei_tiff", read)
    monkeypatch.setattr(ui_adapter.time, "sleep", lambda _s: None)
    out = a._read_tiff_settled("x.tiff", None)
    assert out["kind"] == "sem" and len(tries) == 3


def test_a_tiff_that_never_reads_still_fails(monkeypatch):
    a = object.__new__(ui_adapter.UiAdapter)
    a.TIFF_READ_RETRY_S = 0.0
    monkeypatch.setattr(fei_tiff, "read_fei_tiff", lambda *a_, **k: (_ for _ in ()).throw(OSError("bad")))
    with pytest.raises(OSError):
        a._read_tiff_settled("x.tiff", None)


# ---- (5) the series' clipping check -----------------------------------------------------------------------------------
def test_the_series_clip_check_takes_any_image():
    src = (runner.Path(runner.__file__).parent / "runner_imaging.py").read_text(encoding="utf-8")
    assert "analysis.exposure(arr)\n                clip" not in src
    assert "np.issubdtype(np.asarray(arr).dtype, np.integer) and g.size else 0.0" in src


# ---- (6) Run.state writes under its lock ------------------------------------------------------------------------------
def test_run_state_writes_under_its_lock(tmp_path, monkeypatch):
    r = object.__new__(runner.Run)
    r.folder = tmp_path
    r.id = "run_x"
    r._started_mono = time.monotonic()
    r._state = {}
    r._state_flushed_at = 0.0
    r._state_lock = threading.RLock()
    held = []
    real = store.write_json

    def write(p, d):
        held.append(r._state_lock._is_owned())
        return real(p, d)

    monkeypatch.setattr(runner.store, "write_json", write)
    monkeypatch.setattr(runner, "panel_dir", lambda: tmp_path / "panel")
    r.state(state="running", message="x")
    assert held and all(held)
    assert store.read_json(tmp_path / "state.json")["message"] == "x"
