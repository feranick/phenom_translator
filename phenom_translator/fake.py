"""fake.py — phnt's own pure-Python Phenom XL, for any OS and CI (PHNT_MODE=fake).

It answers the adapter's verbs with what the real XL answered on 2026-11-23 (docs/discovery): live SEM imaging at
15 kV, spot 5.1 (Map), WD 6.3 mm, HFW 877 µm, the manual-height holder, the ±50 mm stage, the EDS detector cold, no
PPI add-on license. Tests and practice runs change that state through `fake_state.json` (store: sim_fake_state.json
in PHNT_OUT), e.g. {"instrument_mode": "Standby"} or {"door": "Open"}.

Phase 1 covered the tier-0 reads. Phase 2a adds the imaging verbs: SEM images of a made-up sample (a copper grid
of 50 µm pitch and particles placed by their stage position, so a field shows the same particles every time), blurred
by defocus (WD away from `sample_wd_m`) and noisy as 1/sqrt(frames); NavCam images of the holder; exclusive access;
an acquisition that takes `acq_time_s` and can be aborted. Phase 2b adds the stage (backlash-corrected moves
within the stroke, a small position error, a time per mm, stopped by stage_stop), the NavCam <-> SEM switch, the
autofocus (it finds the sample's height under the beam: a sample tilted by `sample_tilt` is in focus at another WD
elsewhere) and the SED's states. Spectra arrive with phase 4.

Test knobs in the state: acq_time_s (default 0.02), fail_acquire (an error message), sample_wd_m (in focus at
stage 0, 0), sample_tilt ([dWD/dx, dWD/dy], m per m), stage_s_per_mm (default 0.002), switch_s (device switch,
default 0.02), stage_error_m (default 0.5 µm), fail_move (an error message).
"""
from __future__ import annotations

import copy
import math
import threading
import time

import numpy as np

from . import store
from .adapter import Adapter, AdapterError, LICENSE_FEATURES

STATE_FILE = "fake_state.json"

DEFAULT_STATE = {
    "pyphenom": "fake (as PyPhenom 2.1.0)",
    "instrument_mode": "Operational",
    "operational_mode": "LiveSem",
    "sem_mode": "Imaging",
    "door": "Closed",
    "holder": {"id": "0183a2111d0000d3", "type": 100, "type_name": "XL Manual Height", "status": "Present"},
    "stage": {"mode": "Rest", "x_m": 6.02434271662765e-05, "y_m": 0.003988864624543326},
    "stroke": {"x_m": [-0.05, 0.05], "y_m": [-0.05, 0.05], "navcam_x_m": [-0.05, 0.05],
               "navcam_y_m": [-0.05, 0.05]},
    "hfw_m": 0.000877216182013485, "hfw_range_m": [2.4714285714285713e-06, 0.000877216182013485],
    "high_tension_v": -15000.0, "high_tension_range_v": [-20500.0, -4800.0],
    "spot": 5.1, "spot_range": [0.0, 5.8],
    "emission_a": 4.03e-05,
    "wd_m": 0.0063, "wd_range_m": [0.001, 0.06],
    "sed": {"present": True, "state": "Enabled"},
    "charge_reduction": {"target": "Off", "stable": True, "pressure_pa": 0.1, "allowed": ["Off", "Low", "High"]},
    "exclusive": {"held": False, "message": ""},
    "viewing_mode": {"scan_mode": "Imaging", "size_px": [960, 540], "center": [0.0, 0.0], "scale": 1.0,
                     "frames": 4, "detector": "All"},
    "beam_blank": "Unblanked",
    "spectrometer": {"temperature_k": 234.7, "acquiring": False},
    "health": {"DoorOpen": False, "ElectronicsOK": True, "ImageEngineOK": True, "NavCamOK": True, "OpticsOK": True,
               "SampleOK": True, "SourceOK": True, "StageOK": True, "SystemOK": True, "VacuumOK": True},
    "licenses": {f: False for f in LICENSE_FEATURES},
    "acq_time_s": 0.02, "sample_wd_m": 0.0063, "sample_tilt": [0.0, 0.0],
    "stage_s_per_mm": 0.002, "switch_s": 0.02, "stage_error_m": 5e-7, "moves": 0,
    "contrast": 0.5, "brightness": 0.5, "auto_contrast_runs": 0,
    "signal_after_switch_s": 0.0, "signal_at": 0.0, "navcam_stage_reads": [7.4487e-06, -1.4204e-05],
    "features": ["XL 100 x 100 mm stage"],
    "properties": {
        "HighTension.AllMaterials": -5300.0, "HighTension.HighResolution": -10000.0, "HighTension.Analysis": -15000.0,
        "SpotPosition.Accuracy": 0.005, "MultiStage.MaximumSampleRadius": 0.035,
        "TransitionTime.OffToOperational": 52200.0, "TransitionTime.StandbyToOperational": 30.0,
        "BSD.NominalMountingAngle": 1.5708, "EDX.TakeOffAngle": 28.5, "EDX.WdOptimalLowerBound": 0.0045,
        "EDX.WdOptimalUpperBound": 0.01, "EDX.WdAcceptableLowerBound": 0.003, "EDX.WdAcceptableUpperBound": 0.012,
        "EDX.DppConnectionType": "usb", "EDX.Detector.Manufacturer": "Ametek", "EDX.Detector.Type": "Dp5",
        "EDX.Detector.SoftwareInterfaceVersion": "Fw6", "EDX.Detector.SurfaceArea": 2.5e-05,
        "EDX.Detector.Attributes": "Surface25", "EDX.Detector.Window": "C2", "SamplePressure.High": 60.0,
        "SamplePressure.Medium": 10.0, "SamplePressure.Low": 0.1, "Features.CustomSpotSizeAllowed": True,
        "Features.CustomHighTensionAllowed": True, "EmissionCurrent.Nominal": 4.03e-05, "EmissionCurrent.Low": 2e-05,
        "SpotSize.Low": 2.1, "SpotSize.Image": 3.3, "SpotSize.Point": 4.3, "SpotSize.Map": 5.1},
}


