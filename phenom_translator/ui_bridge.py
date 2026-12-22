"""ui_bridge.py — desktop-session bridge for Phenom Pure UI Automation, built on `lab_translator.bridge`.

Runs in the interactive Windows desktop session where `PhenomUserInterface` is open (`phnt ui-bridge`, or started
automatically inside `phnt session` when `PHNT_MODE=ui`). The CLI, MCP server, runner, and panels (including over
SSH) talk to it through files in `config.ui_bridge_dir()` (`cmd_<seq>.json`, `res_<seq>.json`, `heartbeat.json`).

Non-blocking STOP / Abort: while `acquire_sem` or `autofocus` holds `Bridge._io`, `UiAdapter.abort()` writes
`abort.json` in the bridge folder; the running verb checks `abort_requested()` every 250 ms and clicks the visible
`Cancel` button immediately.

Includes `FakeUiBackend`: a pure-Python stateful simulator of Phenom User Interface 1.10.6-rel that writes real
`FeiImage`-tagged TIFFs to a temporary gallery folder so Stage U1 tests run identically on macOS, Linux, and Windows.
"""
from __future__ import annotations

import itertools
import math
import os
import threading
import time
from pathlib import Path

import numpy as np
from lab_translator import bridge as B

from . import __version__, config, fei_tiff, store, ui_map

_CLIENT_SEQ_LOCK = threading.Lock()
_CLIENT_SEQ_COUNT = itertools.count(1)

PROTOCOL = 1
WATCH_S = 2.5
START_HINT = "start the Pure UI bridge in the desktop session (`phnt ui-bridge` or `phnt session`)"


def abort_path(folder: str | Path) -> Path:
    return Path(folder) / "abort.json"


def request_abort(folder: str | Path, reason: str = "STOP") -> Path:
    p = abort_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    return store.write_json(p, {"time": time.time(), "reason": reason})


def clear_abort(folder: str | Path) -> None:
    try:
        abort_path(folder).unlink()
    except FileNotFoundError:
        pass


def abort_requested(folder: str | Path, since: float = 0.0) -> str | None:
    d = store.read_json(abort_path(folder))
    if not d:
        return None
    if float(d.get("time") or 0.0) >= since - 0.5:
        return str(d.get("reason") or "STOP")
    return None


