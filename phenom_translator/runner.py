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

import json
import math
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from . import __version__, adapter, config, profile, store

CONFIRM = ("request", "study", "never")
SEM_MODES = ("LiveSem", "AcquireSemImage")
NAVCAM_MODES = ("LiveNavCam", "AcquireNavCamImage")
FINAL = ("done", "failed", "stopped", "refused", "not_confirmed", "interrupted")


def _uses_eds(s: dict) -> bool:
    """A study that counts EDS spectra."""
    k = s.get("kind")
    return k in ("eds_point", "eds_grid") or (k == "calibration" and (s.get("calibration") or {}).get("target")
                                              == "eds_energy") or (k == "particles" and bool(s.get("eds"))) or \
        (k == "montage" and bool((s.get("montage") or {}).get("eds_grid")))


def confirm_policy() -> str:
    c = os.environ.get("PHNT_CONFIRM", "request").strip().lower() or "request"
    return {"off": "never", "on": "request"}.get(c, c) if c in CONFIRM + ("off", "on") else "request"


def confirm_timeout_s() -> float:
    try:
        return float(os.environ.get("PHNT_CONFIRM_TIMEOUT_S", "600"))
    except ValueError:
        return 600.0


def exclusive_wanted() -> bool:
    return os.environ.get("PHNT_EXCLUSIVE", "on").strip().lower() not in ("off", "0", "no", "false")


# --------------------------------------------------------------------------------------------- files

def lock_path() -> Path:
    return store.path("instrument.lock")


def panel_dir() -> Path:
    """Where the runner and the panel meet: status.json (the runner), alive (the panel), stop (the panel, phnt stop)."""
    return store.path("panel")


def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == 259              # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_holder() -> dict | None:
    """The request holding the instrument, or None (a lock left by a dead process is cleared)."""
    d = store.read_json(lock_path())
    if not d:
        return None
    if not pid_alive(int(d.get("pid") or 0)):
        try:
            lock_path().unlink()
        except OSError:
            pass
        return None
    return d


def interrupted(folder) -> dict | None:
    """A request whose runner ended without finishing it (a log-off ends every process of the account; a restart;
    its process ended): marked `interrupted` once, by whoever looks at it next (study_status, jobs, a new session).
    Its studies finished before keep their results (partial_results.json, written after each one); the others are
    marked not done; the lock (if it was its) is freed by lock_holder; a usage line is written. Returns the results
    written, or None when the request is running or final."""
    folder = Path(folder)
    st = store.read_json(folder / "state.json")
    if not st or st.get("state") in FINAL:
        return None
    pid = int(st.get("pid") or 0)
    if not pid or pid_alive(pid):
        return None
    req = store.read_json(folder / "request.json")
    studies = req.get("studies") or {}
    part = store.read_json(folder / "partial_results.json")
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    why = (f"the runner ended before the request finished (seen {when}): a log-off or a restart of the PC, or its "
           "process was ended; the studies not done are marked so; run them again in a new request")
    res = {"request": folder.name, "state": "interrupted", "studies": dict(part.get("studies") or {}),
           "interrupted": {"seen": when, "during": st.get("study"), "note": why}}
    for name in study_order(studies) if studies else []:
        if name not in res["studies"]:
            res["studies"][name] = {"ok": False, "kind": (studies[name] or {}).get("kind"), "not_done": True,
                                    "error": "not done: the runner was interrupted"
                                             + (" during it" if name == st.get("study") else " before it")}
    store.write_json(folder / "results.json", res)
    ok_n = sum(1 for r in res["studies"].values() if isinstance(r, dict) and r.get("ok"))
    st.update(state="interrupted", study=None, question=None, studies_ok=ok_n,
              studies_failed=len(res["studies"]) - ok_n, message=why, updated=when)
    store.write_json(folder / "state.json", st)
    lock_holder()                                        # a lock left by the dead runner is cleared
    try:
        from . import facility
        facility.record_usage(facility.request_usage(folder, req, res, "interrupted"))
    except Exception:  # noqa: BLE001 - the usage line is not worth failing over
        pass
    return res


_HELD = {}


def take_lock(request: str) -> dict | None:
    """None when taken; else the holder. The lock stays open in this process until release_lock: on Windows nobody
    can delete or replace an open file, so another account's process cannot remove it to take the Phenom (live\\ is
    a folder every account may change)."""
    p = lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = lock_holder()
            if holder:
                return holder
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            from . import facility
            json.dump({"request": request, "pid": os.getpid(), "since": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "user": facility.current_user()}, fh)
        try:
            _HELD[request] = open(p, "rb")      # noqa: SIM115 - held until release_lock
        except OSError:
            pass
        return None
    return lock_holder() or {"request": "?", "pid": None}


def release_lock(request: str):
    fh = _HELD.pop(request, None)
    if fh is not None:
        fh.close()
    d = store.read_json(lock_path())
    if d.get("request") == request:
        try:
            lock_path().unlink()
        except OSError:
            pass


def panel_alive(max_age_s: float = 5.0) -> bool:
    p = panel_dir() / "alive"
    try:
        return time.time() - p.stat().st_mtime < max_age_s
    except OSError:
        return False


def write_stop(request: str = "*", by: str = "phnt stop") -> Path:
    """STOP for the running request (or `*`, any): read by the runner's watchdog within half a second."""
    p = panel_dir() / "stop"
    store.write_json(p, {"request": request, "by": by, "time": time.time()})
    return p


# --------------------------------------------------------------------------------------------- the run

def _used(cal: dict) -> int:
    return sum(1 for ln in cal.get("lines") or [] if ln.get("used"))


def _cal_better(prev: dict, new: dict) -> bool:
    """The kept calibration is better than the new one: more lines used (a gain needs two or more), or as many with
    a clearly lower rms."""
    p, n = _used(prev), _used(new)
    if p >= 2 and n < 2:
        return True
    if p > n + 1:
        return True
    return p == n and float(prev.get("rms_ev") or 0) + 2.0 < float(new.get("rms_ev") or 0)


def study_offsets(s: dict, prof: dict, origin_m=None) -> list:
    """The stage offsets (µm from home) a study goes to (for a montage: its tiles' centres, from the field asked
    for; the field read back at run time may differ slightly). A move to a point of an image: its offset from
    origin_m (stage x, y in m: where the stage is, or the stub's centre), none when origin_m is not given."""
    k = s["kind"]
    if k == "move":
        m = s.get("move") or {}
        if m.get("image"):
            # 2026-12-03: the question said "the stage does not move" before a 9.7 mm move to a picked point
            if origin_m is None:
                return []
            from . import images
            try:
                X, Y = images.point_mm(images.geometry(*str(m["image"]).split("/", 1)), m["at"])
            except (ValueError, KeyError, TypeError):
                return []
            return [[(X * 1e-3 - origin_m[0]) * 1e6, (Y * 1e-3 - origin_m[1]) * 1e6]]
        return [[0.0, 0.0]] if m.get("to_home") else [[float(m.get("x_um", 0.0)), float(m.get("y_um", 0.0))]]
    if k == "montage":
        from . import plan
        nx, ny, _ = plan.montage_grid(s, prof)
        fw = plan.hfw_um(s.get("acquire") or {}, prof)
        w, h = (s.get("acquire") or {}).get("size_px") or [1024, 1024]
        ov = (s.get("montage") or {}).get("overlap", 0.15)
        return [list(montage_offset(i, j, nx, ny, fw * (1 - ov), fw * h / w * (1 - ov)))
                for j in range(ny) for i in range(nx)]
    if k == "calibration":
        c = s.get("calibration") or {}
        d = float(c.get("distance_um", 1000.0 if c.get("target") == "stage_repeatability" else 0.0))
        if c.get("target") == "stage_repeatability":
            return [[d, 0.0], [0.0, 0.0]]
        if c.get("target") == "grid":
            fw = plan_hfw(s, prof)
            return [[0.25 * fw, 0.0], [0.0, 0.25 * fw], [0.0, 0.0]]
    at = (s.get("eds") or {}).get("at_um")
    return [[float(x), float(y)] for x, y in (s.get("points") or [])] + ([[float(at[0]), float(at[1])]] if at else [])


TOPO_PLAIN = 0.05       # each BSD segment's weight at the dial's centre (read at the XL, 2026-12-04)


def topo_mix(angle_deg: float, strength: float) -> dict:
    """The detector mix of the Phenom UI's Topological imaging dial (read off the XL at its centre, 0°, 45°, 90°,
    45° half-way; 2026-12-04): the direction on the square (x, y each -1..1: 0° = (1, 0), 45° = (1, 1)) weights the
    four BSD quadrants, A upper right, B upper left, C lower right, D lower left: A (x + y)/4, B (y - x)/4,
    C (x - y)/4, D -(x + y)/4; the strength blends from plain BSD (TOPO_PLAIN each, the centre) to that (the rim)."""
    t = math.radians(float(angle_deg))
    c, s = math.cos(t), math.sin(t)
    m = max(abs(c), abs(s))
    x, y = c / m, s / m
    k = min(1.0, max(0.0, float(strength)))
    d = {"bsdA": (x + y) / 4, "bsdB": (y - x) / 4, "bsdC": (x - y) / 4, "bsdD": -(x + y) / 4}
    out = {key: round(TOPO_PLAIN * (1 - k) + k * v, 6) for key, v in d.items()}
    return {**out, "sed": 0.0, "stem": 0.0}


def study_order(studies: dict) -> list:
    """The studies in the order of their names, numbers as numbers (1_a, 2_b, 10_c): what reaches phnt may have its
    keys reordered on the way (2026-12-01: the app's call came sorted by name), so the order is a rule, not luck."""
    import re

    def key(n):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", n)]
    return sorted(studies, key=key)


def sharpness(a) -> float:
    """Gradient energy of an image after a 3x3 box smoothing: high when in focus, little moved by pixel noise."""
    import numpy as np
    a = np.asarray(a, dtype=float)
    k = (a[:-2, :-2] + a[:-2, 1:-1] + a[:-2, 2:] + a[1:-1, :-2] + a[1:-1, 1:-1] + a[1:-1, 2:]
         + a[2:, :-2] + a[2:, 1:-1] + a[2:, 2:]) / 9.0
    gx, gy = np.diff(k, axis=1), np.diff(k, axis=0)
    return float((gx ** 2).mean() + (gy ** 2).mean())


def trend_peak(wds, scores, deg: int = 2) -> tuple[int, float]:
    """The index of the sharpest WD of a sweep once the smooth trend is taken out, and how far it stands above that
    trend (log of the ratio). The trend: a polynomial in log(score) over WD, fitted again without the points above it
    (the peak must not pull it up). 2026-12-03, salt crystals at 10 kV in low vacuum: the raw score rose steadily
    toward short WD (5.9 at 1 mm, 0.7-0.8 at 3-5 mm: the BSD collects more there) and the focus, at 6.6 mm (1.24), was
    only a local peak; the raw maximum took the WD search to 2.7 mm. Only the sweep's interior local maxima are
    candidates; none: (the raw maximum, 0)."""
    import numpy as np
    w = np.asarray(wds, dtype=float)
    y = np.log(np.maximum(np.asarray(scores, dtype=float), 1e-12))
    if len(w) < deg + 4:
        i = int(np.argmax(y))
        return i, float(y[i] - np.median(y))
    keep = np.ones(len(w), bool)
    for _ in range(3):
        c = np.polyfit(w[keep], y[keep], deg)
        r = y - np.polyval(c, w)
        keep = r <= np.percentile(r, 70)
    r = y - np.polyval(c, w)
    # only the sweep's own local maxima: a smooth trend has none, while its knee can stand above a polynomial fit
    cand = [k for k in range(1, len(w) - 1) if y[k] >= y[k - 1] and y[k] >= y[k + 1]]
    if not cand:
        return int(np.argmax(y)), 0.0
    i = max(cand, key=lambda k: r[k])
    return int(i), float(r[i])


MOSAIC_MAX_PX = 4096    # the montage's single image (<name>.tiff/.png) at most this on its longer side
FULL_MAX_PX = 16000     # a full-resolution mosaic larger than this (on its longer side) is not made: 16-bit, 512 MB


def montage_offset(i: int, j: int, nx: int, ny: int, step_x: float, step_y: float) -> tuple[float, float]:
    """Tile (i, j)'s centre as a stage offset (µm) from the montage's centre: i left to right, j top to bottom
    (stage +y is up in the image)."""
    return ((i - (nx - 1) / 2) * step_x, ((ny - 1) / 2 - j) * step_y)


def plan_hfw(s: dict, prof: dict) -> float:
    from . import plan
    return plan.hfw_um(s.get("acquire") or {}, prof)


class Stop(Exception):
    """The request ends early, cleanly (STOP, the door, a mode change, no confirmation): not a failure."""


class Refused(Stop):
    """The instrument is not in a state to start (Standby, door open): nothing was done."""