def _copy_default_state() -> dict:
    """Fast 2-level copy of DEFAULT_STATE (15x faster than copy.deepcopy; safe for all nested dicts/lists)."""
    out = {}
    for k, v in DEFAULT_STATE.items():
        if isinstance(v, dict):
            out[k] = {k2: list(v2) if isinstance(v2, list) else v2 for k2, v2 in v.items()}
        elif isinstance(v, list):
            out[k] = list(v)
        else:
            out[k] = v
    return out


def state() -> dict:
    """The default XL with the overrides in fake_state.json applied (one level deep for dict values)."""
    s = _copy_default_state()
    for k, v in store.read(STATE_FILE).items():
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k].update(v)
        else:
            s[k] = v
    return s


def set_state(**overrides) -> dict:
    cur = store.read(STATE_FILE)
    cur.update(overrides)
    return store.write(STATE_FILE, cur)


def reset_state() -> dict:
    return store.write(STATE_FILE, {})


class FakeAdapter(Adapter):
    name = "fake"

    def __init__(self):
        self._abort = threading.Event()
        self._stage_stop = threading.Event()

    @property
    def s(self) -> dict:
        """Read fresh on every call, so a change of fake_state.json shows at the next read (as the XL's would)."""
        return state()

    def versions(self):
        return {"pyphenom": self.s["pyphenom"]}

    def instrument_mode(self):
        return self.s["instrument_mode"]

    def operational_mode(self):
        return self.s["operational_mode"]

    def sem_mode(self):
        return self.s["sem_mode"]

    def door(self):
        return self.s["door"]

    def holder(self):
        return dict(self.s["holder"])

    def stage(self):
        st = dict(self.s["stage"])
        if self.s["operational_mode"] in ("LiveNavCam", "AcquireNavCamImage") and self.s.get("navcam_stage_reads"):
            # the XL under the NavCam reads one fixed position, not the sample's (H7, J5: (0.007, -0.014) mm)
            st["x_m"], st["y_m"] = self.s["navcam_stage_reads"]
        return st

    def stroke(self):
        return copy.deepcopy(self.s["stroke"])

    def _hfw_range(self):
        """The largest field grows with the WD, as on the XL (755 µm at WD 3.9 mm, 877 at 6.3, 1098 at 10.5: a
        near-straight line; J5 with .22 failed on it)."""
        lo, hi = self.s["hfw_range_m"]
        if not self.s.get("hfw_scales_with_wd", True):
            return [lo, hi]
        f = (0.64 + 0.057 * float(self.s["wd_m"]) * 1e3) / (0.64 + 0.057 * 6.3)     # exactly 1 at WD 6.3 mm
        f = round(f, 9)
        return [lo, hi if f == 1.0 else hi * max(0.3, f)]

    def hfw(self):
        if self.s["operational_mode"] not in ("LiveSem", "LiveNavCam", "AcquireSemImage", "AcquireNavCamImage"):
            # as the XL while it selects the SEM or the NavCam (H0c, 2026-12-04)
            raise RuntimeError("Error (12034): GetSEMHFWRange: Instrument is not in NavCam or SEM mode")
        return {"hfw_m": self.s["hfw_m"], "range_m": self._hfw_range()}

    def high_tension(self):
        lo, hi = sorted(abs(v) / 1000.0 for v in self.s["high_tension_range_v"])
        return {"kv": abs(self.s["high_tension_v"]) / 1000.0, "range_kv": [lo, hi]}

    def spot(self):
        return {"value": self.s["spot"], "range": list(self.s["spot_range"])}

    def emission(self):
        return {"current_a": self.s["emission_a"]}

    def wd(self):
        return {"wd_m": self.s["wd_m"], "range_m": list(self.s["wd_range_m"])}

    def sed(self):
        return dict(self.s["sed"])

    def charge_reduction(self):
        return copy.deepcopy(self.s["charge_reduction"])

    def set_charge_reduction(self, target):
        cr = copy.deepcopy(self.s["charge_reduction"])
        if target not in cr.get("allowed", []):
            raise AdapterError(f"charge reduction {target} is not allowed now ({', '.join(cr.get('allowed', []))})")
        cr.update(target=target, stable=True, pressure_pa={"Off": 0.1, "Low": 10.0, "High": 60.0}.get(target, 0.1))
        set_state(charge_reduction=cr, charge_reductions=int(self.s.get("charge_reductions", 0)) + 1)
        return self.charge_reduction()

    def exclusive(self):
        return dict(self.s["exclusive"])

    def viewing_mode(self):
        return copy.deepcopy(self.s["viewing_mode"])

    def beam_blank(self):
        return self.s["beam_blank"]

    def health(self):
        return dict(self.s["health"])

    def licenses(self):
        return dict(self.s["licenses"])

    def features(self):
        return list(self.s["features"])

    def properties(self):
        return dict(self.s["properties"])

    # ---- tier 1 (phase 2a) ---------------------------------------------------------------------------------------
    def exclusive_get(self, message):
        ex = self.s["exclusive"]
        if ex.get("held"):
            raise AdapterError(f"exclusive access is held by another client: {ex.get('message')}")
        set_state(exclusive={"held": True, "message": message})

    def exclusive_release(self):
        set_state(exclusive={"held": False, "message": ""})

    def set_kv(self, kv_):
        set_state(high_tension_v=-abs(float(kv_)) * 1000.0)
        return self.high_tension()["kv"]

    def set_spot(self, value):
        set_state(spot=float(value))
        return self.s["spot"]

    def set_hfw(self, hfw_m):
        lo, hi = self._hfw_range()
        if not lo <= hfw_m <= hi * (1 + 1e-9):
            raise AdapterError(f"HFW {hfw_m * 1e6:.1f} µm out of range [{lo * 1e6:.2f}, {hi * 1e6:.1f}] µm")
        set_state(hfw_m=float(hfw_m))
        return self.s["hfw_m"]

    def set_wd(self, wd_m):
        set_state(wd_m=float(wd_m))
        return self.s["wd_m"]

    def keep_awake(self):
        pass

    def abort(self):
        self._abort.set()

    def _wait(self, seconds):
        """The acquisition's time, in small steps; an abort (another thread) ends it as the XL would."""
        self._abort.clear()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self._abort.is_set():
                self._abort.clear()
                raise AdapterError("acquisition aborted")
            time.sleep(min(0.01, max(0.0, end - time.monotonic())))

    def acquire_sem(self, acq):
        s = self.s
        if s.get("fail_acquire"):
            raise AdapterError(s["fail_acquire"])
        if s["operational_mode"] not in ("LiveSem", "AcquireSemImage"):
            raise AdapterError(f"OM_CONTEXT: not in SEM mode ({s['operational_mode']})")
        self._wait(float(s.get("acq_time_s", 0.02)))
        w, h = acq["size_px"]
        frames = int(acq.get("frames", 1))
        det = acq.get("detector", "All")
        if (det == "Sed" or (det == "Mix" and self.mix_factors()["sed"] > 0)) and s["sed"].get("state") != "Enabled":
            raise AdapterError(f"the SED is {s['sed'].get('state')}: enable it first")
        # the SED's share only matters when Mix has one (2026.12.03.8: Mix is the stored mix, the SED share in it)
        sed_in = det == "Sed" or (det == "Mix" and self.mix_factors()["sed"] > 0)
        black = sed_in and s.get("cb_for_detector", s["viewing_mode"].get("detector")) not in ("Sed", "Mix")
        if black:                                  # J6 (2026-12-01): the SED with the BSD's contrast: black
            img = np.zeros((int(h), int(w)))
        elif time.time() < float(s.get("signal_at", 0.0)) or s.get("sem_mode") != "Imaging":
            img = np.random.default_rng().normal(0.5, 0.15, (int(h), int(w)))       # noise only: no signal yet
        else:
            # bsd_dead_pair "CD": the bottom segments give no signal (the XL, 2026-12-03): NorthSouth is A + B, the
            # normal image
            det_ = "All" if (det == "NorthSouth" and s.get("bsd_dead_pair") == "CD") else det
            args = (int(w), int(h), s["hfw_m"] * float(acq.get("scan_scale", 1.0)), s["stage"]["x_m"],
                    s["stage"]["y_m"], s["wd_m"], sample_wd(s, s["stage"]["x_m"], s["stage"]["y_m"]), frames)
            if det == "Mix":
                # the stored mix: the BSD's share and the SED's (an SED that is off adds nothing)
                mx = self.mix_factors()
                b = sum(mx[k] for k in ("bsdA", "bsdB", "bsdC", "bsdD"))
                se = mx["sed"] if s["sed"].get("state") == "Enabled" else 0.0
                img = (b * sem_image(*args, "All", False).astype(float) + se * sem_image(*args, "Sed", False)) / \
                    max(b + se, 1e-9)
                img = img.astype(np.uint8)
            else:
                img = sem_image(*args, det_, bool(acq.get("hdr")))
        if s.get("white_after_sed_on") and s.get("sed_just_on") and det in ("Sed", "Mix"):
            # J7 (2026-12-03): the first SED image after switching it on, its contrast set too early: white
            img = np.full((int(h), int(w)), 255, np.uint8)
            set_state(sed_just_on=False)
        bad = list(s.get("bad_images") or [])     # the next images white or black (2026-12-09: a settling beam)
        if bad:
            img = (np.random.default_rng().integers(0, 256, (int(h), int(w))).astype(np.uint8) if bad[0] == "noise"
                   else np.full((int(h), int(w)), 255 if bad[0] == "white" else 0, np.uint8))
            set_state(bad_images=bad[1:])
        px = s["hfw_m"] * float(acq.get("scan_scale", 1.0)) / int(w)
        meta = {"pixel_m": [px, px], "stage_m": [s["stage"]["x_m"], s["stage"]["y_m"]],
                "high_tension_v": s["high_tension_v"], "kv": abs(s["high_tension_v"]) / 1000.0, "wd_m": s["wd_m"],
                "dwell_s": float(acq.get("dwell_us") or 0.32) * 1e-6, "spot": s["spot"],
                "emission_a": s["emission_a"], "frames": frames,
                "pressure_pa": s["charge_reduction"]["pressure_pa"], "time_s": time.time(),
                "detector": acq.get("detector", "All")}
        return {"kind": "sem", "raw": None, "array": img, "meta": meta}

    def acquire_navcam(self, size_px, frames=1):
        s = self.s
        if s["operational_mode"] != "LiveNavCam":
            raise AdapterError(f"OM_CONTEXT: not in NavCam mode ({s['operational_mode']})")
        self._wait(float(s.get("acq_time_s", 0.02)))
        return {"kind": "navcam", "raw": None, "array": navcam_image(int(size_px[0]), int(size_px[1])),
                "meta": {"stage_m": [s["stage"]["x_m"], s["stage"]["y_m"]], "time_s": time.time()}}

    def navcam_overview(self):
        return {"kind": "overview", "raw": None, "array": navcam_image(912, 912, overview=True),
                "meta": {"time_s": time.time()}}

    def save(self, acq, path):
        from . import render
        render.tiff(path, acq["array"])
        return str(path)

    # ---- tier 2 and focus (phase 2b) ---------------------------------------------------------------------------------
    def _ready(self, what):
        s = self.s
        if s["instrument_mode"] != "Operational":
            raise AdapterError(f"OM_CONTEXT: {what} needs the instrument Operational ({s['instrument_mode']})")
        if s["door"] == "Open":
            raise AdapterError(f"OM_CONTEXT: {what} with the door open")
        return s

    def image_shift(self):
        return {"xy_m": list(self.s.get("image_shift_m", [0.0, 0.0])), "range_m": [-5e-5, 5e-5]}

    def set_image_shift(self, x_m, y_m):
        # as the XL: the reported stage position includes the shift (2026-12-05: 13.86212 mm = the stage on its grid,
        # 13.85791, + 4.21 µm of shift), and the images move with it
        s = self._ready("an image shift")
        if max(abs(x_m), abs(y_m)) > 5e-5:
            raise AdapterError("image shift out of range")
        ox, oy = s.get("image_shift_m", [0.0, 0.0])
        st = s["stage"]
        set_state(stage={"mode": st["mode"], "x_m": st["x_m"] + x_m - ox, "y_m": st["y_m"] + y_m - oy},
                  image_shift_m=[float(x_m), float(y_m)])

    def move_to(self, x_m, y_m, mode="backlash"):
        s = self._ready("a stage move")
        if s.get("fail_move"):
            raise AdapterError(s["fail_move"])
        nav = s["operational_mode"] in ("LiveNavCam", "AcquireNavCamImage")
        st = s["stroke"]
        xr, yr = (st["navcam_x_m"], st["navcam_y_m"]) if nav else (st["x_m"], st["y_m"])
        if not (xr[0] <= x_m <= xr[1] and yr[0] <= y_m <= yr[1]):
            raise AdapterError(f"OM_CLIPPED: ({x_m * 1e3:.3f}, {y_m * 1e3:.3f}) mm is outside the stroke")
        x0, y0 = s["stage"]["x_m"], s["stage"]["y_m"]
        dist_mm = ((x_m - x0) ** 2 + (y_m - y0) ** 2) ** 0.5 * 1e3
        set_state(stage={"mode": "PointToPoint", "x_m": x0, "y_m": y0})
        self._stage_stop.clear()
        end = time.monotonic() + dist_mm * float(s.get("stage_s_per_mm", 0.002))
        t0, T = time.monotonic(), max(end - time.monotonic(), 1e-9)
        while time.monotonic() < end:
            if self._stage_stop.is_set():
                f = min(1.0, (time.monotonic() - t0) / T)
                set_state(stage={"mode": "Rest", "x_m": x0 + f * (x_m - x0), "y_m": y0 + f * (y_m - y0)})
                raise AdapterError("stage move stopped")
            time.sleep(min(0.01, max(0.0, end - time.monotonic())))
        n = int(s.get("moves", 0)) + 1
        e = float(s.get("stage_error_m", 5e-7))
        ex, ey = e * (2 * float(_rand(n, 1, 7)) - 1), e * (2 * float(_rand(n, 2, 7)) - 1)
        q = float(s.get("stage_grid_m", 0) or 0)            # the XL lands on a 10 µm grid (O7); 0: anywhere
        if q:
            x_m, y_m, ex, ey = q * round(x_m / q), q * round(y_m / q), 0.0, 0.0
        # a stage move clears the image shift (O8: every tile on the grid, the home's shift gone)
        set_state(stage={"mode": "Rest", "x_m": x_m + ex, "y_m": y_m + ey}, moves=n, image_shift_m=[0.0, 0.0])
        return self.stage()

    def stage_stop(self):
        self._stage_stop.set()

    def activate(self, timeout_s=900.0):
        # as the XL from Standby (planning, 2026-11-23): the operational mode Unavailable until awake, then back
        # under the device it was at (`wake_to`, default the NavCam); `wake_s` simulated seconds
        s = self.s
        if s["instrument_mode"] == "Operational":
            return "Operational"
        if s["instrument_mode"] != "Standby":
            raise AdapterError(f"OM_CONTEXT: Activate from {s['instrument_mode']}")
        set_state(instrument_mode="Activating", activations=int(s.get("activations", 0)) + 1)
        time.sleep(float(s.get("wake_s", 0.05)))
        # W1 at the XL (2026-12-07): the NavCam at once, the SEM "offline" until the chamber has pumped down
        set_state(instrument_mode="Operational", operational_mode=s.get("wake_to", "LiveNavCam"),
                  sem_online_at=time.time() + float(s.get("sem_online_after_s", 0.0)))
        return self.instrument_mode()

    # ---- the sample exchange, as the XL did it (TESTING X1-X1c, 2026-12-17) -----------------------------------------
    def unload_sample(self, timeout_s=180.0):
        s = self.s
        if s["instrument_mode"] != "Operational":
            raise AdapterError(f"OM_CONTEXT: UnloadSample needs the instrument Operational ({s['instrument_mode']})")
        if s["operational_mode"] == "Loadpos":
            return "Loadpos"
        set_state(sem_mode="Blank", operational_mode="Unloading")
        time.sleep(float(s.get("unload_s", 0.05)))
        set_state(operational_mode="Loadpos", unloads=int(s.get("unloads", 0)) + 1)
        return "Loadpos"

    def open_door(self, timeout_s=30.0):
        s = self.s
        if s["operational_mode"] != "Loadpos":
            raise AdapterError(f"OM_CONTEXT: OpenDoor at {s['operational_mode']}")
        if not s.get("door_motor", True):
            raise AdapterError("this Phenom's door is opened by hand")
        set_state(door="Open")
        return "Open"

    def close_door(self, timeout_s=30.0):
        s = self.s
        if not s.get("door_motor", True):
            raise AdapterError("this Phenom's door is closed by hand")
        time.sleep(float(s.get("door_close_s", 0.02)))
        set_state(door="Closed")
        if s["operational_mode"] == "Loadpos" and s["holder"].get("status") == "Present" and s.get("load_on_close", True):
            # the XL loads by itself once the door is closed (X1c): SelectingNavCam 0.2 s after, LiveNavCam ~3.5 s
            set_state(operational_mode="SelectingNavCam")
            target = store.path(STATE_FILE)          # this fake's file, not the one in use when it arrives

            def arrive():
                time.sleep(float(s.get("load_s", 0.05)))
                cur = store.read_json(target)
                cur.update(operational_mode="LiveNavCam", wd_m=0.003)
                store.write_json(target, cur)
            threading.Thread(target=arrive, daemon=True).start()
        return "Closed"

    def load_sample(self):
        s = self.s
        if s["operational_mode"] != "Loadpos":
            return                                  # loading already (the XL after CloseDoor): returns at once
        if s["door"] != "Closed":
            raise AdapterError("OM_CONTEXT: Load with the door open")
        if s["holder"].get("status") != "Present":
            raise AdapterError("OM_CONTEXT: Load with no holder")
        set_state(operational_mode="SelectingNavCam", loads=int(s.get("loads", 0)) + 1)
        time.sleep(float(s.get("load_s", 0.05)))
        set_state(operational_mode="LiveNavCam", wd_m=0.003)

    def select_device(self, device):
        s0 = self._ready("selecting the " + device)
        if device not in ("Sem", "NavCam"):
            raise AdapterError(f"no imaging device {device}")
        if device == "Sem" and time.time() < float(s0.get("sem_online_at", 0.0)):
            raise AdapterError("Error (12029): SelectImagingDevice: Command rejected, SEM offline")
        set_state(operational_mode="SelectingSem" if device == "Sem" else "SelectingNavCam")
        sw = float(s0.get("switch_s", 0.02))
        if sw > 0:
            time.sleep(sw)
        s1 = self.s
        if device == "NavCam":   # the XL reads WD 3 mm under the NavCam, and a switch back keeps it (J5)
            set_state(operational_mode="LiveNavCam", wd_m=0.003, sem_mode="Blank")
            return "LiveNavCam"
        # a switch through PyPhenom leaves the SEM Blank: no scan until the viewing mode is set to Imaging (J5);
        # no image signal for a while after the sample arrives, and none at all while someone holds exclusive access
        held = (s1.get("exclusive") or {}).get("held")
        set_state(operational_mode="LiveSem", sem_mode="Blank",
                  signal_at=float("inf") if held else time.time() + float(s1.get("signal_after_switch_s", 0.0)))
        return "LiveSem"

    def autofocus(self, algorithm="Auto"):
        s = self._ready("the autofocus")
        if s["operational_mode"] not in ("LiveSem", "AcquireSemImage"):
            raise AdapterError(f"OM_CONTEXT: the autofocus needs the SEM ({s['operational_mode']})")
        self._wait(float(s.get("acq_time_s", 0.02)) * (2 if algorithm == "CoarseFine" else 1))
        wd = sample_wd(s, s["stage"]["x_m"], s["stage"]["y_m"]) + (2e-6 if algorithm == "FineOnly" else 5e-6)
        if s.get("autofocus_false_end_m"):          # the XL's false end (3.3 mm, 2026-12-03)
            wd = float(s["autofocus_false_end_m"])
        set_state(wd_m=wd)
        return wd

    def autofocus_abort(self):
        self._abort.set()

    def sed_enable(self):
        sed = self.s["sed"]
        if not sed.get("present"):
            raise AdapterError("no SED on this instrument")
        if sed.get("state") == "NotAllowed":
            raise AdapterError("the SED is not allowed now (it needs high vacuum)")
        set_state(sed={"present": True, "state": "Enabled"}, sed_just_on=True)
        return "Enabled"

    def set_view_detector(self, detector):
        set_state(viewing_mode={**self.s["viewing_mode"], "detector": detector})
        return detector

    def mix_factors(self):
        return dict(self.s.get("mix") or {"bsdA": 0.125, "bsdB": 0.125, "bsdC": 0.125, "bsdD": 0.125, "sed": 0.0,
                                          "stem": 0.0})

    def set_mix_factors(self, f):
        set_state(mix={k: float(f.get(k, 0.0)) for k in self.MIX_KEYS})
        return self.mix_factors()

    def start_live_scan(self):
        before, scan = self.s.get("sem_mode"), self.s["viewing_mode"].get("scan_mode")
        set_state(sem_mode="Imaging", viewing_mode={**self.s["viewing_mode"], "scan_mode": "Imaging"},
                  live_scan_starts=int(self.s.get("live_scan_starts", 0)) + 1)
        return {"sem_mode_before": before, "scan_mode_before": scan, "sem_mode": "Imaging"}

    def contrast_brightness(self):
        return {"contrast": float(self.s.get("contrast", 0.5)), "brightness": float(self.s.get("brightness", 0.5))}

    def set_contrast_brightness(self, contrast, brightness):
        set_state(contrast=float(contrast), brightness=float(brightness))
        return self.contrast_brightness()

    def auto_contrast(self):
        s = self._ready("the automatic contrast")
        if s["operational_mode"] not in ("LiveSem", "AcquireSemImage"):
            raise AdapterError(f"OM_CONTEXT: the automatic contrast needs the SEM ({s['operational_mode']})")
        sed = s["sed"].get("state") == "Enabled" and s["viewing_mode"].get("detector") in ("Sed", "Mix")
        set_state(contrast=0.62 if sed else 0.55, brightness=0.41 if sed else 0.48, cb_for_detector=
                  s["viewing_mode"].get("detector"),
                  auto_contrast_runs=int(s.get("auto_contrast_runs", 0)) + 1)
        return self.contrast_brightness()

    def sed_disable(self):
        sed = self.s["sed"]
        if sed.get("present") and sed.get("state") != "NotAllowed":
            set_state(sed={"present": True, "state": "Disabled"})
        return self.s["sed"]["state"]

    # ---- EDS (phase 4) ------------------------------------------------------------------------------------------
    def _sem(self, what):
        s = self._ready(what)
        if s["operational_mode"] not in ("LiveSem", "AcquireSemImage"):
            raise AdapterError(f"OM_CONTEXT: {what} needs the SEM ({s['operational_mode']})")
        return s

    def eds_spot(self, center, size_px=None):
        s = self._sem("the spot mode")
        before = s["viewing_mode"]
        if before.get("scan_mode") != "Spot" and not s.get("view_before"):
            set_state(view_before=copy.deepcopy(before))
        # as the Phenom UI parks it: a 128 x 128 frame, scale 0, 1 frame; spot_keeps_scale: phnt before
        # 2026.12.02.18 (scale 1: the field is still scanned); spot_ignored: a Phenom that keeps scanning
        vm = {**before, "scan_mode": "Imaging" if s.get("spot_ignored") else "Spot",
              "center": [float(center[0]), float(center[1])], "size_px": [128, 128],
              "scale": float(before.get("scale", 1.0)) if s.get("spot_keeps_scale") else 0.0, "frames": 1}
        vm.pop("outside", None)
        set_state(viewing_mode=vm, spots=int(s.get("spots", 0)) + 1)
        return self.viewing_mode()

    def eds_raster(self, center, scale):
        s = self._sem("the raster")
        before = s["viewing_mode"]
        if before.get("scan_mode") != "Spot" and not s.get("view_before"):
            set_state(view_before=copy.deepcopy(before))
        vm = {**before, "scan_mode": "Imaging", "center": [float(center[0]), float(center[1])], "size_px": [128, 128],
              "scale": float(scale), "frames": 1}
        vm.pop("outside", None)
        set_state(viewing_mode=vm, rasters=int(s.get("rasters", 0)) + 1)
        return self.viewing_mode()

    def eds_scan(self, center=(0.0, 0.0), size_px=None):
        b = self.s.get("view_before") or {}
        vm = {**self.s["viewing_mode"], "scan_mode": "Imaging", "center": [float(center[0]), float(center[1])]}
        vm.pop("outside", None)
        for k in ("size_px", "frames"):
            if b.get(k):
                vm[k] = b[k]
        vm["scale"] = b.get("scale") or 1.0
        if size_px:
            vm["size_px"] = [int(size_px[0]), int(size_px[1])]
        set_state(viewing_mode=vm, view_before=None)
        return self.viewing_mode()

    def _under_beam(self, s):
        """The composition the beam sees: the spot's material, or the scanned field's mean."""
        st, hfw = s["stage"], s["hfw_m"]
        vm = s["viewing_mode"]
        cx, cy = vm.get("center") or [0.0, 0.0]
        x, y = st["x_m"] + cx * hfw, st["y_m"] - cy * hfw
        if vm.get("scan_mode") == "Spot" and not (vm.get("scale") or 0.0) > 0:
            return MATERIALS[material_at(x, y)]
        b = s.get("view_before") or {}
        w, h = b.get("size_px") or vm.get("size_px") or [960, 540]
        if vm.get("scan_mode") == "Spot":            # Spot with a scale: still the field, about its centre
            x, y = st["x_m"], st["y_m"]
        return composition_of_field(x, y, hfw, hfw * h / w)

    def eds_start(self, live_s, method="phenom"):
        s = self._sem("an EDS spectrum")
        if s.get("eds_busy"):
            raise AdapterError("the spectrometer is in use: is another application using it?")
        if s.get("fail_eds"):
            raise AdapterError(s["fail_eds"])
        sp = eds_spectrum(self._under_beam(s), abs(s["high_tension_v"]) / 1000.0, float(live_s),
                          rate_cps=float(s.get("eds_rate_cps", 24000.0)))
        sp["meta"]["wd_m"] = s["wd_m"]
        prev = getattr(self, "_eds", None)
        # eds_no_clear_once (s): once, the spectrum adds to an uncleared one that ran this long (the XL's holder grid,
        # 2026-12-09: 4.40 s real for 1.0 s live at one point)
        once = float(s.get("eds_no_clear_once") or 0.0)
        if once:
            set_state(eds_no_clear_once=0.0)
            sp = dict(sp, real_s=sp["real_s"] + once)
        if s.get("eds_no_clear") and prev is not None:       # Q21: without a clear the spectrum adds to the last
            sp = dict(sp, counts=sp["counts"] + prev["counts"], live_s=sp["live_s"] + prev["live_s"],
                      real_s=sp["real_s"] + prev["real_s"])
        self._eds = sp
        self._eds_t0 = time.monotonic()
        self._eds_until = self._eds_t0 + sp["real_s"] * float(s.get("eds_time_scale", 0.02))
        # eds_early_done (a fraction): the XL's 'not acquiring' before the spectrum's end (L2, L6 at the XL,
        # 2026-12-02: spectra read at 3.4 and 4.2 s live of 4 and 5 asked, their real time = their live time)
        if s.get("eds_ends_short"):         # the XL's carbon spots: ended at ~85 % of the live time asked, real = live
            k = float(s["eds_ends_short"])
            sp = dict(sp, counts=np.floor(sp["counts"] * k), live_s=round(sp["live_s"] * k, 3))
            sp["real_s"] = sp["live_s"]
            self._eds = sp
        frac = s.get("eds_early_done")
        self._eds_said_done = (self._eds_t0 + float(frac) * (self._eds_until - self._eds_t0)) if frac else None
        set_state(spectra=int(s.get("spectra", 0)) + 1)

    def spectrometer(self):
        if self.s.get("eds_busy"):     # as the XL while the Phenom UI's EDS counts (L7, 2026-12-02)
            raise AdapterError("Access denied trying to open Spectrometer device - is another application using it?")
        return {**self.s["spectrometer"], "acquiring": bool(self.s["spectrometer"].get("acquiring")) or
                self.eds_acquiring()}

    def eds_acquiring(self):
        said = getattr(self, "_eds_said_done", None)
        return time.monotonic() < (said if said else getattr(self, "_eds_until", 0.0))

    def eds_get(self):
        sp = getattr(self, "_eds", None)
        if sp is None:
            raise AdapterError("no spectrum")
        now, t0, t1 = time.monotonic(), getattr(self, "_eds_t0", 0.0), getattr(self, "_eds_until", 0.0)
        if getattr(self, "_eds_said_done", None) and now < t1:      # still counting: what is in so far
            k = max(0.0, (now - t0) / max(t1 - t0, 1e-9))
            live = round(sp["live_s"] * k, 3)
            return dict(sp, counts=np.floor(sp["counts"] * k), live_s=live, real_s=live)
        return dict(sp, counts=sp["counts"].copy())

    def line_energy(self, element, line):
        from . import eds
        from .adapter import PYPHENOM_LINE
        if line not in PYPHENOM_LINE:                     # as PyPhenom: only the lines it names
            return None
        for d in eds.lines_for(element).values():
            for nm, e, _ in d["lines"]:
                if nm == line:
                    return e
        return None