# ---- Simulated Pure UI backend (cross-platform pytest & CI) ---------------------------------------------------------
class FakeUiBackend:
    """Pure-Python simulator of Phenom User Interface 1.10.6-rel (writes real FeiImage-tagged TIFFs)."""

    mode = "ui_fake"

    def __init__(self, gallery_dir: str | Path, *, acquire_delay_s: float = 0.05, focus_delay_s: float = 0.02,
                 step_delay_s: float = 0.005, stage_angle_deg: float = ui_map.DEFAULT_STAGE_ANGLE_DEG,
                 phys_offset_m: tuple[float, float] = (350e-6, -200e-6),
                 acquire_sizes: list[list[int]] | tuple[tuple[int, int], ...] | None = None,
                 saved_size_px: list[int] | tuple[int, int] | None = None,
                 autofocus_wd_mm: float = 7.105):
        self.gallery_dir = Path(gallery_dir)
        self.gallery_dir.mkdir(parents=True, exist_ok=True)
        self.acquire_delay_s = float(acquire_delay_s)
        self.focus_delay_s = float(focus_delay_s)
        self.step_delay_s = float(step_delay_s)
        self.stage_angle_deg = float(stage_angle_deg)
        self._acquire_sizes = [list(x) for x in (acquire_sizes or ui_map.ACQUIRE_SIZES)]
        self._saved_size_px = [int(saved_size_px[0]), int(saved_size_px[1])] if saved_size_px else None
        self._last_fei_size_px: list[int] | None = None
        self._autofocus_wd_mm = float(autofocus_wd_mm)
        default_sz = list(self._acquire_sizes[1] if len(self._acquire_sizes) > 1 else self._acquire_sizes[0])
        # Simulated physical <samplePosition> offset from initial [0, 0] (tests closed-loop anchoring & no mid-run jump)
        self._phys_m: list[float] = [float(phys_offset_m[0]), float(phys_offset_m[1])]
        self._has_fei_anchor: bool = False
        self._fei_offset_m: list[float] | None = None
        self.state = {
            "instrument_mode": "Operational",
            "operational_mode": "LiveSem",
            "sem_mode": "Imaging",
            "busy": None,
            "countdown": None,
            "has_cancel": False,
            "kv": 10.0,
            "spot": 4.3,
            "spot_preset": "Point",
            "detector": "All",
            "detector_text": "BSD Full",
            "topo_angle_deg": None,
            "topo_strength": 0.0,
            "side_panel_open": False,
            "hfw_m": 844e-6,
            "mag": 830.0,
            "wd_m": 7.122e-3,
            "pressure_pa": 1.0,
            "label": "pure-sample",
            "averaging": "High",
            "averaging_frames": 16,
            "acquire_size_px": default_sz,
            "time_estimate_s": 8,
            "drawer_open": False,
            "stage_m": [0.0, 0.0],
            "stage_mode": "KeySteps",
            "beam_shift_m": [0.0, 0.0],
            "contrast": 0.52,
            "brightness": 0.41,
        }
        self._seq = 0
        self.calls: list[tuple[str, dict]] = []

    def sync_stage(self) -> None:
        if not self._has_fei_anchor and self._fei_offset_m is not None:
            self.state["stage_m"] = [
                round(self.state["stage_m"][0] + self._fei_offset_m[0], 9),
                round(self.state["stage_m"][1] + self._fei_offset_m[1], 9),
            ]
            self._fei_offset_m = None
            self._has_fei_anchor = True
            self.state["stage_mode"] = "FeiImage"

    def info(self) -> dict:
        return {
            "running": True,
            "reachable": True,
            "pid": 15708,
            "title": "Phenom User Interface (fake)",
            "minimized": False,
            "gallery_dir": str(self.gallery_dir),
        }

    def read_state(self) -> dict:
        s = dict(self.state)
        s["presets"] = {
            "present": True,
            "drawer_open": s["drawer_open"],
            "kv": s["kv"],
            "spot_preset": s["spot_preset"],
            "spot": s["spot"],
            "detector": s["detector"],
            "averaging": s["averaging"],
            "averaging_frames": s["averaging_frames"],
            "acquire_size_px": list(s["acquire_size_px"]),
            "time_estimate_s": s["time_estimate_s"],
            "kv_choices": [5.3, 10.0],
            "spot_choices": ["Image", "Point"],
            "detector_choices": ["All", "Topo", "EastWest", "NorthSouth"],
            "averaging_choices": ["Live", "Medium", "High", "Best"],
            "acquire_size_choices": [list(x) for x in self._acquire_sizes],
        }
        s["y_aspect"] = round(ui_map.viewport_y_aspect(s), 6)
        if self._last_fei_size_px is not None:
            s["fei_size_px"] = list(self._last_fei_size_px)
        s["sliders"] = {"contrast": s["contrast"], "brightness": s["brightness"],
                        "values": [0.067, 0.104, s["contrast"], s["brightness"], 0.5]}
        s["gallery_dir"] = str(self.gallery_dir)
        return s

    def set_topo_dial(self, angle_deg: float, strength: float = 1.0) -> dict:
        self.calls.append(("set_topo_dial", {"angle_deg": float(angle_deg), "strength": float(strength)}))
        if self.state["instrument_mode"] != "Operational" or self.state["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot set topo dial in {self.state['instrument_mode']} / {self.state['operational_mode']}")
        k = min(1.0, max(0.0, float(strength)))
        if k <= 0.02:
            return self.set_presets(detector="All")
        ang = round(float(angle_deg) % 360.0, 1)
        self.state["topo_angle_deg"] = ang
        self.state["topo_strength"] = k
        self.state["detector_text"] = f"BSD {int(round(ang))}°"
        if min(ang, 360.0 - ang) <= 5.0:
            self.state["detector"] = "NorthSouth"
        elif abs(ang - 270.0) <= 5.0:
            self.state["detector"] = "EastWest"
        else:
            self.state["detector"] = "Topo"
        return self.read_state()

    def set_presets(self, *, kv=None, spot=None, detector=None, averaging=None, size_px=None) -> dict:
        self.calls.append(("set_presets", {"kv": kv, "spot": spot, "detector": detector,
                                           "averaging": averaging, "size_px": size_px}))
        if self.state["instrument_mode"] != "Operational" or self.state["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot change presets in {self.state['instrument_mode']} / {self.state['operational_mode']}")
        if kv is not None:
            want_kv, _ = ui_map.resolve_kv_preset(kv)
            self.state["kv"] = want_kv
        if spot is not None:
            nm, num, _ = ui_map.resolve_spot_preset(spot)
            self.state["spot_preset"] = nm
            self.state["spot"] = num
        if detector is not None:
            det, _ = ui_map.resolve_detector_preset(detector)
            self.state["detector"] = det
            if det == "All":
                self.state["detector_text"] = "BSD Full"
                self.state["topo_angle_deg"] = None
                self.state["topo_strength"] = 0.0
            elif det == "NorthSouth":
                self.state["detector_text"] = "BSD 0°"
                self.state["topo_angle_deg"] = 0.0
                self.state["topo_strength"] = 1.0
            elif det == "EastWest":
                self.state["detector_text"] = "BSD 270°"
                self.state["topo_angle_deg"] = 270.0
                self.state["topo_strength"] = 1.0
            else:
                self.state["detector_text"] = "BSD 45°"
                self.state["topo_angle_deg"] = 45.0
                self.state["topo_strength"] = 0.65
        if averaging is not None:
            nm, fr, _ = ui_map.resolve_averaging_preset(averaging)
            self.state["averaging"] = nm
            self.state["averaging_frames"] = fr
        if size_px is not None:
            sz, _ = ui_map.resolve_acquire_size(size_px, choices=self._acquire_sizes)
            self.state["acquire_size_px"] = list(sz)
        return self.read_state()

    def set_hfw(self, hfw_m: float) -> dict:
        self.calls.append(("set_hfw", {"hfw_m": hfw_m}))
        if self.state["operational_mode"] != "LiveSem":
            raise RuntimeError("not in LiveSem")
        # Pure HFW range roughly 3 um .. 2500 um (depends slightly on WD)
        lo, hi = 3e-6, 2500e-6
        if not lo <= hfw_m <= hi:
            raise RuntimeError(f"HFW {hfw_m * 1e6:.1f} um out of range ({lo * 1e6:.1f}-{hi * 1e6:.1f} um)")
        self.state["hfw_m"] = round(float(hfw_m), 9)
        self.state["mag"] = round(0.700 / self.state["hfw_m"], 1)
        return self.read_state()

    def auto_contrast(self) -> dict:
        self.calls.append(("auto_contrast", {}))
        self.state["contrast"] = 0.55
        self.state["brightness"] = 0.44
        return self.read_state()

    def autofocus(self, *, abort_check=None, publish=None, timeout_s: float = 35.0) -> dict:
        self.calls.append(("autofocus", {}))
        if publish:
            publish({"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "autofocus"})
        end = time.monotonic() + self.focus_delay_s
        while time.monotonic() < end:
            if abort_check and abort_check():
                raise RuntimeError("autofocus cancelled")
            time.sleep(0.01)
        self.state["wd_m"] = self._autofocus_wd_mm * 1e-3
        return self.read_state()

    def acquire_sem(self, acq: dict, *, abort_check=None, publish=None, timeout_s: float = 150.0) -> dict:
        import tifffile

        self.calls.append(("acquire_sem", dict(acq)))
        self.set_presets(detector=acq.get("detector"), size_px=acq.get("size_px"), averaging=acq.get("frames"))
        t0 = time.monotonic()
        end = t0 + self.acquire_delay_s
        if publish:
            publish({"instrument_mode": "Operational", "operational_mode": "AcquireSemImage",
                     "busy": "acquiring", "countdown": "0:01"})
        while time.monotonic() < end:
            if abort_check and abort_check():
                raise RuntimeError("acquisition cancelled")
            time.sleep(0.01)

        self._seq += 1
        w, h = self._saved_size_px if self._saved_size_px is not None else self.state["acquire_size_px"]
        self._last_fei_size_px = [int(w), int(h)]
        px_m = self.state["hfw_m"] / float(w)
        px_um = px_m * 1e6
        # Continuous world-coordinate sample texture (shifted by physical stage with stage_angle_deg rotation!)
        # so real analysis.stitch() phase correlation and calibration:grid stage-axis checks work end-to-end.
        rng = np.random.default_rng(1000 + self._seq)
        yy, xx = np.mgrid[0:h, 0:w]
        ux = (xx - w / 2.0) * px_um
        uy = -(yy - h / 2.0) * px_um  # stage +y is up in the image
        th = math.radians(self.stage_angle_deg)
        ct, st_ = math.cos(th), math.sin(th)
        sx_um, sy_um = self._phys_m[0] * 1e6, self._phys_m[1] * 1e6
        # Rotate stage displacement into image coordinates
        wx = ux + (sx_um * ct - sy_um * st_)
        wy = uy + (sx_um * st_ + sy_um * ct)
        # Non-periodic multi-scale features (strong unique phase correlation peak for stitch/repeatability)
        # plus bright circular particles for particle segmentation
        base = (
            65.0
            + 20.0 * np.sin(2 * np.pi * wx / 173.0) * np.cos(2 * np.pi * wy / 137.0)
            + 16.0 * np.sin(2 * np.pi * (wx * 0.71 + wy * 0.70) / 89.0)
            + 14.0 * np.cos(2 * np.pi * (wx * 0.43 - wy * 0.90) / 53.0)
        )
        # Deterministic scatter of smooth raised dome particles in sample coordinates
        # (separate smooth height surface `height` so EastWest/NorthSouth render true physical slopes!)
        height = (
            10.0 * np.sin(2 * np.pi * wx / 240.0) * np.cos(2 * np.pi * wy / 190.0)
        )
        for px0, py0, rad in (
            (180.0, -110.0, 26.0), (490.0, -240.0, 32.0), (260.0, -290.0, 22.0),
            (600.0, -140.0, 28.0), (110.0, -260.0, 24.0), (410.0, -70.0, 25.0),
            (720.0, -320.0, 30.0), (50.0, -40.0, 27.0), (350.0, -195.0, 29.0),
        ):
            r2 = (wx - px0) ** 2 + (wy - py0) ** 2
            mask = r2 <= rad ** 2
            base[mask] = 215.0
            height[mask] += 40.0 * np.sqrt(np.maximum(0.0, 1.0 - r2[mask] / (rad ** 2)))
        det_now = self.state["detector"]
        if det_now in ("Topo", "EastWest", "NorthSouth"):
            # Physical Pure BSD dial slope (verified 2026-12-21 on BRKRSPC-SEM2):
            #   0° = NorthSouth (+dz/dv, top lit), 45° = top-left lit, 90° = left lit (+dz/du), 270° = EastWest (-dz/du)
            gy, gx = np.gradient(height)
            ang = self.state.get("topo_angle_deg")
            if ang is None:
                ang = 0.0 if det_now == "NorthSouth" else (270.0 if det_now == "EastWest" else 45.0)
            rad_a = math.radians(float(ang))
            slope = gy * math.cos(rad_a) + gx * math.sin(rad_a)
            k = float(self.state.get("topo_strength") or 1.0)
            topo_img = np.clip(128.0 + slope * 18.0, 0, 255)
            base = (1.0 - k) * base + k * topo_img
        img = np.clip(base + rng.normal(0, 2.5, (h, w)), 0, 255).astype(np.uint8)
        dh = 32
        databar = np.full((dh, w), 20, dtype=np.uint8)
        full = np.vstack([img, databar])

        # Closed-loop FeiImage anchor update (same logic as WinPureBackend)
        fx, fy = self._phys_m[0], self._phys_m[1]
        if self._has_fei_anchor:
            self.state["stage_m"] = [fx, fy]
        elif self._fei_offset_m is None:
            self._fei_offset_m = [fx - self.state["stage_m"][0], fy - self.state["stage_m"][1]]
        else:
            self.state["stage_m"] = [fx - self._fei_offset_m[0], fy - self._fei_offset_m[1]]

        xml = fei_tiff.build_fei_xml({
            "width": w,
            "height": h,
            "databar_height": dh,
            "crop_hint": [0, 0, w, h],
            "databar_label": self.state["label"],
            "pixel_m": [px_m, px_m],
            "stage_m": [fx, fy],
            "beam_shift_m": list(self.state["beam_shift_m"]),
            "wd_m": self.state["wd_m"],
            "kv": self.state["kv"],
            "spot": self.state["spot"],
            "spot_preset": self.state["spot_preset"],
            "frames": self.state["averaging_frames"],
            "detector": self.state["detector"],
            "pressure_pa": self.state["pressure_pa"],
            "contrast": self.state["contrast"],
            "brightness": self.state["brightness"],
        })
        out_path = self.gallery_dir / f"{self.state['label']}{self._seq:02d}.tiff"
        tifffile.imwrite(str(out_path), full, extratags=[(fei_tiff.FEI_TAG, "s", 0, xml, True)])
        return {
            "tiff_path": str(out_path),
            "seconds": round(time.monotonic() - t0, 3),
            "stage_m": list(self.state["stage_m"]),
            "fei_stage_m": [fx, fy],
        }

    def move_stage(self, x_m: float, y_m: float, *, y_aspect: float | None = None,
                   y_sign: int = ui_map.DEFAULT_Y_SIGN, settle_s: float = 0.0,
                   hfw_range_um: tuple[float, float] = (3.0, 2500.0), allow_hfw_zoom: bool = True,
                   abort_check=None, publish=None, timeout_s: float = 120.0) -> dict:
        st0 = self.read_state()
        true_y_aspect = ui_map.viewport_y_aspect(st0)
        eff_y_aspect = float(y_aspect) if y_aspect is not None else true_y_aspect
        self.calls.append(("move_stage", {"x_m": x_m, "y_m": y_m, "y_aspect": eff_y_aspect, "y_sign": y_sign}))
        if self.state["instrument_mode"] != "Operational" or self.state["operational_mode"] != "LiveSem":
            raise RuntimeError(f"cannot move stage in {self.state['instrument_mode']} / {self.state['operational_mode']}")
        t0 = time.monotonic()
        orig_hfw_m = float(self.state["hfw_m"])
        dx_um = (float(x_m) - self.state["stage_m"][0]) * 1e6
        dy_um = (float(y_m) - self.state["stage_m"][1]) * 1e6
        if math.hypot(dx_um, dy_um) < 0.5:
            return {"mode": self.state["stage_mode"], "x_m": self.state["stage_m"][0],
                    "y_m": self.state["stage_m"][1], "steps_sent": 0, "hfw_changed": False,
                    "y_aspect": round(eff_y_aspect, 6), "seconds": 0.0}
        passes = ui_map.plan_move_passes(
            dx_um, dy_um, orig_hfw_m * 1e6,
            y_aspect=eff_y_aspect, y_sign=y_sign,
            hfw_range_um=hfw_range_um, allow_hfw_zoom=allow_hfw_zoom,
        )
        steps_sent = 0
        hfw_changed = False
        cur_hfw_m = orig_hfw_m
        try:
            for p in passes:
                if abort_check and abort_check():
                    raise RuntimeError("stage move cancelled")
                if p["hfw_um"] is not None:
                    self.set_hfw(p["hfw_um"] * 1e-6)
                    hfw_changed = True
                    cur_hfw_m = float(self.state["hfw_m"])
                rem_dx = (float(x_m) - self.state["stage_m"][0]) * 1e6
                rem_dy = (float(y_m) - self.state["stage_m"][1]) * 1e6
                steps, _ = ui_map._plan_at_hfw(rem_dx, rem_dy, cur_hfw_m * 1e6, y_aspect=eff_y_aspect, y_sign=y_sign)
                for direction, ctrl in steps:
                    if abort_check and abort_check():
                        raise RuntimeError("stage move cancelled")
                    sdx, sdy = ui_map.step_delta_m(direction, ctrl, cur_hfw_m, y_aspect=eff_y_aspect, y_sign=y_sign)
                    pdx, pdy = ui_map.step_delta_m(direction, ctrl, cur_hfw_m, y_aspect=true_y_aspect, y_sign=y_sign)
                    self.state["stage_m"][0] = round(self.state["stage_m"][0] + sdx, 9)
                    self.state["stage_m"][1] = round(self.state["stage_m"][1] + sdy, 9)
                    self._phys_m[0] = round(self._phys_m[0] + pdx, 9)
                    self._phys_m[1] = round(self._phys_m[1] + pdy, 9)
                    steps_sent += 1
                    if publish:
                        publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                                 "sem_mode": "Imaging", "busy": "moving", "stage_m": list(self.state["stage_m"])})
                    if self.step_delay_s > 0:
                        time.sleep(self.step_delay_s)
        finally:
            if hfw_changed:
                self.set_hfw(orig_hfw_m)
        return {
            "mode": self.state["stage_mode"],
            "x_m": self.state["stage_m"][0],
            "y_m": self.state["stage_m"][1],
            "steps_sent": steps_sent,
            "hfw_changed": hfw_changed,
            "y_aspect": round(eff_y_aspect, 6),
            "seconds": round(time.monotonic() - t0, 3),
        }

    def select_sem(self, *, abort_check=None, publish=None, timeout_s: float = 100.0) -> dict:
        self.calls.append(("select_sem", {}))
        if abort_check and abort_check():
            raise RuntimeError("select SEM cancelled")
        self.state["instrument_mode"] = "Operational"
        self.state["operational_mode"] = "LiveSem"
        self.state["sem_mode"] = "Imaging"
        self.state["stage_m"] = [0.0, 0.0]
        self.state["stage_mode"] = "KeySteps"
        self._has_fei_anchor = False
        self._fei_offset_m = None
        return self.read_state()


