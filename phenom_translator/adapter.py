"""adapter.py — the only module that talks to the microscope.

Nothing else in phnt imports PyPhenom. The adapter offers a fixed set of verbs, each in a tier:

  0  read        always allowed: modes, health, door, holder, stage, ranges, settings, licenses, properties
  1  imaging     inside a request that holds the instrument: HFW, WD, focus, detectors, images, EDS spectra
  2  stage       inside a request, within the profile's limits: backlash-corrected moves, NavCam <-> SEM
  3  operator    never inside a study, each after the operator's Yes: activate (the wake study); unload, door,
                load (a sample exchange request, its Yes in the session window at the PC, admins only); never standby

Phase 1 implemented tier 0; phase 2a adds the tier-1 imaging verbs the runner uses inside a request (exclusive
access, kV, spot, HFW, WD, SEM and NavCam acquisitions, abort, save). Nothing in 2a moves the sample (tier 2: phase
2b). PPI_ALLOWED lists every PyPhenom name the adapter may use (with the tier that will use it); PPI_FORBIDDEN lists
the names it must never use. tests/test_adapter.py reads this file's
source and fails on any PyPhenom name outside PPI_ALLOWED or inside PPI_FORBIDDEN.

Conventions (measured on the XL, 2026-11-23, see planning.md):
  - high tension: PyPhenom reports it negative (−15000 V); the adapter speaks positive kV;
  - lengths in the adapter's answers are in SI units with the unit in the key (x_m, hfw_m, wd_m);
  - enums are returned as their short names ("Standby", "LiveSem").
"""
from __future__ import annotations

from . import config

# PyPhenom names the adapter may use, by tier. Tier 0 ones are used now; the others are listed for the phases to come
# so that adding them is a reviewed change to this table, not a silent one.
PPI_ALLOWED = {
    # module level and types (no instrument access)
    "Phenom": 0, "__version__": 0, "HasLicense": 0, "Features": 0, "SampleHolderType": 0, "Name": 0,
    "Error": 0, "Position": 1, "Size": 1, "ScanParams": 1, "ScanParamsEx": 1, "DriftCorrection": 1,
    "DetectorMode": 1, "ScanMode": 1,
    "EdsTimeType": 1, "NavigationAlgorithm": 2, "ImagingDevice": 2, "OperationalMode": 0, "Save": 1,
    "Application": 1, "ToWorld": 1, "RoughFocus": 1, "Spectroscopy": 1, "WriteMsaFile": 1, "LineEnergy": 1,
    "EstimateIcr": 1, "Processing": 1, "GetShift": 1, "GetFocusCriteria": 1, "CamParams": 1, "DetectorMixFactors": 1,
    "AutoFocusAlgorithm": 1, "VacuumChargeReduction": 1,
    "GetSemContrast": 0, "GetSemBrightness": 0, "SemViewingMode": 1,
    # tier 0: reads
    "GetInstrumentMode": 0, "GetOperationalMode": 0, "GetSemDeviceMode": 0, "GetDoorStatus": 0,
    "GetSampleHolder": 0, "GetStageModeAndPosition": 0, "GetStageStroke": 0, "GetHFW": 0, "GetHFWRange": 0,
    "GetSemImageShift": 0, "GetSemImageShiftRange": 0, "SetSemImageShift": 1,
    "GetSemHighTension": 0, "GetSemHighTensionRange": 0, "GetSemSpotSize": 0, "GetSemSpotSizeRange": 0,
    "SemGetEmissionCurrent": 0, "GetSemWD": 0, "GetSemWDRange": 0, "SemHasSed": 0, "SemGetSedState": 0,
    "SemGetVacuumChargeReductionState": 0, "SemGetAllowedVacuumChargeReduction": 0,
    "GetExclusiveAccessStatus": 0, "Spectrometer": 0, "GetStatus": 0, "GetInstrumentHealth": 0,
    "GetActivatedFeatures": 0, "GetPropertyNames": 0, "GetPropertyDouble": 0, "GetPropertyInt": 0,
    "GetPropertyBool": 0, "GetPropertyString": 0, "GetSemViewingMode": 0, "SemGetBlankBeamState": 0,
    "IsAcquiringSpectrum": 0, "Connected": 0, "RequiresLogin": 0, "GetCurrentUser": 0,
    "SemIsSupportedScan": 0, "SemGetDetectorMixFactors": 0,
    # EDS counting methods compared at the XL (L2, 2026-12-02: spot spectra came out as the field's): the
    # synchronous Phenom-level call, and the detector's own start / status / spectrum
    "AcquireSpectrum": 1, "Start": 1, "IsAcquiring": 1,
    # tier 1: imaging and EDS (phase 2 and 4)
    "GetExclusiveAccess": 1, "ReleaseExclusiveAccess": 1, "SetHFW": 1, "SetSemWD": 1, "SemAutoFocus": 1,
    "SemAbortAutoFocus": 1, "SemAutoContrastBrightness": 1, "SemAutoStigmate": 1, "SemAbortAutoStigmate": 1,
    "SemAcquireImage": 1, "SemAcquireImageEx": 1, "BeginSemAcquisition": 1, "SemGetAcquisition": 1,
    "AbortAcquisition": 1, "SemGetAcquisitionTimeEstimate": 1, "NavCamAcquireImage": 1,
    "NavCamGetOverviewImage": 1, "SetSemViewingMode": 1, "SemBlankBeam": 1, "SemUnblankBeam": 1,
    "SetSemHighTension": 1, "SetSemSpotSize": 1, "SemSetEmissionCurrent": 1, "SemSetTargetVacuumChargeReduction": 1,
    "SemSetDetectorMixFactors": 1, "SemEnableSed": 1, "SemWaitForSedEnabled": 1, "SetSemBrightness": 1,
    "SetSemContrast": 1, "StartAcquireSpectrum": 1, "GetSpectrum": 1, "ClearSpectrum": 1, "ResetStandbyTimer": 1,
    "SemDisableSed": 1,
    # tier 2: stage
    "MoveTo": 2, "MoveBy": 2, "SelectImagingDevice": 2, "MoveToSem": 2, "MoveToNavCam": 2,
    # Stop(): undocumented in PyPhenom's help; taken to stop a stage move (the watchdog calls it only while one runs;
    # to confirm at the XL: TESTING J4)
    "Stop": 2,
    # tier 3: operator only, never inside a study; Activate as the wake study (2026.12.07.1), asked like any other
    # study and run before the request reads anything; UnloadSample, OpenDoor, CloseDoor and Load only in a sample
    # exchange request (2026.12.17.1), its Yes given in the session window at the PC, admins only
    "Load": 3, "UnloadSample": 3, "OpenDoor": 3, "CloseDoor": 3, "Activate": 3, "Standby": 3,
}