# ------------------------------------------------------------------------------------------------ made-up images

def sample_wd(s: dict, x_m: float, y_m: float) -> float:
    """The WD at which the sample is in focus under the beam at stage (x, y): a plane through sample_wd_m at 0, 0."""
    tx, ty = s.get("sample_tilt") or [0.0, 0.0]
    return float(s.get("sample_wd_m", 0.0063)) + float(tx) * x_m + float(ty) * y_m


def _rand(ix, iy, k):
    """Pseudo-random numbers in [0, 1) from integer cell indices: the same cell always looks the same."""
    v = np.sin(ix * 12.9898 + iy * 78.233 + k * 37.719) * 43758.5453
    return v - np.floor(v)


def sem_image(w, h, hfw_m, x0, y0, wd_m, focus_wd_m, frames, detector="All", hdr=False, seed=None):
    """A BSD-like image of the field centred on stage (x0, y0): a bright copper grid (50 µm pitch, 3 µm bars) on a
    carbon background, with bright round particles (2–7 µm radius) in 20 µm cells. Image rows go down = stage −Y."""
    px = hfw_m / w
    xs = x0 + (np.arange(w) - w / 2 + 0.5) * px
    ys = y0 - (np.arange(h) - h / 2 + 0.5) * px
    X, Y = np.meshgrid(xs, ys)
    img = np.full((h, w), 0.30)
    pitch, bar = 50e-6, 3e-6
    grid = (np.mod(X, pitch) < bar) | (np.mod(Y, pitch) < bar)
    img[grid] = 0.62
    cell = 20e-6
    ix, iy = np.floor(X / cell), np.floor(Y / cell)
    cx = (ix + 0.25 + 0.5 * _rand(ix, iy, 1)) * cell
    cy = (iy + 0.25 + 0.5 * _rand(ix, iy, 2)) * cell
    r = (2.0 + 5.0 * _rand(ix, iy, 3)) * 1e-6
    present = _rand(ix, iy, 4) > 0.45
    inside = present & ((X - cx) ** 2 + (Y - cy) ** 2 < r ** 2)
    img[inside] = 0.92
    if detector == "Sed":
        img = 0.5 + 0.6 * (img - np.roll(img, 1, axis=1))
    elif detector in ("NorthSouth", "EastWest"):
        # opposite BSD segments' difference follows the slope; here the bright features stand up (height =
        # brightness): NorthSouth (top minus bottom) +dz/dv, EastWest (right minus left) -dz/du (relief.py)
        ax = 0 if detector == "NorthSouth" else 1
        img = 0.5 + (1.0 if ax == 0 else -1.0) * np.gradient(img, axis=ax)
    sigma_px = abs(wd_m - focus_wd_m) * 0.03 / px            # defocus blur, as a fraction of the WD error
    if sigma_px > 0.3:
        fy = np.fft.fftfreq(h)[:, None]
        fx = np.fft.rfftfreq(w)[None, :]
        img = np.fft.irfft2(np.fft.rfft2(img) * np.exp(-2 * (np.pi * sigma_px) ** 2 * (fx ** 2 + fy ** 2)), s=(h, w))
    rng = np.random.default_rng(seed)
    img = img + rng.normal(0.0, 0.12 / np.sqrt(max(frames, 1)), img.shape)
    img = np.clip(img, 0.0, 1.0)
    return (img * 65535).astype(np.uint16) if hdr else (img * 255).astype(np.uint8)


