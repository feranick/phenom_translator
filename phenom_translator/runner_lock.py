"""runner_lock.py — instrument lock, process liveness, STOP/confirmation policy, and pure runner helpers.

Re-exported by runner.py for full backward compatibility.
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import filelock
import numpy as np
import psutil

from . import store

CONFIRM = ("request", "study", "never")
SEM_MODES = ("LiveSem", "AcquireSemImage")
NAVCAM_MODES = ("LiveNavCam", "AcquireNavCamImage")
FINAL = ("done", "failed", "stopped", "refused", "not_confirmed", "interrupted")


def _uses_eds(s: dict) -> bool:
    """A study that counts EDS spectra."""
    k = s.get("kind")
    return k in ("eds_point", "eds_grid") or (k == "calibration" and (s.get("calibration") or {}).get("target")
                                              in ("eds_energy", "light_elements")) or (k == "particles" and bool(s.get("eds"))) or \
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


def pid_alive(pid: int, started: float | None = None) -> bool:
    """A process with this id exists (psutil: on Windows it checks the exit code, as phnt's own ctypes code did
    until 2026.12.08.7; another account's process counts) and, given its start time, is that same process: after a
    log-off Windows soon gives the pid to another process (2026.12.10.3; labt's procs, as for its sessions)."""
    if not pid or pid <= 0:
        return False
    if started is not None:
        from lab_translator import procs
        return procs.pid_alive(pid, started)
    try:
        return psutil.pid_exists(int(pid))
    except (OverflowError, ValueError):
        return False


def record_alive(d: dict) -> bool:
    """The process a record names (its 'pid', and 'pid_started' when the record has it) still runs."""
    try:
        pid = int(d.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    return pid_alive(pid, d.get("pid_started"))


def started_at() -> float | None:
    """This process's start time, recorded beside its pid."""
    from lab_translator import procs
    return procs.started_at()


def lock_holder() -> dict | None:
    """The request holding the instrument, or None (a lock left by a dead process is cleared)."""
    d = store.read_json(lock_path())
    if not d:
        return None
    if not record_alive(d):
        try:
            lock_path().unlink()
        except OSError:
            pass
        return None
    return d


STAGE_MEMORY = "sem_stage.json"


def sem_stage(holder_id: str) -> dict | None:
    """The stage's last position under the SEM on this holder, as phnt last read it: {x_m, y_m, time, request, how},
    or None. Under the NavCam the stage reads one fixed position, not the sample's (J5, 2026-12-01); an SEM study
    starts from this one (unless the stage was moved since, e.g. by a click in the Phenom UI). 2026-12-07: a move
    planned from the NavCam's (0, 0) reading went 28 mm off the slide, onto the holder's edge."""
    d = (store.read(STAGE_MEMORY) or {}).get(str(holder_id))
    return d if d and d.get("x_m") is not None else None


def stage_under_navcam(s: dict) -> dict | None:
    """For a status read under the NavCam: what its stage reading is and where an SEM study would start
    ({reads, sem_stage_mm, recorded, warning}); None under the SEM or elsewhere."""
    if s.get("operational_mode") not in NAVCAM_MODES:
        return None
    mem = sem_stage(str((s.get("holder") or {}).get("id") or "unknown"))
    out = {"reads": "the NavCam's fixed position, not the sample's"}
    if mem:
        out["sem_stage_mm"] = [round(mem["x_m"] * 1e3, 4), round(mem["y_m"] * 1e3, 4)]
        out["recorded"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(mem.get("time") or 0))
        out["warning"] = (f"under the NavCam the stage reads a fixed position, not the sample's: an SEM study starts "
                          f"at the stage's last position under the SEM, ({out['sem_stage_mm'][0]:.3f}, "
                          f"{out['sem_stage_mm'][1]:.3f}) mm (phnt's record of {out['recorded']}; unless moved since "
                          "in the Phenom UI)")
    else:
        out["warning"] = ("under the NavCam the stage reads a fixed position, not the sample's: an SEM study starts "
                          "where the stage was last under the SEM, which phnt has no record of")
    return out


def request_active() -> bool:
    """A request is under way: it holds the lock, or its runner (alive) has written a state that is not final. The
    panel and `instrument` status then leave the EDS detector alone: PyPhenom opens the Spectrometer device for each
    read, and a read from another process at the wrong moment made the runner's own open fail with "Access denied
    ... is another application using it?" (2026-12-07 at the XL, the panel polling it every second)."""
    if lock_holder():
        return True
    st = store.read_json(panel_dir() / "status.json")
    if not st or st.get("state") in FINAL:
        return False
    return record_alive(st)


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
    if not int(st.get("pid") or 0) or record_alive(st):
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


def _os_lock_path() -> Path:
    p = lock_path()
    return p.with_name(p.name + ".lock")


def take_lock(request: str) -> dict | None:
    """None when taken; else the holder. Two parts (from 2026.12.08.8): an operating-system lock on lock.json.lock
    (filelock, held open until release_lock: the system frees it when the process dies, and on Windows nobody can
    delete an open file), and lock.json, who holds it, for everyone to read.

    Holding the operating system's lock means its last holder is gone: lock.json is then taken over whatever pid it
    names (2026.12.10.3: a runner ended by a log-off left its record, and Windows had given its pid to another process,
    which was taken for the runner still holding the Phenom). The record keeps this process's start time too."""
    p = lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fl = filelock.FileLock(str(_os_lock_path()), timeout=0, thread_local=False)
    try:
        fl.acquire()
    except filelock.Timeout:
        return lock_holder() or {"request": "?", "pid": None}
    from . import facility
    store.write_json(p, {"request": request, "pid": os.getpid(), "pid_started": started_at(),
                         "since": time.strftime("%Y-%m-%d %H:%M:%S"), "user": facility.current_user()})
    _HELD[request] = fl
    return None


def release_lock(request: str):
    fl = _HELD.pop(request, None)
    d = store.read_json(lock_path())
    if d.get("request") == request:
        try:
            lock_path().unlink()
        except OSError:
            pass
    if fl is not None:
        fl.release()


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
    a = np.asarray(a, dtype=float)
    k = (a[:-2, :-2] + a[:-2, 1:-1] + a[:-2, 2:] + a[1:-1, :-2] + a[1:-1, 1:-1] + a[1:-1, 2:]
         + a[2:, :-2] + a[2:, 1:-1] + a[2:, 2:]) / 9.0
    gx, gy = np.diff(k, axis=1), np.diff(k, axis=0)
    return float((gx ** 2).mean() + (gy ** 2).mean())


def trend_peak(wds, scores, deg: int = 2, smooth: bool = False) -> tuple[int, float]:
    """The index of the sharpest WD of a sweep once the smooth trend is taken out, and how far it stands above that
    trend (log of the ratio). The trend: a polynomial in log(score) over WD, fitted again without the points above it
    (the peak must not pull it up). 2026-12-03, salt crystals at 10 kV in low vacuum: the raw score rose steadily
    toward short WD (5.9 at 1 mm, 0.7-0.8 at 3-5 mm: the BSD collects more there) and the focus, at 6.6 mm (1.24), was
    only a local peak; the raw maximum took the WD search to 2.7 mm. Only the sweep's interior local maxima are
    candidates; none: (the raw maximum, 0)."""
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
    if smooth:
        # smooth: a peak its neighbours rise with (a focus is ~1 mm wide), not one point's noise (2026-12-08, Kapton
        # at 9-16 mm: the curve fell all the way, and one point at 15.5 mm stood 0.22 above the trend, its neighbours
        # not: smoothed 0.11; the salt's focus 0.34)
        r = np.convolve(r, np.ones(3) / 3.0, mode="same")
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
