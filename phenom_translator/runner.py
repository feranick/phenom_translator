"""runner.py — runs a request in its own process: `phnt run-request <folder>` (started by api.run_studies).

Phase 2a: `image` (at the current spot) and `navcam` (under the NavCam, or the Phenom's overview).
Phase 2b: `move` (an offset from the home spot, back home, or a new home with `stay`), `image` at `points`, `focus`
(the Phenom's autofocus, FineOnly, a fixed WD, or phnt's own focus curve), the sample moved under the SEM or the
NavCam as a study needs it, and the SED enabled for a study that asks for it. The home spot is where the stage was
when the request started; every position is an offset from it, every move is backlash-corrected and checked against
limits.max_move_mm and the stroke, and at the end the stage goes back home and the sample under the device it was
found under. The operator's Yes names the moves and the switch.

A request, in order:
  1. phnt's instrument lock (one request at a time on this PC; PHNT_HOME/instrument.lock; a dead holder is cleared);
  2. the instrument checked (Operational, door closed, SEM or NavCam as the studies need);
  3. the operator's Yes (PHNT_CONFIRM: request (default), study, never): asked in the chat (the `confirm` tool, with
     the person's answer) and, if it runs, in the panel on the PC (`phnt panel`); the first answer counts;
  4. PyPhenom's exclusive access ("phnt: <request>"; PHNT_EXCLUSIVE=off skips it);
  5. the settings a study may change (kV, spot, HFW, WD, the stage, the imaging device, the SED) read as found;
  6. each study, with the watchdog running beside it;
  7. always, whatever happened: the settings put back as found, exclusive access and the lock released, results.

The watchdog (a thread with its own connection to the instrument) stops the request on: STOP (the `cancel` tool,
`phnt stop`, the panel), the door opening, the instrument leaving Operational, a health flag, or the operating mode
changing under the study (someone switched to NavCam in the Phenom UI). It sets the stop and asks PyPhenom to abort
the acquisition (a running SemAcquireImage ends within 1-2 s: Q24, TESTING H3), a stage move (Stop: TESTING J4) or
an autofocus.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from . import __version__, adapter, config, profile, store

from .runner_eds import _EdsMixin
from .runner_focus import _FocusMixin
from .runner_imaging import _ImagingMixin
from .runner_lock import (
    CALIBRATION,
    CONFIRM,
    FINAL,
    FULL_MAX_PX,
    MEMORY,
    MOSAIC_MAX_PX,
    NAVCAM_MODES,
    SEM_MODES,
    STAGE_MEMORY,
    TOPO_PLAIN,
    Refused,
    Stop,
    _cal_better,
    _used,
    _uses_eds,
    auto_confirm_reason,
    confirm_policy,
    confirm_timeout_s,
    exclusive_wanted,
    interrupted,
    lock_holder,
    lock_path,
    montage_offset,
    panel_alive,
    panel_dir,
    pid_alive,
    record_alive,
    started_at,
    plan_hfw,
    release_lock,
    request_active,
    sem_stage,
    stage_under_navcam,
    sharpness,
    study_offsets,
    study_order,
    take_lock,
    topo_mix,
    trend_peak,
    write_stop,
)


def _image_point_mm(m: dict) -> str:
    """', stage (X, Y) mm' for a move to a point of an image (the question named only the fractions: at the XL,
    2026-12-07); '' when the image's geometry cannot be read."""
    try:
        from . import images
        X, Y = images.point_mm(images.geometry(*str(m["image"]).split("/", 1)), m["at"])
        return f", stage ({X:.3f}, {Y:.3f}) mm"
    except Exception:  # noqa: BLE001
        return ""