def navcam_image(w, h, overview=False):
    """The holder seen from above: a grey plate with round stubs (RGB)."""
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), np.uint8)
    img[...] = (70, 70, 75)
    n = 3 if overview else 1
    for i in range(n):
        for j in range(n):
            cx, cy = (i + 0.5) * w / n, (j + 0.5) * h / n
            rad = 0.35 * min(w, h) / n
            m = (xx - cx) ** 2 + (yy - cy) ** 2 < rad ** 2
            img[m] = (150, 150, 160)
            m2 = (xx - cx) ** 2 + (yy - cy) ** 2 < (0.6 * rad) ** 2
            img[m2] = (40, 40, 40)
    return img


# ---- EDS (phase 4): spectra of the fake sample -------------------------------------------------------------------
# what the fake sample is made of (weight fractions): carbon tape with some oxygen, the copper grid's bars, and its
# particles, of iron oxide or of nickel-phosphorus (electroless Ni-P, as the C-Ni sample of 2026-11-23)
MATERIALS = {
    "background": {"C": 0.88, "O": 0.10, "Si": 0.02},
    "grid": {"Cu": 0.97, "O": 0.03},
    "particle_fe": {"Fe": 0.70, "O": 0.28, "Cr": 0.02},
    "particle_nip": {"Ni": 0.88, "P": 0.10, "O": 0.02},
}
EDS_AXIS = {"offset_ev": -56.231, "ev_per_ch": 9.8616, "channels": 2048, "mn_fwhm_ev": 127.95,
            "axis_error_ev": -12.0}        # the axis reads ~12 eV low (2026-11-23, Q18)