# Never: calibrations, alignment, power, users, licenses, firmware-side settings, beam writing.
PPI_FORBIDDEN = {
    "SetHFWCalibration", "SetImageDeviceCalibration", "SetNavCamRotationCalibration", "SetStageCenterCalibration",
    "SetStageCorrectionCalibration", "SetVFWCalibrationRatio", "SetSemSourceTilt", "SemAutoSourceTilt",
    "AutoSourceTilt", "SetSemStigmate", "PowerOff", "Reboot", "Hibernate", "SetInstrumentMode", "AddUser",
    "RemoveUser", "ChangePassword", "Login", "Logout", "ActivateFeature", "InstallLicense", "UninstallLicense",
    "GetLicenses", "GetLicenseExpiryDate", "ConfirmBakeout", "OverruleSafeStartupTime", "ResetSpectrometer",
    "SavePulseProcessorSettingsOnInstrument", "RegisterSampleHolder", "SampleHolderSetValue",
    "SampleHolderCallOperation", "SetSemScanDefinition", "SetSemScanLines", "Patterning", "SemDegauss",
    "CreateNewSourceStatistics", "SetStandbyTimeout", "ApplySettings", "SetDatabarFields", "SetDatabarLabel",
    "GenerateSysInfo", "MultiStageSetCenterCalib", "MultiStageSetSampleRadius", "Unload",
}

# phnt's line names as PyPhenom's Spectroscopy.Line names them (L1 at the XL, 2026-12-02: asked as 'Ka', 'La', 'Ma',
# every LineEnergy lookup failed and the comparison came back empty). M2-N4 has no PyPhenom name.
PYPHENOM_LINE = {"Ka": "Ka1", "Ka2": "Ka2", "Kb": "Kb1", "La": "La1", "Lb": "Lb1", "Lb2": "Lb2", "Lg1": "Lg1",
                 "Ll": "Ll1", "Ma": "Ma1", "Mb": "Mb", "Mz": "Mz1", "Mg": "Mg1"}
LICENSE_FEATURES = ("Spectroscopy", "Stitching", "ParticleMetric", "RoughnessReconstruction", "AsbestosDetection",
                    "LiveVideo", "FastSpectrum", "EdsMap", "ResolutionMeasurement")
HEALTH_FLAGS = ("DoorOpen", "ElectronicsOK", "ImageEngineOK", "NavCamOK", "OpticsOK", "SampleOK", "SourceOK",
                "StageOK", "SystemOK", "VacuumOK")


class AdapterError(RuntimeError):
    """The microscope cannot be reached, or refused something; the message says what to do."""


_PPI = {}  # the imported PyPhenom module and how it was found, once per process


def pyphenom_places() -> list:
    """Where PyPhenom.pyd is looked for, after PHNT_PYPHENOM and a plain import: the DLLs folder of the Python this
    venv was made from (PyPhenom 2.1.0 sits in C:\\Program Files\\Python312\\DLLs on the instrument PC), then the
    usual Windows installs of this Python version."""
    import os
    import sys
    from pathlib import Path
    xy = f"{sys.version_info.major}{sys.version_info.minor}"
    places = [Path(sys.base_prefix) / "DLLs"]
    if os.name == "nt":
        places += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / f"Python{xy}" / "DLLs",
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / f"Python{xy}" / "DLLs",
                   Path(f"C:\\Python{xy}") / "DLLs"]
    seen, out = set(), []
    for p in places:
        if str(p) not in seen:
            seen.add(str(p))
            out.append(p)
    return out


def _pyphenom_file(folder):
    for name in ("PyPhenom.pyd", "PyPhenom.py"):
        if (folder / name).exists():
            return folder / name
    found = sorted(folder.glob("PyPhenom*.pyd"))
    return found[0] if found else None