class Run:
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
        self.allowed_modes: tuple = ()
        self.a = None
        self.found = None
        self.changed = set()
        self.results = {"request": self.id, "version": __version__, "mode": config.mode(), "studies": {}}
        self.started = time.time()
        self._watch_thread = None
        self._watch_info = {"reads": 0, "read_errors": 0, "last_error": None}
        self.home = None            # stage (x_m, y_m): where offsets count from
        self.stroke = None
        self._moving = False
        self._focusing = False
        self._counting = False       # an EDS spectrum running (it cannot be stopped early: Q19)
        self._cb_detector = None     # the detector the contrast and brightness are set for
        self._view_changed = False   # the sample went under the SEM, or the SED came on: contrast to be set again
        self._partial = None         # a points study's finished points, kept if it is stopped
        self._exclusive = False      # PyPhenom's exclusive access held
        self.survey_id = self.req.get("survey")          # a request inside an approved survey (phase 5)
        self._stub = None                                # the stub the stage is on, inside a survey
        self._move_limit_um = None                       # inside a survey: the stub's usable radius

    # ---- state -------------------------------------------------------------------------------------------------
    def state(self, **kw):
        cur = store.read_json(self.folder / "state.json")
        cur.update(kw, request=self.id, updated=time.strftime("%Y-%m-%d %H:%M:%S"),
                   elapsed_s=round(time.time() - self.started, 1))
        store.write_json(self.folder / "state.json", cur)
        try:
            store.write_json(panel_dir() / "status.json", {**cur, "folder": str(self.folder)})
        except OSError:
            pass
        return cur

    def log(self, msg: str):
        print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)

    def check(self):
        if self.stop.is_set():
            raise Stop(self.stop_reason or "stopped")

    # ---- the watchdog ------------------------------------------------------------------------------------------
    def _stop_requested(self) -> str | None:
        if (self.folder / "stop").exists():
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
        if self.stop.is_set():
            return
        self.stop_reason = reason
        self.stop.set()
        self.log(f"watchdog: {reason}")
        during = "a stage move" if self._moving else "an autofocus" if self._focusing else \
            "an EDS spectrum (it ends by itself: up to its live time)" if self._counting else None
        if during:
            self.results["stopped_during"] = during
        # when and where STOP took effect, and how long after it was sent (L6: not known otherwise)
        stop = {"at": time.strftime("%H:%M:%S"), "during": during or "between steps"}
        try:
            cur = store.read_json(self.folder / "state.json")
            if cur.get("point"):
                stop["point"] = cur.get("point")
            sent = store.read_json(self.folder / "stop").get("time") if (self.folder / "stop").exists() else None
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
            why = self._stop_requested()
            if why:
                self.trip(why)
            elif w is not None:
                try:
                    q = w.quick()
                    self._watch_info["reads"] += 1
                    if q.get("door") == "Open":
                        self.trip("the sample door opened")
                    elif q.get("instrument_mode") not in (None, "Operational"):
                        self.trip(f"the instrument left Operational ({q.get('instrument_mode')})")
                    elif self.allowed_modes and q.get("operational_mode") not in (None,) + self.allowed_modes:
                        self.trip(f"the operating mode changed to {q.get('operational_mode')} (the Phenom UI?)")
                    if q.get("read_errors"):
                        self._watch_info["read_errors"] += 1
                        self._watch_info["last_error"] = q["read_errors"]
                except Exception as e:  # noqa: BLE001
                    self._watch_info["read_errors"] += 1
                    self._watch_info["last_error"] = f"{type(e).__name__}: {e}"
            self._watch_done.wait(every_s)

    def _watch_files(self, every_s: float = 0.25):
        """The STOP files alone, on a thread of their own: the instrument reads (a second PyPhenom connection) can
        take long, and the STOP files were looked at only between them (L6 at the XL, 2026-12-02: STOP sent during
        the third spectrum, the fourth was taken)."""
        while not self._watch_done.is_set():
            why = self._stop_requested()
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
            try:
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
        return None

    def _describe(self, n: str, s: dict) -> str:
        setup, k = s.get("setup") or {}, s["kind"]
        f = s.get("focus") or {}
        focus = {"auto": "autofocus", "fine": "fine autofocus", "fixed_wd": f"WD {f.get('wd_mm')} mm",
                 "curve": f"a focus curve over ±{f.get('range_mm', 0.3)} mm of WD", "none": None}.get(f.get("mode", "auto"))
        if k == "navcam":
            what = "the Phenom's NavCam overview" if (s.get("navcam") or {}).get("overview") else "a NavCam image"
        elif k == "move":
            m = s.get("move") or {}
            what = ("the stage back to the start" if m.get("to_home") else
                    f"the stage to the point ({m['at'][0]:.3f}, {m['at'][1]:.3f}) of image {m['image']}"
                    if m.get("image") else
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
                    "navcam_offset": f"the NavCam overview mapped to the stage from {len(c.get('sockets') or {})} "
                                     "sockets picked on it (nothing moves; kept for this holder type)"}.get(
                c.get("target"), f"calibration {c.get('target')}")
        elif k == "particles":
            what = "particles in an SEM image at the current spot (sizes, shapes, positions)"
            if s.get("eds") is not None:
                e = s.get("eds") or {}
                what += (f", then an EDS spectrum of {e.get('live_s', 2):g} s on each of up to "
                         f"{e.get('max_spots', 50)} (the beam parked on each)")
        elif k == "eds_point":
            e = s.get("eds") or {}
            sp = e.get("spots") or []
            rep = f"{e.get('repeats', 1)} x {e.get('live_s', 2):g} s live" if e.get("repeats", 1) > 1 else \
                f"{e.get('live_s', 2):g} s live"
            what = (f"an SEM image, then EDS spectra at {len(sp)} spot(s) in it ({rep} each; the beam parked on "
                    "each spot)" if sp else f"an SEM image, then an EDS spectrum over the field ({rep})")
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
        extra = ", ".join(f"{a} {b}" for a, b in setup.items())
        return f"{n}: {what}" + (f" ({extra})" if extra else "")

    def question(self, names) -> str:
        parts = [self._describe(n, self.studies[n]) for n in names]
        far = max((math.hypot(*p) for n in names for p in self._offsets(self.studies[n])), default=0.0)
        stays = any((self.studies[n].get("move") or {}).get("stay") for n in names)
        try:
            om = self.a.operational_mode() if self.a is not None else None
        except Exception:  # noqa: BLE001
            om = None
        here = "Sem" if om in SEM_MODES else "NavCam" if om in NAVCAM_MODES else None
        need = sorted({d for n in names for d in [self._device(self.studies[n])] if d and d != here})
        tail = []
        if far > 0:
            dist = f"{far:.0f} µm" if far < 1000 else f"{far / 1000:.2f} mm"      # K3: 45 µm read "0.04 mm"
            tail.append(f"The stage moves up to {dist} from where it is now (backlash-corrected) and "
                        + ("ends at the new start" if stays else "comes back at the end"))
        else:
            tail.append("The stage does not move")
        if need:
            names_ = " and ".join("the SEM" if d == "Sem" else "the NavCam" for d in need)
            tail.append(f"the sample is moved under {names_}" + (" and back at the end" if here else ""))
            if "Sem" in need:
                known = (store.read(self.MEMORY).get(self._holder_id()) or {}).get("wd_m")
                tail.append(f"under the SEM the WD is set to {known * 1e3:.2f} mm (last in focus on this holder)"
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
        # the automatic contrast is not said when the studies turn it off (2026-12-03: said with auto_contrast false)
        auto = [n for n in names if (self.studies[n].get("setup") or {}).get("auto_contrast") is not False]
        if ((need and "Sem" in need) or seds) and auto:
            tail.append("contrast and brightness are set automatically there and put back at the end")
        return (f"phnt request {self.id} on the {profile.instrument_name(self.prof)}: " + "; ".join(parts) + ". " + "; ".join(tail)
                + "; kV, spot, field width and WD are put back at the end. Go ahead?")

    def confirm(self, names, q: str | None = None):
        q = q or self.question(study_order({n: None for n in names}))
        where = "in the chat" + (" or in the panel on the PC" if panel_alive() else "")
        self.state(state="awaiting_confirmation", question=q, answer_where=where)
        self.log(f"asking ({where}): {q}")
        ans = self.folder / "answer.json"
        end = time.time() + confirm_timeout_s()
        while time.time() < end:
            why = self._stop_requested()
            if why:
                raise Stop(f"{why} while waiting for the confirmation")
            if ans.exists():
                d = store.read_json(ans)
                if str(d.get("answer", "")).lower() not in ("yes", "no", "y", "n", "true", "false", "1", "0"):
                    # not readable yet (Windows: the writer or a scanner has it open for a moment; read_json then
                    # gives {}): read again, never taken as a No (L2, 2026-12-02: a Yes from the chat ended the
                    # request as 'the operator answered No (None)')
                    bad = getattr(self, "_unreadable_since", None) or time.time()
                    self._unreadable_since = bad
                    if time.time() - bad > 10.0:
                        self.log(f"answer.json unreadable for 10 s: {d!r}; set aside")
                        try:
                            ans.replace(ans.with_name("answer.unreadable.json"))
                        except OSError:
                            pass
                        self._unreadable_since = None
                    time.sleep(0.2)
                    continue
                self._unreadable_since = None
                try:
                    ans.unlink()
                except OSError:
                    pass
                yes = str(d.get("answer", "")).lower() in ("yes", "y", "true", "1")
                self.results.setdefault("confirmations", []).append({"studies": names, "answer": "yes" if yes
                                                                     else "no", "by": d.get("by")})
                self.state(question=None, answer_where=None)
                if not yes:
                    raise Stop(f"the operator answered No ({d.get('by')})")
                return
            time.sleep(0.2)
        raise Stop(f"no answer within {confirm_timeout_s():.0f} s")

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
        for key, fn in (("kv", self.a.set_kv), ("spot", self.a.set_spot), ("wd_m", self.a.set_wd)):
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
            from pathlib import Path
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

    def setup(self, s: dict) -> dict:
        setup, out = s.get("setup") or {}, {}
        if "kv" in setup:
            want = self._preset("kv", setup["kv"])
            try:
                if abs(float(self.a.high_tension()["kv"]) - want) > 0.05:
                    self._view_changed = True      # 2026-12-03: 10 -> 5.3 kV with the contrast kept: black
            except Exception:  # noqa: BLE001
                self._view_changed = True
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
            except Exception:  # noqa: BLE001
                self._view_changed = True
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
        return out

    def restore(self):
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
        if "stage" in self.changed and self.home:
            try:
                st = self.a.move_to(*self.home)
                # home with its image shift (the Phenom UI's last few µm): before 2026.12.05.10 the stage went back
                # to its grid and the view was off by up to 7 µm
                st, sh = self._fine(*self.home, st)
                done["stage_m"] = [st["x_m"], st["y_m"]]
                if sh is not None:
                    done["image_shift_um"] = sh
            except Exception as e:  # noqa: BLE001
                errors["stage"] = f"{type(e).__name__}: {e}"
        if "device" in self.changed and f.get("device"):
            try:
                done["device"] = self.switch(f["device"]) if not self.stop.is_set() else \
                    self._switch_stopped(f["device"])
            except Exception as e:  # noqa: BLE001
                errors["device"] = f"{type(e).__name__}: {e}"
        if "sed" in self.changed and f.get("sed") in ("Disabled", "Disabling"):
            try:
                done["sed"] = self.a.sed_disable()
            except Exception as e:  # noqa: BLE001
                errors["sed"] = f"{type(e).__name__}: {e}"
        if "mix" in self.changed and f.get("mix"):
            try:
                done["mix"] = self.a.set_mix_factors(f["mix"])
            except Exception as e:  # noqa: BLE001
                errors["mix"] = f"{type(e).__name__}: {e}"
        if "view_detector" in self.changed and f.get("detector"):
            try:
                done["view_detector"] = self.a.set_view_detector(f["detector"])
            except Exception as e:  # noqa: BLE001
                errors["view_detector"] = f"{type(e).__name__}: {e}"
        if "cb" in self.changed and f.get("cb"):
            try:
                done["contrast_brightness"] = self.a.set_contrast_brightness(f["cb"]["contrast"],
                                                                             f["cb"]["brightness"])
            except Exception as e:  # noqa: BLE001
                errors["contrast_brightness"] = f"{type(e).__name__}: {e}"
        # the WD before the field: the widest field allowed depends on the WD (2026-12-03: the field 1.18 mm refused
        # with the WD still at 3.3 mm, where 0.73 mm was the most)
        # the field through hfw_safe: inside a survey the WD stays the stub's, where the field found may be too wide
        # (2026-12-04, M10a: "SetSEMHFW: (0.000835893) is out of range ... Max: 0.000770138" at WD 4.2 mm)
        for key, fn in (("kv", self.a.set_kv), ("spot", self.a.set_spot), ("wd_m", self.a.set_wd),
                        ("hfw_m", self.hfw_safe)):
            if key in self.changed:
                try:
                    done[key] = fn(self.found[key])
                except Exception as e:  # noqa: BLE001
                    errors[key] = f"{type(e).__name__}: {e}"
        self.results["restored"] = done
        if errors:
            self.results["restore_errors"] = errors
        return done

    # ---- the kinds ---------------------------------------------------------------------------------------------
    def _save(self, name: str, acq: dict, extra: dict) -> dict:
        from . import render
        files = {}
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

    # ---- phase 2b: device, stage, focus, SED --------------------------------------------------------------------
    def need_device(self, device: str):
        """The sample under `device` ('Sem' or 'NavCam'): moved there if it is not (named in the operator's Yes)."""
        modes = SEM_MODES if device == "Sem" else NAVCAM_MODES
        if self.a.quick().get("operational_mode") in modes:
            self.allowed_modes = modes
            return
        self.log(f"selecting the {device}")
        self.allowed_modes = ()                   # the mode passes through Selecting... meanwhile
        self.changed.add("device")
        got = self.switch(device)
        if got not in modes:
            raise RuntimeError(f"selecting the {device} left the instrument in {got}")
        self.allowed_modes = modes
        self._view_changed = device == "Sem" or self._view_changed
        if device == "Sem" and self.home is None:
            st = self.a.stage()
            self.home = [st["x_m"], st["y_m"]]
            self.results["home_m"] = list(self.home)

    def switch(self, device: str) -> str:
        """The sample under `device`, the way the Phenom UI does it. With exclusive access held, the UI cannot start
        the live SEM scan after the switch ("SetSEMViewingMode: Access denied, system in use by phnt", J5
        2026-12-01), and the SEM then shows no signal (a white image, or noise after the automatic contrast). So
        exclusive access is let go for the switch, and taken again once the instrument is under the device and,
        for the SEM, a test frame shows the sample (wait_signal). The watchdog still watches meanwhile."""
        held = self._exclusive
        if held:
            self.a.exclusive_release()
            self._exclusive = False
            self.log(f"exclusive access let go for the switch to the {device}")
        try:
            got = self.a.select_device(device)
            self.check()
            if device == "Sem":
                # J5 (.23, 2026-12-01): still no signal: a switch through PyPhenom leaves the SEM Blank (no scan);
                # the UI's SetSEMViewingMode turns the scan on. phnt does that itself
                self.results.setdefault("live_scan", []).append(self.a.start_live_scan())
                self.check()
                # J5 (.24): the image taken at 22.7 Pa, the chamber pumping down after the switch (0.1 Pa later)
                self.results.setdefault("vacuum_wait", []).append(self.wait_vacuum())
                # J5 (.21): the WD was still the NavCam view's 3 mm (the sample in focus at ~10 mm): a switch through
                # PyPhenom does not set the WD as the UI does. So: the WD last seen in focus for this holder, or a
                # focus search; then the signal check
                self.results.setdefault("sem_focus", []).append(self.sem_focus_after_switch())
                self._wd_coarse = True      # good to ~0.1 mm: enough over 200 µm, not for a narrower field
                self.results.setdefault("signal_wait", []).append(self.wait_signal())
        finally:
            if held:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True
                self.log("exclusive access taken again")
        return got

    # ---- the WD after a switch to the SEM -------------------------------------------------------------------------
    MEMORY = "sem_focus.json"

    def _holder_id(self) -> str:
        try:
            return str((self.a.holder() or {}).get("id") or "unknown")
        except Exception:  # noqa: BLE001
            return "unknown"

    def remember_wd(self, wd_m: float, how: str):
        """The WD at which the sample on this holder was in focus under the SEM (PHNT_HOME/sem_focus.json)."""
        lo, hi = self.prof["ranges"]["wd_mm"]
        if not (lo <= wd_m * 1e3 <= hi):
            return
        mem = store.read(self.MEMORY)
        mem[self._holder_id()] = {"wd_m": wd_m, "how": how, "request": self.id, "time": time.time()}
        store.write_json(store.path(self.MEMORY), mem)

    def sem_focus_after_switch(self) -> dict:
        wd_now = self.a.wd()["wd_m"]
        mem = store.read(self.MEMORY).get(self._holder_id())
        if mem and mem.get("wd_m"):
            if abs(wd_now - mem["wd_m"]) > 0.1e-3:
                self.changed.add("wd_m")
                self.a.set_wd(mem["wd_m"])
            c = self._detail()
            if c is None or c > 0.3:
                return {"from": "memory", "wd_mm": round(mem["wd_m"] * 1e3, 4), "was_mm": round(wd_now * 1e3, 4),
                        "seen": mem.get("how"), "corr": c}
            out = self.focus_search(wd_now)   # another sample height on this holder: search after all
            out["memory_mm"] = round(mem["wd_m"] * 1e3, 4)
            return out
        return self.focus_search(wd_now)

    def hfw_safe(self, hfw_m: float) -> float:
        """A field width kept inside the range the Phenom gives now: the largest field shrinks as the WD grows (J5,
        .22: "SetSEMHFW ... 0.000711612 out of range, Max 0.000664973" after the focus search moved the WD)."""
        try:
            r = self.a.hfw().get("range_m")
        except Exception:  # noqa: BLE001
            r = None
        if r and not r[0] <= hfw_m <= r[1]:          # a field inside the range is set as it is (a restore exact)
            hfw_m = min(max(hfw_m, r[0] * 1.001), r[1] * 0.999)
        return self.a.set_hfw(hfw_m)

    def _detail(self, hfw_um: float = 500.0):
        """One small frame over a wide field: the correlation of neighbouring pixels, or None. It tells signal from
        noise, not focus: blur raises it (2026-12-03: 0.86 on salt crystals ~11 mm out of focus)."""
        import numpy as np
        hfw0 = self.a.hfw()["hfw_m"]
        self.changed.add("hfw_m")
        self.hfw_safe(hfw_um * 1e-6)
        try:
            img = self.a.acquire_sem({"size_px": [256, 256], "frames": 2}).get("array")
        finally:
            self.hfw_safe(hfw0)
        if img is None:
            return None
        a = np.asarray(img, dtype=float)
        a = a.mean(axis=-1) if a.ndim == 3 else a
        if a.std() < 1e-6:
            return None
        return float(np.corrcoef(a[:, :-1].ravel(), a[:, 1:].ravel())[0, 1])

    SEARCH_PEAK = 1.2      # the coarse sweep's best over its trend: under this, no clear focus (salt: 1.37; noise
                           # alone, 5 % per frame, reaches ~1.3 at most in simulation)

    def focus_search(self, wd_now: float) -> dict:
        """No WD known for this holder: three sweeps of small frames, each scored by its detail: the widest field
        at WD 2-20 mm in 0.5 mm steps (a wide field keeps detail over a deep focus), then a 500 µm field ±0.75 mm in
        0.1 mm steps, then 300 µm ±0.15 mm in 0.025 mm steps. The first two picked over their trend (`trend_peak`:
        the BSD's signal rises toward short WD). No clear peak in the first: the WD left as it was, with a warning.
        The field put back after."""
        import numpy as np
        t0 = time.time()
        lo, hi = self.prof["ranges"]["wd_mm"]
        hfw0 = self.a.hfw()["hfw_m"]
        self.changed.update({"wd_m", "hfw_m"})

        def sweep(wds, hfw_m, px):
            out = []
            for wd in wds:
                self.check()
                self.a.set_wd(wd)
                self.hfw_safe(hfw_m)
                img = self.a.acquire_sem({"size_px": [px, px], "frames": 1}).get("array")
                if img is None:
                    raise RuntimeError("the focus search needs the images' pixels, which were not readable")
                a = np.asarray(img, dtype=float)
                out.append(sharpness(a.mean(axis=-1) if a.ndim == 3 else a))
            return out

        def around(c, half, step):
            return [w for w in (c + d * 1e-3 for d in np.arange(-half, half + 1e-9, step)) if lo <= w * 1e3 <= hi]
        try:
            wide = (self.a.hfw().get("range_m") or [0, 877e-6])[1]
            coarse = [w * 1e-3 for w in np.arange(max(lo, 2.0), min(hi, 20.0) + 1e-9, 0.5)]
            sc = sweep(coarse, wide, 128)
            i, lift = trend_peak(coarse, sc)
            peak = float(np.exp(lift))          # the peak over the sweep's trend (1.4 on the salt, 2026-12-03)
            curve = [[round(w * 1e3, 2), round(v, 4)] for w, v in zip(coarse, sc)]
            if peak < self.SEARCH_PEAK:
                self.a.set_wd(wd_now)
                return {"from": "search", "warning": f"no clear focus between {coarse[0] * 1e3:.1f} and "
                        f"{coarse[-1] * 1e3:.1f} mm (peak over the trend {peak:.2f}): the WD left at "
                        f"{wd_now * 1e3:.2f} mm", "curve": curve, "seconds": round(time.time() - t0, 1)}
            mid = around(coarse[i], 0.75, 0.1)
            sm = sweep(mid, 500e-6, 256)
            j, _ = trend_peak(mid, sm, deg=1) if len(mid) >= 7 else (int(np.argmax(sm)), 0.0)
            fine = around(mid[j], 0.15, 0.025)
            sf = sweep(fine, 300e-6, 256)
            got = self.a.set_wd(fine[int(np.argmax(sf))])
            self.remember_wd(got, "focus search after a switch")
            return {"from": "search", "wd_mm": round(got * 1e3, 4), "was_mm": round(wd_now * 1e3, 4),
                    "peak_over_trend": round(peak, 2), "curve": curve, "frames": len(coarse) + len(mid) + len(fine),
                    "seconds": round(time.time() - t0, 1)}
        finally:
            self.hfw_safe(hfw0)

    def wait_vacuum(self, timeout_s: float = 120.0) -> dict:
        """Until the vacuum is stable again (charge reduction's target reached), up to timeout_s."""
        t0 = time.time()
        cr = {}
        while time.time() - t0 < timeout_s:
            self.check()
            try:
                cr = self.a.charge_reduction() or {}
            except Exception:  # noqa: BLE001
                return {"s": round(time.time() - t0, 1), "note": "vacuum not readable"}
            if cr.get("stable"):
                return {"s": round(time.time() - t0, 1), "pressure_pa": cr.get("pressure_pa")}
            time.sleep(1.0)
        return {"s": round(time.time() - t0, 1), "pressure_pa": cr.get("pressure_pa"),
                "warning": f"the vacuum not stable {timeout_s:.0f} s after the switch"}

    def wait_signal(self, timeout_s: float = 60.0, hfw_um: float = 500.0) -> dict:
        """Small test frames, over a wide field (where a sample shows detail), until the image shows the sample:
        neighbouring pixels correlate in an image of something, not in noise. A saturated frame gets the automatic
        contrast once. The field is put back after. No detail within timeout_s: a warning, and the study goes on."""
        import numpy as np
        t0, checks, corr, cb_done, beam = time.time(), 0, None, False, None
        hfw0 = self.a.hfw()["hfw_m"]
        lo, hi = self.a.hfw().get("range_m") or (0, hfw_um * 1e-6)
        self.changed.add("hfw_m")
        self.hfw_safe(min(hi, max(lo, hfw_um * 1e-6)))
        try:
            return self._wait_signal(t0, timeout_s)
        finally:
            self.hfw_safe(hfw0)

    def _wait_signal(self, t0, timeout_s) -> dict:
        import numpy as np
        checks, corr, cb_done, beam = 0, None, False, None
        while True:
            self.check()
            try:
                beam = self.a.beam_blank()
            except Exception:  # noqa: BLE001
                pass
            img = self.a.acquire_sem({"size_px": [256, 256], "frames": 2}).get("array")
            checks += 1
            if img is None:
                return {"s": round(time.time() - t0, 1), "checks": checks, "note": "pixels not readable: not checked"}
            a = np.asarray(img, dtype=float)
            if a.ndim == 3:
                a = a.mean(axis=-1)
            if a.std() < 1e-6:
                if not cb_done:
                    self.changed.add("cb")
                    self.a.auto_contrast()
                    cb_done = True
            else:
                x, y = a[:, :-1].ravel(), a[:, 1:].ravel()
                corr = float(np.corrcoef(x, y)[0, 1])
                if corr > 0.3:
                    return {"s": round(time.time() - t0, 1), "checks": checks, "corr": round(corr, 3), "beam": beam}
            if time.time() - t0 > timeout_s:
                return {"s": round(time.time() - t0, 1), "checks": checks, "corr": corr, "beam": beam,
                        "warning": f"no detail in a 500 µm field {timeout_s:.0f} s after the sample went under the "
                                   "SEM: a featureless sample, or no signal (check the images)"}
            time.sleep(1.0)

    def _switch_stopped(self, device: str) -> str:
        """The switch back after a STOP: no test frames (check() would raise); exclusive access let go as above."""
        held = self._exclusive
        if held:
            self.a.exclusive_release()
            self._exclusive = False
        try:
            return self.a.select_device(device)
        finally:
            if held:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True

    def goto(self, x_um: float, y_um: float, mode: str = "backlash") -> dict:
        """The stage to an offset (µm) from home: checked against limits.max_move_mm and the stroke, backlash-corrected,
        read back, the last few µm by image shift (_fine). Returns {target_um, at_um, error_um, image_shift_um?}.
        The XL's stage lands on a 10 µm grid (O7, 2026-12-05: error_um up to 7.07 µm, half the grid's diagonal) and
        the Phenom UI places the rest by image shift (2026-12-05: the shift read (4.21, 2.51) µm, O8's offset)."""
        if self.home is None:
            raise RuntimeError("no start position yet (the sample is under the NavCam): moves are made under the SEM")
        lim = self.prof["limits"]["max_move_mm"] * 1000.0
        if self._move_limit_um is not None:          # inside a survey: the stub's disc, from its centre
            lim = self._move_limit_um
        if math.hypot(x_um, y_um) > lim + 1e-6:
            raise RuntimeError(f"({x_um}, {y_um}) µm is beyond {lim / 1000:.3f} mm from "
                               + (f"stub {self._stub}'s centre" if self._stub else
                                  "home (limits.max_move_mm)"))
        x, y = self.home[0] + x_um * 1e-6, self.home[1] + y_um * 1e-6
        nav = self.a.quick().get("operational_mode") in NAVCAM_MODES
        if self.stroke:
            xr = self.stroke["navcam_x_m" if nav else "x_m"]
            yr = self.stroke["navcam_y_m" if nav else "y_m"]
            if not (xr[0] <= x <= xr[1] and yr[0] <= y <= yr[1]):
                raise RuntimeError(f"({x * 1e3:.3f}, {y * 1e3:.3f}) mm is outside the stage's stroke")
        self.check()
        self.changed.add("stage")
        self._moving = True
        try:
            st = self.a.move_to(x, y, mode) if mode != "backlash" else self.a.move_to(x, y)
        except Exception:
            self.check()                          # stopped by the watchdog: a Stop, not a failure
            raise
        finally:
            self._moving = False
        self.check()
        shift = None
        if mode == "backlash":
            st, shift = self._fine(x, y, st)
        at = [(st["x_m"] - self.home[0]) * 1e6, (st["y_m"] - self.home[1]) * 1e6]
        return {"target_um": [x_um, y_um], "at_um": [round(at[0], 2), round(at[1], 2)],
                "error_um": round(math.hypot(at[0] - x_um, at[1] - y_um), 2),
                **({"image_shift_um": shift} if shift is not None else {})}

    IMAGE_SHIFT_MAX_UM = 10.0      # the most of a position made by image shift (the XL's grid: 7.07 at most)
    IMAGE_SHIFT_MIN_UM = 0.1

    def _fine(self, x_m: float, y_m: float, st: dict):
        """After a stage move to (x_m, y_m) that landed at st (the stage's grid): the rest by image shift, as the
        Phenom UI does, if within IMAGE_SHIFT_MAX_UM and the shift's range; kept only if the read-back comes closer
        (it includes the shift). Returns (the stage read now, the shift set in µm or a "not: ..." reason, or None
        when nothing was left). ranges.fine_by_image_shift false: the stage's grid alone."""
        if not self.prof["ranges"].get("fine_by_image_shift", True):
            return st, None
        rx, ry = x_m - st["x_m"], y_m - st["y_m"]
        off = math.hypot(rx, ry) * 1e6
        if off < self.IMAGE_SHIFT_MIN_UM:
            return st, None
        if off > self.IMAGE_SHIFT_MAX_UM:
            return st, f"not: {off:.1f} µm off, more than {self.IMAGE_SHIFT_MAX_UM:g} µm for an image shift"
        try:
            sh = self.a.image_shift()
            cur = sh["xy_m"]
            new = [cur[0] + rx, cur[1] + ry]
            lo, hi = sh.get("range_m") or [-5e-5, 5e-5]
            lo, hi = (lo if not isinstance(lo, list) else min(lo)), (hi if not isinstance(hi, list) else max(hi))
            if not all(lo <= v <= hi for v in new):
                return st, f"not: the shift ({new[0] * 1e6:.1f}, {new[1] * 1e6:.1f}) µm is outside its range"
            self.changed.add("stage")
            self.a.set_image_shift(*new)
            st2 = self.a.stage()
        except Exception as e:  # noqa: BLE001 - the stage's grid position stands
            self.check()
            return st, f"not: {type(e).__name__}: {e}"
        if math.hypot(x_m - st2["x_m"], y_m - st2["y_m"]) * 1e6 > off - 0.05:
            try:
                self.a.set_image_shift(*cur)            # no closer: as it was
            except Exception:  # noqa: BLE001
                pass
            return st, "not: the read-back did not come closer"
        return st2, [round(new[0] * 1e6, 2), round(new[1] * 1e6, 2)]

    MIX_SED = 0.5     # the Phenom software's Mix (BSD + SED) button: the four segments 0.125 each, the SED 0.5

    @staticmethod
    def sed_share(s: dict) -> float:
        st = s.get("setup") or {}
        if st.get("detector") != "Mix" or st.get("topo"):
            return 0.0                   # the topo dial: the BSD's segments only
        return float(st.get("sed_fraction", Run.MIX_SED))

    def mix_for(self, s: dict) -> dict:
        """detector Mix: phnt sets the mix itself, the BSD's four segments equally and the SED its share
        (setup.sed_fraction, 0.5 as the Phenom software's Mix button), and puts the one found back at the end
        (2026-12-03: Mix took whatever the software's buttons had stored: after its BSD Topo, the four segments and
        no SED, the same as All, while phnt switched the SED on for it)."""
        topo = (s.get("setup") or {}).get("topo")
        if topo:
            want, f = topo_mix(*topo), 0.0
        else:
            f = self.sed_share(s)
            want = {"bsdA": (1 - f) / 4, "bsdB": (1 - f) / 4, "bsdC": (1 - f) / 4, "bsdD": (1 - f) / 4, "sed": f,
                    "stem": 0.0}
        self.check()
        got = self.a.set_mix_factors(want)
        self._mix_sed = f
        self.changed.add("mix")
        self._view_changed = True        # another signal: the contrast again
        return {k: round(v, 4) for k, v in got.items()}

    SED_SETTLE_S = 5.0      # after switching the SED on, before its contrast is set (J7: under ~10 s)
    EXPOSURE_BAD = 0.5      # an image this much saturated or black is taken again once, after auto contrast

    def _acquire_checked(self, acq: dict, s: dict) -> tuple[dict, float, dict | None]:
        """An image, checked: mostly saturated or black (the contrast wrong for what the detector sees now), the
        Phenom's automatic contrast and the image once more, unless the study turned auto_contrast off. Returns
        (result, seconds, what was redone or None)."""
        from . import analysis
        res, dt = self._acquire(acq)
        ex = analysis.exposure(res.get("array")) if res.get("array") is not None else None
        if not ex or max(ex.values()) < self.EXPOSURE_BAD or (s.get("setup") or {}).get("auto_contrast") is False:
            return res, dt, None
        why = "saturated" if ex["saturated"] >= ex["black"] else "black"
        self.log(f"image {why} ({ex[why] * 100:.0f} %): auto contrast and again")
        cb = self.cb_for(acq.get("detector", "All"), {"setup": {"auto_contrast": True}})
        res2, dt2 = self._acquire(acq)
        ex2 = analysis.exposure(res2.get("array")) if res2.get("array") is not None else None
        return res2, round(dt + dt2, 2), {"first": {why: ex[why]}, "auto_contrast": cb, "after": ex2}

    def sed_for(self, detector: str):
        if detector not in ("Sed", "Mix"):
            return
        if detector == "Mix" and getattr(self, "_mix_sed", None) == 0.0:
            return                       # a Mix without the SED: it stays as it is
        st = (self.a.sed() or {}).get("state")
        if st == "Enabled":
            return
        if st == "NotAllowed":
            raise RuntimeError("the SED is not allowed now (it needs high vacuum: charge reduction Off, and the "
                               "vacuum stable): use a BSD detector, or wait")
        self.changed.add("sed")
        got = self.a.sed_enable()
        if got != "Enabled":
            raise RuntimeError(f"the SED did not enable ({got})")
        self._view_changed = True      # J6: the SED image with the BSD's contrast came out nearly black
        # J7 (2026-12-03): the automatic contrast right after the SED came on set the brightness too low (0.23
        # against 0.31 ~10 s later, twice): the first image white. Its signal settles first
        self.log(f"the SED is on: {self.SED_SETTLE_S:g} s for its signal to settle")
        self._wait_until(time.time() + self.SED_SETTLE_S)

    def cb_for(self, detector: str, s: dict) -> dict | None:
        """The Phenom's automatic contrast and brightness when what the detector sees changed (the sample just
        went under the SEM, the SED came on, another detector than the last one), or when setup.auto_contrast asks;
        never when it is false. Put back as found at the end."""
        want = (s.get("setup") or {}).get("auto_contrast")
        if want is False:
            return None
        if not (want or self._view_changed or detector != self._cb_detector):
            return None
        self.check()
        self.changed.add("cb")
        # the automatic contrast works on the live view's detector: the view is put on the study's detector first
        # (J6, 2026-12-01: the SED image black, its contrast set for the BSD the view was on); put back at the end
        if detector != (self.found or {}).get("detector") or "view_detector" in self.changed:
            self.changed.add("view_detector")
            self.a.set_view_detector(detector)
        got = self.a.auto_contrast()
        self.check()
        self._cb_detector, self._view_changed = detector, False
        return {k: round(v, 4) for k, v in got.items()}

    def focus(self, f: dict, s: dict) -> dict:
        """The focus block: auto (the Phenom's), fine (FineOnly), fixed_wd, curve (phnt's WD sweep), none."""
        mode = f.get("mode", "auto")
        if mode == "none":
            return {"mode": "none"}
        self._wd_coarse = False
        self.changed.add("wd_m")
        t0 = time.time()
        if mode == "fixed_wd":
            got = self.a.set_wd(f["wd_mm"] / 1000.0)
            out = {"mode": mode}
        elif mode == "curve":
            got, out = self.focus_curve(f, s)
        else:
            det = (s.get("setup") or {}).get("detector", "All")
            wd0 = self.a.wd()["wd_m"]
            before = self._focus_check(det, "before")
            check_cb = None
            # a check image mostly white or black (the contrast set for something else) is judged after the
            # automatic contrast too (2026-12-04, the holder's trench: 89 % white, "still blurred" for a sharp focus)
            if before is not None and (before.get("contrast", 1.0) < self.FLAT_CONTRAST or before.get("clipped")):
                # M11 at the XL (2026-12-04): on carbon, with the contrast set for bright crystals, the check images
                # were black (sharpness 0 before and after): the autofocus could not be judged, nor fall back
                try:
                    self.changed.add("cb")
                    check_cb = {k: round(v, 4) for k, v in (self.a.auto_contrast() or {}).items()}
                    before = self._focus_check(det, "before")
                except Exception as e:  # noqa: BLE001 - judged as it is
                    self.log(f"auto contrast for the focus check: {type(e).__name__}: {e}")
            self.a.keep_awake()
            self._focusing = True
            try:
                got = self.a.autofocus("FineOnly" if mode == "fine" else "Auto")
            except Exception:
                self.check()
                raise
            finally:
                self._focusing = False
            self.check()
            out = {"mode": mode, **({"check_auto_contrast": check_cb} if check_cb else {})}
            # the Phenom's result checked against the WD it started from (2026-12-03: from 11.97 mm on a sample it
            # stopped at 3.3 mm, its usual false end, and the images were blurred)
            after = self._focus_check(det, "after")
            false_end = self.prof["ranges"].get("autofocus_false_end_mm")
            at_false_end = bool(false_end) and abs(got * 1e3 - float(false_end)) < 0.05 and \
                abs(got - wd0) * 1e3 > self.FOCUS_JUMP_MM
            if at_false_end and not (before and after):
                before = before or {"sharpness": 0.0}
                after = after or {"sharpness": 0.0}
            if before and after:
                out["check"] = {"before": {"wd_mm": round(wd0 * 1e3, 4), "sharpness": before.get("sharpness")},
                                "after": after.get("sharpness")}
                blurred = (after.get("sharpness", 0) < self.ARRIVAL_MIN[1]
                           or after.get("snr", 0) < self.ARRIVAL_MIN[0])
                far = abs(got - wd0) * 1e3 > self.FOCUS_JUMP_MM
                flat = before.get("contrast", 1.0) < self.FLAT_CONTRAST or bool(before.get("clipped"))
                no_detail = (before.get("sharpness", 0) < self.NO_DETAIL and after.get("sharpness", 0) < self.NO_DETAIL
                             and not flat and not after.get("clipped"))
                if no_detail:
                    out["featureless"] = True
                if flat and not at_false_end:
                    out["warning"] = ("the autofocus could not be checked: the check images were flat (no signal) or "
                                      "mostly white or black even after the automatic contrast; the focus is the "
                                      "Phenom's, unjudged")
                elif at_false_end or after.get("sharpness", 0) < self.FOCUS_WORSE * before.get("sharpness", 0) or (
                        blurred and far):
                    # M11 at the XL (2026-12-04, .10): on bare carbon from 7.5 mm the Phenom went to 3.3 mm again,
                    # 0.25 after against 0.03 before: "sharper", both blur. A far jump that ends blurred is not kept
                    self.a.set_wd(wd0)
                    out["rejected"] = {"wd_mm": round(got * 1e3, 4), "sharpness": after.get("sharpness")}
                    got_was, got = got, wd0
                    msg = (f"the Phenom's autofocus went to WD {out['rejected']['wd_mm']:.2f} mm, "
                           + (f"where it stops when it fails on this instrument (ranges.autofocus_false_end_mm; "
                              f"sharpness {after.get('sharpness')} there)" if at_false_end else
                              f"still blurred there (sharpness {after.get('sharpness')}, {abs(got_was - wd0) * 1e3:.1f} "
                              f"mm from {wd0 * 1e3:.2f} mm)" if after.get("sharpness", 0) >= self.FOCUS_WORSE * before.get(
                                  "sharpness", 0) else
                              f"less sharp (sharpness {after.get('sharpness')}) than at {wd0 * 1e3:.2f} mm "
                              f"({before.get('sharpness')})") + ": the WD put back")
                    if f.get("fallback", "curve") == "curve":
                        # then phnt's own WD sweep around where it started (2026-12-04, an open item since .10)
                        got, cur = self.focus_curve(f, s)
                        out["fallback"] = {"mode": "curve", "wd_mm": round(got * 1e3, 4),
                                           **({"warning": cur["warning"]} if cur.get("warning") else {})}
                        msg += f"; phnt's WD sweep then focused at {got * 1e3:.2f} mm (focus.fallback curve)"
                    else:
                        msg += "; focus.mode curve or a smaller field"
                    if no_detail:
                        msg += "; " + self.featureless_hint(self._field_now_um())
                    self.results.setdefault("warnings", []).append(msg)
                    self.log(msg)
                elif no_detail:
                    out["warning"] = (f"after the autofocus the image is still without detail (sharpness "
                                      f"{after.get('sharpness')}, before {before.get('sharpness')}): "
                                      + self.featureless_hint(self._field_now_um()))
                elif blurred:
                    out["warning"] = (f"after the autofocus the image is still blurred or noisy (sharpness "
                                      f"{after.get('sharpness')}, snr {after.get('snr')})")
        lo, hi = self.prof["ranges"]["wd_mm"]
        if not lo <= got * 1000.0 <= hi:
            raise RuntimeError(f"the focus ended at WD {got * 1000:.3f} mm, outside {lo}-{hi} mm")
        out.update(wd_mm=round(got * 1000.0, 4), seconds=round(time.time() - t0, 2))
        if out.get("warning") and "fallback" not in out:
            return out                 # not remembered as "last in focus" (M11: a false 3.3 mm was, 2026-12-04)
        try:
            self.remember_wd(got, f"focus {mode}")
        except Exception as e:  # noqa: BLE001
            self.log(f"sem_focus memory: {e}")
        return out

    FOCUS_WORSE = 0.8      # an autofocus whose check image is less sharp than this share of the one before: undone
    NO_DETAIL = 0.15       # check images under this sharpness both before and after: nothing to focus on there
    FLAT_CURVE = 0.08      # a focus curve whose best is under this share over its worst: no peak to find

    def featureless_hint(self, field_um=None) -> str:
        """The warning for a surface with nothing to focus on (Nicola, 2026-12-04: stub h, flat silicon with a few
        microstructures: the Phenom's autofocus went to 3.3 mm and phnt's sweeps were flat at 500 µm; on the holder's
        machined trench beside it both found 10.3 mm within 5 µm, from 3.3 mm out)."""
        fe = self.prof["ranges"].get("autofocus_false_end_mm")
        at = f" at {field_um:g} µm" if field_um else ""
        return (f"almost no detail to focus on{at}: the surface is flat or featureless here (or the signal too low); "
                "the Phenom's autofocus may fail on it" + (f" (on this instrument it then stops at {fe} mm)" if fe
                                                           else "")
                + ": focus at a smaller field on an edge or a feature, or give the WD (focus.mode fixed_wd)")

    def _field_now_um(self):
        try:
            return round(self.a.hfw()["hfw_m"] * 1e6, 1)
        except Exception:  # noqa: BLE001
            return None
    FOCUS_JUMP_MM = 1.0    # ... or that moved the WD further than this and still ends blurred (M11, 2026-12-04)

    def _focus_check(self, detector: str = "All", tag: str = "") -> dict | None:
        """A small image (512 px, 8 frames) at the field now, scored like a contact-sheet tile (snr, sharpness);
        None when its pixels are not readable. With tag, kept as focus_check_<n>_<tag>.png in the request folder (M11
        at the XL, 2026-12-04: a check scored 0.95 at the Phenom's false end, and its image was not there to see)."""
        from . import analysis, render
        try:
            img = self.a.acquire_sem({"size_px": [512, 512], "frames": 8, "detector": detector}).get("array")
        except Exception as e:  # noqa: BLE001 - a check that cannot be taken: the autofocus stands as it was
            self.log(f"focus check image: {type(e).__name__}: {e}")
            return None
        self.check()
        if img is None:
            return None
        m = analysis.tile_metrics(img)
        if tag:
            try:
                self._checks = getattr(self, "_checks", 0) + 1
                (self.folder / f"focus_check_{self._checks:02d}_{tag}.png").write_bytes(
                    render.png_bytes(render.to_u8(analysis.gray(img))))
            except Exception as e:  # noqa: BLE001 - a picture for people, never a failure
                self.log(f"focus check image not kept: {e}")
        return m

    def focus_curve(self, f: dict, s: dict):
        """phnt's own focus: small fast images over a WD range around the current WD, each scored by its sharpness
        (gradient energy after a 3x3 smoothing, so that the noise does not count as detail); the WD of the best score,
        refined by a parabola through its neighbours."""
        import numpy as np
        wd0 = self.a.wd()["wd_m"]
        r, n = float(f.get("range_mm", 0.3)) * 1e-3, int(f.get("steps", 21))
        lo, hi = (v * 1e-3 for v in self.prof["ranges"]["wd_mm"])
        wds = [min(hi, max(lo, wd0 - r + 2 * r * i / (n - 1))) for i in range(n)]
        acq = {"size_px": [256, 256], "frames": 1, "detector": (s.get("setup") or {}).get("detector", "All")}
        scores = []
        for wd in wds:
            self.check()
            self.a.set_wd(wd)
            img = self.a.acquire_sem(acq).get("array")
            if img is None:
                raise RuntimeError("the focus curve needs the images' pixels, which were not readable")
            a = np.asarray(img, dtype=float)
            if a.ndim == 3:
                a = a.mean(axis=-1)
            scores.append(sharpness(a))
        if r >= 1e-3 and n >= 9:
            # a wide sweep: the sharpest over its trend (2026-12-03: a 4 mm sweep on salt rose to its 1 mm end)
            i, _ = trend_peak([w for w in wds], scores)
        else:
            i = int(np.argmax(scores))
        best = wds[i]
        if 0 < i < n - 1:
            y0, y1, y2 = scores[i - 1], scores[i], scores[i + 1]
            den = y0 - 2 * y1 + y2
            if den < 0:
                best = wds[i] + 0.5 * (y0 - y2) / den * (wds[1] - wds[0])
        got = self.a.set_wd(best)
        edge = i in (0, n - 1)
        out = {"mode": "curve", "curve": [[round(w * 1000, 4), round(v, 3)] for w, v in zip(wds, scores)]}
        lo_s, hi_s = min(scores), max(scores)
        if lo_s > 0 and hi_s / lo_s - 1 < self.FLAT_CURVE:
            # 2026-12-04, stub h at 100-500 µm: curves within 2-4 % end to end, no peak; the trench: 40 %
            out["featureless"] = True
            out["warning"] = (f"the focus curve is flat ({100 * (hi_s / lo_s - 1):.0f} % from its worst to its best): "
                              + self.featureless_hint(self._field_now_um()))
        elif edge:
            out["warning"] = "the sharpest image was at the edge of the range: widen range_mm"
        return got, out

    # ---- the kinds ---------------------------------------------------------------------------------------------
    def _field(self, s: dict, set_: dict) -> dict:
        acq = dict(s.get("acquire") or {})
        acq.setdefault("size_px", [1024, 1024])
        acq.setdefault("frames", 2)
        acq["detector"] = (s.get("setup") or {}).get("detector", "All")
        hfw_um = acq.get("hfw_um") or (acq["pixel_um"] * acq["size_px"][0] if "pixel_um" in acq else None)
        if hfw_um:
            got = self.a.set_hfw(hfw_um * 1e-6)
            self.changed.add("hfw_m")
            if abs(got * 1e6 - hfw_um) > 0.01 * hfw_um:
                raise RuntimeError(f"HFW read back {got * 1e6:.2f} µm after setting {hfw_um} µm (the largest field "
                                   "depends on the WD)")
            set_["hfw_um"] = round(got * 1e6, 3)
        return acq

    def _acquire(self, acq: dict):
        self.check()
        self.a.keep_awake()
        t0 = time.time()
        try:
            res = self.a.acquire_sem(acq)
        except Exception:
            self.check()                   # an abort from the watchdog: a Stop, not a failure
            raise
        self.check()
        return res, round(time.time() - t0, 2)

    def run_image(self, name: str, s: dict) -> dict:
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        pts = s.get("points") or []
        if not pts:
            focus = self.focus(f, s) if f else None
            res, dt, redo = self._acquire_checked(acq, s)
            geo = self._image_geometry(res, acq)
            files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt, "focus": focus,
                                           **({"geometry": geo} if geo else {}), **({"retaken": redo} if redo else {})})
            out = {"ok": True, "kind": "image", "files": files, "setup": set_, "seconds": dt, "meta": res.get("meta"),
                   **({"geometry": geo} if geo else {}), **({"retaken": redo} if redo else {})}
            if focus:
                out["focus"] = focus
            return out
        every = int((f or {}).get("every_n", 0))
        shots = []
        self._partial = {"name": name, "kind": "image", "setup": set_, "points": shots, "of": len(pts)}
        for i, (x, y) in enumerate(pts):
            pos = self.goto(float(x), float(y))
            focus = self.focus(f, s) if f and (i == 0 or (every and i % every == 0)) else None
            res, dt, redo = self._acquire_checked(acq, s)
            pn = f"{name}_p{i + 1:02d}"
            geo = self._image_geometry(res, acq)
            files = self._save(pn, res, {"setup": set_, "acquire": acq, "seconds": dt, "point": pos, "focus": focus,
                                         **({"geometry": geo} if geo else {})})
            shots.append({"point": i + 1, **pos, "files": files, "seconds": dt,
                          **({"focus": focus} if focus else {}), **({"retaken": redo} if redo else {})})
            self.state(point=i + 1, points=len(pts))
        return {"ok": True, "kind": "image", "points": shots, "setup": set_,
                "files": {"png": [p["files"].get("png") for p in shots if p["files"].get("png")]}}

    def run_navcam_offset(self, name: str, s: dict) -> dict:
        """The NavCam overview -> stage mapping (2026.12.04.1): sockets' centres picked on an overview, their stage
        positions from the holder map, an affine fit kept per holder type. Nothing on the instrument moves."""
        from . import images, profile
        c = s.get("calibration") or {}
        t = str(self.prof["instrument"].get("holder_type"))
        sockets = (profile.holder(self.prof, t) or {}).get("sockets") or {}
        pairs = [(float(v[0]), float(v[1]), float(sockets[k]["x_mm"]), float(sockets[k]["y_mm"]))
                 for k, v in (c.get("sockets") or {}).items() if k in sockets]
        fit = images.fit_affine(pairs)
        rec = {**fit, "holder_type": t, "overview": c.get("overview"), "sockets": c.get("sockets"),
               "when": time.strftime("%Y-%m-%d %H:%M:%S"), "request": self.id}
        allm = store.read(images.MAP)
        allm[t] = rec
        store.write(images.MAP, allm)
        out = {"ok": True, "kind": "calibration", "target": "navcam_offset", "holder_type": t, **fit,
               "sockets_used": len(pairs)}
        out["note"] = ("accurate to ~0.05 mm at the holder's face and on the stubs' tops (M9, 2026-12-04); an edge "
                       "seen on the overview (a stub's rim, a chip's side) shows ~0.6 mm inside the real one: pick a "
                       "feature's centre, or aim a little outward")
        if fit["residual_mm"] > 0.5:
            out["warning"] = (f"a socket is {fit['residual_mm']} mm off the fit: check the points picked on the "
                              "overview (each socket's centre) and the holder map; a move from the overview may be "
                              "that far off")
        return out

    def run_navcam(self, name: str, s: dict) -> dict:
        nc = s.get("navcam") or {}
        t0 = time.time()
        if nc.get("overview"):
            res = self.a.navcam_overview()
        else:
            self.need_device("NavCam")
            self.a.keep_awake()
            res = self.a.acquire_navcam(nc.get("size_px") or [912, 912], int(nc.get("frames", 1)))
        self.check()
        dt = round(time.time() - t0, 2)
        files = self._save(name, res, {"navcam": nc, "seconds": dt})
        return {"ok": True, "kind": "navcam", "files": files, "seconds": dt, "meta": res.get("meta")}

    def run_move(self, name: str, s: dict) -> dict:
        self.need_device("Sem")              # moves are made under the SEM (the NavCam's stage reading is not the
        m = s.get("move") or {}             # sample's position)
        x, y = (0.0, 0.0) if m.get("to_home") else (float(m.get("x_um", 0.0)), float(m.get("y_um", 0.0)))
        picked = None
        if m.get("image"):
            # a point picked on an image: its stage position from the image's geometry, as an offset from home
            from . import images
            req, img = str(m["image"]).split("/", 1)
            g = images.geometry(req, img)
            X, Y = images.point_mm(g, m["at"])
            x, y = round((X * 1e-3 - self.home[0]) * 1e6, 2), round((Y * 1e-3 - self.home[1]) * 1e6, 2)
            picked = {"image": m["image"], "at": list(m["at"]), "stage_mm": [round(X, 4), round(Y, 4)]}
        t0 = time.time()
        mode = m.get("mode", "backlash")
        pos = self.goto(x, y, mode)
        out = {"ok": True, "kind": "move", **pos, "seconds": round(time.time() - t0, 2),
               **({"mode": mode} if mode != "backlash" else {}),
               **({"from_image": picked} if picked else {})}
        if m.get("stay") and not m.get("to_home"):
            st = self.a.stage()
            self.home = [st["x_m"], st["y_m"]]
            self.results["home_m"] = list(self.home)
            out["new_home_mm"] = [round(v * 1e3, 4) for v in self.home]
        return out

    # ---- phase 3: montage, series, calibration, particles --------------------------------------------------------
    def _prepare(self, s: dict) -> tuple[dict, dict]:
        """Under the SEM, the setup, the field, the SED and the contrast as for an image; (setup read back, acquire)."""
        self.need_device("Sem")
        set_ = self.setup(s)
        acq = self._field(s, set_)
        if acq["detector"] == "Mix":
            set_["mix"] = self.mix_for(s)
        self.sed_for(acq["detector"])
        cb = self.cb_for(acq["detector"], s)
        if cb:
            set_["auto_contrast"] = cb
        # K2 (2026-12-02): after a switch the WD (remembered, or searched over wide fields) is good to ~0.1 mm: a
        # field narrower than COARSE_WD_UM came out soft. A study with no focus block of its own gets the Phenom's
        # autofocus once there (the question says so)
        if "focus" not in s and getattr(self, "_wd_coarse", False) and \
                self.a.hfw()["hfw_m"] * 1e6 < self.COARSE_WD_UM:
            set_["focus"] = {"why": f"field under {self.COARSE_WD_UM:.0f} µm after the switch",
                             **self.focus({"mode": "auto"}, s)}
        return set_, acq

    COARSE_WD_UM = 200.0
    PREPARED = ("image", "montage", "series", "calibration", "particles", "eds_point", "eds_grid")

    def _image_geometry(self, res: dict, acq: dict) -> dict | None:
        """Where an image lies on the stage (images.py): its centre from the image's own stage reading (or the
        stage's), its field from the pixel size."""
        try:
            meta = res.get("meta") or {}
            st = meta.get("stage_m")
            if not st:
                s_ = self.a.stage()
                st = [s_["x_m"], s_["y_m"]]
            w, h = acq["size_px"]
            pm = (meta.get("pixel_m") or [None])[0]
            fw = pm * 1e6 * w if pm else self._field_um(acq)[0]
            fh = fw * h / w
            return {"top_left_mm": [round(st[0] * 1e3 - fw / 2000.0, 5), round(st[1] * 1e3 + fh / 2000.0, 5)],
                    "extent_um": [round(fw, 3), round(fh, 3)]}
        except Exception:  # noqa: BLE001 - the image is the result; its geometry is a convenience
            return None

    def _field_um(self, acq: dict) -> tuple[float, float]:
        fw = self.a.hfw()["hfw_m"] * 1e6
        w, h = acq["size_px"]
        return fw, fw * h / w

    def run_montage(self, name: str, s: dict) -> dict:
        from . import analysis, plan, render
        set_, acq = self._prepare(s)
        m = s.get("montage") or {}
        nx, ny, _ = plan.montage_grid(s, self.prof)
        fw, fh = self._field_um(acq)
        ov = float(m.get("overlap", 0.15))
        sx, sy = plan.montage_step(fw, fh, ov, self.prof)          # whole multiples of the stage's grid (O7)
        w, h = acq["size_px"]
        px = fw / w
        f = s.get("focus") if "focus" in s else None
        every = int((f or {}).get("every_n", 0))
        order = [(i if j % 2 == 0 else nx - 1 - i, j) for j in range(ny) for i in range(nx)]       # snake
        relief_src = m.get("relief", "brightness")
        topo = {"NorthSouth": {}, "EastWest": {}} if relief_src == "topography" else None
        grid = self._montage_grid_setup(s, acq, m, sx, sy, fw) if m.get("eds_grid") else None
        tiles, at, shots = {}, {}, []
        self._partial = {"name": name, "kind": "montage", "setup": set_, "points": shots, "of": nx * ny}
        spent = {"move": 0.0, "focus": 0.0, "image": 0.0, "save": 0.0, "eds": 0.0}  # where a tile's time goes
        for n, (i, j) in enumerate(order):                                  # (K1: the estimate 4x short)
            x, y = montage_offset(i, j, nx, ny, sx, sy)
            t = [time.time()]
            pos = self.goto(x, y)
            t.append(time.time())
            focus = self.focus(f, s) if f and (n == 0 or (every and n % every == 0)) else None
            t.append(time.time())
            # the first tile checked (the contrast then holds for the mosaic: never changed between tiles)
            if n == 0:
                res, dt, redo = self._acquire_checked(acq, s)
                if redo:
                    self._partial["retaken_first_tile"] = redo
            else:
                res, dt = self._acquire(acq)
            t.append(time.time())
            tn = f"{name}_t{j + 1:02d}_{i + 1:02d}"
            files = self._save(tn, res, {"setup": set_, "acquire": acq, "seconds": dt, "tile": [i, j], "point": pos,
                                         "focus": focus})
            if res.get("array") is not None:
                tiles[(i, j)] = analysis.gray(res["array"])
            t.append(time.time())
            if grid:
                # the tile's own grid, the beam parked on its points while the tile is under it (phase 7 step 5)
                gx, gy = len(grid["xs"]), len(grid["ys"])

                def each(done, i_, j_, n_=n):
                    self.state(point=n_ + 1, points=nx * ny, tile_spectra=[done, gx * gy])
                cube, _, grid["total"], beam, done = self._count_grid(s, acq, grid["xs"], grid["ys"], grid["e"], each,
                                                                      grid["total"])
                grid["first_beam"] = grid["first_beam"] or beam
                grid["points"] += done
                for (i_, j_), c in cube.items():
                    grid["cube"][(n, i_, j_)] = c
            t.append(time.time())
            secs = {k: round(t[q + 1] - t[q], 2) for q, k in enumerate(spent) if k != "eds" or grid}
            for k in secs:
                spent[k] += secs[k]
            at[(i, j)] = pos["at_um"]
            shots.append({"point": n + 1, "tile": [i, j], **pos, "files": files, "seconds": secs,
                          **({"focus": focus} if focus else {})})
            self.state(point=n + 1, points=nx * ny)
        if topo is not None:
            # the BSD's difference images in passes of their own after the normal tiles, each with its own contrast
            # set once (2026-12-03, 2026.12.03.5: taken between the tiles with the normal image's contrast, EastWest
            # came out black and the normal tiles' brightness wandered, gains 0.59-1.47)
            spent["image"] += self._topo_passes(name, acq, order, nx, ny, sx, sy, topo, shots)
        eds_out = self._montage_maps(name, grid, order, nx, ny, spent["eds"]) if grid else None
        redo0 = self._partial.get("retaken_first_tile")
        out = {"ok": True, "kind": "montage", **({"retaken_first_tile": redo0} if redo0 else {}),
               "tiles": [nx, ny], "field_um": [round(fw, 3), round(fh, 3)],
               "step_um": [round(sx, 3), round(sy, 3)],
               "overlap_um": [round(fw - sx, 2), round(fh - sy, 2)], "pixel_um": round(px, 5), "setup": set_,
               "tile_files": [p["files"].get("tiff") for p in shots],
               "seconds_in": {k: round(v, 1) for k, v in spent.items() if k != "eds" or grid}}
        if eds_out:
            out["eds"] = {k: v for k, v in eds_out.items() if not k.startswith("_")}
            for wn in eds_out.get("_warnings", []):
                out.setdefault("warnings", []).append(wn)
        if len(tiles) != nx * ny:
            out["warning"] = "some tiles' pixels were not readable: no mosaic (the tiles are saved)"
            return out
        # nominal positions (image px, rows down) from the stage positions read back
        nominal = {k: ((v[0] - at[(0, 0)][0]) / px, -(v[1] - at[(0, 0)][1]) / px) for k, v in at.items()}
        t0 = time.time()
        # a measured overlap may differ from the stage's read-back by at most 10 µm (the stage's own error: a few µm)
        # and an overlap is judged false only beyond 3 µm (or 3 px) from what the others and the stage give
        st = analysis.stitch(tiles, nominal, (h, w), blend_max_px=MOSAIC_MAX_PX, max_shift_px=10.0 / px,
                             tolerance_px=max(3.0, 3.0 / px))
        mosaic = st.pop("mosaic")
        scale = st.pop("mosaic_scale")
        used, pos = st.pop("tiles"), st.pop("pos")
        ref = next(iter(tiles.values()))
        lo, hi = float(min(t.min() for t in tiles.values())), float(max(t.max() for t in tiles.values()))
        m8 = np.clip((mosaic - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8) if ref.max() <= 255 else \
            np.clip((mosaic - lo) / max(hi - lo, 1e-9) * 65535, 0, 65535).astype(np.uint16)
        render.tiff(self.folder / f"{name}.tiff", m8)
        pv = render.preview(m8, 2048)
        render.png(self.folder / f"{name}.png", render.scale_bar(pv, px * scale * m8.shape[1] / pv.shape[1]))
        # the contact sheet: the tiles as laid out, numbered in reading order, each with its numbers, to choose
        # regions from in one look (phase 5); each tile's stage offset to go back to it
        choice, labels = [], {}
        for (i, j), t in sorted(tiles.items(), key=lambda kv_: (kv_[0][1], kv_[0][0])):
            n = j * nx + i + 1
            mt = analysis.tile_metrics(t)
            labels[(i, j)] = (n, f"S{mt['sharpness']:.2f} N{mt['snr']:.0f} C{mt['contrast']:.2f} "
                                 f"F{mt['coverage'] * 100:.0f}%")
            choice.append({"n": n, "tile": [i, j], "offset_um": at[(i, j)], **mt})
        try:
            render.png(self.folder / f"{name}_sheet.png", render.contact_sheet(tiles, nx, ny, labels))
            out["sheet"] = {"png": f"{name}_sheet.png", "tiles": choice,
                            "legend": "S sharpness, noise discounted (0 noise or blur, ~0.3 some edges, ~1 dense "
                                      "crisp detail), N signal to noise (under ~10: mostly noise: more frames or "
                                      "focus), C contrast (0-1), F coverage (bright material, %); offset_um: the "
                                      "tile's centre from home (a survey: from the stub's centre)"}
            noisy = [c["n"] for c in choice if c["snr"] < 10 or c["sharpness"] < 0.05]
            if len(noisy) > len(choice) // 2:
                out.setdefault("warnings", []).append(
                    f"tiles {noisy} are mostly noise or blur (N under 10 or S under 0.05): focus at a smaller field "
                    "and more frames before choosing regions (2026-12-03, the paper at 5.3 kV)")
        except Exception as e:  # noqa: BLE001 - the mosaic is the result
            out.setdefault("warnings", []).append(f"no contact sheet: {type(e).__name__}: {e}")
        files = {"tiff": f"{name}.tiff", "png": f"{name}.png", "json": f"{name}.json"}
        # where the mosaic lies on the stage: its top-left corner from tile (0, 0)'s centre (read back) and the fitted
        # positions; a point on any copy of it is gone to by its fractions (images.py)
        xs, ys = [p_[0] for p_ in pos.values()], [p_[1] for p_ in pos.values()]
        x0, y0 = math.floor(min(xs)), math.floor(min(ys))
        full_wh = [int(math.ceil(max(xs) - x0)) + w, int(math.ceil(max(ys) - y0)) + h]
        a0 = at[(0, 0)]
        tl_um = (a0[0] + (x0 - w / 2) * px, a0[1] - (y0 - h / 2) * px)
        geo = {"top_left_mm": [round(self.home[0] * 1e3 + tl_um[0] / 1000.0, 5),
                               round(self.home[1] * 1e3 + tl_um[1] / 1000.0, 5)],
               "extent_um": [round(full_wh[0] * px, 3), round(full_wh[1] * px, 3)]}
        out["geometry"] = geo
        # the mosaic at the tiles' own resolution, beside the one capped at 4096 px (2026-12-03: the 100-tile penny
        # mosaic was 9000 px across at full resolution, its single image 3006 px)
        if scale > 1 and m.get("full_res", True):
            if max(full_wh) <= FULL_MAX_PX:
                try:
                    t1 = time.time()
                    full = analysis.blend_to(used, pos, (h, w), lo, hi, m8.dtype.type)
                    render.tiff(self.folder / f"{name}_full.tiff", full)
                    files["full_tiff"] = f"{name}_full.tiff"
                    out["full_res"] = {"px": full_wh, "pixel_um": round(px, 5), "seconds": round(time.time() - t1, 1)}
                    del full
                except MemoryError:
                    out.setdefault("warnings", []).append("no full-resolution mosaic: not enough memory (the tiles "
                                                          "are saved)")
            else:
                out.setdefault("warnings", []).append(
                    f"no full-resolution mosaic: {full_wh[0]} x {full_wh[1]} px is over {FULL_MAX_PX} px (the tiles "
                    "are saved)")
        layers = None
        if eds_out:
            files.update(eds_out["files"])
        if eds_out and eds_out.get("_values"):
            try:
                from . import overlay
                idx = overlay.montage_index(m8.shape, pos, order, (h, w), scale, grid["xs"], grid["ys"],
                                            grid["aw"], grid["ah"])
                gx, gy = len(grid["xs"]), len(grid["ys"])
                ov_sum, layers = overlay.write_montage(
                    self.folder, name, f"{name} ({self.folder.name})", m8, eds_out["_values"], idx,
                    f"{nx} x {ny} tiles of {gx} x {gy} points", geo["extent_um"], files,
                    cell_um=fw * grid["aw"] / gx)
                if ov_sum:
                    out["overlay"] = ov_sum
                overlay.write_counts(self.folder, name, f"{name} ({self.folder.name})", m8, eds_out["_counts"], idx,
                                     f"{nx} x {ny} tiles of {gx} x {gy} points", geo["extent_um"], files)
            except Exception as e:  # noqa: BLE001 - the maps stand without their picture
                out.setdefault("warnings", []).append(f"no element overlay: {type(e).__name__}: {e}")
        if relief_src != "none":
            try:
                rel = self._relief(name, m8, topo, pos, (h, w), geo["extent_um"], relief_src, layers)
                files.update(rel.pop("files"))
                for wn in rel.get("warnings", []):
                    out.setdefault("warnings", []).append(f"relief: {wn}")
                out["relief"] = rel
            except Exception as e:  # noqa: BLE001 - the mosaic is the result
                out.setdefault("warnings", []).append(f"no 3D relief: {type(e).__name__}: {e}")
        side = {"study": name, "montage": {**out, **st, "mosaic_scale": scale, "mosaic_px": list(m8.shape[::-1]),
                                           "mosaic_pixel_um": round(px * scale, 5)}, "tiles": shots}
        store.write_json(self.folder / f"{name}.json", side)
        out.update(files=files,
                   mosaic_px=list(m8.shape[::-1]), mosaic_pixel_um=round(px * scale, 5),
                   stitch={"measured_pairs": st["measured_pairs"], "all_pairs": st["all_pairs"],
                           "rejected_pairs": st["rejected_pairs"], "residual_px": st["residual_px"],
                           "flat_field": st["flat_field"], "tile_gains": st.get("gains"),
                           "seconds": round(time.time() - t0, 1)},
                   points=shots)
        return out

    def _montage_grid_setup(self, s, acq, m, sx, sy, fw) -> dict:
        """A montage's grids (phase 7 step 5): each tile's grid covers its own share of the montage, one step of it
        (aw = step / width; the height likewise, at most the live view's frame, where the spots are set): the grids
        meet between tiles and no point is counted twice."""
        self._eds_ready()
        e = self._eds_settings(s)
        gx, gy = (int(v) for v in m["eds_grid"])
        frame = self._spot_frame(s, acq) or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        aw = sx / fw
        want = sy / fw
        ah = min(want, frame[1] / frame[0])
        kv = self.a.high_tension()["kv"]
        self._eds_view()
        return {"e": e, "kv": kv, "corr": self.eds_corr(kv), "aw": aw, "ah": ah, "want_ah": want,
                "xs": [(-aw / 2 + (i + 0.5) * aw / gx) for i in range(gx)],
                "ys": [(-ah / 2 + (j + 0.5) * ah / gy) for j in range(gy)],
                "cube": {}, "total": None, "points": 0, "first_beam": None, "field_um": [fw]}

    def _montage_maps(self, name, grid, order, nx, ny, seconds) -> dict | None:
        """The montage's element maps: the elements from the sum of every tile's points (or those given), each point
        fitted with them; <name>_maps.npy (element, tile in snake order, row, column), <name>_maps.json, the sum's
        spectrum. Returns the results' eds block, with _values {element: (points,)} for the overlays."""
        from . import eds
        if not grid["cube"] or grid["total"] is None:
            return None
        e, kv, corr = grid["e"], grid["kv"], grid["corr"]
        gx, gy = len(grid["xs"]), len(grid["ys"])
        self._learn_point_time(seconds, grid["points"], e)
        total = dict(grid["total"], kv=grid["total"].get("kv") or kv)
        r_sum = eds.analyse(total, elements=e["elements"], corr=corr)
        names = sorted({fa["element"] for fa in r_sum["families"] if fa["detected"]} | set(e["elements"] or []))
        fitted = self._fit_points(grid["cube"], total, names, corr, r_sum["_bg"])
        n_pts = len(order) * gx * gy
        values = {el: np.zeros(n_pts) for el in names}
        counts = np.zeros(n_pts)
        for (n, i, j), c in grid["cube"].items():
            counts[n * gx * gy + j * gx + i] = float(c.sum())
        for el, got in fitted.items():
            for (n, i, j), v in got.items():
                values[el][n * gx * gy + j * gx + i] = v
        np.save(self.folder / f"{name}_maps.npy", np.stack([values[el].reshape(len(order), gy, gx) for el in names])
                if names else np.zeros((0, len(order), gy, gx)))
        store.write_json(self.folder / f"{name}_maps.json", {
            "study": name, "elements": names, "tiles": [nx, ny], "tile_order": [list(k) for k in order],
            "grid": [gx, gy], "spots_x": grid["xs"], "spots_y": grid["ys"],
            "area": [round(grid["aw"], 4), round(grid["ah"], 4)],
            "maps": {el: [round(float(v), 1) for v in values[el]] for el in names},
            "counts": [int(v) for v in counts]})
        o = self._spectrum_out(f"{name}_sum", total, kv, e,
                               f"{name}: sum of {nx} x {ny} tiles x {gx} x {gy} points, {kv:g} kV")
        o.pop("_result")
        fw = grid["field_um"][0]
        out = {"elements": names, "grid": [gx, gy], "points": grid["points"], "live_s": e["live_s"],
               "area": [round(grid["aw"], 4), round(grid["ah"], 4)], "cell_um": round(fw * grid["aw"] / gx, 3),
               "seconds": round(seconds, 1), "beam": grid["first_beam"],
               "sum": {k: v for k, v in o.items() if k != "files"},
               "range_per_point": {el: [round(float(values[el].min()), 1), round(float(values[el].max()), 1)]
                                   for el in names},
               "files": {"maps_npy": f"{name}_maps.npy", "maps_json": f"{name}_maps.json",
                         "sum_msa": o["files"]["msa"], "sum_png": o["files"]["png"]},
               "_values": values, "_counts": counts}
        from . import overlay
        out["counts_per_point"], cwarn = overlay.low_counts(counts, values)
        out["_warnings"] = [cwarn] if cwarn else []
        if grid["ah"] < grid["want_ah"] - 1e-6:
            out["_warnings"] += [
                f"each tile's grid covers {grid['ah'] / grid['want_ah']:.0%} of the tile's share in height (the spots "
                "stay inside the live view's frame): a band between tile rows has no points; tiles of the live "
                "view's shape (acquire.size_px [1920, 1200]) would cover it all"]
        return out

    def _topo_passes(self, name, acq, order, nx, ny, sx, sy, topo, shots) -> float:
        """Each difference mode over all the tiles, snake order: the live view on that mode and the Phenom's automatic
        contrast once at the first tile, then held for every tile (one contrast for the whole mosaic). Returns the
        seconds spent imaging."""
        from . import analysis
        t_img, k = 0.0, 0
        for det in ("EastWest", "NorthSouth"):
            got = topo[det]
            for n, (i, j) in enumerate(order):
                x, y = montage_offset(i, j, nx, ny, sx, sy)
                self.goto(x, y)
                if n == 0:
                    cb = self.cb_for(det, {"setup": {"auto_contrast": True}})
                    if cb:
                        topo.setdefault("_contrast", {})[det] = cb
                res, dt = self._acquire({**acq, "detector": det})
                t_img += dt
                tn = f"{name}_t{j + 1:02d}_{i + 1:02d}_{det.lower()}"
                try:
                    self.a.save(res, self.folder / f"{tn}.tiff")
                except Exception as e:  # noqa: BLE001 - kept in memory for the relief
                    self.log(f"{tn}: TIFF not saved ({type(e).__name__}: {e})")
                if res.get("array") is not None:
                    got[(i, j)] = analysis.gray(res["array"])
                k += 1
                self.state(point=len(order) + k, points=3 * len(order))
        return t_img

    def _relief(self, name, m8, topo, pos, tile_hw, extent_um, source, layers=None) -> dict:
        """The montage's 3D relief: heights from its brightness, or from the BSD's NorthSouth and EastWest mosaics
        (placed where the tiles were stitched); <name>_relief.png (the mosaic lit by its heights, to look at) and
        <name>_3d.html (to turn in a browser; nothing loaded from the network)."""
        from . import analysis, relief, render
        t0 = time.time()
        h, w = tile_hw
        files, extra = {}, {}
        sc = extent_um[0] / 1536.0
        if source == "topography":
            dets = [d for d in ("NorthSouth", "EastWest") if d in topo]
            if any(len(topo[d]) != len(pos) for d in dets):
                raise RuntimeError("the NorthSouth or EastWest images of some tiles were not readable")
            xs = [p_[0] for p_ in pos.values()]
            ys = [p_[1] for p_ in pos.values()]
            f = max(1, math.ceil(max(max(xs) - min(xs) + w, max(ys) - min(ys) + h) / 1024))
            sp = {k: (v[0] / f, v[1] / f) for k, v in pos.items()}
            mos = {}
            for det in dets:
                # each tile's own offset and tilt taken out (its contrast, and the detector's view across the
                # field), so that the slopes join without steps
                small = {k: relief.detrend(analysis.shrink(v, f)) for k, v in topo[det].items()}
                mos[det] = analysis.blend(small, sp, next(iter(small.values())).shape)
                render.png(self.folder / f"{name}_{det.lower()}.png",
                           render.scale_bar(render.to_u8(render.preview(mos[det], 1536)), sc))
                files[f"{det.lower()}_png"] = f"{name}_{det.lower()}.png"
            # the BSD's own check: a difference image that is the normal image over again means a segment pair
            # gives (almost) no signal (2026-12-03, the XL: C and D ~1/200 of A and B, NorthSouth = A + B)
            normal = analysis.shrink(m8, max(1, round(m8.shape[0] / mos[dets[0]].shape[0])))
            use = {}
            for det in dets:
                c = relief.likeness(mos[det], normal)
                extra.setdefault("likeness_to_normal", {})[det] = round(c, 3)
                if c > relief.DEAD_PAIR_LIKENESS:
                    extra.setdefault("warnings", []).append(
                        f"{det} is the normal image over again (likeness {c:.2f}): one pair of the BSD's segments "
                        "gives little or no signal; it is left out of the heights. A detector matter for service "
                        "(check the single segments A-D)")
                else:
                    use[det] = mos[det]
            if not use:
                raise RuntimeError("neither difference image follows the slopes: " + "; ".join(extra["warnings"]))
            z = relief.from_slopes(use.get("NorthSouth"), use.get("EastWest"), n=relief.SHADE_GRID)
            if len(use) == 1:
                extra["one_direction"] = ("heights from the " + next(iter(use)) + " slope only: relief across it is "
                                          "seen, relief along it is smoothed")
        else:
            z = relief.from_brightness(m8, n=relief.SHADE_GRID)
        np.save(self.folder / f"{name}_heights.npy", z)                  # for phnt overlay (2026.12.05.5)
        files["heights_npy"] = f"{name}_heights.npy"
        render.png(self.folder / f"{name}_height.png", render.scale_bar(relief.height_image(z), extent_um[0] / z.shape[1]))
        pv = relief.shaded(m8, z, extent_um)
        render.png(self.folder / f"{name}_relief.png", render.scale_bar(pv, extent_um[0] / pv.shape[1]))
        note = None
        if layers:
            note = ("Colours: EDS net counts per point (" + ", ".join(layers["names"]) + "), a grid on each tile, no "
                    "quantification." + (" " + extra["one_direction"][0].upper() + extra["one_direction"][1:] + "."
                                         if extra.get("one_direction") else ""))
        html = relief.page(m8, z, extent_um, f"{name} ({self.folder.name})", source, note=note, layers=layers)
        (self.folder / f"{name}_3d.html").write_text(html, encoding="utf-8")
        files.update(relief_png=f"{name}_relief.png", height_png=f"{name}_height.png", html=f"{name}_3d.html")
        return {"source": source, "files": files, **extra,
                **({"contrast": topo["_contrast"]} if source == "topography" and topo.get("_contrast") else {}),
                "html_mb": round(len(html) / 1e6, 2), "seconds": round(time.time() - t0, 1),
                "note": ("heights from the BSD's difference images, relative (not calibrated)"
                         if source == "topography" else
                         "heights from the brightness: a shaded-relief picture, not a measurement")}

    def _wait_until(self, t_end: float):
        """Waits (checking STOP) until t_end; a long wait lets go of exclusive access so the UI is usable."""
        long = t_end - time.time() > 10.0 and self._exclusive
        if long:
            self.a.exclusive_release()
            self._exclusive = False
        try:
            while time.time() < t_end:
                self.check()
                time.sleep(min(0.25, max(0.0, t_end - time.time())))
        finally:
            if long:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True
        self.check()

    def run_series(self, name: str, s: dict) -> dict:
        from . import analysis
        set_, acq = self._prepare(s)
        sr = s.get("series") or {}
        count, interval = int(sr.get("count", 1)), float(sr.get("interval_s", 0.0))
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        fw, _ = self._field_um(acq)
        px = fw / acq["size_px"][0]
        shots, first = [], None
        self._partial = {"name": name, "kind": "series", "setup": set_, "points": shots, "of": count}
        t0 = time.time()
        for k in range(count):
            if k and interval:
                self._wait_until(t0 + k * interval)
            if k == 0:                       # the first checked; the contrast then holds for the series
                res, dt, redo = self._acquire_checked(acq, s)
                if redo:
                    self._partial["retaken_first"] = redo
            else:
                res, dt = self._acquire(acq)
            sn = f"{name}_{k + 1:03d}"
            arr = res.get("array")
            rec = {"index": k + 1, "t_s": round(time.time() - t0, 2), "seconds": dt}
            if arr is not None:
                g = analysis.gray(arr)
                rec["mean"] = round(float(g.mean()), 3)
                # an image mostly at its top or bottom value: nothing to match (2026-12-04, M10a on stub h: the
                # field charged under the live scan between the images, white from the 7th on, and the white images
                # matched each other: "0 µm drift")
                clip = float(max((g >= g.max()).mean(), (g <= g.min()).mean())) \
                    if np.issubdtype(np.asarray(arr).dtype, np.integer) else 0.0
                if clip > 0.25:
                    rec["clipped"] = round(clip, 3)
                elif first is None:
                    first = g
                    rec["drift_um"] = [0.0, 0.0]
                else:
                    # noisy, soft frames at high magnification: binned and low-passed (K2: phase_corr failed)
                    pc = analysis.drift_shift(first, g)
                    # the image content moved by (dx, dy) px: the sample drifted the other way in the view
                    rec["drift_um"] = [round(-pc["dx"] * px, 4), round(pc["dy"] * px, 4)]
                    rec["match"] = round(pc["strength"], 1)
                    rec["spread_um"] = round(pc["spread_px"] * px, 4)
            rec["files"] = self._save(sn, res, {"setup": set_, "acquire": acq, **rec})
            shots.append(rec)
            self.state(point=k + 1, points=count)
        out = {"ok": True, "kind": "series", **({"retaken_first": self._partial["retaken_first"]}
                                               if self._partial.get("retaken_first") else {}),
               "count": count, "interval_s": interval, "setup": set_, "images": shots,
               "files": {"png": [r["files"].get("png") for r in shots if r["files"].get("png")]}}
        if focus:
            out["focus"] = focus
        measured = [r for r in shots if "drift_um" in r]
        if len(measured) > 1:
            last = measured[-1]
            d = last["drift_um"]
            mins = max(last["t_s"] / 60.0, 1e-9)
            out["drift"] = {"total_um": [d[0], d[1]], "um": round(math.hypot(*d), 4),
                            "um_per_min": round(math.hypot(*d) / mins, 4),
                            **({"to_image": last["index"]} if last is not shots[-1] else {})}
        if len(shots) > 1 and shots[0].get("mean"):
            out["brightness_change"] = round(shots[-1]["mean"] / shots[0]["mean"] - 1, 4)
        clipped = [r["index"] for r in shots if r.get("clipped")]
        if clipped:
            out["clipped_images"] = clipped
            w = (f"series {name}: image(s) {', '.join(map(str, clipped))} of {len(shots)} mostly white or black "
                 f"(the mean {shots[0].get('mean')} -> {shots[-1].get('mean')}): nothing to measure there; a "
                 "brightening field charges under the live scan between the images: a wider field, a lower kV or "
                 "spot, or charge reduction")
            out["warnings"] = out.get("warnings", []) + [w]
            self.results.setdefault("warnings", []).append(w)
        return out

    def run_calibration(self, name: str, s: dict) -> dict:
        from . import analysis
        c = s.get("calibration") or {}
        t = c.get("target")
        if t == "eds_energy":
            return self.run_eds_energy(name, s)
        if t == "navcam_offset":
            return self.run_navcam_offset(name, s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        fw, fh = self._field_um(acq)
        px = fw / acq["size_px"][0]

        def shot(tag, x, y):
            pos = self.goto(x, y)
            res, dt = self._acquire(acq)
            files = self._save(f"{name}_{tag}", res, {"setup": set_, "acquire": acq, "point": pos})
            if res.get("array") is None:
                raise RuntimeError("the calibration needs the images' pixels, which were not readable")
            return analysis.gray(res["array"]), pos, files
        out = {"ok": True, "kind": "calibration", "target": t, "setup": set_, "pixel_um_reported": round(px, 6)}
        if focus:
            out["focus"] = focus
        if t == "grid":
            pitch = float(c["pitch_um"])
            g0, p0, f0 = shot("0", 0.0, 0.0)
            gp = analysis.grid_period(g0, pitch / px)
            if not gp["ok"]:
                # what the lines that were found say the pitch is (K3: a 6.5 µm scale given as 5 µm)
                seen = [p_ * px for p_, n_ in zip((gp["period_x_px"], gp["period_y_px"]), gp["lines_found"])
                        if p_ and n_ >= 3]
                looks = f"; the lines found are {', '.join(f'{v:.2f}' for v in seen)} µm apart" if seen else ""
                why = (f"lines midway between them: the grid's pitch looks like {pitch / 2:g} µm"
                       if gp.get("midway", 0) >= 0.5 else
                       f"lines {gp['lines']} of {gp['lines_found']}, periods {gp['period_x_px']}/{gp['period_y_px']} px, "
                       f"expected {pitch / px:.1f}{looks}")
                raise RuntimeError(f"no {pitch} µm grid found in the image ({why}): check the pitch, the field "
                                   "(several grid periods across) and the focus")
            meas = pitch / gp["period_px"]
            d = 0.25 * fw
            gx, px_, fx = shot("x", d, 0.0)
            gy, py_, fy = shot("y", 0.0, d)
            ax = analysis.phase_corr(g0, gx)
            ay = analysis.phase_corr(g0, gy)
            # what the image saw, in stage axes: the content moved (dx, dy) px, so the stage moved (-dx, +dy) px
            # (stage +y is up in the image); compared with the move the stage read back (its own error is not the
            # image's): scale and the angle between them
            def axis(pc, p):
                seen = (-pc["dx"] * meas, pc["dy"] * meas)
                mv = (p["at_um"][0] - p0["at_um"][0], p["at_um"][1] - p0["at_um"][1])
                ang = math.degrees(math.atan2(mv[0] * seen[1] - mv[1] * seen[0], mv[0] * seen[0] + mv[1] * seen[1]))
                return {"moved_um": round(math.hypot(*mv), 3), "seen_um": round(math.hypot(*seen), 3),
                        "scale": round(math.hypot(*seen) / max(math.hypot(*mv), 1e-9), 5), "angle_deg": round(ang, 3),
                        "match": round(pc["strength"], 1)}
            out.update(grid={"pitch_um": pitch, **gp},
                       pixel_um_measured=round(meas, 6), pixel_scale_error=round(px / meas - 1, 5),
                       stage_x=axis(ax, px_), stage_y=axis(ay, py_),
                       files={"png": [f0.get("png"), fx.get("png"), fy.get("png")]})
            note = []
            if abs(out["pixel_scale_error"]) > 0.02:
                note.append(f"the reported pixel size is {out['pixel_scale_error'] * 100:+.1f} % off the grid's")
            if abs(gp["angle_deg"]) > 1.0:
                note.append(f"the grid is rotated {gp['angle_deg']:+.2f}° in the image")
            if note:
                out["notes"] = note
        elif t == "stage_repeatability":
            dist = float(c.get("distance_um", 1000.0))
            reps = int(c.get("repeats", 5))
            g0, p0, f0 = shot("home_00", 0.0, 0.0)
            back = []
            for r in range(reps):
                self.goto(dist, 0.0)
                gr, pr, fr = shot(f"home_{r + 1:02d}", 0.0, 0.0)
                pc = analysis.phase_corr(g0, gr)
                back.append({"repeat": r + 1, "offset_um": [round(-pc["dx"] * px, 4), round(pc["dy"] * px, 4)],
                             "read_back_um": pr["at_um"], "match": round(pc["strength"], 1)})
                self.state(point=r + 1, points=reps)
            errs = [math.hypot(*b["offset_um"]) for b in back]
            out.update(distance_um=dist, repeats=reps, returns=back,
                       max_um=round(max(errs), 4), rms_um=round(math.sqrt(sum(e * e for e in errs) / len(errs)), 4),
                       pixel_um=round(px, 5))
        else:
            raise RuntimeError(f"calibration target {t} is not run yet")
        try:
            cal = store.read("calibration.json")
            cal[t] = {**{k: v for k, v in out.items() if k not in ("files", "returns", "setup")},
                      "request": self.id, "time": time.time()}
            store.write_json(store.path("calibration.json"), cal)
        except Exception as e:  # noqa: BLE001
            self.log(f"calibration.json: {e}")
        return out

    def run_particles(self, name: str, s: dict) -> dict:
        from . import analysis, render
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        p = s.get("particles") or {}
        res, dt, _ = self._acquire_checked(acq, s)
        files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt})
        if res.get("array") is None:
            raise RuntimeError("the particle analysis needs the image's pixels, which were not readable")
        meta = res.get("meta") or {}
        px = (meta.get("pixel_m") or [None])[0]
        px_um = px * 1e6 if px else self._field_um(acq)[0] / acq["size_px"][0]
        r = analysis.particles(res["array"], px_um, p.get("threshold", "auto"), float(p.get("min_diameter_um", 1.0)),
                               bool(p.get("exclude_edge", True)), int(p.get("max_particles", 200)))
        lab = r.pop("labels")
        eds_summary = None
        if s.get("eds") is not None and r["particles"]:
            eds_summary = self.particles_eds(name, s, r["particles"], px_um * acq["size_px"][0], acq)
        st = self.a.stage()
        for q in r["particles"]:            # the stage position of each particle (image y down = stage -y)
            q["stage_mm"] = [round(st["x_m"] * 1e3 + q["dx_um"] / 1000, 5), round(st["y_m"] * 1e3 - q["dy_um"] / 1000, 5)]
            q["offset_um"] = [round((st["x_m"] - self.home[0]) * 1e6 + q["dx_um"], 3),
                              round((st["y_m"] - self.home[1]) * 1e6 - q["dy_um"], 3)] if self.home else None
        cols = ("n", "diameter_um", "major_um", "minor_um", "aspect", "angle_deg", "area_um2", "x_px", "y_px",
                "stage_x_mm", "stage_y_mm") + (("elements",) if eds_summary else ())
        lines = [",".join(cols)]
        for n, q in enumerate(r["particles"], 1):
            row = [n, q["diameter_um"], q["major_um"], q["minor_um"], q["aspect"], q["angle_deg"], q["area_um2"],
                   q["x_px"], q["y_px"], q["stage_mm"][0], q["stage_mm"][1]]
            if eds_summary:
                row.append(" ".join((q.get("eds") or {}).get("elements") or []))
            lines.append(",".join(str(v) for v in row))
        (self.folder / f"{name}_particles.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        over = analysis.outline(res["array"], lab, {q["label"] for q in r["particles"]})
        render.png(self.folder / f"{name}_outlines.png", render.preview(over, 1024))
        for q in r["particles"]:
            q.pop("label", None)
        store.write_json(self.folder / f"{name}_particles.json", {"study": name, "pixel_um": px_um, **r})
        out = {"ok": True, "kind": "particles", "setup": set_, "seconds": dt, "pixel_um": round(px_um, 5),
               "stats": r["stats"], "threshold": r["threshold"], "dropped": {"edge": r["edge_dropped"],
                                                                              "small": r["small_dropped"],
                                                                              "over_max": r["more_than_max"]},
               "largest": r["particles"][:10],
               "files": {**files, "csv": f"{name}_particles.csv", "outlines": f"{name}_outlines.png",
                         "particles": f"{name}_particles.json"}}
        if eds_summary:
            out["eds"] = eds_summary
        if focus:
            out["focus"] = focus
        return out

    # ---- phase 4: EDS ------------------------------------------------------------------------------------------
    CALIBRATION = "eds_calibration.json"     # the energy axis' correction per kV (an eds_energy calibration)

    BUSY = "the EDS detector is in use by another application (the Phenom UI's EDS?): stop it there, then run again"

    def _eds_ready(self):
        try:
            st = self.a.spectrometer() or {}
        except Exception as e:  # noqa: BLE001 - PyPhenom's 'Access denied trying to open Spectrometer device'
            if "Access denied" in str(e) or "another application" in str(e) or "in use" in str(e):
                raise RuntimeError(self.BUSY) from None
            raise
        if st.get("acquiring"):
            raise RuntimeError("the EDS detector is counting for someone else (a spectrum started in the Phenom UI?)")
        try:
            self._eds_vacuum = (self.a.charge_reduction() or {}).get("target") or "Off"
        except Exception:  # noqa: BLE001 - only for a warning
            self._eds_vacuum = None
        t = st.get("temperature_k")
        if t is not None and t > 245.0:
            raise RuntimeError(f"the EDS detector is not cold yet ({t} K; it works at ~235 K)")

    EDS_SETTLE_S = 0.5      # after parking the beam, before counting (the Phenom UI waits ~0.5 s, 2026-11-23)
    EDS_SETTLE_GRID_S = 0.1  # a grid's later points

    def _spot_frame(self, s: dict, acq: dict):
        """The scan frame the spots are set in. "live" (default since L2, 2026-12-02): the live view's own, as the
        Phenom UI's spots (which parked: C 79 %, O 21 % on carbon) while phnt's, set in the image's 1024 x 1024
        frame, read back Spot yet gave the field's spectrum. "image": the study's image size (2026.12.02.5-.14)."""
        if ((s.get("eds") or {}).get("spot_frame") or "live") == "image":
            return acq["size_px"]
        return None

    def _park(self, x: float, y: float, size_px, settle_s: float | None = None) -> dict:
        """The beam parked at (x, y) for a spot spectrum, and what the Phenom reads back: the scan mode must read
        Spot (waited for up to 3 s), then EDS_SETTLE_S more. L2 at the XL (2026-12-02): spot spectra on a crystal
        and on bare carbon came out alike, as if the field were still scanned; the readback says what happened."""
        t0 = time.time()
        frame = size_px
        if not frame:                       # the live view's frame, as the spots were placed in it
            try:
                now = self.a.viewing_mode()
            except Exception:  # noqa: BLE001 - the profile's then
                now = {}
            frame = now.get("size_px") if now.get("scan_mode") == "Imaging" else None
            frame = frame or self.prof["ranges"].get("live_view_px") or [960, 540]
        seen = self.a.eds_spot([x, y], size_px)
        while seen.get("scan_mode") != "Spot" and time.time() - t0 < 3.0:
            time.sleep(0.1)
            seen = self.a.viewing_mode()
        time.sleep(self.EDS_SETTLE_S if settle_s is None else settle_s)
        try:
            sem = self.a.sem_mode()
        except Exception:  # noqa: BLE001 - a readback for the record only
            sem = None
        beam = {"scan_mode": seen.get("scan_mode"), "center": [round(float(c), 4) for c in seen.get("center") or []],
                "size_px": seen.get("size_px"), "scale": seen.get("scale"), "frames": seen.get("frames"),
                "frame_px": list(frame), "supported": seen.get("supported"), "sem_mode": sem,
                "waited_s": round(time.time() - t0, 2)}
        fw, fh = list(frame)[:2]
        if abs(y) > 0.5 * fh / fw + 1e-9 or abs(x) > 0.5 + 1e-9:
            raise RuntimeError(f"spot [{x}, {y}] is outside the scanned frame ({fw} x {fh}: |y| up to "
                               f"{0.5 * fh / fw:.3f} of the width); keep spots inside it, or eds.spot_frame: "
                               "\"image\"")
        if seen.get("scan_mode") != "Spot":
            raise RuntimeError(f"the beam is not parked: the scan mode reads {seen.get('scan_mode')} after "
                               f"{beam['waited_s']} s (asked: Spot at [{x}, {y}])")
        if (seen.get("scale") or 0.0) > 1e-6:
            # Spot with the scan's scale still scans the field (L2, 2026-12-02): the UI's spot has scale 0
            raise RuntimeError(f"the beam is not parked: Spot reads back with scale {seen.get('scale')} (a "
                               "parked beam has 0)")
        return beam

    def _unpark(self, s: dict, acq: dict) -> dict:
        """The scan back to Imaging right after a spot spectrum, not only at the end: a runner that dies with the
        beam parked leaves the Phenom in 'analysis mode', its UI locked and every change refused ('SEM busy') until
        the Phenom software is restarted (L2, 2026-12-02)."""
        try:
            return {"scan_mode": self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq)).get("scan_mode")}
        except Exception as e:  # noqa: BLE001 - tried again by the finally and by restore
            return {"error": f"{type(e).__name__}: {e}"}

    def _eds_view(self):
        """The live view as found, kept once (put back at the end: the scan mode, its centre and size)."""
        if "view" not in self.found:
            self.found["view"] = self.a.viewing_mode()
        self.changed.add("scan")

    def eds_corr(self, kv: float):
        """The energy axis' correction kept for this kV (eds_energy calibration), or None."""
        c = store.read(self.CALIBRATION).get(f"{float(kv):.1f}")
        return {"offset_ev": c["offset_ev"], "gain": c["gain"]} if c else None

    def eds_count(self, live_s: float, repeats: int, method: str = "phenom") -> dict:
        """repeats spectra of live_s each (clear, start, wait, get), summed; each checked to be a fresh spectrum
        (its real time about the live time asked: a running total would be a multiple, Q21). STOP is acted on when
        the spectrum in progress ends (nothing stops one early, Q19)."""
        total, parts = None, []
        for _ in range(int(repeats)):
            self.check()
            self.a.keep_awake()
            t0 = time.time()
            self._counting = True
            try:
                self.a.eds_start(float(live_s), method)
                limit = time.time() + 3.0 * float(live_s) + 15.0
                while self.a.eds_acquiring():
                    if time.time() > limit:
                        raise RuntimeError(f"the spectrum did not end within {3 * live_s + 15:.0f} s")
                    time.sleep(0.05)
            finally:
                self._counting = False
            sp = self.a.eds_get()
            rechecks = 0
            if method == "phenom":
                # the XL said 'not acquiring' before the end (L2, L6, 2026-12-02: 3.4 and 4.2 s live read of 4 and 5
                # asked, their real time = their live time): read again until the live time asked is in
                # ... and give up after ~1 s without progress: on the XL the short ones had ended (L6, .23: 110
                # reads over 22 s, the live time still 4.202 s of 5)
                still = 0
                while sp["live_s"] < 0.97 * float(live_s) and time.time() < limit and still < 5:
                    time.sleep(0.2)
                    rechecks += 1
                    before = sp["live_s"]
                    sp = self.a.eds_get()
                    still = still + 1 if sp["live_s"] <= before else 0
            sp.setdefault("meta", {})["method"] = method
            if sp["real_s"] > 2.0 * float(live_s) + 1.0:
                raise RuntimeError(f"the spectrum's real time {sp['real_s']:.2f} s for {live_s} s live: it added to an "
                                   "earlier one (not cleared); refused")
            part = {"live_s": round(sp["live_s"], 3), "real_s": round(sp["real_s"], 3),
                    "counts": int(np.sum(sp["counts"])), "wall_s": round(time.time() - t0, 2)}
            if rechecks:
                part["read_again"] = rechecks
            if sp["live_s"] < 0.97 * float(live_s):
                part["short"] = True             # still short at the time limit: kept, and said
            parts.append(part)
            if total is None:
                total = dict(sp, counts=np.asarray(sp["counts"], dtype=float).copy())
            else:
                if len(sp["counts"]) != len(total["counts"]) or abs(sp["ev_per_ch"] - total["ev_per_ch"]) > 1e-6:
                    raise RuntimeError("the spectra's energy axes differ between repeats")
                total["counts"] = total["counts"] + np.asarray(sp["counts"], dtype=float)
                total["live_s"] += sp["live_s"]
                total["real_s"] += sp["real_s"]
            self.check()
        total["repeats"] = len(parts)
        total["time_s"] = time.time()
        if len(parts) > 1:
            # stability: counts per live second between repeats, against counting statistics
            r = np.array([p["counts"] / p["live_s"] for p in parts])
            expect = float(np.sqrt(np.mean([p["counts"] for p in parts]))) / float(np.mean([p["live_s"] for p in parts]))
            total["stability"] = {"cps": [round(float(x), 1) for x in r], "spread_cps": round(float(r.std()), 1),
                                  "poisson_cps": round(expect, 1)}
        total["parts"] = parts
        return total

    def _eds_settings(self, s: dict) -> dict:
        e = s.get("eds") or {}
        return {"live_s": float(e.get("live_s", 2.0)), "repeats": int(e.get("repeats", 1)),
                "method": e.get("method") or "phenom",
                "elements": e.get("elements") or None}

    def _spectrum_out(self, tag: str, sp: dict, kv: float, e: dict, title: str, extra: dict | None = None) -> dict:
        """The spectrum analysed and written: .msa, a JSON of the analysis, a PNG. Returns what the results show."""
        from . import eds, render
        sp.setdefault("kv", kv)
        corr = self.eds_corr(sp.get("kv") or kv)
        r = eds.analyse(sp, elements=e["elements"], corr=corr)
        eds.write_msa(self.folder / f"{tag}.msa", sp, title=title)
        render.png(self.folder / f"{tag}.png", eds.plot(sp, r, title=title))
        keep = {k: v for k, v in r.items() if not k.startswith("_")}
        store.write_json(self.folder / f"{tag}.json", {"spectrum": tag, **(extra or {}), **keep,
                                                       "stability": sp.get("stability"), "parts": sp.get("parts")})
        det = [f for f in r["families"] if f["detected"]]
        out = {"elements": sorted({f["element"] for f in det}, key=lambda el: -max(
                   f["net"] for f in det if f["element"] == el)),
               "net_cps": {f"{f['element']} {f['family']}": f["cps"] for f in det},
               "counts": r["counts"], "live_s": r["live_s"], "real_s": round(float(sp.get("real_s") or 0.0), 3),
               "dead_time": r["dead_time"],
               "unidentified_kev": [round(p["energy_ev"] / 1000, 3) for p in r["peaks"] if p.get("is") == "unidentified"],
               **({"short": True} if any(p.get("short") for p in sp.get("parts") or []) else {}),
               **({"read_again": sum(p.get("read_again", 0) for p in sp.get("parts") or [])}
                  if any(p.get("read_again") for p in sp.get("parts") or []) else {}),
               "files": {"msa": f"{tag}.msa", "png": f"{tag}.png", "json": f"{tag}.json"}}
        amb = {c["element"]: c["alternatives"] for c in r["elements"] if c.get("alternatives")}
        if amb:
            out["could_also_be"] = amb
        if r.get("axis"):
            out["axis"] = r["axis"]
        out["method"] = (sp.get("meta") or {}).get("method", "phenom")
        cr = getattr(self, "_eds_vacuum", None)
        if cr and cr != "Off":
            # 2026-12-03, rock salt at 10 kV, charge reduction Low (9.7 Pa): ~690 cps in all, Cl missing on a crystal
            out["warning"] = (f"charge reduction {cr}: the gas scatters the beam (a skirt around the spot) and cuts the "
                              "count rate; elements around the spot can show and weak lines can be missed")
        if sp.get("stability"):
            out["stability"] = sp["stability"]
        out["_result"] = r
        return out

    def _spots_image(self, name: str, s: dict, set_: dict, acq: dict):
        """The image the spots are placed on (and shown on): one SEM image of the field."""
        res, dt, _ = self._acquire_checked(acq, s)
        files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt})
        return res, files

    def _mark(self, arr, spots, size_px, tag_fmt="{n}"):
        """An RGB copy of the image with each spot marked (a cross and its number)."""
        from . import render
        a = render.to_u8(render.preview(arr, 1024))
        if a.ndim == 2:
            a = np.stack([a] * 3, axis=-1)
        a = a.copy()
        h, w = a.shape[:2]
        for n, (x, y) in enumerate(spots, 1):
            cx, cy = (x + 0.5) * w, y * w + h / 2.0
            render.line(a, cx - 8, cy, cx + 8, cy, (255, 40, 40), 2)
            render.line(a, cx, cy - 8, cx, cy + 8, (255, 40, 40), 2)
            render.text(a, int(cx + 6), int(cy + 4), tag_fmt.format(n=n), (255, 220, 40), 2)
        return a

    def _eds_go(self, s: dict):
        """eds.at_um: the stage to that offset from home first (2026-12-03: spots elsewhere needed a move study)."""
        at = (s.get("eds") or {}).get("at_um")
        return self.goto(float(at[0]), float(at[1])) if at else None

    def run_eds_point(self, name: str, s: dict) -> dict:
        from . import render
        self._eds_ready()
        moved = self._eds_go(s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = self._eds_settings(s)
        spots = [[float(x), float(y)] for x, y in ((s.get("eds") or {}).get("spots") or [])]
        kv = self.a.high_tension()["kv"]
        res, files = self._spots_image(name, s, set_, acq)
        self._eds_view()
        out_spots = []
        self._partial = {"name": name, "kind": "eds_point", "setup": set_, "points": out_spots,
                         "of": max(len(spots), 1), **({"move": moved} if moved else {})}
        try:
            if spots:
                for n, (x, y) in enumerate(spots, 1):
                    beam = self._park(x, y, self._spot_frame(s, acq))
                    sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                    beam["after"] = self._unpark(s, acq)
                    tag = f"{name}_s{n:02d}"
                    o = self._spectrum_out(tag, sp, kv, e, f"{name} spot {n} [{x:+.3f}, {y:+.3f}] {kv:g} kV",
                                           {"spot": [x, y]})
                    o.pop("_result")
                    out_spots.append({"spot": n, "at": [x, y], **o, "beam": beam})
                    self.state(point=n, points=len(spots))
            else:
                self.a.eds_scan([0.0, 0.0], acq["size_px"])
                sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                o = self._spectrum_out(f"{name}_field", sp, kv, e, f"{name} field {kv:g} kV")
                o.pop("_result")
                out_spots.append({"spot": None, "at": "field", **o})
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001 - put back at the end in any case (restore)
                self.log(f"scan mode: {ex}")
        if res.get("array") is not None and spots:
            render.png(self.folder / f"{name}_spots.png", self._mark(res["array"], spots, acq["size_px"]))
            files["spots"] = f"{name}_spots.png"
        out = {"ok": True, "kind": "eds_point", "setup": set_, "kv": kv, "files": files, "spectra": out_spots}
        if moved:
            out["move"] = moved
        if focus:
            out["focus"] = focus
        return out

    def run_eds_grid(self, name: str, s: dict) -> dict:
        from . import eds, render
        self._eds_ready()
        self._eds_go(s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = self._eds_settings(s)
        g = s.get("eds_grid") or {}
        nx, ny = (int(v) for v in g.get("grid", [8, 8]))
        frame = self._spot_frame(s, acq) or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        w, h = frame
        aw, ah = g.get("area") or [1.0, h / w]
        ah = min(float(ah), h / w)                # the spots stay inside the scan frame (16:9 for the live one)
        xs = [(-aw / 2 + (i + 0.5) * aw / nx) for i in range(nx)]
        ys = [(-ah / 2 + (j + 0.5) * ah / ny) for j in range(ny)]
        kv = self.a.high_tension()["kv"]
        res, files = self._spots_image(name, s, set_, acq)
        self._eds_view()
        corr = self.eds_corr(kv)
        self._partial = {"name": name, "kind": "eds_grid", "setup": set_, "points": [], "of": nx * ny}
        found = set(e["elements"] or [])

        def each(done, i, j):
            self._partial["points"].append({"point": done, "at": [xs[i], ys[j]]})
            self.state(point=done, points=nx * ny)
        t_points = time.time()
        cube, counts_map, total, first_beam, done = self._count_grid(s, acq, xs, ys, e, each)
        self._learn_point_time(time.time() - t_points, done, e)
        # the field's topography for the 3D page (phase 7 step 3): the BSD's EastWest and NorthSouth images, after
        # the grid so that its spots are placed on the image taken before it
        topo = None
        if g.get("relief") == "topography" and res.get("array") is not None:
            try:
                topo = self._field_topography(name, acq, res["array"], files)
            except Exception as ex:  # noqa: BLE001 - the 3D page then takes its heights from the brightness
                topo = {"error": f"{type(ex).__name__}: {ex}"}
                self.log(f"topography: {topo['error']}")
        # the elements: from the sum of all points (or those given), then each point fitted with them
        r_sum = eds.analyse(dict(total, kv=total.get("kv") or kv), elements=e["elements"], corr=corr)
        names = sorted({fa["element"] for fa in r_sum["families"] if fa["detected"]} | found)
        maps = {el: np.zeros((ny, nx)) for el in names}
        for el, got in self._fit_points(cube, total, names, corr, r_sum["_bg"]).items():
            for (i, j), v in got.items():
                maps[el][j, i] = v
        tag = f"{name}_sum"
        o = self._spectrum_out(tag, dict(total, kv=total.get("kv") or kv), kv, e,
                               f"{name}: sum of {nx} x {ny} points, {kv:g} kV")
        o.pop("_result")
        np.save(self.folder / f"{name}_maps.npy", np.stack([maps[el] for el in names]) if names else np.zeros((0, ny, nx)))
        render.png(self.folder / f"{name}_maps.png",
                   eds.map_panel({**{el: maps[el] for el in names}, "counts": counts_map},
                                 title=f"{name}: net counts per point, {nx} x {ny}, {e['live_s']:g} s live"))
        store.write_json(self.folder / f"{name}_maps.json", {
            "study": name, "elements": names, "grid": [nx, ny], "spots_x": xs, "spots_y": ys,
            "maps": {el: [[round(float(v), 1) for v in row] for row in maps[el]] for el in names},
            "counts": [[int(v) for v in row] for row in counts_map]})
        ov = None
        if res.get("array") is not None:
            pts = [[x, y] for y in ys for x in xs]
            render.png(self.folder / f"{name}_grid.png", self._mark(res["array"], pts, acq["size_px"], tag_fmt=""))
            files["grid"] = f"{name}_grid.png"
            try:
                ov = self._overlays(name, res["array"], maps, xs, ys, aw, ah, set_, files, topo)
            except Exception as ex:  # noqa: BLE001 - the maps stand without their picture
                self.log(f"overlay: {type(ex).__name__}: {ex}")
        files.update(maps_png=f"{name}_maps.png", maps_json=f"{name}_maps.json", maps_npy=f"{name}_maps.npy",
                     sum_msa=o["files"]["msa"], sum_png=o["files"]["png"])
        from . import overlay as _ov
        cinfo, cwarn = _ov.low_counts(counts_map, maps)
        out = {"ok": True, "kind": "eds_grid", "setup": set_, "kv": kv, "grid": [nx, ny], "beam": first_beam,
               "counts_per_point": cinfo, **({"warnings": [cwarn]} if cwarn else {}),
               "area": [round(aw, 4), round(ah, 4)], "elements": names, "sum": {k: v for k, v in o.items()
                                                                                if k != "files"},
               "range_per_point": {el: [round(float(maps[el].min()), 1), round(float(maps[el].max()), 1)]
                                   for el in names}, "files": files}
        if ov:
            out["overlay"] = ov
        if topo:
            out["relief"] = {"source": "topography" if "z" in topo else "brightness",
                             **{k: v for k, v in topo.items() if k not in ("z", "files")}}
        if focus:
            out["focus"] = focus
        return out

    def _field_topography(self, name, acq, base, files) -> dict:
        """One field's heights from the BSD's EastWest and NorthSouth images (as a montage's, relief.from_slopes), each
        with the Phenom's automatic contrast first; a difference image that is the normal image over again (a segment
        pair with little signal: C and D on this XL) is left out, the heights then from one slope only."""
        from . import analysis, relief, render
        got, out = {}, {"likeness_to_normal": {}}
        for det in ("EastWest", "NorthSouth"):
            self.cb_for(det, {"setup": {"auto_contrast": True}})
            res, _ = self._acquire({**acq, "detector": det})
            tn = f"{name}_{det.lower()}"
            try:
                self.a.save(res, self.folder / f"{tn}.tiff")
            except Exception as e:  # noqa: BLE001 - kept in memory for the heights
                self.log(f"{tn}: TIFF not saved ({type(e).__name__}: {e})")
            if res.get("array") is not None:
                got[det] = relief.detrend(analysis.gray(res["array"]))
                render.png(self.folder / f"{tn}.png", render.to_u8(render.preview(got[det], 1024)))
                files[f"{det.lower()}_png"] = f"{tn}.png"
        normal = analysis.gray(base)
        use = {}
        for det, im in got.items():
            c = relief.likeness(im, normal if normal.shape == im.shape else analysis.shrink(normal, 1))
            out["likeness_to_normal"][det] = round(c, 3)
            if c > relief.DEAD_PAIR_LIKENESS:
                out.setdefault("warnings", []).append(
                    f"{det} is the normal image over again (likeness {c:.2f}): one pair of the BSD's segments gives "
                    "little or no signal; left out of the heights")
            else:
                use[det] = im
        if not use:
            raise RuntimeError("neither difference image follows the slopes")
        out["z"] = relief.from_slopes(use.get("NorthSouth"), use.get("EastWest"), n=relief.SHADE_GRID)
        np.save(self.folder / f"{name}_heights.npy", out["z"])          # for phnt overlay (step 4)
        files["heights_npy"] = f"{name}_heights.npy"
        if len(use) == 1:
            out["one_direction"] = ("heights from the " + next(iter(use)) + " slope only: relief across it is seen, "
                                    "relief along it is smoothed")
        return out

    def _count_grid(self, s, acq, xs, ys, e, each=None, total=None):
        """A spot spectrum at each point of a grid on the field now (snake order: shorter beam jumps), the beam back
        to scanning after each and at the end. Returns ({(i, j): counts}, (ny, nx) total counts, the running sum
        spectrum, the first point's beam readback, points done); each(done, i, j) after every point."""
        nx, ny = len(xs), len(ys)
        cube, counts_map, done, first_beam = {}, np.zeros((ny, nx)), 0, None
        try:
            for j, y in enumerate(ys):
                order = range(nx) if j % 2 == 0 else range(nx - 1, -1, -1)
                for i in order:
                    # the settle only at the first point: the beam moves a few µm between points (L4 at the XL,
                    # 2026-12-02: 1.5 s a point at 0.5 s live, 0.6 s of it parking)
                    beam = self._park(xs[i], y, self._spot_frame(s, acq),
                                      None if done == 0 else self.EDS_SETTLE_GRID_S)
                    if done == 0:
                        first_beam = beam
                    sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                    self._unpark(s, acq)
                    cube[(i, j)] = np.asarray(sp["counts"], dtype=float)
                    counts_map[j, i] = float(cube[(i, j)].sum())
                    total = dict(sp, counts=cube[(i, j)].copy()) if total is None else \
                        dict(total, counts=total["counts"] + cube[(i, j)], live_s=total["live_s"] + sp["live_s"],
                             real_s=total["real_s"] + sp["real_s"])
                    done += 1
                    if each:
                        each(done, i, j)
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        return cube, counts_map, total, first_beam, done

    def _fit_points(self, cube: dict, total: dict, names, corr, bg_sum) -> dict:
        """Each point's net counts per element, fitted with the elements found in the sum, its background the sum's
        (bg_sum) scaled to the point's counts (a point's own has too few). {element: {key: net}}."""
        from . import eds
        out = {el: {} for el in names}
        n = max(len(cube), 1)
        for key, c in cube.items():
            sp = dict(total, counts=c, live_s=total["live_s"] / n, real_s=total["real_s"] / n)
            scale = c.sum() / max(total["counts"].sum(), 1.0)
            fr = eds.fit(sp, names, bg=bg_sum * scale, corr=corr)
            best = {}
            for fa in fr["families"]:
                best[fa["element"]] = max(best.get(fa["element"], 0.0), fa["net"])
            for el in names:
                out[el][key] = best.get(el, 0.0)
        return out

    POINT_TIMES = "point_times.json"
    POINT_TIMES_KEEP = 5

    def _learn_point_time(self, seconds: float, points: int, e: dict) -> None:
        """An eds_grid's time per point beyond its spectrum's (plan.spectrum_s: the beam parked, the readback, the
        spectrum read), kept in live\\point_times.json (the last five grids, by any account) for the estimate: at the
        XL 1.1 s a point at 0.5 s live (O2/O3, 2026-12-04) against 0.7 s estimated from a saved profile's spot_move_s."""
        if points < 16 or seconds <= 0:
            return
        try:
            from . import plan, profile
            spec = plan.spectrum_s(e, profile.load())          # the live time, its real time and overhead
            extra = round(max(seconds / points - spec, 0.0), 3)
            d = store.read(self.POINT_TIMES)
            keep = (list(d.get("eds_grid_extra_s") or []) + [extra])[-self.POINT_TIMES_KEEP:]
            store.write(self.POINT_TIMES, {"eds_grid_extra_s": keep, "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                                           "last": {"seconds": round(seconds, 1), "points": points,
                                                    "live_s": e["live_s"]}})
        except Exception as ex:  # noqa: BLE001 - the estimate is not worth a failed grid
            self.log(f"point times: {type(ex).__name__}: {ex}")

    def _overlays(self, name, arr, maps, xs, ys, aw, ah, set_, files, topo=None) -> dict | None:
        """The element maps in colour over the grid's own image and the 3D page (phase 7, steps 1-3; overlay.write):
        <name>_overlay.png (the strongest elements blended), <name>_overlay_dominant.png, one <name>_overlay_<El>.png
        each, <name>_overlay.json, <name>_3d.html; cells as blocks, Okabe-Ito colours (Nicola's choices)."""
        from . import overlay
        return overlay.write(self.folder, name, f"{name} ({self.folder.name})", arr, maps, xs, ys, aw, ah,
                             set_.get("hfw_um"), files, topo, log=self.log)

    def run_eds_energy(self, name: str, s: dict) -> dict:
        """The energy axis from a sample of known elements: a spectrum over the field (or at eds.spots[0]), the
        main lines located, true = offset + gain x axis; kept per kV (eds_calibration.json) and used for phnt's peak
        positions and fits from then on. Also PyPhenom's line energies against phnt's table (L1)."""
        from . import eds
        self._eds_ready()
        self._eds_go(s)
        c = s.get("calibration") or {}
        els = list(c.get("elements") or [])
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = dict(self._eds_settings(s), elements=els)
        e["live_s"] = float((s.get("eds") or {}).get("live_s", 10.0))
        e["repeats"] = int((s.get("eds") or {}).get("repeats", 3))
        kv = self.a.high_tension()["kv"]
        self._eds_view()
        spots = (s.get("eds") or {}).get("spots") or []
        try:
            if spots:
                self._park(spots[0][0], spots[0][1], self._spot_frame(s, acq))
            else:
                self.a.eds_scan([0.0, 0.0], acq["size_px"])
            sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        sp["kv"] = sp.get("kv") or kv
        cal = eds.calibrate(sp, els)
        before = self.eds_corr(sp["kv"])
        o = self._spectrum_out(f"{name}_spectrum", sp, kv, e, f"{name}: {', '.join(els)} {kv:g} kV")
        o.pop("_result")
        table = []
        for el in els:
            for fam, d in eds.lines_for(el).items():
                for nm, le, w in d["lines"]:
                    if le > kv * 1000.0:
                        continue
                    pp = self.a.line_energy(el, nm)
                    if pp:                      # 0: PyPhenom has no energy for that line (Si Ka2, 2026-12-03)
                        table.append({"line": f"{el} {nm}", "phnt_ev": round(le, 1), "pyphenom_ev": round(pp, 1),
                                      "diff_ev": round(pp - le, 1)})
        out = {"ok": bool(cal.get("ok")), "kind": "calibration", "target": "eds_energy", "setup": set_, "kv": kv,
               "elements": els, "calibration": cal, "before": before, "spectrum": o, "line_table": table}
        prev = (store.read(self.CALIBRATION) or {}).get(f"{float(sp['kv']):.1f}") if cal.get("ok") else None
        if cal.get("ok") and prev and _cal_better(prev, cal):
            # a calibration on fewer lines does not replace a better one (2026-12-03: Si Ka alone, gain fixed at 1,
            # replaced a five-line W/O calibration at 15 kV)
            out["kept"] = None
            out["not_kept"] = (f"the {float(sp['kv']):.1f} kV calibration of {prev.get('when')} (request "
                               f"{prev.get('request')}) stays: {_used(prev)} lines, rms {prev.get('rms_ev')} eV, "
                               f"against {_used(cal)} line(s) here")
        elif cal.get("ok"):
            keep = store.read(self.CALIBRATION)
            keep[f"{float(sp['kv']):.1f}"] = {"offset_ev": cal["offset_ev"], "gain": cal["gain"],
                                              "rms_ev": cal["rms_ev"], "lines": cal["lines"], "request": self.id,
                                              "when": time.strftime("%Y-%m-%d %H:%M:%S")}
            store.write(self.CALIBRATION, keep)
            out["kept"] = f"{self.CALIBRATION} at {float(sp['kv']):.1f} kV"
        else:
            out["error"] = cal.get("error")
        store.write_json(self.folder / f"{name}.json", {"study": name, **out})
        out["files"] = {"json": f"{name}.json", **o["files"]}
        if focus:
            out["focus"] = focus
        return out

    def particles_eds(self, name: str, s: dict, parts: list, fw_um: float, acq: dict) -> dict:
        """A spot spectrum on each particle, at the point deepest inside it (`spot_dx_um`; the centroid if none),
        the largest first, until eds.max_spots spectra: particles outside the live scan frame are skipped and do not
        count (L5 at the XL, 2026-12-02: 4 of the 10 largest outside it, 6 spectra)."""
        e = self._eds_settings(s)
        cap = int((s.get("eds") or {}).get("max_spots", 50))
        kv = self.a.high_tension()["kv"]
        self._eds_ready()            # here, not only before the question: a survey's arrival may set charge reduction
        warn_cr = None
        self._eds_view()
        done = []
        frame = self._spot_frame(s, acq) or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        half_h = 0.5 * frame[1] / frame[0]
        seen = []
        try:
            for n, q in enumerate(parts, 1):
                if len(done) >= cap:
                    break
                seen.append(q)
                x = q.get("spot_dx_um", q["dx_um"]) / fw_um
                y = q.get("spot_dy_um", q["dy_um"]) / fw_um
                if abs(y) > half_h or abs(x) > 0.5:
                    # outside the live scan frame (16:9): the beam cannot be parked there
                    q["eds"] = {"skipped": f"outside the scan frame (|y| {abs(y):.3f} > {half_h:.3f})"}
                    continue
                beam = self._park(x, y, self._spot_frame(s, acq))
                sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                self._unpark(s, acq)
                o = self._spectrum_out(f"{name}_p{n:03d}", sp, kv, e, f"{name} particle {n} {kv:g} kV",
                                       {"particle": n})
                o.pop("_result")
                if o.get("warning"):
                    warn_cr = o["warning"]
                q["eds"] = {"elements": o["elements"], "net_cps": o["net_cps"], "files": o["files"], "beam": beam,
                            "at": [round(x, 4), round(y, 4)],
                            "where": "deepest inside" if "spot_dx_um" in q else "centroid"}
                done.append(n)
                self.state(point=len(done), points=min(cap, len(parts)))
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        groups = {}
        for q in seen:
            if (q.get("eds") or {}).get("elements") is not None:
                key = "+".join(q["eds"]["elements"][:3]) or "none"
                groups[key] = groups.get(key, 0) + 1
        skipped = sum(1 for q in seen if (q.get("eds") or {}).get("skipped"))
        out = {"spectra": len(done), "of": len(parts), "outside_frame": skipped,
               "by_main_elements": dict(sorted(groups.items(), key=lambda kv_: -kv_[1]))}
        if warn_cr:
            out["warning"] = warn_cr          # 2026-12-03: rock salt in low vacuum, ~100 cps, no Na or Cl
        return out

    def run_focus(self, name: str, s: dict) -> dict:
        self.need_device("Sem")
        set_ = self.setup(s)
        if s.get("acquire"):
            self._field(s, set_)
        det = (s.get("setup") or {}).get("detector", "All")
        self.sed_for(det)
        cb = self.cb_for(det, s)
        if cb:
            set_["auto_contrast"] = cb
        f = s.get("focus") or {"mode": "auto"}
        out = self.focus(f, s)
        store.write_json(self.folder / f"{name}.json", {"study": name, "setup": set_, "focus": out})
        return {"ok": True, "kind": "focus", "setup": set_, "files": {"json": f"{name}.json"}, **out}

    # ---- the request -------------------------------------------------------------------------------------------
    def precheck(self):
        st = self.a.quick()
        problems = []
        if st.get("instrument_mode") != "Operational":
            problems.append(f"the instrument is in {st.get('instrument_mode')}: wake it in the Phenom UI"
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
        if any(_uses_eds(s) for s in self.studies.values()):
            # before the question, not after (L7 at the XL, 2026-12-02: asked, then refused on the Yes)
            try:
                self._eds_ready()
            except RuntimeError as e:
                problems.append(str(e))
        if problems:
            raise Refused("; ".join(problems))

    SETTLED = ("LiveSem", "LiveNavCam", "AcquireSemImage", "AcquireNavCamImage")
    SETTLE_S = 120.0

    def settle(self):
        """Before the settings are read (H0c at the XL, 2026-12-04: a request sent while the Phenom went from the
        NavCam to the SEM failed on GetHFWRange, "not in NavCam or SEM mode"): wait, up to SETTLE_S, until the
        Phenom is under the SEM or the NavCam (or its field reads), saying so; STOP works meanwhile."""
        t0, said = time.time(), None
        while True:
            try:
                om = self.a.operational_mode()
            except Exception as e:  # noqa: BLE001
                om = f"unreadable ({e})"
            if om in self.SETTLED:
                return
            try:
                self.a.hfw()
                return                                 # a mode not listed, but the settings read
            except Exception:  # noqa: BLE001
                pass
            r = self._stop_requested()
            if r:
                raise Stop(r)
            if time.time() - t0 > self.SETTLE_S:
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
        from . import sessions
        e = sessions.ended_info(ses.get("started_at"), ses.get("id"))
        if e is None:
            return None
        how = e.get("how") or "the session ended"
        when = time.strftime("%H:%M", time.localtime(float(e["ended_at"]))) if e.get("ended_at") else "?"
        return {"how": how, "when": when,
                "note": f"the session this request started in ended at {when} ({how}); this request ran on to its end"}

    def run(self) -> int:
        holder = take_lock(self.id)
        if holder:
            self.state(state="refused", message=f"the instrument is held by request {holder.get('request')}")
            return 2
        final = "failed"
        exclusive = False
        try:
            self.state(state="starting", pid=os.getpid())
            self.a = adapter.get()
            if self.req.get("survey_new"):
                final = self.approve_survey()
                return 0 if final == "done" else 1
            if self.req.get("survey_end"):
                final = self.end_survey()
                return 0 if final == "done" else 1
            self.precheck()
            names = study_order(self.studies)
            policy = confirm_policy()
            self.results["confirm_policy"] = policy
            if self.survey_id:
                # inside an approved survey: the operator's Yes was given once for it (run_studies checked this
                # request against it)
                self.results["confirmations"] = [{"studies": names, "answer": "yes", "by": f"survey {self.survey_id}"}]
            elif policy == "request":
                self.confirm(names)
            self.settle()
            if exclusive_wanted():
                self.a.exclusive_get(f"phnt: {self.id}")
                exclusive = True
                self._exclusive = True
            self.found = self.a.as_found()
            self.results["as_found"] = self.found
            # under the NavCam the stage reads one fixed position, not the sample's (J5, 2026-12-01: (0.007,
            # -0.014) mm there, (-0.107, 7.661) mm under the SEM for the same spot): the start is taken under the SEM
            self.home = list(self.found.get("stage_m") or [0.0, 0.0]) if self.found.get("device") != "NavCam" \
                else None
            self._cb_detector = self.found.get("detector")
            if self.found.get("device") == "Sem" and self.found.get("wd_m"):
                try:
                    self.remember_wd(self.found["wd_m"], "as found under the SEM")
                except Exception as e:  # noqa: BLE001
                    self.log(f"sem_focus memory: {e}")
            try:
                self.stroke = self.a.stroke()
            except Exception as e:  # noqa: BLE001 - the adapter's own check still applies
                self.log(f"stroke not read: {e}")
            self.watch_start()
            for i, name in enumerate(names, 1):
                self.check()
                if i > 1:
                    self.between_studies(name)
                if policy == "study":
                    self.confirm([name])
                s = self.studies[name]
                self.state(state="running", study=name, index=i, of=len(names), question=None)
                self.log(f"study {i}/{len(names)} {name} ({s['kind']})")
                t0 = time.time()
                self._partial = None
                try:
                    if self.survey_id and s.get("stub") and s["stub"] != self._stub:
                        self.results.setdefault("arrivals", {})[s["stub"]] = self.arrive(s["stub"], s)
                    r = {"image": self.run_image, "navcam": self.run_navcam, "move": self.run_move,
                         "focus": self.run_focus, "montage": self.run_montage, "series": self.run_series,
                         "calibration": self.run_calibration, "particles": self.run_particles,
                         "eds_point": self.run_eds_point, "eds_grid": self.run_eds_grid}[s["kind"]](name, s)
                except Stop:
                    raise
                except Exception as e:  # noqa: BLE001 - one study fails, the request goes on
                    r = {"ok": False, "kind": s["kind"], "error": f"{type(e).__name__}: {e}"}
                    self.log(f"{name}: {r['error']}")
                r.setdefault("seconds", round(time.time() - t0, 2))
                self.results["studies"][name] = r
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
            final = "done"
        except Stop as e:
            p = self._partial
            if p and p["name"] not in self.results.get("studies", {}):
                # J4: a points study stopped part way keeps the points it finished
                self.results.setdefault("studies", {})[p["name"]] = {
                    "ok": False, "kind": p["kind"], "stopped": True, "setup": p["setup"],
                    "points": list(p["points"]), "points_done": len(p["points"]), "of": p["of"],
                    "files": {"png": [x["files"].get("png") for x in p["points"] if x["files"].get("png")]}}
            final = ("refused" if isinstance(e, Refused) else
                     "not_confirmed" if "answered No" in str(e) or "no answer" in str(e) else "stopped")
            self.results["stopped"] = str(e)
            self.log(f"stopped: {e}")
        except Exception as e:  # noqa: BLE001
            self.results["error"] = f"{type(e).__name__}: {e}"
            self.log(traceback.format_exc())
        finally:
            self.watch_end()
            if self.a is not None:
                try:
                    self.restore()
                except Exception as e:  # noqa: BLE001
                    self.results["restore_errors"] = {"all": f"{type(e).__name__}: {e}"}
                if self._exclusive:
                    try:
                        self.a.exclusive_release()
                    except Exception as e:  # noqa: BLE001
                        self.results["exclusive_release_error"] = f"{type(e).__name__}: {e}"
            self.results["exclusive"] = exclusive
            self.results["watchdog"] = dict(self._watch_info)
            self.results["seconds"] = round(time.time() - self.started, 1)
            ok_n = sum(1 for r in self.results["studies"].values() if r.get("ok"))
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
                                  time.time() - self.started, final)
                except Exception as e:  # noqa: BLE001
                    self.log(f"survey record: {e}")
            self.state(state=final, study=None, question=None, answer_where=None, studies_ok=ok_n,
                       studies_failed=len(self.results["studies"]) - ok_n,
                       message=self.results.get("stopped") or self.results.get("error"))
            release_lock(self.id)
            try:
                p = panel_dir() / "stop"
                if p.exists() and store.read_json(p).get("request") in (self.id, "*"):
                    p.unlink()
            except OSError:
                pass
        return 0 if final == "done" else 1


def main(folder: str) -> int:
    return Run(folder).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