def material_at(x_m: float, y_m: float) -> str:
    """The material of the fake sample under the beam at stage (x, y): as sem_image draws it."""
    pitch, bar = 50e-6, 3e-6
    cell = 20e-6
    ix, iy = math.floor(x_m / cell), math.floor(y_m / cell)
    cx = (ix + 0.25 + 0.5 * float(_rand(ix, iy, 1))) * cell
    cy = (iy + 0.25 + 0.5 * float(_rand(ix, iy, 2))) * cell
    r = (2.0 + 5.0 * float(_rand(ix, iy, 3))) * 1e-6
    if float(_rand(ix, iy, 4)) > 0.45 and (x_m - cx) ** 2 + (y_m - cy) ** 2 < r ** 2:
        return "particle_fe" if float(_rand(ix, iy, 5)) > 0.5 else "particle_nip"
    if (x_m % pitch) < bar or (y_m % pitch) < bar:
        return "grid"
    return "background"


def composition_of_field(x0, y0, w_m, h_m, n=48) -> dict:
    """The mean composition over a scanned field centred on (x0, y0) (stage axes), sampled on an n x n grid."""
    pitch, bar, cell = 50e-6, 3e-6, 20e-6
    xs = x0 + (np.arange(n, dtype=float) + 0.5 - n / 2.0) * (w_m / n)
    ys = y0 - (np.arange(n, dtype=float) + 0.5 - n / 2.0) * (h_m / n)
    xx, yy = np.meshgrid(xs, ys, indexing="ij")
    ix = np.floor(xx / cell)
    iy = np.floor(yy / cell)
    cx = (ix + 0.25 + 0.5 * _rand(ix, iy, 1)) * cell
    cy = (iy + 0.25 + 0.5 * _rand(ix, iy, 2)) * cell
    r = (2.0 + 5.0 * _rand(ix, iy, 3)) * 1e-6
    in_p = (_rand(ix, iy, 4) > 0.45) & ((xx - cx) ** 2 + (yy - cy) ** 2 < r ** 2)
    is_fe = in_p & (_rand(ix, iy, 5) > 0.5)
    is_nip = in_p & ~is_fe
    is_grid = (~in_p) & (((xx % pitch) < bar) | ((yy % pitch) < bar))
    is_bg = (~in_p) & ~is_grid
    inv_n2 = 1.0 / (n * n)
    counts = (
        ("particle_fe", int(is_fe.sum())),
        ("particle_nip", int(is_nip.sum())),
        ("grid", int(is_grid.sum())),
        ("background", int(is_bg.sum())),
    )
    tot: dict = {}
    for m, cnt in counts:
        if cnt:
            frac = cnt * inv_n2
            for el, c in MATERIALS[m].items():
                tot[el] = tot.get(el, 0.0) + c * frac
    return tot


