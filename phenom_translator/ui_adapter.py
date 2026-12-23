"""ui_adapter.py — Adapter implementation for the Phenom Pure over Windows UI Automation (`PHNT_MODE=ui`).

Talks to the desktop-session bridge (`ui_bridge.py`, on `lab_translator.bridge`) so the CLI, MCP server, runner,
and panels work identically from any session (including SSH), reusing all of phnt's existing analysis, schemas,
preview rendering, panel, and facility layers while keeping the XL's PyPhenom adapter completely untouched.
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

from lab_translator import bridge as B

from . import config, fei_tiff, profile, ui_bridge, ui_map
from .adapter import Adapter, AdapterError

# Pure G6 approximate ranges when not exposed directly by UIA
# Stroke live-measured on MVE093710-60515-S (Pure Single Mount): hard stops at (-8.96, +8.83) and (-8.86, -8.87) mm
_PURE_STROKE_M = [-0.0088, 0.0088]
_PURE_HFW_RANGE_M = [3.0e-6, 2500.0e-6]
_PURE_WD_RANGE_M = [1.0e-3, 30.0e-3]
_PURE_KV_RANGE = [5.3, 10.0]
_PURE_SPOT_RANGE = [3.3, 4.3]


_LONG_VERBS = (
    "acquire_sem", "acquire_navcam", "autofocus", "select_sem", "select_navcam", "activate", "standby",
    "set_presets", "set_topo_dial", "move_stage", "set_hfw", "auto_contrast",
)


class UiAdapter(Adapter):
    """Phenom Pure driven through PhenomUserInterface via `ui_bridge` (Stages U1 + U2)."""

    name = "ui"

    def __init__(self, bridge_dir: str | Path | None = None):
        self.bridge_dir = Path(bridge_dir) if bridge_dir else config.ui_bridge_dir()
        self.client = ui_bridge.client(self.bridge_dir)
        self._cache: dict | None = None
        self._cache_at: float = 0.0
        self._cache_ttl: float = 0.5
        self._cache_lock = threading.Lock()
        self._last_tiff_meta: dict = {}
        self._gallery_lock = threading.Lock()
        self._gallery_tiffs: list[Path] = []

    # ---- Bridge communication & caching -----------------------------------------------------------------------------
    def _invalidate(self) -> None:
        with self._cache_lock:
            self._cache = None
            self._cache_at = 0.0

    def _call(self, verb: str, args: dict | None = None, *, timeout_s: float = 30.0) -> dict:
        try:
            res = self.client.call(verb, args or {}, timeout_s=timeout_s)
        except B.BridgeError as e:
            raise AdapterError(str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise AdapterError(f"Pure UI bridge ({verb}): {type(e).__name__}: {e}") from e
        if verb == "status" or "instrument_mode" in res:
            with self._cache_lock:
                self._cache = dict(res)
                self._cache_at = time.monotonic()
        elif verb == "move_stage" and "x_m" in res and "y_m" in res:
            with self._cache_lock:
                if self._cache is not None:
                    self._cache["stage_m"] = [float(res["x_m"]), float(res["y_m"])]
                    if res.get("mode"):
                        self._cache["stage_mode"] = str(res["mode"])
                    self._cache["busy"] = None
                    self._cache_at = time.monotonic()
        elif verb == "acquire_sem" and "stage_m" in res:
            with self._cache_lock:
                if self._cache is not None:
                    self._cache["stage_m"] = list(res["stage_m"])
                    self._cache["busy"] = None
                    m = res.get("meta")
                    if isinstance(m, dict):
                        if m.get("beam_shift_m"):
                            self._cache["beam_shift_m"] = list(m["beam_shift_m"])
                        ch = m.get("crop_hint")
                        if isinstance(ch, (list, tuple)) and len(ch) == 4 and int(ch[2]) > 0 and int(ch[3]) > 0:
                            self._cache["fei_size_px"] = [int(ch[2]), int(ch[3])]
                        if m.get("wd_m") is not None:
                            self._cache["wd_m"] = float(m["wd_m"])
                    self._cache_at = time.monotonic()
        else:
            self._invalidate()
        return res

    def _busy_heartbeat_state(self) -> dict | None:
        hb = self.client.heartbeat()
        if hb.get("present") and self.client.alive(hb)[0] and hb.get("state") == "busy" and hb.get("verb") in _LONG_VERBS:
            inst = hb.get("instrument")
            # A verb publishes its final reading (busy=None) right before Bridge.handle() returns to idle, up to
            # HEARTBEAT_S before _beat() rewrites state='idle': do not mask fresh status calls behind it.
            if isinstance(inst, dict) and inst.get("instrument_mode"):
                if "busy" in inst and inst.get("busy") is None:
                    return None
                return dict(inst)
            with self._cache_lock:
                if self._cache is not None:
                    return dict(self._cache)
        return None

    def _fresh_heartbeat_state(self, max_age_s: float = 2.0) -> dict | None:
        hb = self.client.heartbeat()
        if not (hb.get("present") and self.client.alive(hb)[0]):
            return None
        inst = hb.get("instrument")
        if hb.get("state") == "busy" and hb.get("verb") in _LONG_VERBS:
            if isinstance(inst, dict) and inst.get("instrument_mode"):
                if "busy" not in inst or inst.get("busy") is not None:
                    return dict(inst)
            else:
                with self._cache_lock:
                    if self._cache is not None:
                        return dict(self._cache)
                return None
        if isinstance(inst, dict) and inst.get("instrument_mode"):
            # the reading's own time (labt: instrument['as_of'], set by the watcher or a verb's publish), not the
            # heartbeat's ('time', rewritten every second: with it a reading of any age passed, 2026.12.22.7)
            try:
                as_of = float(inst.get("as_of"))
            except (TypeError, ValueError):
                return None
            if (time.time() - as_of) <= max_age_s:
                return dict(inst)
        return None

    def _state(self, *, fresh: bool = False) -> dict:
        now = time.monotonic()
        if not fresh:
            with self._cache_lock:
                if self._cache is not None and (now - self._cache_at) < self._cache_ttl:
                    return dict(self._cache)
        # If a long-running UI verb (acquire_sem / autofocus / select_sem) holds the bridge, read heartbeat.json
        # instead of queueing behind it or contending with Qt UIA.
        busy_inst = self._busy_heartbeat_state()
        if busy_inst is not None:
            with self._cache_lock:
                self._cache = busy_inst
                self._cache_at = now
            return dict(busy_inst)
        return self._call("status", timeout_s=15.0)

    def status(self, skip: dict | None = None) -> dict:
        st = self._state(fresh=True)
        out = super().status(skip)
        if st.get("desktop_locked"):
            out.setdefault("warnings", []).append(
                "Windows desktop on the Pure PC is locked or showing a screensaver: UI clicks/keystrokes will fail "
                "(win32 error 5) until the PC desktop is unlocked"
            )
        return out

    def quick(self, skip: dict | None = None) -> dict:
        hb_inst = self._fresh_heartbeat_state(max_age_s=2.0)
        if hb_inst is not None:
            with self._cache_lock:
                self._cache = hb_inst
                self._cache_at = time.monotonic()
            return super().quick(skip)
        self._state(fresh=True)
        return super().quick(skip)

    def actual_image_aspect(self) -> float | None:
        """Actual saved tile height/width ratio learned from `<FeiImage>` `crop_hint` (guards against RDP aspect
        shifts where `OperationalSettings` reports `960x600` while saved TIFFs are `960x540`)."""
        st = self._state()
        sz = st.get("fei_size_px")
        if isinstance(sz, (list, tuple)) and len(sz) == 2 and float(sz[0]) > 0 and float(sz[1]) > 0:
            return float(sz[1]) / float(sz[0])
        ch = self._last_tiff_meta.get("crop_hint")
        if isinstance(ch, (list, tuple)) and len(ch) == 4 and float(ch[2]) > 0 and float(ch[3]) > 0:
            return float(ch[3]) / float(ch[2])
        return None

    def as_found(self) -> dict:
        # Promote any <FeiImage> coordinate learned in a prior request before runner records self.home
        self._call("status", {"sync_stage": True}, timeout_s=15.0)
        base = super().as_found()
        st = self._state()
        base["averaging"] = st.get("averaging")
        base["acquire_size_px"] = list(st["acquire_size_px"]) if st.get("acquire_size_px") else None
        base["label"] = st.get("label")
        return base

    # ---- Tier 0 reads -----------------------------------------------------------------------------------------------
    def versions(self) -> dict:
        hb = self.client.heartbeat()
        return {
            "backend": "ui",
            "bridge_version": hb.get("version"),
            "bridge_mode": hb.get("mode"),
            "application": self._last_tiff_meta.get("application_id") or "Phenom User Interface 1.10.6-rel",
            "instrument_id": self._last_tiff_meta.get("instrument_id") or "MVE093710-60515-S",
        }

    def instrument_mode(self) -> str:
        return str(self._state().get("instrument_mode") or "Unknown")

    def operational_mode(self) -> str:
        return str(self._state().get("operational_mode") or "Unavailable")

    def sem_mode(self) -> str:
        return str(self._state().get("sem_mode") or "Unknown")

    def door(self) -> str:
        # Phenom Pure door is manual and not exposed to UIA: only known closed when NavCam or SEM live view is active
        st = self._state()
        if st.get("instrument_mode") == "Operational" and st.get("operational_mode") in (
            "LiveSem", "AcquireSemImage", "LiveNavCam", "SelectingSem", "SelectingNavCam"
        ):
            return "Closed"
        return "Unknown"

    def holder(self) -> dict:
        st = self._state()
        present = st.get("instrument_mode") == "Operational"
        return {
            "type": 1,
            "type_name": "Pure Single Mount",
            "id": self._last_tiff_meta.get("holder_id") or "pure-single",
            "status": "Present" if present else "Unknown",
        }

    def stage(self) -> dict:
        # Bridge maintains consistent KeySteps / FeiImage-anchored coordinates across moves and acquisitions
        st = self._state()
        pos = st.get("stage_m")
        if pos and len(pos) == 2:
            return {"mode": str(st.get("stage_mode") or "KeySteps"), "x_m": float(pos[0]), "y_m": float(pos[1])}
        return {"mode": "Unknown", "x_m": 0.0, "y_m": 0.0}

    def stroke(self) -> dict:
        return {"x_m": list(_PURE_STROKE_M), "y_m": list(_PURE_STROKE_M)}

    def hfw(self) -> dict:
        st = self._state()
        return {"hfw_m": st.get("hfw_m"), "range_m": list(_PURE_HFW_RANGE_M)}

    def image_shift(self) -> dict:
        sh = self._last_tiff_meta.get("beam_shift_m") or self._state().get("beam_shift_m") or [0.0, 0.0]
        return {"xy_m": [float(sh[0]), float(sh[1])], "range_m": None}

    def high_tension(self) -> dict:
        return {"kv": self._state().get("kv"), "range_kv": list(_PURE_KV_RANGE)}

    def spot(self) -> dict:
        st = self._state()
        return {"value": st.get("spot"), "preset": st.get("spot_preset"), "range": list(_PURE_SPOT_RANGE)}

    def emission(self) -> dict:
        em_a = self._last_tiff_meta.get("emission_a")
        return {"current_a": float(em_a) if em_a is not None else 40.3e-6}

    def wd(self) -> dict:
        return {"wd_m": self._state().get("wd_m"), "range_m": list(_PURE_WD_RANGE_M)}

    def sed(self) -> dict:
        return {"present": False, "state": "Absent"}

    def charge_reduction(self) -> dict:
        p = self._state().get("pressure_pa")
        # Pure UI exposes pressure only, not charge-reduction stability target
        return {"target": "Unknown", "pressure_pa": p, "stable": True if p is not None else None}

    def exclusive(self) -> dict:
        return {"held": False, "message": None, "supported": False}

    def viewing_mode(self) -> dict:
        st = self._state()
        return {
            "detector": st.get("detector") or "All",
            "scan_mode": "Imaging" if st.get("operational_mode") == "LiveSem" else None,
            "size_px": st.get("acquire_size_px"),
            "averaging": st.get("averaging"),
        }

    def beam_blank(self) -> str:
        return "Unblanked" if self.operational_mode() in ("LiveSem", "AcquireSemImage") else "Blanked"

    def spectrometer(self) -> dict:
        return {"present": False, "acquiring": False, "temperature_k": None}

    def health(self) -> dict:
        return {"SystemOK": self.instrument_mode() == "Operational"}

    def licenses(self) -> dict:
        return {}

    def features(self) -> list:
        return ["Phenom Pure UI Automation"]

    def mix_factors(self) -> dict:
        return {}

    def contrast_brightness(self) -> dict:
        sl = (self._state().get("sliders") or {})
        out = {}
        if sl.get("contrast") is not None:
            out["contrast"] = float(sl["contrast"])
        if sl.get("brightness") is not None:
            out["brightness"] = float(sl["brightness"])
        return out

    def properties(self) -> dict:
        st = self._state(fresh=True)
        pre = st.get("presets") or {}
        return {
            "UI.Application": self.versions().get("application"),
            "UI.GalleryDir": st.get("gallery_dir"),
            "UI.KvPresets": pre.get("kv_choices") or [5.3, 10.0],
            "UI.SpotPresets": pre.get("spot_choices") or ["Image", "Point"],
            "UI.DetectorPresets": pre.get("detector_choices") or ["All", "Topo", "EastWest", "NorthSouth"],
            "UI.AcquireSizes": pre.get("acquire_size_choices") or [list(x) for x in ui_map.ACQUIRE_SIZES],
            "UI.AveragingPresets": pre.get("averaging_choices") or ["Live", "Medium", "High", "Best"],
        }

    # ---- Tier 1 imaging verbs ---------------------------------------------------------------------------------------
    def exclusive_get(self, message: str):
        # Phenom UI has no exclusive-access lock; runner's confirmation warns the operator not to touch the UI.
        return None

    def exclusive_release(self):
        return None

    def keep_awake(self):
        return None

    def set_kv(self, kv_: float) -> float:
        st = self._call("set_presets", {"kv": float(kv_)}, timeout_s=45.0)
        return float(st["kv"])

    def set_spot(self, value: float) -> float:
        st = self._call("set_presets", {"spot": float(value)}, timeout_s=30.0)
        return float(st["spot"])

    def set_view_detector(self, detector: str) -> str:
        st = self._call("set_presets", {"detector": str(detector)}, timeout_s=30.0)
        return str(st.get("detector") or detector)

    def set_topo_dial(self, angle_deg: float, strength: float = 1.0) -> dict:
        st = self._call("set_topo_dial", {"angle_deg": float(angle_deg), "strength": float(strength)}, timeout_s=30.0)
        return {
            "detector": st.get("detector"),
            "angle_deg": st.get("topo_angle_deg"),
            "strength": round(min(1.0, max(0.0, float(strength))), 3),
        }

    def acquire_size_choices(self) -> list[list[int]]:
        """Live `acquireSizeButton(W×H)` presets exposed by Phenom User Interface (tracks 16:9 / 16:10 viewport)."""
        pre = (self._state().get("presets") or {})
        choices = pre.get("acquire_size_choices")
        if isinstance(choices, list) and choices:
            return [list(x) for x in choices if isinstance(x, (list, tuple)) and len(x) == 2]
        return [list(x) for x in ui_map.ACQUIRE_SIZES]

    def set_acquire_presets(self, *, averaging=None, size_px=None) -> dict:
        st = self._call("set_presets", {"averaging": averaging, "size_px": size_px}, timeout_s=20.0)
        return {"averaging": st.get("averaging"), "size_px": st.get("acquire_size_px")}

    def set_hfw(self, hfw_m: float) -> float:
        st = self._call("set_hfw", {"hfw_m": float(hfw_m)}, timeout_s=30.0)
        if st.get("hfw_m") is None:
            raise AdapterError("HFW could not be read back from the Phenom UI databar")
        return float(st["hfw_m"])

    def set_label(self, label: str) -> str:
        st = self._call("set_label", {"label": str(label)}, timeout_s=15.0)
        return str(st.get("label") or "")

    def auto_contrast(self) -> dict:
        st = self._call("auto_contrast", timeout_s=20.0)
        sl = st.get("sliders") or {}
        out = {}
        if sl.get("contrast") is not None:
            out["contrast"] = float(sl["contrast"])
        if sl.get("brightness") is not None:
            out["brightness"] = float(sl["brightness"])
        return out

    def autofocus(self, algorithm: str = "Auto") -> float:
        st = self._call("autofocus", {"algorithm": algorithm}, timeout_s=45.0)
        if st.get("wd_m") is None:
            raise AdapterError("WD could not be read back after autofocus")
        return float(st["wd_m"])

    def abort(self):
        ui_bridge.request_abort(self.bridge_dir, reason="STOP")

    def autofocus_abort(self):
        ui_bridge.request_abort(self.bridge_dir, reason="STOP autofocus")

    def acquire_sem(self, acq: dict) -> dict:
        res = self._call("acquire_sem", {"acq": dict(acq)}, timeout_s=180.0)
        tiff_path = res.get("tiff_path")
        if not tiff_path:
            raise AdapterError("Pure UI bridge returned no TIFF path after acquisition")
        p = Path(tiff_path)
        with self._gallery_lock:
            if p not in self._gallery_tiffs:
                self._gallery_tiffs.append(p)
        out = self._read_tiff_settled(tiff_path, res.get("meta"))
        if out.get("meta"):
            self._last_tiff_meta = dict(out["meta"])
        return out

    def acquire_navcam(self, size_px=None, frames: int = 1) -> dict:
        args = {"size_px": list(size_px) if size_px else None, "frames": int(frames)}
        res = self._call("acquire_navcam", args, timeout_s=60.0)
        img_path = res.get("image_path") or res.get("tiff_path")
        if not img_path:
            raise AdapterError("Pure UI bridge returned no image path after NavCam acquisition")
        p = Path(img_path)
        with self._gallery_lock:
            if p not in self._gallery_tiffs:
                self._gallery_tiffs.append(p)
        out = self._read_tiff_settled(img_path, res.get("meta"))
        out["kind"] = "navcam"
        meta = dict(out.get("meta") or {})
        arr = out.get("array")
        if not meta.get("pixel_m") and meta.get("hfw_m") and arr is not None and getattr(arr, "ndim", 0) >= 2 and arr.shape[1] > 0:
            px = float(meta["hfw_m"]) / float(arr.shape[1])
            meta["pixel_m"] = [px, px]
        out["meta"] = meta
        return out

    TIFF_READ_RETRY_S = 2.0

    def _read_tiff_settled(self, tiff_path, meta) -> dict:
        """The bridge calls a TIFF written once its size holds for 0.15 s (2026.12.22.7); a pause in the UI's own write
        longer than that would end in a read of a part file. A failed read is tried again for TIFF_READ_RETRY_S."""
        end = time.monotonic() + self.TIFF_READ_RETRY_S
        while True:
            try:
                return fei_tiff.read_fei_tiff(tiff_path, crop=True, meta=meta)
            except Exception:  # noqa: BLE001 - Pillow/tifffile on a file still being written
                if time.monotonic() >= end:
                    raise
                time.sleep(0.2)

    def save(self, acq: dict, path) -> str:
        from . import render

        dst = Path(path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = acq.get("tiff_path")
        if src and Path(src).exists():
            src_p = Path(src)
            if src_p.suffix.lower() in (".tif", ".tiff"):
                if src_p.resolve() != dst.resolve():
                    moved = False
                    for _ in range(3):
                        try:
                            shutil.move(str(src_p), str(dst))
                            moved = True
                            break
                        except PermissionError:
                            time.sleep(0.15)
                        except OSError:
                            break
                    if not moved:
                        shutil.copy2(src_p, dst)
                    else:
                        with self._gallery_lock:
                            self._gallery_tiffs = [p for p in self._gallery_tiffs if p != src_p]
                        acq["tiff_path"] = str(dst)
                return str(dst)
            if acq.get("array") is not None:
                render.tiff(dst, acq["array"])
                try:
                    src_p.unlink()
                    with self._gallery_lock:
                        self._gallery_tiffs = [p for p in self._gallery_tiffs if p != src_p]
                except OSError:
                    pass
                acq["tiff_path"] = str(dst)
                return str(dst)
        if acq.get("array") is not None:
            render.tiff(dst, acq["array"])
            return str(dst)
        raise AdapterError("no TIFF or image array to save")

    def cleanup_gallery(self) -> int:
        """Remove any temporary TIFFs still left in the Phenom UI gallery (unsaved focus/contrast check frames
        or files whose move fell back to copy2 while Phenom UI's gallery briefly held a handle)."""
        with self._gallery_lock:
            pending = list(self._gallery_tiffs)
            self._gallery_tiffs.clear()
        removed = 0
        for p in pending:
            try:
                if p.exists():
                    p.unlink()
                    removed += 1
            except OSError:
                pass
        return removed

    # ---- Tier 2/3 (NavCam <-> SEM, wake from Standby, and keyboard-step stage moves) --------------------------------
    def select_device(self, device: str) -> str:
        if device == "Sem":
            st = self._call("select_sem", timeout_s=120.0)
            return str(st.get("operational_mode") or "LiveSem")
        if device == "NavCam":
            st = self._call("select_navcam", timeout_s=120.0)
            return str(st.get("operational_mode") or "LiveNavCam")
        raise AdapterError(f"Phenom Pure UI mode cannot select unknown device {device!r}")

    def activate(self, timeout_s: float = 240.0) -> str:
        st = self._call("activate", timeout_s=float(timeout_s))
        return str(st.get("instrument_mode") or "Operational")

    def standby(self, timeout_s: float = 120.0) -> str:
        st = self._call("standby", timeout_s=float(timeout_s))
        return str(st.get("instrument_mode") or "StandbyOrUnloaded")

    def move_to(self, x_m: float, y_m: float, mode: str = "backlash") -> dict:
        prof = profile.load()
        ui = prof.get("ui") or {}
        hfw_rng = (prof.get("ranges") or {}).get("hfw_um") or [3.0, 2500.0]
        raw_ya = ui.get("stage_y_aspect")
        # "auto" (and unpinned legacy default 0.5625) tracks the live viewport's acquire_size_px height/width ratio
        if raw_ya in (None, "", "auto") or (
            not ui.get("stage_y_aspect_fixed")
            and isinstance(raw_ya, (int, float))
            and abs(float(raw_ya) - ui_map.DEFAULT_Y_ASPECT) < 1e-6
        ):
            ya = None
        else:
            ya = float(raw_ya)
        settle_s = float(ui.get("stage_step_settle_s", ui_map.DEFAULT_STEP_SETTLE_S))
        try:
            st_now = self._state()
            pos_now = st_now.get("stage_m") or [0.0, 0.0]
            cur_hfw_um = float(st_now.get("hfw_m") or 500e-6) * 1e6
            ya_est = float(ya) if ya is not None else ui_map.viewport_y_aspect(st_now)
            move_timeout_s = ui_map.estimate_move_timeout_s(
                (float(x_m) - float(pos_now[0])) * 1e6,
                (float(y_m) - float(pos_now[1])) * 1e6,
                cur_hfw_um,
                y_aspect=ya_est,
                settle_s=settle_s,
            )
        except Exception:  # noqa: BLE001
            move_timeout_s = 120.0
        res = self._call(
            "move_stage",
            {
                "x_m": float(x_m),
                "y_m": float(y_m),
                "mode": str(mode),
                "y_aspect": ya,
                "y_sign": int(ui.get("stage_y_sign", ui_map.DEFAULT_Y_SIGN)),
                "settle_s": settle_s,
                "hfw_range_um": [float(hfw_rng[0]), float(hfw_rng[1])],
                "allow_hfw_zoom": bool(ui.get("stage_allow_hfw_zoom", True)),
            },
            timeout_s=move_timeout_s,
        )
        if "x_m" not in res or "y_m" not in res:
            raise AdapterError(
                f"Pure UI bridge (move_stage) returned payload without stage coordinates: {sorted(res)}"
            )
        return {
            "mode": str(res.get("mode") or "KeySteps"),
            "x_m": float(res["x_m"]),
            "y_m": float(res["y_m"]),
            "steps_sent": int(res.get("steps_sent", 0)),
        }

    def stage_stop(self):
        ui_bridge.request_abort(self.bridge_dir, reason="STOP stage")

    def start_live_scan(self) -> dict:
        st = self._state(fresh=True)
        return {"sem_mode_before": st.get("sem_mode"), "scan_mode_before": "Imaging", "sem_mode": st.get("sem_mode")}

    # ---- Unsupported operations in Stage U1 (clean, explicit refusals) ----------------------------------------------
    def _unsupported(self, what: str) -> None:
        raise AdapterError(f"{what} is not available in Phenom Pure UI mode (PHNT_MODE=ui, Stage U1)")

    def set_wd(self, wd_m: float) -> float:
        self._unsupported("direct WD setting (use focus.mode auto)")

    def set_contrast_brightness(self, contrast: float, brightness: float) -> dict:
        self._unsupported("direct contrast/brightness setting (use auto_contrast)")

    def set_mix_factors(self, f: dict) -> dict:
        self._unsupported("detector mix factors (use detector All or Topo)")

    def set_charge_reduction(self, target: str) -> dict:
        self._unsupported("charge reduction control")

    def sed_enable(self) -> str:
        self._unsupported("SED detector")

    def sed_disable(self) -> str:
        return "Absent"

    def set_image_shift(self, x_m: float, y_m: float) -> None:
        self._unsupported("beam image shift")

    def navcam_overview(self) -> dict:
        self._unsupported("NavCam overview")

    def unload_sample(self, timeout_s: float = 180.0) -> str:
        self._unsupported("remote sample unload (manual door: unload at the Pure PC)")

    def open_door(self, timeout_s: float = 30.0) -> str:
        self._unsupported("motorised door open (the Pure's door is manual)")

    def close_door(self, timeout_s: float = 30.0) -> str:
        self._unsupported("motorised door close (the Pure's door is manual)")

    def load_sample(self):
        self._unsupported("remote sample load (manual door: load at the Pure PC)")

    def eds_spot(self, center, size_px=None) -> dict:
        self._unsupported("EDS spectroscopy (the Pure has no EDS)")

    def eds_scan(self, center=(0.0, 0.0), size_px=None) -> dict:
        self._unsupported("EDS spectroscopy")

    def eds_raster(self, center, scale: float) -> dict:
        self._unsupported("EDS spectroscopy")

    def eds_start(self, live_s: float, method: str = "phenom"):
        self._unsupported("EDS spectroscopy")

    def eds_acquiring(self) -> bool:
        return False

    def eds_get(self) -> dict:
        self._unsupported("EDS spectroscopy")
