"""fake.py — phnt's own pure-Python Phenom XL, for any OS and CI (PHNT_MODE=fake).

It answers the adapter's verbs with what the real XL answered on 2026-11-23 (docs/discovery): live SEM imaging at
15 kV, spot 5.1 (Map), WD 6.3 mm, HFW 877 µm, the manual-height holder, the ±50 mm stage, the EDS detector cold, no
PPI add-on license. Tests and practice runs change that state through `fake_state.json` (store: sim_fake_state.json
in PHNT_OUT), e.g. {"instrument_mode": "Standby"} or {"door": "Open"}.

Phase 1 covered the tier-0 reads. Phase 2a adds the imaging verbs: SEM images of a made-up sample (a copper grid
of 50 µm pitch and particles placed by their stage position, so a field shows the same particles every time), blurred
by defocus (WD away from `sample_wd_m`) and noisy as 1/sqrt(frames); NavCam images of the holder; exclusive access;
an acquisition that takes `acq_time_s` and can be aborted. Spectra and the stage arrive with phases 2b–4.

Test knobs in the state: acq_time_s (default 0.02), fail_acquire (an error message), sample_wd_m (in focus).
"""
from __future__ import annotations

import copy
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
    "acq_time_s": 0.02, "sample_wd_m": 0.0063,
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


def state() -> dict:
    """The default XL with the overrides in fake_state.json applied (one level deep for dict values)."""
    s = copy.deepcopy(DEFAULT_STATE)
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
        return dict(self.s["stage"])

    def stroke(self):
        return copy.deepcopy(self.s["stroke"])

    def hfw(self):
        return {"hfw_m": self.s["hfw_m"], "range_m": list(self.s["hfw_range_m"])}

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

    def exclusive(self):
        return dict(self.s["exclusive"])

    def viewing_mode(self):
        return copy.deepcopy(self.s["viewing_mode"])

    def beam_blank(self):
        return self.s["beam_blank"]

    def spectrometer(self):
        return dict(self.s["spectrometer"])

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
        lo, hi = self.s["hfw_range_m"]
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
        img = sem_image(int(w), int(h), s["hfw_m"] * float(acq.get("scan_scale", 1.0)), s["stage"]["x_m"],
                        s["stage"]["y_m"], s["wd_m"], s.get("sample_wd_m", 0.0063), frames,
                        acq.get("detector", "All"), bool(acq.get("hdr")))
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


# ------------------------------------------------------------------------------------------------ made-up images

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