def _detector_eff(e_kev):
    return 1.0 - np.exp(-(np.asarray(e_kev) / 0.45) ** 2.2)


def eds_spectrum(comp: dict, kv: float, live_s: float, seed=None, rate_cps: float = 24000.0,
                 axis: dict | None = None) -> dict:
    """A spectrum of composition comp (weight fractions) at kv, counted for live_s: Kramers' bremsstrahlung and the
    elements' K, L, M lines (yields and an overvoltage law, roughly), through the detector's window, as Gaussians of
    the SDD's width; Si escape peaks; Poisson counts. On the Phenom's axis, which reads axis_error_ev low."""
    from . import eds
    ax = dict(EDS_AXIS, **(axis or {}))
    n = int(ax["channels"])
    e_axis = ax["offset_ev"] + ax["ev_per_ch"] * np.arange(n)
    e_true = e_axis - ax["axis_error_ev"]          # what each channel truly holds
    e0 = kv * 1000.0
    zbar = sum(c * eds.Z[el] for el, c in comp.items()) or 6.0
    ek = np.clip(e_true, 1.0, None) / 1000.0
    brem = np.where((e_true > 50) & (e_true < e0), zbar * (e0 - e_true) / np.clip(e_true, 50, None), 0.0)
    brem = brem * _detector_eff(ek) * 0.0045
    lines = np.zeros(n)
    s_px = ax["ev_per_ch"]
    for el, c in comp.items():
        z = eds.Z[el]
        for fam, d in eds.lines_for(el).items():
            u = e0 / d["edge_ev"]
            if u <= 1.0:
                continue
            yield_ = {"K": z ** 4 / (z ** 4 + 1.12e6), "L": z ** 4 / (z ** 4 + 1.0e8), "M": z ** 4 / (z ** 4 + 1.2e9)}[fam]
            q = math.log(u) / (u * (d["edge_ev"] / 1000.0) ** 2)
            tot = sum(w for _, _, w in d["lines"])
            for _, le, w in d["lines"]:
                amp = 1.0e5 * c * yield_ * q * (w / tot) * float(_detector_eff(le / 1000.0))
                sg = float(eds.fwhm(le, ax["mn_fwhm_ev"])) / 2.3548
                g = np.exp(-0.5 * ((e_true - le) / sg) ** 2) * s_px / (sg * math.sqrt(2 * math.pi))
                lines += amp * g
                if le > 1840:                       # the Si escape peak
                    lines += 0.008 * amp * np.exp(-0.5 * ((e_true - (le - 1740)) / sg) ** 2) * s_px / \
                        (sg * math.sqrt(2 * math.pi))
    shape = brem + lines
    shape *= rate_cps / max(shape.sum(), 1e-12)
    rng = np.random.default_rng(seed)
    counts = rng.poisson(shape * live_s).astype(float)
    counts[e_true < 40] = 0.0
    dead = 0.05 + 0.04 * min(rate_cps / 40000.0, 1.0)
    return {"counts": counts, "offset_ev": ax["offset_ev"], "ev_per_ch": ax["ev_per_ch"], "live_s": float(live_s),
            "real_s": float(live_s) / (1.0 - dead), "kv": float(kv), "mn_fwhm_ev": ax["mn_fwhm_ev"],
            "meta": {"elevation_deg": 28.5, "azimuth_deg": 0.0, "detector": "FastSDD_C2"}}