# ---- Bridge wiring --------------------------------------------------------------------------------------------------
def _make_verbs(backend, folder: Path) -> dict[str, B.Verb]:
    def v_status(ctx):
        if ctx.args.get("sync_stage") and hasattr(backend, "sync_stage"):
            backend.sync_stage()
        return backend.read_state()

    def v_set_presets(ctx):
        a = ctx.args
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "setting_presets"})
        st = backend.set_presets(
            kv=a.get("kv"),
            spot=a.get("spot"),
            detector=a.get("detector"),
            averaging=a.get("averaging"),
            size_px=a.get("size_px"),
        )
        ctx.publish(st)
        return st

    def v_set_topo_dial(ctx):
        a = ctx.args
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "setting_topo_dial"})
        st = backend.set_topo_dial(float(a["angle_deg"]), float(a.get("strength", 1.0)))
        ctx.publish(st)
        return st

    def v_set_hfw(ctx):
        st = backend.set_hfw(float(ctx.args["hfw_m"]))
        ctx.publish(st)
        return st

    def v_auto_contrast(ctx):
        st = backend.auto_contrast()
        ctx.publish(st)
        return st

    def v_autofocus(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "autofocus"})
        st = backend.autofocus(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(10.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_acquire_sem(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "AcquireSemImage", "busy": "acquiring"})
        res = backend.acquire_sem(
            dict(ctx.args.get("acq") or {}),
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        try:
            ctx.publish(backend.read_state())
        except Exception:  # noqa: BLE001
            pass
        return res

    def v_select_sem(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "SelectingSem", "busy": "moving_to_sem"})
        st = backend.select_sem(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_move_stage(ctx):
        a = ctx.args
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "moving"})
        raw_ya = a.get("y_aspect")
        ya = None if raw_ya in (None, "", "auto") else float(raw_ya)
        res = backend.move_stage(
            float(a["x_m"]),
            float(a["y_m"]),
            y_aspect=ya,
            y_sign=int(a.get("y_sign", ui_map.DEFAULT_Y_SIGN)),
            settle_s=float(a.get("settle_s", ui_map.DEFAULT_STEP_SETTLE_S)),
            hfw_range_um=tuple(a.get("hfw_range_um") or (3.0, 2500.0)),
            allow_hfw_zoom=bool(a.get("allow_hfw_zoom", True)),
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        try:
            ctx.publish(backend.read_state())
        except Exception:  # noqa: BLE001
            pass
        return res

    return {
        "status": B.Verb(v_status, allowance_s=15.0, tier=0, doc="read Phenom UI state"),
        "set_presets": B.Verb(v_set_presets, allowance_s=45.0, tier=1, doc="set kV, spot, detector, averaging, size"),
        "set_topo_dial": B.Verb(v_set_topo_dial, allowance_s=30.0, tier=1, doc="set BSD Topological imaging dial (angle, strength)"),
        "set_hfw": B.Verb(v_set_hfw, allowance_s=30.0, tier=1, doc="set databar FW via SetValue + Enter"),
        "auto_contrast": B.Verb(v_auto_contrast, allowance_s=20.0, tier=1, doc="click SemContrastBrightnessButton"),
        "autofocus": B.Verb(v_autofocus, allowance_s=45.0, tier=1, doc="click SemFocusButton and wait"),
        "acquire_sem": B.Verb(v_acquire_sem, allowance_s=180.0, tier=1, doc="click AcquireButton and locate new TIFF"),
        "select_sem": B.Verb(v_select_sem, allowance_s=120.0, tier=2, doc="click MoveToSemButton and wait for LiveSem"),
        "move_stage": B.Verb(v_move_stage, allowance_s=120.0, tier=2, doc="move stage via Arrow / Ctrl+Arrow keys"),
    }


def make_backend(gallery_dir: str | Path | None = None, *, fake: bool = False):
    gdir = Path(gallery_dir) if gallery_dir else config.ui_gallery_dir()
    if fake:
        return FakeUiBackend(gdir)
    from . import ui_win

    return ui_win.WinPureBackend(gdir)


def make_bridge(folder: str | Path | None = None, *, backend=None, gallery_dir: str | Path | None = None,
                fake: bool = False, kind: str = "console") -> B.Bridge:
    bdir = Path(folder) if folder else config.ui_bridge_dir()
    bk = backend if backend is not None else make_backend(gallery_dir, fake=fake)
    return B.Bridge(
        "phnt",
        _make_verbs(bk, bdir),
        bdir,
        version=__version__,
        protocol=PROTOCOL,
        info=bk.info,
        mode=getattr(bk, "mode", "ui"),
        kind=kind,
        watch=bk.read_state,
        every_s=WATCH_S,
    )


class _UiBridgeClient(B.Client):
    """Bridge client with a thread-safe monotonic counter in `_seq()` (defense in depth against same-tick
    `time.time_ns()` collisions between main and watchdog threads even when paired with older labt installs)."""

    @staticmethod
    def _seq() -> str:
        with _CLIENT_SEQ_LOCK:
            n = next(_CLIENT_SEQ_COUNT)
        return f"{time.time_ns():020d}_{os.getpid()}_{n:06d}"

    def _answer(self, res_path: Path, verb: str) -> dict | None:
        if not res_path.exists():
            return None
        res = store.read_json(res_path)
        if not res:
            return None
        got_verb = res.get("verb")
        if got_verb and got_verb != verb:
            try:
                res_path.unlink()
            except OSError:
                pass
            raise B.BridgeError(f"the {self.tool} bridge answered {got_verb!r} for {verb!r} (seq {res.get('seq')})")
        return super()._answer(res_path, verb)


def client(folder: str | Path | None = None) -> B.Client:
    bdir = Path(folder) if folder else config.ui_bridge_dir()
    return _UiBridgeClient("phnt", bdir, protocol=PROTOCOL, start_hint=START_HINT)


def start_background(folder: str | Path | None = None, *, backend=None, gallery_dir: str | Path | None = None,
                     fake: bool = False, kind: str = "session") -> tuple[B.Bridge, threading.Thread]:
    """Start the UI bridge in a daemon thread (used by `phnt session` when PHNT_MODE=ui, and by tests)."""
    br = make_bridge(folder, backend=backend, gallery_dir=gallery_dir, fake=fake, kind=kind)
    br.heartbeat()
    t = br.serve_in_background(poll=0.05)
    return br, t


def main_serve(folder: str | Path | None = None, *, gallery_dir: str | Path | None = None, fake: bool = False) -> int:
    from . import lifecycle, runner_lock

    br = make_bridge(folder, gallery_dir=gallery_dir, fake=fake, kind="console")
    return B.main_serve(br, lifecycle=lifecycle, holding=lambda: runner_lock.request_active() is not None)