def _load_file(path):
    """PyPhenom from its file alone. The folder is not put on sys.path: it is another Python's DLLs folder (the
    installer's Python is 3.12.10, the PC's 3.12.2), whose own extension modules (_ssl, _ctypes, ...) must not
    shadow this Python's (2026-12-01). Its DLL dependencies are looked for next to it (os.add_dll_directory)."""
    import importlib.util
    import os
    import sys
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        try:
            _DLL_DIRS.append(os.add_dll_directory(str(path.parent)))
        except OSError:
            pass
    spec = importlib.util.spec_from_file_location("PyPhenom", str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["PyPhenom"] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop("PyPhenom", None)
        raise
    return mod


_DLL_DIRS: list = []     # kept: a DLL directory is removed when its handle is collected


def find_pyphenom():
    """(module or None, info). info is {version, path, found_by} when found, {error, searched} when not: the shape
    llm-translators reads for a backend. Importing PyPhenom does not connect to the microscope."""
    if "module" in _PPI:
        return _PPI["module"], _PPI["info"]
    import importlib
    tried = []
    candidates = ([("PHNT_PYPHENOM", config.pyphenom_dir())] if config.pyphenom_dir() else []) + [("import", None)] \
        + [("folder", p) for p in pyphenom_places()]
    mod, info, last_error = None, None, None
    for how, folder in candidates:
        try:
            if folder is None:
                mod = importlib.import_module("PyPhenom")
            else:
                tried.append(str(folder))
                f = _pyphenom_file(folder)
                if f is None:
                    continue
                mod = _load_file(f)
        except ImportError as e:
            last_error = str(e)
            mod = None
            continue
        info = {"version": getattr(mod, "__version__", None), "path": getattr(mod, "__file__", None),
                "found_by": how}
        break
    if mod is None:
        info = {"error": "PyPhenom not found" + (f" ({last_error})" if last_error and "No module" not in last_error
                                                 else ""),
                "searched": ["PHNT_PYPHENOM", "this Python's imports"] + tried,
                "note": "PyPhenom exists only on the instrument PC (2.1.0 for Python 3.12); elsewhere use "
                        "PHNT_MODE=fake. A .pyd built for another Python version does not load."}
    _PPI.update(module=mod, info=info)
    return mod, info


def short(e) -> str:
    """An enum's short name: PyPhenom.InstrumentMode.Standby -> 'Standby'."""
    return str(e).split(".")[-1]


def kv(volts) -> float:
    """PyPhenom's high tension (negative volts) -> positive kV."""
    return round(abs(float(volts)) / 1000.0, 4)


class Adapter:
    """The verbs, independent of what answers them (the XL, PyPhenom's simulator, or phnt's fake)."""

    name = "adapter"

    # tier 0 primitives, implemented by each backend ---------------------------------------------------------
    def versions(self) -> dict: raise NotImplementedError
    def instrument_mode(self) -> str: raise NotImplementedError
    def operational_mode(self) -> str: raise NotImplementedError
    def sem_mode(self) -> str: raise NotImplementedError
    def door(self) -> str: raise NotImplementedError
    def holder(self) -> dict: raise NotImplementedError
    def stage(self) -> dict: raise NotImplementedError
    def stroke(self) -> dict: raise NotImplementedError
    def hfw(self) -> dict: raise NotImplementedError
    def image_shift(self) -> dict:
        """The SEM's image (beam) shift and its range: {xy_m, range_m} (read only)."""
        raise NotImplementedError

    def set_image_shift(self, x_m: float, y_m: float) -> None:
        """The image (beam) shift (tier 1, put back at a request's end): the last few µm of a position, as the Phenom
        UI places it (the stage on its 10 µm grid, the rest shifted; the stage position read back includes it)."""
        raise NotImplementedError
    def high_tension(self) -> dict: raise NotImplementedError
    def spot(self) -> dict: raise NotImplementedError
    def emission(self) -> dict: raise NotImplementedError
    def wd(self) -> dict: raise NotImplementedError
    def sed(self) -> dict: raise NotImplementedError
    def charge_reduction(self) -> dict: raise NotImplementedError
    def set_charge_reduction(self, target: str) -> dict: raise NotImplementedError
    def exclusive(self) -> dict: raise NotImplementedError
    def viewing_mode(self) -> dict: raise NotImplementedError
    def beam_blank(self) -> str: raise NotImplementedError
    def spectrometer(self) -> dict: raise NotImplementedError
    def health(self) -> dict: raise NotImplementedError
    def licenses(self) -> dict: raise NotImplementedError
    def features(self) -> list: raise NotImplementedError
    def properties(self) -> dict: raise NotImplementedError

    # composed reads --------------------------------------------------------------------------------------------
    READS = ("versions", "instrument_mode", "operational_mode", "sem_mode", "door", "holder", "stage", "stroke",
             "hfw", "image_shift", "high_tension", "spot", "emission", "wd", "sed", "charge_reduction", "exclusive",
             "viewing_mode", "beam_blank", "spectrometer", "health", "licenses", "features", "mix_factors",
             "contrast_brightness")

    # what changes from second to second: read often by watches (and the phase-2 watchdog); a full status took
    # 0.39 s on the XL (2026-11-23), too long to poll fast
    QUICK = ("instrument_mode", "operational_mode", "door", "sed", "charge_reduction", "viewing_mode", "spectrometer")

    # ---- tier 1 (phase 2a): only the runner calls these, inside a request that holds the instrument -------------
    def as_found(self) -> dict:
        """The settings a request may change, read before it does (restored at its end): kV, spot, HFW, WD, and
        (phase 2b) the stage position (the home spot), the imaging device (SEM or NavCam) and the SED state."""
        st = self.stage()
        om = self.operational_mode()
        sed = self.sed()
        try:
            cb = self.contrast_brightness()
        except Exception:  # noqa: BLE001 - a read that fails leaves contrast and brightness unchanged at the end
            cb = None
        try:
            det = self.viewing_mode().get("detector")
        except Exception:  # noqa: BLE001
            det = None
        try:
            mix = self.mix_factors()
        except Exception:  # noqa: BLE001 - not readable: left as it is at the end
            mix = None
        return {"cb": cb, "detector": det, "mix": mix, "kv": self.high_tension()["kv"], "spot": self.spot()["value"], "hfw_m": self.hfw()["hfw_m"],
                "wd_m": self.wd()["wd_m"], "stage_m": [st["x_m"], st["y_m"]],
                "device": "Sem" if om in ("LiveSem", "AcquireSemImage") else
                          "NavCam" if om in ("LiveNavCam", "AcquireNavCamImage") else None,
                "sed": sed.get("state") if sed.get("present") else None}

    def exclusive_get(self, message: str): raise NotImplementedError
    def exclusive_release(self): raise NotImplementedError
    # tier 3, the sample exchange (2026.12.17.1): only an exchange request calls these, after a Yes in the session
    # window at the PC, never inside a study
    def unload_sample(self, timeout_s: float = 180.0) -> str: raise NotImplementedError
    def open_door(self, timeout_s: float = 30.0) -> str: raise NotImplementedError
    def close_door(self, timeout_s: float = 30.0) -> str: raise NotImplementedError
    def load_sample(self): raise NotImplementedError
    def set_kv(self, kv_: float) -> float: raise NotImplementedError
    def set_spot(self, value: float) -> float: raise NotImplementedError
    def set_hfw(self, hfw_m: float) -> float: raise NotImplementedError
    def set_wd(self, wd_m: float) -> float: raise NotImplementedError
    def keep_awake(self): raise NotImplementedError
    def abort(self): raise NotImplementedError
    def acquire_sem(self, acq: dict) -> dict: raise NotImplementedError
    def acquire_navcam(self, size_px, frames: int = 1) -> dict: raise NotImplementedError
    def navcam_overview(self) -> dict: raise NotImplementedError
    def save(self, acq: dict, path) -> str: raise NotImplementedError

    # ---- tier 2 and focus (phase 2b) ---------------------------------------------------------------------------
    MOVE_MODES = ("backlash", "auto", "raw")

    def move_to(self, x_m: float, y_m: float, mode: str = "backlash") -> dict:
        """Absolute stage position (metres), backlash-corrected (mode "backlash", phnt's always but for a move study
        that asks for "auto" or "raw": the Phenom's choice, single moves); blocks until the stage is at rest and
        returns the position read back."""
        raise NotImplementedError
    def stage_stop(self): raise NotImplementedError
    def activate(self, timeout_s: float = 900.0) -> str:
        """Standby -> Operational (tier 3; only the wake study calls it, after the operator's Yes): returns the
        instrument mode once Operational."""
        raise NotImplementedError

    def select_device(self, device: str) -> str:
        """'Sem' or 'NavCam': moves the sample under it (blocks); returns the operational mode read back."""
        raise NotImplementedError
    def autofocus(self, algorithm: str = "Auto") -> float:
        """The Phenom's autofocus ('Auto', 'CoarseFine' or 'FineOnly'); returns the WD (m) it set."""
        raise NotImplementedError
    def autofocus_abort(self): raise NotImplementedError
    def sed_enable(self) -> str: raise NotImplementedError
    def sed_disable(self) -> str: raise NotImplementedError
    def start_live_scan(self) -> dict:
        """The SEM's live scan on (SetSemViewingMode with the scan mode Imaging), as the Phenom UI does after a
        switch to the SEM; waits until the SEM reports Imaging. Returns {sem_mode_before, scan_mode_before,
        sem_mode}."""
        raise NotImplementedError
    def set_view_detector(self, detector: str) -> str:
        """The live view's detector (the one the automatic contrast works on); returns it read back."""
        raise NotImplementedError
    def contrast_brightness(self) -> dict:
        """The SEM image's {contrast, brightness} (the live view's and the acquisitions')."""
        raise NotImplementedError
    MIX_KEYS = ("bsdA", "bsdB", "bsdC", "bsdD", "sed", "stem")
    def mix_factors(self) -> dict:
        """The detector mix the Phenom uses for detector Mix: {bsdA, bsdB, bsdC, bsdD, sed, stem} (2026-12-03: an
        acquisition with Mix takes whatever is stored, which the Phenom software's buttons change)."""
        raise NotImplementedError
    def set_mix_factors(self, f: dict) -> dict: raise NotImplementedError
    def set_contrast_brightness(self, contrast: float, brightness: float) -> dict: raise NotImplementedError
    def auto_contrast(self) -> dict:
        """The Phenom's automatic contrast and brightness for what the detector sees now; returns the new values."""
        raise NotImplementedError

    # ---- EDS (phase 4): only Phenom-level calls and Spectrometer.ClearSpectrum (planning.md: "EDS on this XL") ----
    def eds_spot(self, center, size_px=None) -> dict:
        """The beam parked at center [x, y] (fractions of the field width, image axes: +y down) in spot mode; with
        size_px the scan's frame set to that size first, so that a spot picked in an image of that size lands where
        it was picked (the live view is 16:9 on the XL, an image may be square). Returns the viewing mode."""
        raise NotImplementedError
    def eds_scan(self, center=(0.0, 0.0), size_px=None) -> dict:
        """Back to the live field scan (Imaging) at center (and size_px): after spots, and at a request's end."""
        raise NotImplementedError
    def eds_raster(self, center, scale: float) -> dict:
        """A small square scanned round center (fractions of the field width, +y down), scale its side as a fraction
        of the field: for charging samples, instead of a parked beam (2026-12-07). The scan as it was is kept for
        eds_scan, as eds_spot keeps it. Returns the viewing mode."""
        raise NotImplementedError
    def eds_start(self, live_s: float, method: str = "phenom"):
        """A new spectrum: the pulse processor's spectrum cleared (else it adds to the last: Q21), then counting for
        live_s of live time. A spectrum cannot be stopped early (Q19): keep live_s short."""
        raise NotImplementedError
    def eds_acquiring(self) -> bool: raise NotImplementedError
    def eds_get(self) -> dict:
        """The spectrum: {counts (numpy), offset_ev, ev_per_ch, live_s, real_s, kv, mn_fwhm_ev, meta}."""
        raise NotImplementedError
    def line_energy(self, element: str, line: str) -> float | None:
        """PyPhenom's energy (eV) of a line (free: Spectroscopy.LineEnergy), or None."""
        return None


    def status(self, skip: dict | None = None) -> dict:
        """Every tier-0 read; a read that fails is reported with its error instead of failing the whole status.
        skip: {read: why} left out (the value None, the reason in not_read)."""
        return self._reads(self.READS, skip)

    def quick(self, skip: dict | None = None) -> dict:
        """The few reads that change from second to second (QUICK), with the same summary and warnings."""
        return self._reads(self.QUICK, skip)

    def _reads(self, names, skip: dict | None = None) -> dict:
        out, errors, unavailable = {"backend": self.name}, {}, {}
        skip = skip or {}
        if any(r in skip for r in names):
            out["not_read"] = {r: why for r, why in skip.items() if r in names}
        for r in names:
            if r in skip:
                out[r] = None
                continue
            try:
                out[r] = getattr(self, r)()
            except NotImplementedError:
                raise
            except Exception as e:  # noqa: BLE001 - one unreadable value must not hide the rest
                out[r] = None
                msg = f"{type(e).__name__}: {e}"
                why = next((w for pat, w in UNAVAILABLE if pat in msg), None)
                if why:
                    unavailable[r] = why
                else:
                    errors[r] = msg
        if errors:
            out["read_errors"] = errors
        if unavailable:
            out["unavailable"] = unavailable
        out["summary"], out["warnings"] = summarise(out)
        return out

    def discover(self) -> dict:
        """status() plus the instrument's properties (presets, EDX geometry): what a profile proposal needs."""
        d = self.status()
        try:
            d["properties"] = self.properties()
        except Exception as e:  # noqa: BLE001
            d["properties"] = None
            d.setdefault("read_errors", {})["properties"] = f"{type(e).__name__}: {e}"
        return d


# What the panel and `instrument` status leave out while a phnt request runs (runner_lock.request_active)
QUIET_WHILE_RUNNING = {"spectrometer": "not read while a phnt request runs (the runner opens the EDS detector)"}


# Refusals that are a state of the instrument, not a fault: the value is None and the reason is in "unavailable".
# Both seen in the watch of 2026-11-23 16:50 (2026.11.23.5) on the XL.
UNAVAILABLE = (
    # an EDS spectrum started in the Phenom UI holds the detector: 15 reads refused over ~7 s, scan mode Spot
    ("Access denied trying to open Spectrometer device", "in use by another application (the Phenom UI's EDS)"),
    # GetHFWRange while unloading, loading or selecting the SEM
    ("Instrument is not in NavCam or SEM mode", "not in NavCam or SEM mode"),
)


def summarise(s: dict) -> tuple[dict, list]:
    """What a person (or an LLM) needs first: can it image now, and what is in the way."""
    warnings = []
    imode, omode = s.get("instrument_mode"), s.get("operational_mode")
    live_sem = omode in ("LiveSem", "AcquireSemImage")
    if imode and imode != "Operational":
        warnings.append(
            "the instrument is in StandbyOrUnloaded (no live NavCam or SEM view in the Phenom UI): load the sample "
            "or wake the microscope at the PC" if imode == "StandbyOrUnloaded" else
            f"the instrument is in {imode}: it must be Operational to image"
            + (" (a wake study wakes it, asked first, a few minutes; or the operator, in the Phenom UI or "
               "with the button on the microscope)" if imode == "Standby" else
               " (the operator, in the Phenom UI)")
        )
    elif omode in ("LiveNavCam", "AcquireNavCamImage"):
        # 2026-12-07: "select the SEM in the Phenom UI" sent a new chat to the UI, though any SEM study moves the
        # sample under the SEM itself (named in the question)
        warnings.append(f"operational mode {omode}: the sample is under the NavCam; any SEM study moves it under the "
                        "SEM itself (named in the question), or a select study")
    elif omode == "Unavailable" and (s.get("holder") or {}).get("status") == "Present":
        # W1 at the XL (2026-12-07): so after a wake, the sample loaded; any request puts it under a device itself
        warnings.append("the sample is under neither the SEM nor the NavCam (so after a wake): any study puts it under "
                        "the NavCam first, then the SEM if it needs it (named in the question), or a select study")
    elif omode and not live_sem:
        warnings.append(f"operational mode {omode}: the sample is not under the SEM (load it and select the SEM in "
                        "the Phenom UI)")
    if s.get("door") == "Open":
        warnings.append("the sample door is open")
    ex = s.get("exclusive") or {}
    if ex.get("held"):
        warnings.append(f"another client holds exclusive access: {ex.get('message') or '(no message)'}")
    h = s.get("health") or {}
    bad = [k for k, v in h.items() if k.endswith("OK") and v is False]
    if bad:
        warnings.append("instrument health: " + ", ".join(bad) + " not OK")
    sp = s.get("spectrometer") or {}
    t = sp.get("temperature_k")
    eds_elsewhere = (s.get("unavailable") or {}).get("spectrometer")
    eds_not_read = (s.get("not_read") or {}).get("spectrometer")
    if eds_elsewhere:
        warnings.append(f"the EDS detector is {eds_elsewhere}: phnt cannot use it until the UI releases it")
    if t is not None and t > 245:
        warnings.append(f"the EDS detector is at {t:.1f} K: not cold yet (234.7 K when ready on 2026-11-23)")
    if s.get("stage", {}) and (s.get("stage") or {}).get("mode") == "NotHomed":
        warnings.append("the stage is not homed")
    cr = s.get("charge_reduction") or {}
    operational = imode in (None, "Operational")
    # in Standby the chamber reads ~0 Pa, not stable (2026-12-01): the Standby warning says it all
    if cr and cr.get("stable") is False and operational:
        p = cr.get("pressure_pa")
        warnings.append(f"the vacuum is still changing (charge reduction target {cr.get('target')}, now "
                        + (f"~{p:.1f} Pa" if isinstance(p, (int, float)) else "pressure unknown")
                        + "): wait for it before high-resolution imaging, EDS or the SED")
    sed = s.get("sed") or {}
    # in NavCam or while loading the SED is NotAllowed whatever the vacuum (seen 2026-11-23 at 0.1 Pa): the
    # 'not under the SEM' warning covers it there
    if sed.get("present") and sed.get("state") == "NotAllowed" and live_sem:
        warnings.append("the SED is not allowed now (it needs high vacuum): BSD only until the vacuum settles")
    can_image = bool(imode == "Operational" and live_sem and s.get("door") != "Open")
    summary = {"can_image": can_image,
               "vacuum_stable": cr.get("stable"), "pressure_pa": cr.get("pressure_pa"),
               "sed": sed.get("state") if sed.get("present") else "absent",
               "kv": (s.get("high_tension") or {}).get("kv"), "hfw_um": _um((s.get("hfw") or {}).get("hfw_m")),
               "wd_mm": _mm((s.get("wd") or {}).get("wd_m")),
               "stage_mm": [_mm((s.get("stage") or {}).get("x_m")), _mm((s.get("stage") or {}).get("y_m"))],
               "holder": (s.get("holder") or {}).get("type_name"),
               # a cold, free detector and a beam on the sample (2026-12-01: true in Standby before)
               "eds_ready": bool(t is not None and t <= 245 and not eds_elsewhere and can_image),
               "eds": "busy elsewhere" if eds_elsewhere else "not read (a phnt request is running)" if eds_not_read
               else None if "spectrometer" not in s or s["spectrometer"] is None
               else "acquiring" if sp.get("acquiring") else "idle"}
    return summary, warnings


def _um(m):
    return None if m is None else round(m * 1e6, 3)


def _mm(m):
    return None if m is None else round(m * 1e3, 4)


class PhenomAdapter(Adapter):
    """The XL (or PyPhenom's simulator) through PyPhenom. Connects with the PPI license installed on this PC."""

    name = "phenom"

    def __init__(self, simulator: bool = False):
        ppi, info = find_pyphenom()
        if ppi is None:
            raise AdapterError(
                "PyPhenom is not importable here: it exists only on the instrument PC (PyPhenom 2.1.0 for Python "
                "3.12, C:\\Program Files\\Python312\\DLLs\\PyPhenom.pyd); with another Python or a venv, set "
                "PHNT_PYPHENOM to that folder. Elsewhere use PHNT_MODE=fake. Searched: "
                + ", ".join(info.get("searched", [])))
        self.ppi = ppi
        self.name = "ppisim" if simulator else "phenom"
        try:
            self._p = ppi.Phenom("Simulator", "", "") if simulator else ppi.Phenom()
        except Exception as e:  # noqa: BLE001
            raise AdapterError(f"could not connect to the Phenom: {e} (is the Phenom on and on this PC's network, "
                               "and the PPI license installed?)") from e

    def versions(self):
        return {"pyphenom": getattr(self.ppi, "__version__", None)}

    def instrument_mode(self):
        return short(self._p.GetInstrumentMode())

    def operational_mode(self):
        return short(self._p.GetOperationalMode())

    def sem_mode(self):
        return short(self._p.GetSemDeviceMode())

    def door(self):
        return short(self._p.GetDoorStatus())

    def holder(self):
        h = self._p.GetSampleHolder()
        t = int(h.holderType)
        try:
            name = self.ppi.SampleHolderType.Name(t)
        except Exception:  # noqa: BLE001
            name = None
        return {"id": str(h.holderID), "type": t, "type_name": name, "status": short(h.status)}

    def stage(self):
        s = self._p.GetStageModeAndPosition()
        return {"mode": short(s.mode), "x_m": s.position.x, "y_m": s.position.y}

    def stroke(self):
        s = self._p.GetStageStroke()
        return {"x_m": [s.SemX.begin, s.SemX.end], "y_m": [s.SemY.begin, s.SemY.end],
                "navcam_x_m": [s.NavCamX.begin, s.NavCamX.end], "navcam_y_m": [s.NavCamY.begin, s.NavCamY.end]}

    def hfw(self):
        r = self._p.GetHFWRange()
        return {"hfw_m": self._p.GetHFW(), "range_m": [r.begin, r.end]}

    def set_image_shift(self, x_m, y_m):
        self._p.SetSemImageShift(self.ppi.Position(float(x_m), float(y_m)))

    def image_shift(self):
        def v(o):
            return [float(o.x), float(o.y)] if hasattr(o, "x") else float(o)
        r = self._p.GetSemImageShiftRange()
        return {"xy_m": v(self._p.GetSemImageShift()), "range_m": [v(r.begin), v(r.end)]}

    def high_tension(self):
        r = self._p.GetSemHighTensionRange()
        lo, hi = sorted((kv(r.begin), kv(r.end)))
        return {"kv": kv(self._p.GetSemHighTension()), "range_kv": [lo, hi]}

    def spot(self):
        r = self._p.GetSemSpotSizeRange()
        return {"value": self._p.GetSemSpotSize(), "range": [r.begin, r.end]}

    def emission(self):
        return {"current_a": self._p.SemGetEmissionCurrent()}

    def wd(self):
        r = self._p.GetSemWDRange()
        return {"wd_m": self._p.GetSemWD(), "range_m": [r.begin, r.end]}

    def sed(self):
        present = bool(self._p.SemHasSed())
        return {"present": present, "state": short(self._p.SemGetSedState()) if present else None}

    def charge_reduction(self):
        s = self._p.SemGetVacuumChargeReductionState()
        return {"target": short(s.target), "stable": bool(s.isStable), "pressure_pa": s.pressureEstimate,
                "allowed": [short(v) for v in self._p.SemGetAllowedVacuumChargeReduction()]}

    def set_charge_reduction(self, target: str) -> dict:
        """The vacuum charge reduction's target (Off, Low, High: the chamber pressure changes; slow): only a value
        the Phenom allows now."""
        allowed = [short(v) for v in self._p.SemGetAllowedVacuumChargeReduction()]
        if target not in allowed:
            raise AdapterError(f"charge reduction {target} is not allowed now ({', '.join(allowed)})")
        self._p.SemSetTargetVacuumChargeReduction(getattr(self.ppi.VacuumChargeReduction, target))
        return self.charge_reduction()

    def exclusive(self):
        s = self._p.GetExclusiveAccessStatus()
        return {"held": bool(s.isExclusive), "message": s.message}

    def viewing_mode(self):
        v = self._p.GetSemViewingMode()
        sp = v.scanParams
        return {"scan_mode": short(v.scanMode), "size_px": [sp.size.width, sp.size.height],
                "center": [sp.center.x, sp.center.y], "scale": sp.scale, "frames": sp.nFrames,
                "detector": short(sp.detector)}

    def beam_blank(self):
        return short(self._p.SemGetBlankBeamState())

    def spectrometer(self):
        s = self._p.Spectrometer.GetStatus()
        return {"temperature_k": round(s.detectorTemperature, 2), "acquiring": bool(self._p.IsAcquiringSpectrum())}

    def health(self):
        h = self._p.GetInstrumentHealth()
        return {k: bool(getattr(h, k)) for k in HEALTH_FLAGS if hasattr(h, k)}

    def licenses(self):
        return {f: bool(self.ppi.HasLicense(getattr(self.ppi.Features, f))) for f in LICENSE_FEATURES
                if hasattr(self.ppi.Features, f)}

    def features(self):
        return list(self._p.GetActivatedFeatures())

    # ---- tier 1 (phase 2a) ---------------------------------------------------------------------------------------
    def exclusive_get(self, message):
        self._p.GetExclusiveAccess(message)

    def exclusive_release(self):
        self._p.ReleaseExclusiveAccess()

    def set_kv(self, kv_):
        # PyPhenom reports the high tension negative on the XL (−15000 V): it is set with the sign it reports (Q2,
        # checked on PyPhenom's simulator first, TESTING H2), and the runner checks the read-back
        sign = -1.0 if self._p.GetSemHighTension() < 0 else 1.0
        self._p.SetSemHighTension(sign * abs(float(kv_)) * 1000.0)
        return kv(self._p.GetSemHighTension())

    def set_spot(self, value):
        self._p.SetSemSpotSize(float(value))
        return self._p.GetSemSpotSize()

    def set_hfw(self, hfw_m):
        self._p.SetHFW(float(hfw_m))
        return self._p.GetHFW()

    def set_wd(self, wd_m):
        self._p.SetSemWD(float(wd_m))
        return self._p.GetSemWD()

    def keep_awake(self):
        self._p.ResetStandbyTimer()

    def abort(self):
        # documented for BeginSemAcquisition; whether it ends a SemAcquireImage running in another thread is Q24
        self._p.AbortAcquisition()

    def acquire_sem(self, acq):
        ppi = self.ppi
        w, h = acq["size_px"]
        ex = acq.get("dwell_us") is not None or bool(acq.get("drift_correction"))
        sp = ppi.ScanParamsEx() if ex else ppi.ScanParams()
        sp.size = ppi.Size(int(w), int(h))
        sp.nFrames = int(acq.get("frames", 1))
        sp.detector = getattr(ppi.DetectorMode, acq.get("detector", "All"))
        sp.hdr = bool(acq.get("hdr", False))
        sp.scale = float(acq.get("scan_scale", 1.0))
        cx, cy = acq.get("scan_center") or [0.0, 0.0]
        sp.center = ppi.Position(float(cx), float(cy))
        if ex:
            sp.dwellTime = float(acq.get("dwell_us") or 0.32) * 1e-6
            # an enum, not a bool: PyPhenom refused True/False with an ArgumentError, so any study with dwell_us failed
            # (2026-12-04, M10a at the XL: "None.None(ScanParamsEx, bool) did not match ... DriftCorrection")
            dc = ppi.DriftCorrection
            sp.driftCorrect = dc.On if acq.get("drift_correction") else dc.Off
            a = self._p.SemAcquireImageEx(sp)
        else:
            a = self._p.SemAcquireImage(sp)
        return _acquisition(a, "sem")

    def acquire_navcam(self, size_px, frames=1):
        cp = self.ppi.CamParams()
        cp.size = self.ppi.Size(int(size_px[0]), int(size_px[1]))
        cp.nFrames = int(frames)
        return _acquisition(self._p.NavCamAcquireImage(cp), "navcam")

    def navcam_overview(self):
        return _acquisition(self._p.NavCamGetOverviewImage(), "overview")

    def save(self, acq, path):
        self.ppi.Save(acq["raw"], str(path))      # TIFF with the Phenom's metadata
        return str(path)

    # ---- tier 2 and focus (phase 2b) -------------------------------------------------------------------------------
    def move_to(self, x_m, y_m, mode="backlash"):
        # BacklashOnly but where a move study asks: its accuracy holds only when the moves before it used it too
        # (PyPhenom's docstring); on the XL it lands on a 10 µm grid (O7, 2026-12-05), whether Auto or Raw do: O9
        alg = {"backlash": self.ppi.NavigationAlgorithm.BacklashOnly, "auto": self.ppi.NavigationAlgorithm.Auto,
               "raw": self.ppi.NavigationAlgorithm.Raw}[mode]
        self._p.MoveTo(float(x_m), float(y_m), alg)
        # whether MoveTo returns before the stage is at rest is not documented: wait for Rest either way (J0)
        return self._until(lambda: self.stage(), lambda st: st["mode"] == "Rest", 120.0, "the stage to stop")

    def _until(self, read, done, timeout_s, what):
        import time
        end = time.monotonic() + timeout_s
        v = read()
        while not done(v):
            if time.monotonic() > end:
                raise AdapterError(f"waited {timeout_s:.0f} s for {what}: {v}")
            time.sleep(0.1)
            v = read()
        return v

    def stage_stop(self):
        self._p.Stop()

    def activate(self, timeout_s=900.0):
        # PyPhenom's Activate (tier 3): Standby -> Operational; the XL's TransitionTime.StandbyToOperational reads
        # 30 s, the chamber pumps down meanwhile (planning, 2026-11-23). Whether the call returns at once or once
        # awake is not known: wait for Operational either way (to confirm at the XL: TESTING Q4)
        self._p.Activate()
        return self._until(self.instrument_mode, lambda m: m == "Operational", timeout_s, "the Phenom awake")

    # ---- tier 3: the sample exchange (2026.12.17.1), as measured at the XL (TESTING X1-X1c, 2026-12-17) ------------
    def unload_sample(self, timeout_s=180.0):
        """UnloadSample: the sample to the loading position, the door unlocked. The call blocks until about done
        (31-33 s from the SEM, venting; 4 s from the NavCam); then Loadpos (0.1-0.3 s later)."""
        self._p.UnloadSample()
        return self._until(self.operational_mode, lambda m: m == "Loadpos", timeout_s, "the loading position")

    def open_door(self, timeout_s=30.0):
        """OpenDoor (the XL's door has a motor): returns at once; the door reads Open ~0.3 s later (X1c)."""
        self._p.OpenDoor()
        return self._until(self.door, lambda d: d == "Open", timeout_s, "the door open")

    def close_door(self, timeout_s=30.0):
        """CloseDoor: returns at once; the door reads Closed ~4.7 s later (the motor), and the XL then begins loading
        by itself (SelectingNavCam 0.2 s after, X1c)."""
        self._p.CloseDoor()
        return self._until(self.door, lambda d: d == "Closed", timeout_s, "the door closed")

    def load_sample(self):
        """Load: for a sample still at the loading position with the door closed (on the XL closing the door has
        loaded it already, and Load then returns at once, X1c). Returns about when the sample is under the NavCam."""
        self._p.Load()

    def select_device(self, device):
        self._p.SelectImagingDevice(getattr(self.ppi.ImagingDevice, device))
        want = "LiveSem" if device == "Sem" else "LiveNavCam"
        # the sample travels (SelectingSem / SelectingNavCam): wait until it is under the device (J5)
        return self._until(self.operational_mode, lambda m: m == want, 120.0, f"the sample under the {device}")

    def autofocus(self, algorithm="Auto"):
        self._p.SemAutoFocus(getattr(self.ppi.AutoFocusAlgorithm, algorithm))
        return self._p.GetSemWD()

    def autofocus_abort(self):
        self._p.SemAbortAutoFocus()

    def sed_enable(self):
        self._p.SemEnableSed()
        self._p.SemWaitForSedEnabled()
        return self.sed()["state"]

    def sed_disable(self):
        self._p.SemDisableSed()
        return self.sed()["state"]

    def start_live_scan(self):
        import time
        before = self.sem_mode()
        v = self._p.GetSemViewingMode()
        scan_before = short(v.scanMode)
        if before != "Imaging" or scan_before != "Imaging":
            try:
                v.scanMode = self.ppi.ScanMode.Imaging
                self._p.SetSemViewingMode(v)
            except (AttributeError, TypeError):
                self._p.SetSemViewingMode(self.ppi.SemViewingMode(self.ppi.ScanMode.Imaging, v.scanParams))
        end = time.monotonic() + 30.0
        mode = self.sem_mode()
        while mode != "Imaging" and time.monotonic() < end:
            time.sleep(0.2)
            mode = self.sem_mode()
        return {"sem_mode_before": before, "scan_mode_before": scan_before, "sem_mode": mode}

    def set_view_detector(self, detector):
        v = self._p.GetSemViewingMode()
        sp = v.scanParams                      # a copy: changed, then given back
        sp.detector = getattr(self.ppi.DetectorMode, detector)
        v.scanParams = sp
        self._p.SetSemViewingMode(v)
        return self.viewing_mode().get("detector")

    def contrast_brightness(self):
        return {"contrast": float(self._p.GetSemContrast()), "brightness": float(self._p.GetSemBrightness())}

    def mix_factors(self):
        m = self._p.SemGetDetectorMixFactors()
        return {k: float(getattr(m, k, 0.0) or 0.0) for k in self.MIX_KEYS}

    def set_mix_factors(self, f):
        m = self.ppi.DetectorMixFactors()
        for k in self.MIX_KEYS:
            setattr(m, k, float(f.get(k, 0.0)))
        self._p.SemSetDetectorMixFactors(m)
        return self.mix_factors()

    def set_contrast_brightness(self, contrast, brightness):
        self._p.SetSemContrast(float(contrast))
        self._p.SetSemBrightness(float(brightness))
        return self.contrast_brightness()

    def auto_contrast(self):
        self._p.SemAutoContrastBrightness()
        return self.contrast_brightness()

    # The Phenom UI's own spot, read while it counted on carbon (2026-12-02, 27 k counts of C and O): Spot with
    # scale 0.0, a 128 x 128 frame and 1 frame. phnt's spots kept the scan's scale 1.0 (and its frame and 16
    # frames), read back Spot, and still gave the whole field's spectrum: the scale is the scan's extent.
    SPOT_SCAN = {"size_px": (128, 128), "scale": 0.0, "frames": 1}

    def _viewing(self, scan_mode, center, size_px=None, scale=None, frames=None):
        v = self._p.GetSemViewingMode()
        sp = v.scanParams                      # a copy: changed, then given back (as the round-1 tests did)
        if size_px:
            sp.size = self.ppi.Size(int(size_px[0]), int(size_px[1]))
        sp.center = self.ppi.Position(float(center[0]), float(center[1]))
        if scale is not None:
            sp.scale = float(scale)
        if frames:
            sp.nFrames = int(frames)
        v.scanParams = sp
        v.scanMode = getattr(self.ppi.ScanMode, scan_mode)
        try:
            supported = bool(self._p.SemIsSupportedScan(v))
        except Exception:  # noqa: BLE001 - a diagnostic
            supported = None
        self._p.SetSemViewingMode(v)
        out = self.viewing_mode()
        out["supported"] = supported
        return out

    def eds_spot(self, center, size_px=None):
        """The beam parked as the Phenom UI parks it (SPOT_SCAN). center: fractions of the field width, +y down,
        the same place whatever the frame; size_px is the frame the spots were placed in (checked by the runner),
        not the beam's. The scan as it was is kept for eds_scan."""
        if getattr(self, "_view_before", None) is None:
            v = self.viewing_mode()
            if v["scan_mode"] != "Spot":
                self._view_before = v
        sp = self.SPOT_SCAN
        return self._viewing("Spot", center, sp["size_px"], sp["scale"], sp["frames"])

    # a raster round a spot: a small, fast frame scanned over and over while the spectrum counts
    RASTER_SCAN = {"size_px": (128, 128), "frames": 1}

    def eds_raster(self, center, scale):
        if getattr(self, "_view_before", None) is None:
            v = self.viewing_mode()
            if v["scan_mode"] != "Spot":
                self._view_before = v
        sp = self.RASTER_SCAN
        return self._viewing("Imaging", center, sp["size_px"], float(scale), sp["frames"])

    def eds_scan(self, center=(0.0, 0.0), size_px=None):
        """The scan back, with the size, scale and frames it had before the first spot (a scale of 0 is a spot's,
        never left behind: 1.0 then)."""
        b = getattr(self, "_view_before", None) or {}
        self._view_before = None
        scale = b.get("scale") or 0.0
        return self._viewing("Imaging", center, size_px or b.get("size_px"), scale if scale > 0 else 1.0,
                             b.get("frames"))

    def eds_start(self, live_s, method: str = "phenom"):
        self._method = method
        self._p.Spectrometer.ClearSpectrum()
        if method == "phenom":
            self._p.StartAcquireSpectrum(float(live_s), self.ppi.EdsTimeType.LiveTime)
        elif method == "sync":
            # blocks for the spectrum (~4 s more than its time: round 1); it ends by itself
            self._sync = self._p.AcquireSpectrum(float(live_s), self.ppi.EdsTimeType.LiveTime)
        elif method == "detector":
            # the pulse processor alone, for a real time (it has no live-time stop); counts what the beam does
            import time as _t
            self._det_t0 = _t.time()
            self._p.Spectrometer.Start(float(live_s) * 1.08)
        else:
            raise AdapterError(f"unknown EDS method {method!r}")

    def eds_acquiring(self):
        m = getattr(self, "_method", "phenom")
        if m == "sync":
            return False
        if m == "detector":
            return bool(self._p.Spectrometer.IsAcquiring())
        return bool(self._p.IsAcquiringSpectrum())

    def eds_get(self):
        import numpy as np
        m = getattr(self, "_method", "phenom")
        if m == "detector":
            sp = self._p.Spectrometer.GetSpectrum()
            st = self._p.Spectrometer.GetStatus()
            real = float(getattr(st, "realTime", 0.0) or 0.0)
            live = float(getattr(st, "accumulationTime", 0.0) or 0.0) or real
            md = self._p.GetSpectrum().metadata          # kV, resolution and angles: the last Phenom-level spectrum's
            return {"counts": np.asarray(list(sp.data), dtype=float), "offset_ev": float(sp.offset),
                    "ev_per_ch": float(sp.dispersion), "live_s": live, "real_s": real,
                    "kv": abs(float(md.highTension)) / 1000.0, "mn_fwhm_ev": _num(getattr(md, "resolution", None)),
                    "meta": {"method": "detector", "status": {k: _num(getattr(st, k, None)) for k in
                             ("realTime", "accumulationTime", "fastCount", "slowCount")}}}
        a = self._sync if m == "sync" else self._p.GetSpectrum()
        sp, md = a.spectrum, a.metadata
        meta = {}
        for k, name in (("workingDistance", "wd_m"), ("elevationAngle", "elevation_rad"), ("azimuthAngle",
                        "azimuth_rad"), ("detectorType", "detector"), ("instrumentId", "instrument")):
            v = getattr(md, k, None)
            if v is not None:
                meta[name] = v if isinstance(v, str) else _num(v)
        if meta.get("elevation_rad") is not None:
            meta["elevation_deg"] = round(meta["elevation_rad"] * 180 / 3.141592653589793, 2)
        return {"counts": np.asarray(list(sp.data), dtype=float), "offset_ev": float(sp.offset),
                "ev_per_ch": float(sp.dispersion), "live_s": float(md.liveTime), "real_s": float(md.realTime),
                "kv": abs(float(md.highTension)) / 1000.0, "mn_fwhm_ev": _num(getattr(md, "resolution", None)),
                "meta": meta}

    def line_energy(self, element, line):
        name = PYPHENOM_LINE.get(line)
        if name is None:
            return None
        try:
            S = self.ppi.Spectroscopy
            v = float(S.LineEnergy(getattr(S.Element, element), getattr(S.Line, name)))
        except Exception:  # noqa: BLE001 - not in PyPhenom's table: the caller says so
            return None
        return v * 1000.0 if 0 < v < 100 else v        # keV or eV: eV out

    def properties(self):
        out = {}
        for n in self._p.GetPropertyNames():
            for getter in (self._p.GetPropertyDouble, self._p.GetPropertyInt, self._p.GetPropertyBool,
                           self._p.GetPropertyString):
                try:
                    out[n] = getter(n)
                    break
                except Exception:  # noqa: BLE001 - the wrong type for this property: try the next getter
                    pass
            else:
                out[n] = None
        return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pair(v):
    """A PyPhenom (x, y) or (width, height) value as [a, b]; a plain number as [v, v]."""
    for a, b in (("x", "y"), ("width", "height")):
        if hasattr(v, a) and hasattr(v, b):
            return [_num(getattr(v, a)), _num(getattr(v, b))]
    n = _num(v)
    return [n, n] if n is not None else None


META = {"pixelSize": "pixel_m", "position": "stage_m", "highVoltage": "high_tension_v", "workingDistance": "wd_m",
        "dwellTime": "dwell_s", "spotSize": "spot", "emissionCurrent": "emission_a", "integrations": "frames",
        "samplePressureEstimate": "pressure_pa", "time": "time_s", "detector": "detector", "rotation": "rotation_rad",
        "scanCenter": "scan_center", "scanScale": "scan_scale"}


def _acquisition(a, kind: str) -> dict:
    """An Acquisition as {array (numpy, or None with the reason), meta, raw}. The image's pixels: numpy's array
    interface on PyPhenom's Image (to confirm at the XL: TESTING H1); the TIFF is written by PyPhenom either way."""
    import numpy as np
    out = {"kind": kind, "raw": a, "meta": {}, "array": None}
    try:
        arr = np.asarray(a.image)
        if arr.dtype.names:
            # a colour image (NavCam, overview) comes as one record of 3 (or 4) bytes per pixel (2026-12-01:
            # dtype [('f0','u1'),('f1','u1'),('f2','u1')]): made [h, w, channels], in RGB order
            arr = np.stack([arr[n] for n in arr.dtype.names], axis=-1)
            enc = short(getattr(a.image, "encoding", "")) if hasattr(a.image, "encoding") else ""
            if enc.upper().startswith("BGR"):
                arr = arr[..., [2, 1, 0] + list(range(3, arr.shape[-1]))]
            out["encoding"] = enc or None
        if arr.dtype == object or arr.ndim < 2:
            raise TypeError(f"not an image array (dtype {arr.dtype}, shape {arr.shape})")
        out["array"] = arr
    except Exception as e:  # noqa: BLE001
        out["array_error"] = f"{type(e).__name__}: {e}"
    m = getattr(a, "metadata", None)
    for k, name in META.items():
        v = getattr(m, k, None) if m is not None else None
        if v is None:
            continue
        if k in ("pixelSize", "position", "scanCenter"):
            out["meta"][name] = _pair(v)
        elif k == "detector":
            out["meta"][name] = short(v)
        else:
            out["meta"][name] = _num(v)
    if out["meta"].get("high_tension_v") is not None:
        out["meta"]["kv"] = kv(out["meta"]["high_tension_v"])
    return out


def get(mode: str | None = None) -> Adapter:
    """The adapter for PHNT_MODE (or the mode given)."""
    m = mode or config.mode()
    if m == "fake":
        from .fake import FakeAdapter
        return FakeAdapter()
    if m == "ui":
        from .ui_adapter import UiAdapter
        return UiAdapter()
    return PhenomAdapter(simulator=(m == "ppisim"))