class Run(_FocusMixin, _ImagingMixin, _EdsMixin):
    @property
    def allowed_modes(self) -> tuple:
        """The operating modes the watchdog accepts now (empty: none checked, as while phnt switches the device)."""
        return self._allowed_modes

    @allowed_modes.setter
    def allowed_modes(self, modes):
        self._allowed_modes = tuple(modes or ())
        self._allowed_gen = getattr(self, "_allowed_gen", 0) + 1     # a read begun before this is not judged by it

    def _judge_mode(self, om, gen0: int, allowed: tuple):
        """The watchdog's verdict on an operating mode read on its own connection: a reason to stop, or None. Only
        when the accepted modes were the same before and after the read (2026-12-10 at the XL: a read begun while
        phnt switched to the NavCam came back 'SelectingNavCam' just after the switch set the NavCam's modes, and
        the request stopped as if the Phenom UI had been used), and only on the second such read in a row (the second
        connection may lag the first by a read)."""
        if not allowed or om is None or om in allowed or self._allowed_gen != gen0:
            self._mode_strike = None
            return None
        if self._mode_strike == (gen0, om):
            return f"the operating mode changed to {om} (the Phenom UI?)"
        self._mode_strike = (gen0, om)
        return None

    def note(self, warning: str):
        """A warning for the study now running, put in its result's warnings at its end (and in the log): what the
        data cannot be trusted for, said where the result is read (2026-12-07: a white image and charged spectra
        came back ok with nothing said)."""
        notes = getattr(self, "_notes", None)
        if notes is None:
            self._notes = notes = []
        if warning not in notes:
            notes.append(warning)
        self.log(f"warning: {warning}")

    def __init__(self, folder):
        self.folder = Path(folder)
        self.req = store.read_json(self.folder / "request.json")
        self.id = self.req.get("request") or self.folder.name
        self.studies = self.req.get("studies") or {}
        self.prof = profile.load()
        pol = self.req.get("policy")
        if pol and pol.get("limits"):
            # a facility user's request runs with the caps it was validated with (a lowered cap: the next request)
            from . import facility
            self.prof = facility.apply_limits(self.prof, pol["limits"])
        self.stop = threading.Event()
        self.stop_reason = None
        self._trip_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._state: dict = store.read_json(self.folder / "state.json")
        self._state_flushed_at: float = 0.0
        self._awake_at: float = 0.0
        self._allowed_gen = 0
        self._mode_strike = None
        self.allowed_modes: tuple = ()
        self.a = None
        self.found = None
        self.changed = set()
        self._waking = False
        self.leave_device = None    # a select study's device: where the sample stays at the end (2026.12.07.1)
        self.results = {"request": self.id, "version": __version__, "mode": config.mode(), "studies": {}}
        self.started = time.time()              # wall clock: lifecycle.exit_requested() and stop-file comparisons
        self._started_mono = time.monotonic()   # monotonic: elapsed_s, results.seconds, survey duration
        self._watch_thread = None
        self._watch_info = {"reads": 0, "read_errors": 0, "last_error": None}
        # beam-on time (2026.12.07.12): the time the sample is under the SEM, the beam on it (phnt cannot blank the
        # XL's beam), from the watchdog's reads of the operating mode every 0.5 s
        self.beam_on_s = 0.0
        self._sem_since = None
        # while the runner puts things back the watchdog only keeps the beam clock: the restore changes the mode itself
        # and must not be stopped half way (2026-12-08: ~2 min under the SEM putting things back were not counted)
        self._restoring = False
        self.home = None            # stage (x_m, y_m): where offsets count from
        self.stroke = None
        self._moving = False
        self._focusing = False
        self._counting = False       # an EDS spectrum running (it cannot be stopped early: Q19)
        self._cb_detector = None     # the detector the contrast and brightness are set for
        self._view_changed = False   # the sample went under the SEM, or the SED came on: contrast to be set again
        self._partial = None         # a points study's finished points, kept if it is stopped
        self._current = None         # (name, kind, start): the study running, kept if it is stopped before any point
        self.acq_s = {"image": 0.0, "eds": 0.0}   # the studies' images and spectra (real time), for the usage line
        self._exclusive = False      # PyPhenom's exclusive access held
        self.survey_id = self.req.get("survey")          # a request inside an approved survey (phase 5)
        self._stub = None                                # the stub the stage is on, inside a survey
        self._move_limit_um = None                       # inside a survey: the stub's usable radius

    # ---- state -------------------------------------------------------------------------------------------------
    def state(self, **kw):
        lock = getattr(self, "_state_lock", None)
        now = time.monotonic()
        if lock is not None:
            with lock:
                self._state.update(kw, request=self.id, updated=time.strftime("%Y-%m-%d %H:%M:%S"),
                                   elapsed_s=round(now - self._started_mono, 1))
                cur = dict(self._state)
                progress_only = bool(kw) and set(kw) <= {"point", "points", "tile_spectra"}
                pt, pts = cur.get("point"), cur.get("points")
                ts = kw.get("tile_spectra")
                high_rate = ("tile_spectra" in kw) or (isinstance(pts, int) and pts >= 8)
                boundary = (
                    not progress_only
                    or not high_rate
                    or pt in (None, 1, pts)
                    or (isinstance(ts, (list, tuple)) and len(ts) == 2 and ts[0] in (1, ts[1]))
                )
                if not boundary and (now - self._state_flushed_at) < 0.5:
                    return cur
                self._state_flushed_at = now
                # written under the lock (2026.12.22.8): two threads (the run and the watchdog's STOP) could
                # otherwise write their snapshots in reverse order and leave the older one on disk
                self._write_state(cur)
            return cur
        cur = store.read_json(self.folder / "state.json")
        cur.update(kw, request=self.id, updated=time.strftime("%Y-%m-%d %H:%M:%S"),
                   elapsed_s=round(now - self._started_mono, 1))
        self._write_state(cur)
        return cur

    def _write_state(self, cur: dict):
        store.write_json(self.folder / "state.json", cur)
        try:
            store.write_json(panel_dir() / "status.json", {**cur, "folder": str(self.folder)})
        except OSError:
            pass

    def log(self, msg: str):
        print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)

    def check(self):
        if self.stop.is_set():
            raise Stop(self.stop_reason or "stopped")

    # ---- the watchdog ------------------------------------------------------------------------------------------
    def _planned(self, name: str):
        """How many images or points the study would have taken (None when it is not counted that way)."""
        s = self.studies.get(name) or {}
        k = s.get("kind")
        try:
            if k == "series":
                return int((s.get("series") or {}).get("count") or 0) or None
            if k == "montage":
                t = (s.get("montage") or {}).get("tiles")
                return int(t[0]) * int(t[1]) if t else None
            if k in ("image", "eds_point"):
                return len(s.get("points") or []) or (len((s.get("eds") or {}).get("spots") or []) or 1)
            if k == "eds_grid":
                g = (s.get("eds_grid") or {}).get("grid")
                return int(g[0]) * int(g[1]) if g else None
        except (TypeError, ValueError, IndexError):
            return None
        return None

    def _saved_since(self, t0: float) -> list:
        """The image and data files this request wrote since t0 (a stopped study's focus check, its first frames);
        not the files of the studies before it (2026.12.10.18: a second's slack listed the study before's image)."""
        out, earlier = [], set()
        for r in (self.results.get("studies") or {}).values():
            for v in (r.get("files") or {}).values() if isinstance(r, dict) else ():
                if isinstance(v, str):
                    earlier.add(v)
                    earlier.add(Path(v).with_suffix(".tiff").name)
        try:
            for f in sorted(self.folder.iterdir()):
                if f.is_file() and f.suffix.lower() in (".png", ".tiff", ".tif", ".msa") and f.name not in earlier \
                        and f.stat().st_mtime >= t0 - 1:
                    out.append(f.name)
        except OSError:
            pass
        return out

    def _stop_requested(self) -> str | None:
        from lab_translator import requests as R
        d = R.cancelled(self.folder)                    # cancel.json: labt's record of a STOP (phnt 2026.12.10.4)
        if d:
            return f"STOP ({d.get('by', 'cancel')})"
        if (self.folder / "stop").exists():             # a STOP written by phnt before 2026.12.10.4
            d = store.read_json(self.folder / "stop")
            return f"STOP ({d.get('by', 'cancel')})"
        from . import lifecycle
        if lifecycle.exit_requested(self.started):
            return "STOP (the setup is updating phnt)"
        p = panel_dir() / "stop"
        d = store.read_json(p) if p.exists() else {}
        if d and d.get("request") in (self.id, "*") and float(d.get("time", 0)) >= self.started - 1:
            return f"STOP ({d.get('by', 'panel')})"
        return None

    def trip(self, reason: str):
        tlock = getattr(self, "_trip_lock", None)
        if tlock is not None:
            tlock.acquire()
        try:
            if self.stop.is_set():
                return
            self.stop_reason = reason
            self.stop.set()
        finally:
            if tlock is not None:
                tlock.release()
        self.log(f"watchdog: {reason}")
        during = "a stage move" if self._moving else "an autofocus" if self._focusing else \
            "an EDS spectrum (it ends by itself: up to its live time)" if self._counting else None
        if during:
            self.results["stopped_during"] = during
        # when and where STOP took effect, and how long after it was sent (L6: not known otherwise)
        stop = {"at": time.strftime("%H:%M:%S"), "during": during or "between steps"}
        try:
            slock = getattr(self, "_state_lock", None)
            if slock is not None:
                with slock:
                    cur = dict(self._state)
            else:
                cur = store.read_json(self.folder / "state.json")
            if cur.get("point"):
                stop["point"] = cur.get("point")
            sent = (store.read_json(self.folder / "cancel.json") or store.read_json(self.folder / "stop")).get("time")
            if sent:
                stop["after_sent_s"] = round(time.time() - float(sent), 2)
        except Exception:  # noqa: BLE001 - a record only
            pass
        self.results["stop"] = stop
        for what, on, fn in (("abort", True, lambda: self.a.abort()),
                             ("stage stop", self._moving, lambda: self.a.stage_stop()),
                             ("autofocus abort", self._focusing, lambda: self.a.autofocus_abort())):
            if not on or self.a is None:
                continue
            try:
                fn()
                if what != "abort":
                    self.log(f"{what}: called during {during}")
                    self.results.setdefault("stop_calls", {})[what] = "returned"
            except Exception as e:  # noqa: BLE001
                self.log(f"{what}: {type(e).__name__}: {e}")
                if what != "abort":
                    self.results.setdefault("stop_calls", {})[what] = f"{type(e).__name__}: {e}"

    def _watch(self, every_s: float = 0.5):
        w = None
        try:
            w = adapter.get()
        except Exception as e:  # noqa: BLE001
            self._watch_info["last_error"] = f"no second connection ({e}): STOP files only"
        while not self._watch_done.is_set():
            if self._restoring:
                if w is not None:
                    try:
                        self._beam_tick(w.operational_mode())
                        self._watch_info["reads"] += 1
                    except Exception:  # noqa: BLE001
                        pass
                self._watch_done.wait(every_s)
                continue
            files_thr = getattr(self, "_files_thread", None)
            why = None if (files_thr is not None and files_thr.is_alive()) else self._stop_requested()
            if why:
                self.trip(why)
            elif w is not None:
                try:
                    gen0, allowed = self._allowed_gen, self.allowed_modes
                    q = w.quick(adapter.QUIET_WHILE_RUNNING)
                    self._watch_info["reads"] += 1
                    self._beam_tick(q.get("operational_mode"))
                    if q.get("door") == "Open":
                        self.trip("the sample door opened")
                    elif q.get("instrument_mode") not in (None, "Operational"):
                        self.trip(f"the instrument left Operational ({q.get('instrument_mode')})")
                    else:
                        why_mode = self._judge_mode(q.get("operational_mode"), gen0, allowed)
                        if why_mode:
                            self.trip(why_mode)
                    if q.get("read_errors"):
                        self._watch_info["read_errors"] += 1
                        self._watch_info["last_error"] = q["read_errors"]
                except Exception as e:  # noqa: BLE001
                    self._watch_info["read_errors"] += 1
                    self._watch_info["last_error"] = f"{type(e).__name__}: {e}"
            self._watch_done.wait(every_s)

    def _beam_tick(self, om, now: float | None = None):
        """Adds the time since the last read to beam_on_s when both reads found the sample under the SEM."""
        now = time.monotonic() if now is None else now
        if om in SEM_MODES:
            if self._sem_since is not None:
                self.beam_on_s += now - self._sem_since
            self._sem_since = now
        elif om is not None:
            self._sem_since = None

    def _watch_files(self, every_s: float = 0.25):
        """The STOP files alone, on a thread of their own: the instrument reads (a second PyPhenom connection) can
        take long, and the STOP files were looked at only between them (L6 at the XL, 2026-12-02: STOP sent during
        the third spectrum, the fourth was taken)."""
        while not self._watch_done.is_set():
            why = None if self._restoring else self._stop_requested()
            if why:
                self.trip(why)
            self._watch_done.wait(every_s)

    def watch_start(self):
        self._watch_done = threading.Event()
        self._watch_thread = threading.Thread(target=self._watch, name="watchdog", daemon=True)
        self._watch_thread.start()
        self._files_thread = threading.Thread(target=self._watch_files, name="stop-files", daemon=True)
        self._files_thread.start()

    def watch_end(self):
        if self._watch_thread:
            self._watch_done.set()
            self._watch_thread.join(timeout=10)
            if getattr(self, "_files_thread", None):
                self._files_thread.join(timeout=2)

    # ---- confirmation ------------------------------------------------------------------------------------------
    def _offsets(self, s: dict) -> list:
        origin = None
        if s.get("kind") == "move" and (s.get("move") or {}).get("image"):
            # from the start: under the SEM the stage as read; elsewhere its last position under the SEM (the
            # NavCam's reading is a fixed position: at the XL, 2026-12-07, the question said "up to 55.7 mm" for
            # moves up to ~62 mm from the start)
            try:
                if self.a.operational_mode() not in SEM_MODES:
                    mem = sem_stage(self._holder_id())
                    origin = (mem["x_m"], mem["y_m"]) if mem else None
                if origin is None:
                    st = self.a.stage()
                    origin = (st["x_m"], st["y_m"])
            except Exception:  # noqa: BLE001
                origin = None
        return study_offsets(s, self.prof, origin)

    @staticmethod
    def _device(s: dict) -> str | None:
        """The imaging device a study needs: Sem, NavCam, or None (the overview, a move)."""
        if s["kind"] in ("image", "focus", "montage", "series", "calibration", "particles", "eds_point", "eds_grid"):
            return "Sem"
        if s["kind"] == "navcam" and not (s.get("navcam") or {}).get("overview"):
            return "NavCam"
        if s["kind"] == "select":
            return (s.get("select") or {}).get("device")
        return None

    def _describe(self, n: str, s: dict) -> str:
        setup, k = s.get("setup") or {}, s["kind"]
        f = s.get("focus") or {}
        focus = {"auto": "autofocus", "fine": "fine autofocus", "fixed_wd": f"WD {f.get('wd_mm', setup.get('wd_mm'))} mm",
                 "curve": f"a focus curve over ±{f.get('range_mm', 0.3)} mm of WD", "none": None}.get(f.get("mode", "auto"))
        if k == "wake":
            what = ("wake the Phenom from Standby (Activate): a few minutes, the chamber pumping down, before it can "
                    "image (the NavCam at once; the SEM once it is online: phnt waits for it)")
        elif k == "standby":
            what = "put the Phenom into Standby (beam off, sample parked; left in Standby at the end)"
        elif k == "select":
            d = (s.get("select") or {}).get("device")
            what = f"the sample under the {'SEM' if d == 'Sem' else 'NavCam'}, left there at the end (no image)"
        elif k == "navcam":
            what = "the Phenom's NavCam overview" if (s.get("navcam") or {}).get("overview") else "a NavCam image"
        elif k == "move":
            m = s.get("move") or {}
            what = ("the stage back to the start" if m.get("to_home") else
                    f"the stage to the point ({m['at'][0]:.3f}, {m['at'][1]:.3f}) of image {m['image']}"
                    + _image_point_mm(m) if m.get("image") else
                    f"the stage to ({m.get('x_um', 0)}, {m.get('y_um', 0)}) µm from the start"
                    + (", which becomes the new start" if m.get("stay") else ""))
            if m.get("mode") in ("auto", "raw"):
                what += (f" ({m['mode']}: not backlash-corrected, so less accurate, and the next backlash-corrected "
                         "move too)")
        elif k == "focus":
            what = focus or "no focus change"
        elif k == "montage":
            from . import plan
            nx, ny, ext = plan.montage_grid(s, self.prof)
            what = (f"a montage of {nx} x {ny} tiles over {ext[0] / 1000:.2f} x {ext[1] / 1000:.2f} mm centred on the "
                    "start, stitched")
            if (s.get("montage") or {}).get("eds_grid"):
                gx, gy = (s.get("montage") or {})["eds_grid"]
                what += (f", a {gx} x {gy} grid of EDS spot spectra on each tile after its image "
                         f"({(s.get('eds') or {}).get('live_s', 2):g} s live each, {nx * ny * gx * gy} in all: "
                         "element maps)")
            if (s.get("montage") or {}).get("relief") == "topography":
                what += ", each tile also with the BSD's NorthSouth and EastWest images (for its 3D relief)"
            if "focus" in s and focus:
                what += f", {focus}" + (f" every {f['every_n']} tiles" if f.get("every_n") else " at the first tile")
        elif k == "series":
            sr = s.get("series") or {}
            what = (f"{sr.get('count', 1)} SEM images at the current spot"
                    + (f", one every {sr['interval_s']:g} s" if sr.get("interval_s") else ", back to back")
                    + " (drift and brightness measured)")
        elif k == "calibration":
            c = s.get("calibration") or {}
            what = {"grid": f"a grid calibration (pitch {c.get('pitch_um')} µm: pixel size, rotation, stage axes)",
                    "stage_repeatability": f"a stage repeatability test ({c.get('repeats', 5)} moves of "
                                           f"{c.get('distance_um', 1000):g} µm there and back)",
                    "eds_energy": f"an EDS energy calibration on {', '.join(c.get('elements') or [])} "
                                  f"({(s.get('eds') or {}).get('repeats', 3)} x "
                                  f"{(s.get('eds') or {}).get('live_s', 10):g} s over the field; kept for this kV)",
                    "light_elements": f"an EDS light-element calibration on {c.get('reference')} "
                                      f"({(s.get('eds') or {}).get('repeats', 3)} x "
                                      f"{(s.get('eds') or {}).get('live_s', 10):g} s over the field; N and O against "
                                      "C, kept for this kV)",
                    "navcam_offset": f"the NavCam overview mapped to the stage from {len(c.get('sockets') or {})} "
                                     "sockets picked on it (nothing moves; kept for this holder type)"}.get(
                c.get("target"), f"calibration {c.get('target')}")
        elif k == "particles":
            what = "particles in an SEM image at the current spot (sizes, shapes, positions)"
            if s.get("eds") is not None:
                e = s.get("eds") or {}
                raster = (e.get("beam") or ("raster" if (s.get("sample") or {}).get("insulating") else "spot")) \
                    == "raster"
                how = (f"a square of up to {float(e.get('raster_um', 10.0)):g} µm, no wider than half the particle, "
                       "scanned on each" if raster else "the beam parked on each")
                what += (f", then an EDS spectrum of {e.get('live_s', 2):g} s on each of up to "
                         f"{e.get('max_spots', 50)} ({how}; those outside the scan frame brought to it by the stage "
                         "and back)")
        elif k == "eds_point":
            e = s.get("eds") or {}
            sp = e.get("spots") or []
            rep = f"{e.get('repeats', 1)} x {e.get('live_s', 2):g} s live" if e.get("repeats", 1) > 1 else \
                f"{e.get('live_s', 2):g} s live"
            raster = (e.get("beam") or ("raster" if (s.get("sample") or {}).get("insulating") else "spot")) == "raster"
            how = (f"a {float(e.get('raster_um', 10.0)):g} µm square scanned round each spot" if raster else
                   "the beam parked on each spot")
            what = (f"an SEM image, then EDS spectra at {len(sp)} spot(s) in it ({rep} each; {how})"
                    if sp else f"an SEM image, then an EDS spectrum over the field ({rep})")
        elif k == "eds_grid":
            e, g = s.get("eds") or {}, s.get("eds_grid") or {}
            nx, ny = g.get("grid", [8, 8])
            what = (f"an SEM image, then a {nx} x {ny} grid of EDS spot spectra over the field "
                    f"({e.get('live_s', 2):g} s live each: element maps)"
                    # the two images more said too (2026-12-04, O3: the question left them out)
                    + (", then the BSD's EastWest and NorthSouth images (its 3D relief)"
                       if g.get("relief") == "topography" else ""))
        else:
            pts = s.get("points") or []
            what = (f"{len(pts)} SEM image(s) at stage points up to "
                    f"{max(math.hypot(*p) for p in pts) / 1000:.2f} mm from the start" if pts else
                    "an SEM image at the current spot")
            if "focus" in s and focus:
                what += f", {focus}" + (f" every {f['every_n']} points" if f.get("every_n") else "")
        at = (s.get("eds") or {}).get("at_um")
        if at and k in ("eds_point", "eds_grid", "calibration", "particles"):
            # 2026-12-07: eds.at_um moves were left out of the question (only the farthest distance was said)
            what = f"the stage to ({float(at[0]):.0f}, {float(at[1]):.0f}) µm from the start, then " + what
        els = (s.get("eds") or {}).get("elements")
        if els and k != "calibration" and (k in ("eds_point", "eds_grid") or s.get("eds") is not None):
            # 2026-12-07: the elements given (Mo with S) were not in the question
            what += f"; the spectra fitted for {', '.join(els)} (given)"
        extra = ", ".join(f"{a} {b}" for a, b in setup.items())
        return f"{n}: {what}" + (f" ({extra})" if extra else "")

    def _start_said(self, names, here) -> str | None:
        """The start and the new start in stage mm, for the question (2026-12-07: a move planned from the NavCam's
        fixed (0, 0) reading went 28 mm off the slide; the question gave only the distance, so nobody could see it).
        Under the SEM the stage as read; under the NavCam its last position under the SEM (sem_stage), said as such."""
        if self.survey_id or self.a is None:
            return None
        try:
            if here == "Sem":
                st = self.a.stage()
                start, src = (st["x_m"], st["y_m"]), "where the stage is"
            else:
                mem = sem_stage(self._holder_id())
                if not mem:
                    return ("the start is where the stage was last under the SEM: phnt has no record of it (under the "
                            "NavCam the stage reads a fixed position); check it in the Phenom UI")
                start = (mem["x_m"], mem["y_m"])
                self._start_from_record = start        # checked against the stage once under the SEM (need_device)
                src = ("the stage's last position under the SEM (phnt's record of "
                       f"{time.strftime('%H:%M', time.localtime(mem.get('time') or 0))}; unless moved since in the "
                       "Phenom UI)")
        except Exception:  # noqa: BLE001 - the question goes without it
            return None
        pos = list(start)
        moved = False
        for n in names:
            mv = self.studies[n].get("move") or {}
            if self.studies[n].get("kind") != "move" or mv.get("image"):
                continue
            if mv.get("to_home"):
                tgt = list(start)
            else:
                tgt = [pos[0] + float(mv.get("x_um", 0.0)) * 1e-6, pos[1] + float(mv.get("y_um", 0.0)) * 1e-6]
            if mv.get("stay"):
                pos, moved = tgt, True
        out = f"the start is {src}: ({start[0] * 1e3:.3f}, {start[1] * 1e3:.3f}) mm"
        if moved:
            out += f"; the new start ({pos[0] * 1e3:.3f}, {pos[1] * 1e3:.3f}) mm"
        return out

    def question(self, names) -> str:
        parts = [self._describe(n, self.studies[n]) for n in names]
        far = max((math.hypot(*p) for n in names for p in self._offsets(self.studies[n])), default=0.0)
        stays = any((self.studies[n].get("move") or {}).get("stay") for n in names)
        ends_standby = any(self.studies[n].get("kind") == "standby" for n in names)
        try:
            om = self.a.operational_mode() if self.a is not None else None
        except Exception:  # noqa: BLE001
            om = None
        here = "Sem" if om in SEM_MODES else "NavCam" if om in NAVCAM_MODES else None
        unplaced = om == "Unavailable" and self.a is not None and self._unplaced()
        if unplaced:
            here = "NavCam"                   # where settle puts it first
        need = sorted({d for n in names for d in [self._device(self.studies[n])] if d and d != here})
        tail = []
        if unplaced:
            tail.append("The Phenom shows neither the SEM nor the NavCam: phnt first puts the sample under the NavCam "
                        "(as the UI's switcher does)")
        if far > 0:
            dist = f"{far:.0f} µm" if far < 1000 else f"{far / 1000:.2f} mm"      # K3: 45 µm read "0.04 mm"
            stage_end = ("and is parked in Standby at the end" if ends_standby else
                         "and ends at the new start" if stays else "and comes back at the end")
            tail.append(("the" if tail else "The") + f" stage moves up to {dist} from where it is now (backlash-corrected) {stage_end}")
            where = self._start_said(names, here)
            if where:
                tail.append(where)
        else:
            tail.append("the stage does not move" if tail else "The stage does not move")
        if need:
            names_ = " and ".join("the SEM" if d == "Sem" else "the NavCam" for d in need)
            left = [(self.studies[n].get("select") or {}).get("device") for n in names
                    if self.studies[n].get("kind") == "select"]
            dev_end = ("" if ends_standby else
                       f" and left under the {'SEM' if left[-1] == 'Sem' else 'NavCam'} at the end" if left else
                       " and back at the end" if here else "")
            tail.append(f"the sample is moved under {names_}{dev_end}")
            if "Sem" in need and profile.cap(self.prof, "direct_wd"):
                mem = store.read(self.MEMORY).get(self._holder_id()) or {}
                known = mem.get("wd_m")
                # a WD found at a request's start may not have been a focus (2026-12-09: 17.70 mm named 'last in
                # focus' for the empty holder, its face in focus at 9.23 mm): said as what it is
                seen = ("the WD the Phenom was at when an earlier request started: checked on the first image, "
                        "a focus search if it is blurred") if "as found" in str(mem.get("how")) else \
                    "last in focus on this holder"
                tail.append(f"under the SEM the WD is set to {known * 1e3:.2f} mm ({seen})"
                            if known else "under the SEM phnt searches for focus (small fast images, ~40 s)")
                from . import plan
                narrow = [n for n in names if "focus" not in self.studies[n] and
                          self.studies[n].get("kind") in self.PREPARED and
                          plan.hfw_um(self.studies[n].get("acquire") or {}, self.prof) < self.COARSE_WD_UM]
                if narrow:
                    tail.append("then the Phenom's autofocus for " + ", ".join(narrow) +
                                f" (a field under {self.COARSE_WD_UM:.0f} µm)")
        seds = [n for n in names if ((self.studies[n].get("setup") or {}).get("detector") == "Sed"
                                     or self.sed_share(self.studies[n]) > 0)]
        mixes = [n for n in names if (self.studies[n].get("setup") or {}).get("detector") == "Mix"]
        if mixes:
            tail.append("for " + ", ".join(mixes) + " phnt sets the detector mix itself (" +
                        "; ".join((lambda t: f"the topo dial at {t[0]:g}°, strength {t[1]:g}" if t else
                                   f"BSD {100 * (1 - self.sed_share(self.studies[n])):.0f} %, SED "
                                   f"{100 * self.sed_share(self.studies[n]):.0f} %")(
                                      (self.studies[n].get("setup") or {}).get("topo")) for n in mixes) +
                        ") and puts the one found back at the end")
        if seds:
            try:
                on = (self.a.sed() or {}).get("state") == "Enabled"
            except Exception:  # noqa: BLE001
                on = False
            if not on:
                tail.append("the SED is switched on for " + ", ".join(seds) + " and off again at the end")
        crs = [c for c in dict.fromkeys((self.studies[n].get("setup") or {}).get("charge_reduction") for n in names)
               if c]
        if crs:
            try:
                cr_now = (self.a.charge_reduction() or {}).get("target")
            except Exception:  # noqa: BLE001
                cr_now = None
            to = [c for c in crs if c != cr_now]
            if to:
                said = " then ".join("high vacuum (charge reduction Off)" if c == "Off" else f"charge reduction {c}"
                                     for c in to)
                tail.append(f"the vacuum is switched to {said} (up to {self.CR_SETTLE_S / 60:.0f} min to settle"
                            + ("; the chamber's air adds some N and O to EDS spectra"
                               if any(c != "Off" for c in to) else "")
                            + (f") and back to {'high vacuum' if cr_now == 'Off' else 'charge reduction ' + cr_now} "
                               "at the end" if cr_now else ")"))
        # the automatic contrast is not said when the studies turn it off (2026-12-03: said with auto_contrast false)
        auto = [n for n in names if (self.studies[n].get("setup") or {}).get("auto_contrast") is not False]
        # a select that leaves the sample under the other device keeps that device's WD, field and contrast
        lefts = [(self.studies[n].get("select") or {}).get("device") for n in names
                 if self.studies[n].get("kind") == "select"]
        other = bool(lefts) and lefts[-1] != here
        if ((need and "Sem" in need) or seds) and auto:
            tail.append("contrast and brightness are set automatically there"
                        + ("" if (other or ends_standby) else " and put back at the end"))
        if not profile.cap(self.prof, "exclusive_lock"):
            tail.append("Phenom UI is not locked during the run (avoid touching it at the PC)")
        end = "the instrument is left in Standby at the end" if ends_standby else \
            ("kV and spot are put back at the end; the field width and WD stay as set under the "
             + ("SEM" if lefts[-1] == "Sem" else "NavCam")) if other else \
            ("kV, spot and field width are put back at the end" if not profile.cap(self.prof, "direct_wd") else
             "kV, spot, field width and WD are put back at the end")
        return (f"phnt request {self.id} on the {profile.instrument_name(self.prof)}: " + "; ".join(parts) + ". "
                + "; ".join(tail) + f"; {end}. Go ahead?")

    def confirm(self, names, q: str | None = None, where: str | None = None):
        """The operator's go-ahead, through labt's goahead (phnt 2026.12.10.4; white paper 11.4): the question in
        question.json with its id (and in state.json, for status and the panels), the answer in answer.json naming
        that id, so a click on a question that changed a moment before never answers the next one. STOP, the
        installer's exit or the time limit end the wait."""
        from lab_translator import goahead
        q = q or self.question(study_order({n: None for n in names}))
        where = where or ("in the chat" + (" or in the panel on the PC" if panel_alive() else ""))
        self.log(f"asking ({where}): {q}")

        def shown(f):
            qid = (goahead.pending(f) or {}).get("id")
            self.state(state="awaiting_confirmation", question=q, question_id=qid, answer_where=where)

        a = goahead.ask(self.folder, q, confirm_timeout_s(), show=shown,
                        stopped=lambda f: self._stop_requested() is not None)
        self.state(question=None, question_id=None, answer_where=None)
        said = a.get("answer")
        if said == "stopped":
            raise Stop(f"{self._stop_requested() or 'STOP'} while waiting for the confirmation")
        if said not in ("yes", "no"):
            raise Stop(f"no answer within {confirm_timeout_s():.0f} s")
        self.results.setdefault("confirmations", []).append({"studies": names, "answer": said,
                                                             "by": a.get("answered_in"), "question": a.get("id")})
        if said != "yes":
            raise Stop(f"the operator answered No ({a.get('answered_in')})")

    # ---- phase 5: surveys ----------------------------------------------------------------------------------------
    def approve_survey(self) -> str:
        """The survey's one question: what is found is read (to put back at its end), the operator answers; a Yes
        makes it the active survey. Nothing on the instrument changes."""
        from . import survey
        sv, sid = self.req["survey_new"], self.id
        est = survey.estimate(sv, self.prof)
        self.found = self.a.as_found()
        try:
            self.found["charge_reduction"] = (self.a.charge_reduction() or {}).get("target")
        except Exception:  # noqa: BLE001
            pass
        self.results["as_found"] = self.found
        try:
            self.confirm(list(sv.get("stubs") or {}), survey.question(sid, sv, self.prof, est))
        except Stop as e:
            self.results["stopped"] = str(e)
            return "not_confirmed" if "answered No" in str(e) or "no answer" in str(e) else "stopped"
        by = (self.results.get("confirmations") or [{}])[-1].get("by")
        store.write_json(survey.active_path(), {
            "id": sid, "state": "approved", "approved": time.strftime("%Y-%m-%d %H:%M:%S"), "by": by,
            "user": self.req.get("user"),
            "survey": sv, "estimate": est, "as_found": {k: v for k, v in self.found.items() if k != "raw"},
            "folder": str(self.folder), "used_s": 0.0, "stubs": {}, "requests": []})
        self.results["survey"] = {"id": sid, "approved": True, "estimate_min": est["minutes"]}
        return "done"

    def end_survey(self) -> str:
        """The survey's end: what was found at its start put back (stage if it was under the SEM, kV, spot, WD,
        charge reduction), the survey closed."""
        from . import survey
        act = survey.active()
        if not act or act.get("id") != self.req["survey_end"]:
            self.results["error"] = f"no active survey {self.req['survey_end']}"
            return "failed"
        if exclusive_wanted():
            self.a.exclusive_get(f"phnt: {self.id}")
            self._exclusive = True
        f = act.get("as_found") or {}
        self.found = f
        done, errors = {}, {}
        if f.get("device") == "Sem" and f.get("stage_m"):
            try:
                st = self.a.move_to(*f["stage_m"])
                done["stage_m"] = [st["x_m"], st["y_m"]]
            except Exception as e:  # noqa: BLE001
                errors["stage"] = f"{type(e).__name__}: {e}"
        restore_items = [("kv", self.a.set_kv), ("spot", self.a.set_spot)]
        if profile.cap(self.prof, "direct_wd"):
            restore_items.append(("wd_m", self.a.set_wd))
        for key, fn in restore_items:
            if f.get(key) is not None:
                try:
                    done[key] = fn(f[key])
                except Exception as e:  # noqa: BLE001
                    errors[key] = f"{type(e).__name__}: {e}"
        if f.get("charge_reduction"):
            try:
                cr = self.a.charge_reduction() or {}
                if cr.get("target") != f["charge_reduction"]:
                    done["charge_reduction"] = self.a.set_charge_reduction(f["charge_reduction"]).get("target")
            except Exception as e:  # noqa: BLE001
                errors["charge_reduction"] = f"{type(e).__name__}: {e}"
        if self._exclusive:
            self.a.exclusive_release()
            self._exclusive = False
        act["state"] = "ended" if act.get("state") == "approved" else act.get("state")
        act["ended"] = act.get("ended") or time.strftime("%Y-%m-%d %H:%M:%S")
        act["restored"] = done
        if errors:
            act["restore_errors"] = errors
        try:
            try:
                act["report"] = survey.write_report(act)          # the report material (2026-12-04)
            except Exception as e:  # noqa: BLE001
                self.log(f"report: {e}")
            store.write_json(Path(act["folder"]) / "survey_summary.json", act)
        except Exception as e:  # noqa: BLE001
            self.log(f"summary: {e}")
        survey.active_path().unlink()
        self.results.update({"survey": act["id"], "restored": done, **({"restore_errors": errors} if errors else {})})
        return "done"

    ARRIVAL_FIELDS_UM = (300.0, 100.0)   # the arrival's autofocus fields after the stub's overview field
    # (snr, sharpness) of the 512 px check image. 2026-12-03 previews at the XL (scored at 512 px): blurred salt
    # crystals 0.16-0.30, sharp ones 0.52, paper 0.81-0.93, the Si comb 1.5, W powder 2.1-2.7
    ARRIVAL_GOOD = (10.0, 0.45)          # ends the tries at once
    ARRIVAL_MIN = (10.0, 0.35)           # the best try below this: still noise or blur, a warning
    FLAT_CONTRAST = 0.02                 # a check image this flat: no signal (black), contrast/brightness first

    def _arrival_focus(self, first_um: float | None = None, detector: str = "All") -> dict:
        """The Phenom's autofocus at the stub's overview field (if it has one), then 300 and 100 µm, each followed by
        a check image (512 px, 8 frames) scored like a contact-sheet tile; it stops at a clearly sharp one
        (ARRIVAL_GOOD), else keeps the WD of the sharpest. A flat check image (no signal: black) gets the Phenom's
        auto contrast and is taken again. 2026-12-03: the paper at 5.3 kV came out as noise, then black (contrast
        set for 10 kV); on tall salt crystals the autofocus at 300 µm left the WD 1.1 mm off with sharpness 0.17,
        where one at 850 µm was right."""
        from . import analysis
        out, tries = {}, []
        start_wd = self.a.wd()["wd_m"]          # where the WD search left it
        false_end = self.prof["ranges"].get("autofocus_false_end_mm")
        rng = self.a.hfw().get("range_m") or [0.0, 300e-6]
        self.changed.add("hfw_m")
        fields = []
        for f_um in ((first_um,) if first_um else ()) + self.ARRIVAL_FIELDS_UM:
            f_um = min(float(f_um), rng[1] * 1e6)
            if all(abs(f_um - g) > 1.0 for g in fields):
                fields.append(f_um)

        def check():
            img = self.a.acquire_sem({"size_px": [512, 512], "frames": 8, "detector": detector}).get("array")
            return analysis.tile_metrics(img) if img is not None else {}

        def ok(m, bar):
            return m.get("snr", 0) >= bar[0] and m.get("sharpness", 0) >= bar[1]

        for f_um in fields:
            t = {"field_um": round(f_um, 1)}
            try:
                self.hfw_safe(f_um * 1e-6)
                t["wd_mm"] = round(self.a.autofocus("Auto") * 1e3, 4)
            except Exception as e:  # noqa: BLE001 - the check says whether it matters
                t["autofocus"] = f"{type(e).__name__}: {e}"
            try:
                m = check()
                if m and m.get("contrast", 1.0) < self.FLAT_CONTRAST:
                    self.changed.add("cb")
                    t["auto_contrast"] = {k: round(v, 4) for k, v in (self.a.auto_contrast() or {}).items()}
                    try:
                        t["wd_mm"] = round(self.a.autofocus("Auto") * 1e3, 4)
                    except Exception as e:  # noqa: BLE001
                        t["autofocus"] = f"{type(e).__name__}: {e}"
                    m = check()
            except Exception as e:  # noqa: BLE001
                m = {"error": f"{type(e).__name__}: {e}"}
            t["check"] = m
            # the Phenom's false end is never a stub's height, whatever its check says (2026-12-04, M10a: the
            # arrival on h ended at 3.3 mm three times and left the WD there; .12 undid it only in focus studies)
            if false_end and "wd_mm" in t and abs(t["wd_mm"] - float(false_end)) < 0.05:
                t["false_end"] = True
            tries.append(t)
            if ok(m, self.ARRIVAL_GOOD) and not t.get("false_end"):
                break
        out["autofocus"] = tries
        usable = [t for t in tries if "wd_mm" in t and not t.get("false_end") and ok(t["check"], self.ARRIVAL_MIN)]
        best = max(usable, key=lambda t: t["check"].get("sharpness", 0)) if usable else None
        if best and best is not tries[-1]:
            self.changed.add("wd_m")
            self.a.set_wd(best["wd_mm"] / 1000.0)
            out["kept"] = {"field_um": best["field_um"], "wd_mm": best["wd_mm"]}
        if not best and false_end and abs(self.a.wd()["wd_m"] * 1e3 - float(false_end)) < 0.05:
            self.changed.add("wd_m")
            self.a.set_wd(start_wd)
            out["false_end_undone"] = {"wd_mm": round(start_wd * 1e3, 4), "note": "back to the WD search's"}
        if not best:
            last = tries[-1].get("check") or {} if tries else {}
            at = ", ".join(f"{t_['field_um']:g}" for t_ in tries)
            out["warning"] = (f"after autofocus at {at} µm the image is "
                              f"still mostly noise, black or blur (snr {last.get('snr')}, sharpness "
                              f"{last.get('sharpness')}, contrast {last.get('contrast')}): its WD is not kept for the "
                              "stub; use more frames (8-16), setup.auto_contrast and a focus on each study")
            self.results.setdefault("warnings", []).append(f"stub {self._stub}: {out['warning']}")
        return out

    def arrive(self, code: str, s: dict) -> dict:
        """The stage onto a stub of the survey: its socket's centre becomes home (offsets count from it, moves stay
        in its disc), its charge reduction set (and the vacuum waited for), the sample under the SEM, the WD found
        for it (the one seen before on it, or a focus search: each stub sits at its own height on a manual-height
        holder)."""
        from . import survey
        act = survey.active()
        sv = act["survey"]
        x_m, y_m, r_um = survey.socket_centre(self.prof, sv, code)
        out = {"socket_mm": [round(x_m * 1e3, 4), round(y_m * 1e3, 4)]}
        self.home, self._move_limit_um, self._stub = [x_m, y_m], r_um, code
        self.results["home_m"] = list(self.home)
        cr = ((sv["stubs"][code].get("setup") or {}).get("charge_reduction"))
        if cr:
            now = (self.a.charge_reduction() or {}).get("target")
            if now != cr:
                self.changed.add("charge_reduction")
                self.a.set_charge_reduction(cr)
                out["charge_reduction"] = cr
                out["vacuum"] = self.wait_vacuum(timeout_s=240.0)
        self.need_device("Sem")
        out["move"] = self.goto(0.0, 0.0)
        # the stub's kV and spot before its focus, and the contrast for them (2026-12-03: the paper at 5.3 kV came
        # out black with the contrast set for the salt at 10 kV, and its focus search went to 19 mm on it)
        st_setup = sv["stubs"][code].get("setup") or {}
        det = st_setup.get("detector") or "All"
        got = self.setup({"setup": {k: v for k, v in (s.get("setup") or st_setup).items() if k in ("kv", "spot")}})
        if got:
            out["setup"] = got
        if out.get("charge_reduction"):
            self._view_changed = True
        try:
            self.sed_for(det)
            cb = self.cb_for(det, {"setup": {"auto_contrast": True}} if self._view_changed else {})
            if cb:
                out["auto_contrast"] = cb
        except Exception as e:  # noqa: BLE001 - the arrival check sees what it means
            out["auto_contrast"] = f"{type(e).__name__}: {e}"
        seen = ((act.get("stubs") or {}).get(code) or {}).get("wd_mm")
        if seen:
            self.changed.add("wd_m")
            self.a.set_wd(seen / 1000.0)
            out["wd"] = {"from": "this stub before", "wd_mm": seen}
        else:
            # the first arrival on a stub: always phnt's WD search (2026-12-03, 2026.12.03.2: the salt image at WD
            # 17.9 mm, far out of focus, had a neighbour correlation of 0.86 - blur raises it - so the search was
            # skipped, and the Phenom's autofocus from there stopped at 3.3 mm three times; the stub is at ~6.5 mm)
            out["wd"] = self.focus_search(self.a.wd()["wd_m"])
            self.changed.add("wd_m")
            if out["wd"].get("warning"):
                # no clear focus anywhere from 2 to 20 mm: nothing to focus on at the widest field (the user's
                # request, 2026-12-04: say that the autofocus may not work on a flat or featureless surface)
                out["featureless"] = self.featureless_hint()
                self.results.setdefault("warnings", []).append(f"stub {code}: {out['featureless']}")
            ov = (sv["stubs"][code].get("plan") or {}).get("overview_hfw_um")
            out.update(self._arrival_focus(ov, det))
        try:
            wd_mm = round(self.a.wd()["wd_m"] * 1e3, 4)
            out["wd_mm"] = wd_mm
            if not out.get("warning"):          # a WD found on noise or a black image is not kept for the stub
                act = survey.active()
                act.setdefault("stubs", {}).setdefault(code, {"studies": [], "seconds": 0.0})["wd_mm"] = wd_mm
                store.write_json(survey.active_path(), act)
        except Exception as e:  # noqa: BLE001
            self.log(f"stub WD: {e}")
        self.log(f"on stub {code}: {out}")
        return out

    # ---- setup and restore -------------------------------------------------------------------------------------
    def _preset(self, block: str, v):
        if isinstance(v, str):
            pre = self.prof["presets"]["kv" if block == "kv" else "spot"]
            return float(pre[v])
        return float(v)

    CR_SETTLE_S = 240.0     # the vacuum after a charge-reduction switch, at most

    def setup(self, s: dict) -> dict:
        setup, out = s.get("setup") or {}, {}
        if setup.get("charge_reduction"):
            # 2026-12-08, sample 5 (a film that charged on glass, grounded or not): setup.charge_reduction passed the
            # validation and was never applied outside a survey; the operator found no switch in the UI (Advanced)
            want = setup["charge_reduction"]
            now = (self.a.charge_reduction() or {}).get("target")
            if now != want:
                if self.found is not None and "charge_reduction" not in self.found:
                    self.found["charge_reduction"] = now
                self.changed.add("charge_reduction")
                self.state(message=f"the vacuum to charge reduction {want}: waiting for it to settle "
                                   f"(up to {self.CR_SETTLE_S / 60:.0f} min)")
                self.a.set_charge_reduction(want)
                out["vacuum"] = self.wait_vacuum(timeout_s=self.CR_SETTLE_S)
                self._view_changed = True
                self.state(message=None)
            out["charge_reduction"] = want
            self._eds_vacuum = want
        if "kv" in setup:
            want = self._preset("kv", setup["kv"])
            try:
                if abs(float(self.a.high_tension()["kv"]) - want) > 0.05:
                    self._view_changed = True      # 2026-12-03: 10 -> 5.3 kV with the contrast kept: black
                    self._beam_changed_at = time.monotonic()
            except Exception:  # noqa: BLE001
                self._view_changed = True
                self._beam_changed_at = time.monotonic()
            got = self.a.set_kv(want)
            self.changed.add("kv")
            if abs(got - want) > max(0.05, 0.01 * want):
                raise RuntimeError(f"kV read back {got} after setting {want}")
            out["kv"] = got
        if "spot" in setup:
            want = self._preset("spot", setup["spot"])
            try:
                if abs(float(self.a.spot()["value"]) - want) > 0.05:
                    self._view_changed = True
                    self._beam_changed_at = time.monotonic()
            except Exception:  # noqa: BLE001
                self._view_changed = True
                self._beam_changed_at = time.monotonic()
            got = self.a.set_spot(want)
            self.changed.add("spot")
            if abs(got - want) > 0.05:
                raise RuntimeError(f"spot read back {got} after setting {want}")
            out["spot"] = got
        if "wd_mm" in setup:
            got = self.a.set_wd(setup["wd_mm"] / 1000.0)
            self.changed.add("wd_m")
            if abs(got * 1000.0 - setup["wd_mm"]) > 0.005:
                raise RuntimeError(f"WD read back {got * 1000:.3f} mm after setting {setup['wd_mm']} mm")
            out["wd_mm"] = round(got * 1000.0, 4)
        if hasattr(self.a, "set_label"):
            raw_lbl = (s.get("sample") or {}).get("name") or (self._current[0] if self._current else None)
            if raw_lbl:
                try:
                    got_lbl = self.a.set_label(str(raw_lbl))
                    if got_lbl:
                        self.changed.add("label")
                        out["label"] = got_lbl
                except Exception as e:  # noqa: BLE001 - label is best-effort, never fail acquisition
                    self.log(f"label: {type(e).__name__}: {e}")
        return out

    def restore(self):
        if getattr(self, "_entered_standby", False):
            self.results["restored"] = {"standby": True}
            return self.results["restored"]
        if not self.found or not self.changed:
            return {}
        done, errors = {}, {}
        f = self.found
        if "scan" in self.changed and f.get("view"):
            try:
                v = f["view"]
                done["scan"] = self.a.eds_scan(v.get("center") or [0.0, 0.0], v.get("size_px"))
            except Exception as e:  # noqa: BLE001
                errors["scan"] = f"{type(e).__name__}: {e}"
        if self.survey_id and not self.req.get("survey_end"):
            # inside a survey the stage, the stub's settings, its WD and the device stay for the next request; the
            # survey's end puts back what was found at its start (end_survey)
            self.changed -= {"stage", "kv", "spot", "wd_m", "device", "charge_reduction", "cb"}
            # the contrast too: set for the stub's kV (2026-12-03: put back after each request it was the other
            # stub's, and the next image black); the end leaves it as set for the last stub
        if self.leave_device and self.leave_device != f.get("device"):
            # W1 at the XL (2026-12-07, .3): a select left the sample under the SEM, then the WD found under the
            # NavCam (14.1 mm) was put back over the SEM's focus: the WD, field and contrast found belong to the
            # other device, so the ones set under this one stay
            self.changed -= {"wd_m", "hfw_m", "cb"}
            self.results["kept_under"] = self.leave_device
        if "stage" in self.changed and self.home and profile.cap(self.prof, "stage_moves"):
            try:
                st = self.a.move_to(*self.home)
                # home with its image shift (the Phenom UI's last few µm): before 2026.12.05.10 the stage went back
                # to its grid and the view was off by up to 7 µm
                st, sh = self._fine(*self.home, st)
                done["stage_m"] = [st["x_m"], st["y_m"]]
                if sh is not None:
                    done["image_shift_um"] = sh
                self.remember_stage(st["x_m"], st["y_m"], "the request's end")
            except Exception as e:  # noqa: BLE001
                errors["stage"] = f"{type(e).__name__}: {e}"
        back = self.leave_device or f.get("device")      # a select study's device, else the one found
        if "device" in self.changed and back and (
            back == "Sem" or profile.cap(self.prof, "navcam_select") or profile.cap(self.prof, "navcam_capture")
        ):
            try:
                done["device"] = self.switch(back) if not self.stop.is_set() else self._switch_stopped(back)
            except Exception as e:  # noqa: BLE001
                errors["device"] = f"{type(e).__name__}: {e}"
        if "sed" in self.changed and f.get("sed") in ("Disabled", "Disabling") and profile.cap(self.prof, "sed"):
            try:
                done["sed"] = self.a.sed_disable()
            except Exception as e:  # noqa: BLE001
                errors["sed"] = f"{type(e).__name__}: {e}"
        if "mix" in self.changed and f.get("mix") and profile.cap(self.prof, "sed"):
            try:
                done["mix"] = self.a.set_mix_factors(f["mix"])
            except Exception as e:  # noqa: BLE001
                errors["mix"] = f"{type(e).__name__}: {e}"
        if "view_detector" in self.changed and f.get("detector"):
            try:
                done["view_detector"] = self.a.set_view_detector(f["detector"])
            except Exception as e:  # noqa: BLE001
                errors["view_detector"] = f"{type(e).__name__}: {e}"
        if "charge_reduction" in self.changed and f.get("charge_reduction") and profile.cap(self.prof, "charge_reduction"):
            try:
                done["charge_reduction"] = self.a.set_charge_reduction(f["charge_reduction"]).get("target")
            except Exception as e:  # noqa: BLE001
                errors["charge_reduction"] = f"{type(e).__name__}: {e}"
        if "cb" in self.changed and f.get("cb") and profile.cap(self.prof, "direct_cb"):
            try:
                done["contrast_brightness"] = self.a.set_contrast_brightness(f["cb"]["contrast"],
                                                                             f["cb"]["brightness"])
            except Exception as e:  # noqa: BLE001
                errors["contrast_brightness"] = f"{type(e).__name__}: {e}"
        if "acquire_presets" in self.changed and hasattr(self.a, "set_acquire_presets"):
            if f.get("averaging") is not None or f.get("acquire_size_px") is not None:
                try:
                    done["acquire_presets"] = self.a.set_acquire_presets(
                        averaging=f.get("averaging"), size_px=f.get("acquire_size_px")
                    )
                except Exception as e:  # noqa: BLE001
                    errors["acquire_presets"] = f"{type(e).__name__}: {e}"
        if "label" in self.changed and f.get("label") and hasattr(self.a, "set_label"):
            try:
                done["label"] = self.a.set_label(f["label"])
            except Exception as e:  # noqa: BLE001
                errors["label"] = f"{type(e).__name__}: {e}"
        # the WD before the field: the widest field allowed depends on the WD (2026-12-03: the field 1.18 mm refused
        # with the WD still at 3.3 mm, where 0.73 mm was the most)
        # the field through hfw_safe: inside a survey the WD stays the stub's, where the field found may be too wide
        # (2026-12-04, M10a: "SetSEMHFW: (0.000835893) is out of range ... Max: 0.000770138" at WD 4.2 mm)
        restore_items = [("kv", self.a.set_kv), ("spot", self.a.set_spot)]
        if profile.cap(self.prof, "direct_wd"):
            restore_items.append(("wd_m", self.a.set_wd))
        restore_items.append(("hfw_m", self.hfw_safe))
        for key, fn in restore_items:
            if key in self.changed and self.found.get(key) is not None:
                try:
                    done[key] = fn(self.found[key])
                except Exception as e:  # noqa: BLE001
                    errors[key] = f"{type(e).__name__}: {e}"
        self.results["restored"] = done
        if errors:
            self.results["restore_errors"] = errors
        return done

    # ---- the kinds ---------------------------------------------------------------------------------------------
    NOISE_SNR = 6.0     # an image under this snr is noise only (pure noise reads ~4.6; tile_metrics)
    EXCHANGE_AUTOLOAD_WAIT_S = 10.0  # seconds to wait for XL auto-load after door close before calling Load()

    def _spot_now(self):
        try:
            return float(self.a.spot()["value"])
        except Exception:  # noqa: BLE001 - only for a message
            return None

    def noise_hint(self, snr: float) -> str:
        """The words for an image with no detail above its noise (2026-12-08: carbon films at 5 kV, spot Image: every
        image was noise, and the focus curves were flat; 'featureless' pointed at the surface, the cause was the
        signal)."""
        sp = self._spot_now()
        at = f" at spot {sp:g}" if sp is not None else ""
        return (f"the image is noise only (snr {snr:g}; pure noise reads ~4.6): no detail above the noise{at}: the "
                "signal is too low for an image of this sample at this beam current (a spectrum does not depend on "
                "it); a larger spot (more current) or more frames for an image")

    def _save(self, name: str, acq: dict, extra: dict, *, metrics: dict | None = None) -> dict:
        from . import render
        files = {}
        if acq.get("array") is not None and getattr(acq["array"], "ndim", 0) == 2:
            try:
                if metrics is None:
                    from . import analysis
                    metrics = analysis.tile_metrics(acq["array"])
                snr = float(metrics.get("snr", 99.0))
                if snr < self.NOISE_SNR:
                    extra["noise_only"] = round(snr, 1)
                    self.note(f"{name}: " + self.noise_hint(round(snr, 1)))
            except Exception as e:  # noqa: BLE001 - a check for people, never a failure
                self.log(f"noise check: {e}")
        tif = self.folder / f"{name}.tiff"
        try:
            self.a.save(acq, tif)
            files["tiff"] = tif.name
        except Exception as e:  # noqa: BLE001
            extra.setdefault("warnings", []).append(f"TIFF not saved: {type(e).__name__}: {e}")
        if acq.get("array") is not None:
            try:
                pv = render.preview(acq["array"], 1024)
                pm = ((acq.get("meta") or {}).get("pixel_m") or [None])[0]
                if pm:
                    # a scale bar on the preview (phase 5: images chosen for a report carry their scale)
                    pv = render.scale_bar(pv, pm * 1e6 * acq["array"].shape[1] / pv.shape[1])
                render.png(self.folder / f"{name}.png", pv)
                files["png"] = f"{name}.png"
            except Exception as e:  # noqa: BLE001 - the TIFF is the result; a preview that fails is a warning
                a = acq["array"]
                extra.setdefault("warnings", []).append(f"no preview ({type(e).__name__}: {e}; array {a.dtype} "
                                                        f"{a.shape}); the TIFF has the image")
        else:
            extra.setdefault("warnings", []).append(f"no preview: the image's pixels were not readable "
                                                    f"({acq.get('array_error')}); the TIFF has the image")
        side = {"study": name, "meta": acq.get("meta"), **extra}
        store.write_json(self.folder / f"{name}.json", side)
        files["json"] = f"{name}.json"
        return files


    # ---- wake and select (2026.12.07.1) ---------------------------------------------------------------------------
    def run_wake(self, name: str, s: dict) -> dict:
        """Standby -> Operational with PyPhenom's Activate (tier 3), after the operator's Yes; run before the
        request reads anything. Already Operational: nothing done."""
        before = self.a.quick().get("instrument_mode")
        if before == "Operational":
            return {"ok": True, "kind": "wake", "already": True, "instrument_mode": "Operational"}
        self.state(message="waking the Phenom (Standby -> Operational): a few minutes")
        try:
            mode = self.a.activate()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "kind": "wake", "from": before, "error": f"{type(e).__name__}: {e}"}
        if mode == "Operational" and isinstance(self.prof.get("ui"), dict):
            # Pure resets its SEM stage to (0, 0) after Standby: drop any pre-standby sem_stage.json record
            self._forget_stage(self._holder_id())
        return {"ok": mode == "Operational", "kind": "wake", "from": before, "instrument_mode": mode,
                **({} if mode == "Operational" else {"error": f"the instrument is in {mode}"})}

    def run_select(self, name: str, s: dict) -> dict:
        """The sample under the SEM or the NavCam (the switch an SEM or NavCam study makes itself), left there."""
        device = (s.get("select") or {})["device"]
        self.need_device(device)
        self.changed.discard("device")          # not put back: the request ends under this device
        self.leave_device = device
        return {"ok": True, "kind": "select", "device": device, "operational_mode": self.a.operational_mode()}

    def run_standby(self, name: str, s: dict) -> dict:
        """Operational -> Standby (tier 3), after the operator's Yes; last study only."""
        before = self.a.quick().get("instrument_mode")
        if before in ("Standby", "StandbyOrUnloaded"):
            self._entered_standby = True
            self.changed.clear()
            return {"ok": True, "kind": "standby", "already": True, "instrument_mode": before}
        if not hasattr(self.a, "standby"):
            return {"ok": False, "kind": "standby", "from": before,
                    "error": "standby is not supported on this instrument adapter"}
        hid = self._holder_id()
        self.state(message="putting the Phenom into Standby")
        self._restoring = True          # leaving Operational is intentional; watchdog must not trip
        try:
            mode = self.a.standby()
        except Exception as e:  # noqa: BLE001
            self._restoring = False
            return {"ok": False, "kind": "standby", "from": before, "error": f"{type(e).__name__}: {e}"}
        ok = mode in ("Standby", "StandbyOrUnloaded")
        if ok:
            self._entered_standby = True
            self.changed.clear()
            self._forget_stage(hid)
        else:
            self._restoring = False
        return {"ok": ok, "kind": "standby", "from": before, "instrument_mode": mode,
                **({} if ok else {"error": f"the instrument stayed in {mode}"})}

    # ---- the sample exchange (2026.12.17.1; TESTING X1-X1c at the XL) ----------------------------------------------
    EXCHANGE_WHERE = "only in the session window at the PC, by the person at the instrument"

    def _exchange_wait(self, read, done, limit_s: float, what: str):
        """Waits for the Phenom's own sequence; a STOP ends the wait (the Phenom goes on: it cannot be interrupted)."""
        t0 = time.monotonic()
        v = read()
        while not done(v):
            why = self._stop_requested()
            if why:
                raise Stop(f"{why} while waiting for {what} (the Phenom's own sequence goes on: {v} now)")
            if time.monotonic() - t0 > limit_s:
                raise RuntimeError(f"waited {limit_s:.0f} s for {what}: {v}")
            time.sleep(0.2)
            v = read()
        return v

    def _exchange_question(self, action: str, door: str, om: str, then: str, wake: bool = False) -> str:
        if action == "unload":
            if wake:                              # om unknown in Standby: from the SEM, the longer of the two
                q = ("Unload the sample? The Phenom is in Standby: it wakes first (about 2 minutes), then the sample "
                     "goes to the loading position (up to about 33 s, the chamber venting), ")
            else:
                q = (f"Unload the sample? It goes to the loading position (about {'33' if om in SEM_MODES else '5'} s"
                     f"{', the chamber vents' if om in SEM_MODES else ''}), ")
            return q + ("then the door opens (its motor): keep clear of the door." if door == "motor" else
                        "then the door unlocks: open it by hand.")
        q = "Load the sample? " + ("The door closes (its motor): hands clear of the door. " if door == "motor" else "")
        return q + ("Then the chamber pumps down and the sample goes under the NavCam (about 10 s)"
                    + (", then under the SEM (about a minute, pumping)." if then == "sem" else "."))

    def _forget_stage(self, hid: str):
        """Drop recorded SEM stage position(s) after Standby (Pure parks and re-homes to (0, 0) on wake)."""
        try:
            mem = store.read(STAGE_MEMORY)
            if not mem:
                return
            changed = False
            if isinstance(self.prof.get("ui"), dict):
                mem.clear()
                changed = True
            elif hid in mem:
                mem.pop(hid, None)
                changed = True
            if changed:
                store.write(STAGE_MEMORY, mem)
        except Exception as e:  # noqa: BLE001 - a record only
            self.log(f"forget stage ({STAGE_MEMORY}): {e}")

    def _forget_holder(self, hid: str):
        """After a load the holder may carry another sample: phnt's records for it (the stage under the SEM, the WD in
        focus) no longer hold, and are dropped."""
        for name in (self.MEMORY, STAGE_MEMORY):
            try:
                mem = store.read(name)
                if hid in mem:
                    mem.pop(hid)
                    store.write(name, mem)
            except Exception as e:  # noqa: BLE001
                self.log(f"{name}: {e}")

    def run_exchange(self) -> str:
        """The sample unloaded or loaded (api.exchange): checked, asked in the session window at the PC only, then the
        Phenom's own sequence followed by its reads. Unload: UnloadSample (blocks: 31-33 s from the SEM, 4 s from the
        NavCam), then OpenDoor on a door with a motor (the XL). Load: CloseDoor (the XL's motor; the XL then loads by
        itself), Load only if the sample stays at the loading position, under the NavCam; the SEM if asked."""
        action, then = self.req["exchange"], self.req.get("then") or "navcam"
        door = profile.door_kind(self.prof)
        q, h = self.a.quick(), self.a.holder() or {}
        om, im = q.get("operational_mode"), q.get("instrument_mode")
        ex = self.results["exchange"] = {"action": action, "door": door, "then": then if action == "load" else None,
                                         "before": {"instrument_mode": im, "operational_mode": om,
                                                    "door": q.get("door"), "holder": h}}
        problems = []
        # an unload from Standby wakes the Phenom first, in this request after the same Yes (Nicola, 2026-12-17)
        wake = action == "unload" and im == "Standby"
        if im != "Operational" and not wake:
            problems.append(f"the Phenom is in {im}: wake it first (a request with a wake study), then "
                            f"{action}")
        elif wake:
            pass
        elif action == "unload":
            if om == "Loadpos":
                problems.append("the sample is at the loading position already: load it, or swap it first")
            elif om not in ("LiveSem", "LiveNavCam", "Unavailable"):
                problems.append(f"the Phenom is busy ({om}): try again in a moment")
        else:
            if om != "Loadpos":
                problems.append(f"nothing to load: the sample is not at the loading position ({om})")
            elif h.get("status") != "Present":
                problems.append("no holder reads in: put the holder in first")
            elif door == "manual" and q.get("door") != "Closed":
                problems.append("the door is open: close it first (by hand)")
        if problems:
            raise Refused("; ".join(problems))
        self.confirm([], self._exchange_question(action, door, om, then, wake), where=self.EXCHANGE_WHERE)
        self.state(state="running", study=action, index=1, of=1, question=None,
                   message=f"{'unloading' if action == 'unload' else 'loading'} the sample")
        steps = ex["steps"] = {}

        def timed(key, fn):
            t = time.monotonic()
            fn()
            steps[key] = round(time.monotonic() - t, 2)
        if wake:
            self.state(message="waking the Phenom (Standby -> Operational): about 2 minutes")
            self.log("waking the Phenom before unloading")
            t = time.monotonic()
            mode = self.a.activate()
            if mode != "Operational":
                raise RuntimeError(f"woken to {mode}, not Operational: nothing unloaded")
            # then until the sample is live (T1 at the XL: Operational ~100 s, the NavCam live ~22 s later); after a
            # minute the unload is tried from what there is (Unavailable: the call itself says if it cannot)
            try:
                om = self._exchange_wait(self.a.operational_mode, lambda m: m in ("LiveSem", "LiveNavCam", "Loadpos"),
                                         60.0, "the sample live after waking")
            except RuntimeError:
                om = self.a.operational_mode()
            steps["wake_s"] = round(time.monotonic() - t, 2)
            ex["woken"] = True
        if action == "unload" and om == "Loadpos":
            self.log("at the loading position already (after waking): not unloaded again")
        elif action == "unload":
            self.log(f"unloading (from {om})")
            timed("unload_s", self.a.unload_sample)          # blocks; a STOP waits for it
        if action == "unload":
            if door == "motor":
                why = self._stop_requested()
                if why:
                    raise Stop(f"{why}: unloaded, the door left shut")
                self.state(message="opening the door")
                timed("open_door_s", self.a.open_door)
        else:
            if door == "motor":
                self.state(message="closing the door")
                timed("close_door_s", self.a.close_door)
            t = time.monotonic()
            try:                                             # the XL loads by itself once the door is closed (X1c)
                self._exchange_wait(self.a.operational_mode, lambda m: m != "Loadpos",
                                    self.EXCHANGE_AUTOLOAD_WAIT_S, "the load to start")
                ex["loaded_by_itself"] = True
            except RuntimeError:
                self.state(message="loading")
                self.a.load_sample()
                ex["loaded_by_itself"] = False
            self._exchange_wait(self.a.operational_mode, lambda m: m in ("LiveNavCam", "LiveSem"), 180.0,
                                "the sample under the NavCam")
            steps["load_s"] = round(time.monotonic() - t, 2)
            hid = str((self.a.holder() or {}).get("id") or "")
            if hid:
                self._forget_holder(hid)
            if then == "sem":
                self.state(message="the sample to the SEM (pumping)")
                t = time.monotonic()
                self.need_device("Sem")
                steps["to_sem_s"] = round(time.monotonic() - t, 2)
        q2, h2 = self.a.quick(), self.a.holder() or {}
        ex["after"] = {"instrument_mode": q2.get("instrument_mode"), "operational_mode": q2.get("operational_mode"),
                       "door": q2.get("door"), "holder": h2}
        self.results["studies"] = {}
        return "done"

    # ---- the request -------------------------------------------------------------------------------------------
    def precheck(self):
        st = self.a.quick()
        problems = []
        order = study_order(self.studies)
        wakes = [n for n in order if self.studies[n].get("kind") == "wake"]
        if wakes and wakes != order[:1]:
            problems.append(f"{wakes[0]}: a wake study runs first: name it so it comes first in name order")
        standbys = [n for n in order if self.studies[n].get("kind") == "standby"]
        if standbys and standbys != order[-1:]:
            problems.append(f"{standbys[0]}: a standby study runs last: name it so it comes last in name order")
        # a request that starts with a wake runs from Standby (2026.12.07.1; Pure UI StandbyOrUnloaded, 2026-12-22);
        # EDS is checked once it is awake
        wakeable = ("Standby", "StandbyOrUnloaded")
        self._waking = bool(wakes) and wakes == order[:1] and st.get("instrument_mode") in wakeable
        self._standby_only_already = bool(standbys and order == standbys and st.get("instrument_mode") in wakeable)
        self._going_standby = bool(standbys and st.get("instrument_mode") == "Operational")
        if wakes and st.get("instrument_mode") not in ("Operational",) + wakeable:
            problems.append(f"the instrument is in {st.get('instrument_mode')}: a wake study wakes it from Standby "
                            "only; the operator, in the Phenom UI")
        elif self._waking or self._standby_only_already:
            pass
        elif st.get("instrument_mode") == "StandbyOrUnloaded":
            problems.append("Phenom UI shows no live NavCam or SEM view (Standby or sample unloaded): a wake study "
                            "first wakes it from Standby (if a holder is loaded), or load/wake at the PC")
        elif st.get("instrument_mode") != "Operational":
            problems.append(f"the instrument is in {st.get('instrument_mode')}: a wake study first wakes it (asked, a "
                            "few minutes), or the operator in the Phenom UI"
                            + ("; the survey stays active (the Phenom's own standby timer ran out between its "
                               "requests)" if self.survey_id and st.get("instrument_mode") == "Standby" else ""))
        if st.get("door") == "Open":
            problems.append("the sample door is open")
        moves = any(self._offsets(s) for s in self.studies.values())
        if moves:
            try:
                if (self.a.stage() or {}).get("mode") == "NotHomed":
                    problems.append("the stage is not homed")
            except Exception:  # noqa: BLE001
                pass
        lim = float(self.prof["limits"]["max_move_mm"])
        for n, st_ in self.studies.items():
            far = max((math.hypot(*p) for p in self._offsets(st_)), default=0.0)
            if far > lim * 1000.0:
                # M9 at the XL (2026-12-04): a move to a point of the NavCam overview 30.8 mm away was asked about,
                # then refused by run_move: refused before the question instead
                problems.append(f"{n}: the stage would go {far / 1000:.2f} mm from where it is, beyond the profile's "
                                f"limits.max_move_mm ({lim:g} mm): a point nearer, or a person raises the limit")
        if any(_uses_eds(s) for s in self.studies.values()) and not self._waking:
            # before the question, not after (L7 at the XL, 2026-12-02: asked, then refused on the Yes)
            try:
                self._eds_ready()
            except RuntimeError as e:
                problems.append(str(e))
        if problems:
            raise Refused("; ".join(problems))

    SETTLED = ("LiveSem", "LiveNavCam", "AcquireSemImage", "AcquireNavCamImage")
    SETTLE_S = 120.0

    def _unplaced(self) -> bool:
        """Awake (or about to be woken) with a holder in, but the sample under neither the SEM nor the NavCam: the
        Phenom after Activate (W1 at the XL, 2026-12-07: Operational in 1.6 s, then Unavailable until the UI's
        switcher put it under the NavCam). phnt does what the switcher does."""
        try:
            q = self.a.quick()
            if q.get("operational_mode") != "Unavailable" or q.get("instrument_mode") not in ("Operational", "Standby"):
                return False
            return (self.a.holder() or {}).get("status") == "Present"
        except Exception:  # noqa: BLE001
            return False

    def settle(self):
        """Before the settings are read (H0c at the XL, 2026-12-04: a request sent while the Phenom went from the
        NavCam to the SEM failed on GetHFWRange, "not in NavCam or SEM mode"): wait, up to SETTLE_S, until the
        Phenom is under the SEM or the NavCam (or its field reads), saying so; STOP works meanwhile."""
        t0, said, placed = time.monotonic(), None, False
        while True:
            try:
                om = self.a.operational_mode()
            except Exception as e:  # noqa: BLE001
                om = f"unreadable ({e})"
            if om in self.SETTLED:
                return
            if om == "Unavailable" and not placed and self._unplaced():
                # named in the question: the sample under the NavCam (no beam), as the UI's switcher does; a study
                # that needs the SEM takes it there the usual way
                placed = True
                self.log("the sample under neither the SEM nor the NavCam: selecting the NavCam")
                self.state(message="putting the sample under the NavCam (the Phenom showed neither)")
                try:
                    self.results["placed"] = {"device": "NavCam", "mode": self.a.select_device("NavCam")}
                except Exception as e:  # noqa: BLE001
                    self.results["placed"] = {"device": "NavCam", "error": f"{type(e).__name__}: {e}"}
                continue
            try:
                self.a.hfw()
                return                                 # a mode not listed, but the settings read
            except Exception:  # noqa: BLE001
                pass
            r = self._stop_requested()
            if r:
                raise Stop(r)
            if time.monotonic() - t0 > self.SETTLE_S:
                raise Refused(f"the Phenom stayed in {om} for {self.SETTLE_S:.0f} s (not under the SEM or the "
                              "NavCam): nothing was changed; send the request again once it shows the SEM image")
            if om != said:
                said = om
                self.state(message=f"waiting for the Phenom to finish ({om}) before starting")
                self.log(f"waiting for the Phenom: {om}")
            time.sleep(1.0)

    def between_studies(self, name: str):
        """Before each study after the first (long runs, 2026-12-04): the Phenom's standby timer restarted, and its
        health read: a flag that is not OK (vacuum, source, optics, stage...) stops the request before the study,
        cleanly, instead of imaging through it."""
        try:
            self.a.keep_awake()
        except Exception as e:  # noqa: BLE001
            self.log(f"keep_awake: {e}")
        try:
            h = self.a.health() or {}
        except Exception as e:  # noqa: BLE001 - a health read that fails is not a reason to stop
            self.log(f"health: {type(e).__name__}: {e}")
            return
        bad = sorted(k for k, v in h.items() if k.endswith("OK") and v is False)
        if h.get("DoorOpen"):
            bad.append("DoorOpen")
        if bad:
            self.results["health"] = {"before": name, "not_ok": bad}
            raise Stop(f"the instrument reports {', '.join(bad)} before study {name}: stopped there (the studies "
                       "before it are kept)")

    def _session_ended(self) -> dict | None:
        """The session this request started in, if it ended before the request did (it runs on: 2026-12-03)."""
        ses = self.req.get("session")
        if not ses or not config.facility_active():
            return None
        from lab_translator.sessions import Files
        from .facility import FAC
        e = Files(FAC).ended_info(ses.get("started_at"), ses.get("id"))
        if e is None:
            return None
        how = e.get("how") or "the session ended"
        when = time.strftime("%H:%M", time.localtime(float(e["ended_at"]))) if e.get("ended_at") else "?"
        return {"how": how, "when": when,
                "note": f"the session this request started in ended at {when} ({how}); this request ran on to its end"}

    def _capture_as_found(self) -> None:
        self.found = self.a.as_found()
        self.results["as_found"] = self.found
        # under the NavCam the stage reads one fixed position, not the sample's (J5, 2026-12-01: (0.007,
        # -0.014) mm there, (-0.107, 7.661) mm under the SEM for the same spot): the start is taken under the SEM
        self.home = list(self.found.get("stage_m") or [0.0, 0.0]) if self.found.get("device") != "NavCam" else None
        self._cb_detector = self.found.get("detector")
        if self.found.get("device") == "Sem" and self.found.get("stage_m"):
            self.remember_stage(*self.found["stage_m"][:2], "as found under the SEM")
        if self.found.get("device") == "Sem" and self.found.get("wd_m"):
            try:
                self.remember_wd(self.found["wd_m"], "as found under the SEM")
            except Exception as e:  # noqa: BLE001
                self.log(f"sem_focus memory: {e}")
        try:
            self.stroke = self.a.stroke()
        except Exception as e:  # noqa: BLE001 - the adapter's own check still applies
            self.log(f"stroke not read: {e}")

    def _run_studies_loop(self, names: list[str], woke: str | None, policy: str, auto_why: str | None = None) -> None:
        runners = {
            "image": self.run_image, "navcam": self.run_navcam, "move": self.run_move, "select": self.run_select,
            "standby": self.run_standby,
            "focus": self.run_focus, "montage": self.run_montage, "series": self.run_series,
            "calibration": self.run_calibration, "particles": self.run_particles,
            "eds_point": self.run_eds_point, "eds_grid": self.run_eds_grid,
        }
        for i, name in enumerate(names, 1):
            if name == woke:
                continue
            self.check()
            if i > 1:
                self.between_studies(name)
            s = self.studies[name]
            if (policy == "study" or (policy == "never" and s["kind"] == "standby" and getattr(self, "_going_standby", False))) and not self.survey_id and not auto_why:
                self.confirm([name])
            self.state(state="running", study=name, index=i, of=len(names), question=None, message=None)
            self.log(f"study {i}/{len(names)} {name} ({s['kind']})")
            t0, t_wall = time.monotonic(), time.time()
            self._partial = None
            self._current = (name, s["kind"], t_wall)
            self._notes = []
            try:
                if self.survey_id and s.get("stub") and s["stub"] != self._stub:
                    self.results.setdefault("arrivals", {})[s["stub"]] = self.arrive(s["stub"], s)
                r = runners[s["kind"]](name, s)
            except Stop:
                raise
            except Exception as e:  # noqa: BLE001 - one study fails, the request goes on
                r = {"ok": False, "kind": s["kind"], "error": f"{type(e).__name__}: {e}"}
                self.log(f"{name}: {r['error']}")
            r.setdefault("seconds", round(time.monotonic() - t0, 2))
            for w in self._notes:
                if w not in r.setdefault("warnings", []):
                    r["warnings"].append(w)
            self.results["studies"][name] = r
            self._current = None
            if s["kind"] == "move" and not r.get("ok"):
                # M9 at the XL (2026-12-04): the move failed and the next study imaged where the stage was
                later = names[i:]
                for x in later:
                    self.results["studies"][x] = {"ok": False, "kind": self.studies[x]["kind"], "not_done": True,
                                                  "error": f"not run: the move {name} before it failed"}
                raise Stop(f"the move {name} failed ({r.get('error')}): the studies after it ("
                           f"{', '.join(later) or 'none'}) were not run, they would have been in the wrong place")
            self.allowed_modes = ()
            try:                                 # kept if the runner is ended (a log-off): interrupted()
                store.write_json(self.folder / "partial_results.json", {"studies": self.results["studies"]})
            except OSError:
                pass

    def _handle_stop(self, e: Stop) -> str:
        p = self._partial
        if p and p["name"] not in self.results.get("studies", {}):
            # J4: a points study stopped part way keeps the points it finished: ok for what it saved
            # (2026.12.10.5: counted as stopped, not failed; ok when at least one point was saved)
            pts = list(p["points"])
            self.results.setdefault("studies", {})[p["name"]] = {
                "ok": bool(pts), "kind": p["kind"], "stopped": True, "setup": p["setup"],
                "points": pts, "points_done": len(pts), "of": p["of"],
                "files": {"png": [x["files"].get("png") for x in pts if (x.get("files") or {}).get("png")]}}
        elif self._current and self._current[0] not in self.results.get("studies", {}):
            # stopped before its first point (during the switch, the focus...): it still says so, and what it
            # saved meanwhile (a focus check's image), instead of vanishing from the results (2026.12.10.5)
            name, kind, t0 = self._current
            self.results.setdefault("studies", {})[name] = {
                "ok": False, "kind": kind, "stopped": True, "points_done": 0, "of": self._planned(name),
                "files_saved": self._saved_since(t0)}
        final = ("refused" if isinstance(e, Refused) else
                 "not_confirmed" if "answered No" in str(e) or "no answer" in str(e) else "stopped")
        if final == "stopped":
            # the studies a STOP kept from starting say so, as in labt's template (2026.12.12.1): a request's
            # results list all its studies, and the panel's "stopped" counts them
            done = self.results.setdefault("studies", {})
            for name in study_order(self.studies):
                if name not in done:
                    done[name] = {"ok": False, "kind": (self.studies.get(name) or {}).get("kind"),
                                  "stopped": True, "not_started": True, "points_done": 0,
                                  "of": self._planned(name), "message": "STOP before it started"}
        self.results["stopped"] = str(e)
        self.log(f"stopped: {e}")
        return final

    def _finish_run(self, final: str, exclusive: bool) -> None:
        self._restoring = True              # the watchdog now only keeps the beam clock (2026.12.08.1)
        if self.a is not None:
            try:
                self.restore()
            except Exception as e:  # noqa: BLE001
                self.results["restore_errors"] = {"all": f"{type(e).__name__}: {e}"}
            if hasattr(self.a, "cleanup_gallery"):
                try:
                    self.a.cleanup_gallery()
                except Exception as e:  # noqa: BLE001
                    self.log(f"gallery cleanup: {type(e).__name__}: {e}")
            if self._exclusive:
                try:
                    self.a.exclusive_release()
                except Exception as e:  # noqa: BLE001
                    self.results["exclusive_release_error"] = f"{type(e).__name__}: {e}"
        self.watch_end()
        self.results["exclusive"] = exclusive
        self.results["watchdog"] = dict(self._watch_info)
        # the watchdog reads the mode: without its connection the time is not known (None), not 0
        self.results["beam_on_s"] = round(self.beam_on_s, 1) if self._watch_info["reads"] else None
        self.results["seconds"] = round(time.monotonic() - self._started_mono, 1)
        self.results["acquisition_s"] = {k: round(v, 1) for k, v in self.acq_s.items()}
        stopped_n = sum(1 for r in self.results["studies"].values() if r.get("stopped"))
        ok_n = sum(1 for r in self.results["studies"].values() if r.get("ok") and not r.get("stopped"))
        self.results["state"] = final
        sed = self._session_ended()
        if sed:
            self.results["session_ended_during_run"] = sed
            for r in self.results["studies"].values():
                if isinstance(r, dict):
                    r["session_ended_during_run"] = sed
        store.write_json(self.folder / "results.json", self.results)
        try:
            (self.folder / "partial_results.json").unlink()        # only for a runner that is ended
        except OSError:
            pass
        from . import facility
        facility.record_usage(facility.request_usage(self.folder, self.req, self.results, final))
        if self.survey_id and self.a is not None:
            try:                       # the Phenom's standby timer restarted for the next request (long runs)
                self.a.keep_awake()
            except Exception:  # noqa: BLE001
                pass
        if self.survey_id and not self.req.get("survey_new") and not self.req.get("survey_end"):
            try:
                from . import survey
                survey.record(self.survey_id, self.id, self.studies, self.results,
                              time.monotonic() - self._started_mono, final)
            except Exception as e:  # noqa: BLE001
                self.log(f"survey record: {e}")
        self.state(state=final, study=None, question=None, answer_where=None, studies_ok=ok_n,
                   studies_stopped=stopped_n, studies_failed=len(self.results["studies"]) - ok_n - stopped_n,
                   message=self.results.get("stopped") or self.results.get("error"))
        release_lock(self.id)
        try:
            p = panel_dir() / "stop"
            if p.exists() and store.read_json(p).get("request") in (self.id, "*"):
                p.unlink()
        except OSError:
            pass

    def run(self) -> int:
        holder = take_lock(self.id)
        if holder:
            self.state(state="refused", message=f"the instrument is held by request {holder.get('request')}")
            return 2
        final = "failed"
        exclusive = False
        try:
            self.state(state="starting", pid=os.getpid(), pid_started=started_at())   # a reused pid told apart
            self.a = adapter.get()
            if self.req.get("survey_new"):
                final = self.approve_survey()
                return 0 if final == "done" else 1
            if self.req.get("survey_end"):
                final = self.end_survey()
                return 0 if final == "done" else 1
            if self.req.get("exchange"):
                final = self.run_exchange()
                return 0 if final == "done" else 1
            self.precheck()
            names = study_order(self.studies)
            policy = confirm_policy()
            self.results["confirm_policy"] = policy
            auto_why = None if self.survey_id else auto_confirm_reason(self.studies, self.prof)
            if self.survey_id:
                # inside an approved survey: the operator's Yes was given once for it (run_studies checked this
                # request against it)
                self.results["confirmations"] = [{"studies": names, "answer": "yes", "by": f"survey {self.survey_id}"}]
            elif auto_why:
                self.results["confirmations"] = [{"studies": names, "answer": "yes", "by": auto_why}]
            elif policy == "request":
                self.confirm(names)
            woke = names[0] if self.studies[names[0]].get("kind") == "wake" else None
            if woke:
                # before anything is read: in Standby the settings do not read (GetHFWRange fails)
                # always asked (tier 3), with PHNT_CONFIRM=never too, when there is something to wake (unless auto-approved)
                if (policy == "study" or (policy == "never" and self._waking)) and not self.survey_id and not auto_why:
                    self.confirm([woke])
                self.state(state="running", study=woke, index=1, of=len(names), question=None)
                self.log(f"study 1/{len(names)} {woke} (wake)")
                t0 = time.monotonic()
                r = self.run_wake(woke, self.studies[woke])
                r.setdefault("seconds", round(time.monotonic() - t0, 2))
                self.results["studies"][woke] = r
                if not r.get("ok"):
                    raise Stop(f"the wake {woke} failed ({r.get('error')}): nothing else was run")
                if self._waking and any(_uses_eds(s) for s in self.studies.values()):
                    try:
                        self._eds_ready()
                    except RuntimeError as e:
                        raise Refused(f"awake, but {e}") from e
            if not getattr(self, "_standby_only_already", False):
                self.settle()
                if exclusive_wanted():
                    self.a.exclusive_get(f"phnt: {self.id}")
                    exclusive = True
                    self._exclusive = True
                self._capture_as_found()
                self.watch_start()
            self._run_studies_loop(names, woke, policy, auto_why=auto_why)
            final = "done"
        except Stop as e:
            final = self._handle_stop(e)
        except Exception as e:  # noqa: BLE001
            self.results["error"] = f"{type(e).__name__}: {e}"
            self.log(traceback.format_exc())
        finally:
            self._finish_run(final, exclusive)
        return 0 if final == "done" else 1


def main(folder: str) -> int:
    return Run(folder).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
