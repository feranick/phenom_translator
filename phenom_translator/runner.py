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

from . import __version__, adapter, config, profile, store

CONFIRM = ("request", "study", "never")
SEM_MODES = ("LiveSem", "AcquireSemImage")
NAVCAM_MODES = ("LiveNavCam", "AcquireNavCamImage")
FINAL = ("done", "failed", "stopped", "refused", "not_confirmed")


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


def take_lock(request: str) -> dict | None:
    """None when taken; else the holder."""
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
            json.dump({"request": request, "pid": os.getpid(), "since": time.strftime("%Y-%m-%d %H:%M:%S")}, fh)
        return None
    return lock_holder() or {"request": "?", "pid": None}


def release_lock(request: str):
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
        self._cb_detector = None     # the detector the contrast and brightness are set for
        self._view_changed = False   # the sample went under the SEM, or the SED came on: contrast to be set again
        self._partial = None         # a points study's finished points, kept if it is stopped
        self._exclusive = False      # PyPhenom's exclusive access held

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
        during = "a stage move" if self._moving else "an autofocus" if self._focusing else None
        if during:
            self.results["stopped_during"] = during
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

    def watch_start(self):
        self._watch_done = threading.Event()
        self._watch_thread = threading.Thread(target=self._watch, name="watchdog", daemon=True)
        self._watch_thread.start()

    def watch_end(self):
        if self._watch_thread:
            self._watch_done.set()
            self._watch_thread.join(timeout=10)

    # ---- confirmation ------------------------------------------------------------------------------------------
    @staticmethod
    def _offsets(s: dict) -> list:
        """The stage offsets (µm from home) a study goes to."""
        if s["kind"] == "move":
            m = s.get("move") or {}
            return [[0.0, 0.0]] if m.get("to_home") else [[float(m.get("x_um", 0.0)), float(m.get("y_um", 0.0))]]
        return [[float(x), float(y)] for x, y in (s.get("points") or [])]

    @staticmethod
    def _device(s: dict) -> str | None:
        """The imaging device a study needs: Sem, NavCam, or None (the overview, a move)."""
        if s["kind"] in ("image", "focus"):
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
                    f"the stage to ({m.get('x_um', 0)}, {m.get('y_um', 0)}) µm from the start"
                    + (", which becomes the new start" if m.get("stay") else ""))
        elif k == "focus":
            what = focus or "no focus change"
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
            tail.append(f"The stage moves up to {far / 1000:.2f} mm from where it is now (backlash-corrected) and "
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
        seds = [n for n in names if ((self.studies[n].get("setup") or {}).get("detector") in ("Sed", "Mix"))]
        if seds:
            try:
                on = (self.a.sed() or {}).get("state") == "Enabled"
            except Exception:  # noqa: BLE001
                on = False
            if not on:
                tail.append("the SED is switched on for " + ", ".join(seds) + " and off again at the end")
        if (need and "Sem" in need) or seds:
            tail.append("contrast and brightness are set automatically there and put back at the end")
        return (f"phnt request {self.id}: " + "; ".join(parts) + ". " + "; ".join(tail)
                + "; kV, spot, field width and WD are put back at the end. Go ahead?")

    def confirm(self, names):
        q = self.question(study_order({n: None for n in names}))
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
            got = self.a.set_kv(want)
            self.changed.add("kv")
            if abs(got - want) > max(0.05, 0.01 * want):
                raise RuntimeError(f"kV read back {got} after setting {want}")
            out["kv"] = got
        if "spot" in setup:
            want = self._preset("spot", setup["spot"])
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
        if "stage" in self.changed and self.home:
            try:
                st = self.a.move_to(*self.home)
                done["stage_m"] = [st["x_m"], st["y_m"]]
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
        for key, fn in (("kv", self.a.set_kv), ("spot", self.a.set_spot), ("hfw_m", self.a.set_hfw),
                        ("wd_m", self.a.set_wd)):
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
                render.png(self.folder / f"{name}.png", render.preview(acq["array"], 1024))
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
        if r:
            hfw_m = min(max(hfw_m, r[0] * 1.001), r[1] * 0.999)
        return self.a.set_hfw(hfw_m)

    def _detail(self, hfw_um: float = 500.0):
        """One small frame over a wide field: the correlation of neighbouring pixels (detail), or None."""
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

    def focus_search(self, wd_now: float) -> dict:
        """No WD known for this holder: three sweeps of small frames, each scored by its detail: the widest field
        at WD 2-20 mm in 0.5 mm steps (a wide field keeps detail over a deep focus), then a 500 µm field ±0.75 mm in
        0.1 mm steps, then 300 µm ±0.15 mm in 0.025 mm steps. No clear peak in the first: the WD left as it was,
        with a warning. The field put back after."""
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
            i = int(np.argmax(sc))
            peak = sc[i] / max(float(np.median(sc)), 1e-12)
            if peak < 1.1:
                self.a.set_wd(wd_now)
                return {"from": "search", "warning": f"no clear focus between {coarse[0] * 1e3:.1f} and "
                        f"{coarse[-1] * 1e3:.1f} mm (peak/median {peak:.2f}): the WD left at {wd_now * 1e3:.2f} mm",
                        "seconds": round(time.time() - t0, 1)}
            mid = around(coarse[i], 0.75, 0.1)
            sm = sweep(mid, 500e-6, 256)
            fine = around(mid[int(np.argmax(sm))], 0.15, 0.025)
            sf = sweep(fine, 300e-6, 256)
            got = self.a.set_wd(fine[int(np.argmax(sf))])
            self.remember_wd(got, "focus search after a switch")
            return {"from": "search", "wd_mm": round(got * 1e3, 4), "was_mm": round(wd_now * 1e3, 4),
                    "peak_over_median": round(peak, 2), "frames": len(coarse) + len(mid) + len(fine),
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

    def goto(self, x_um: float, y_um: float) -> dict:
        """The stage to an offset (µm) from home: checked against limits.max_move_mm and the stroke, backlash-corrected,
        read back. Returns {target_um, at_um, error_um}."""
        if self.home is None:
            raise RuntimeError("no start position yet (the sample is under the NavCam): moves are made under the SEM")
        lim = self.prof["limits"]["max_move_mm"] * 1000.0
        if math.hypot(x_um, y_um) > lim + 1e-6:
            raise RuntimeError(f"({x_um}, {y_um}) µm is beyond limits.max_move_mm {lim / 1000} mm from home")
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
            st = self.a.move_to(x, y)
        except Exception:
            self.check()                          # stopped by the watchdog: a Stop, not a failure
            raise
        finally:
            self._moving = False
        self.check()
        at = [(st["x_m"] - self.home[0]) * 1e6, (st["y_m"] - self.home[1]) * 1e6]
        return {"target_um": [x_um, y_um], "at_um": [round(at[0], 2), round(at[1], 2)],
                "error_um": round(math.hypot(at[0] - x_um, at[1] - y_um), 2)}

    def sed_for(self, detector: str):
        if detector not in ("Sed", "Mix"):
            return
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
        self.changed.add("wd_m")
        t0 = time.time()
        if mode == "fixed_wd":
            got = self.a.set_wd(f["wd_mm"] / 1000.0)
            out = {"mode": mode}
        elif mode == "curve":
            got, out = self.focus_curve(f, s)
        else:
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
            out = {"mode": mode}
        lo, hi = self.prof["ranges"]["wd_mm"]
        if not lo <= got * 1000.0 <= hi:
            raise RuntimeError(f"the focus ended at WD {got * 1000:.3f} mm, outside {lo}-{hi} mm")
        out.update(wd_mm=round(got * 1000.0, 4), seconds=round(time.time() - t0, 2))
        try:
            self.remember_wd(got, f"focus {mode}")
        except Exception as e:  # noqa: BLE001
            self.log(f"sem_focus memory: {e}")
        return out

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
        i = int(np.argmax(scores))
        best = wds[i]
        if 0 < i < n - 1:
            y0, y1, y2 = scores[i - 1], scores[i], scores[i + 1]
            den = y0 - 2 * y1 + y2
            if den < 0:
                best = wds[i] + 0.5 * (y0 - y2) / den * (wds[1] - wds[0])
        got = self.a.set_wd(best)
        edge = i in (0, n - 1)
        return got, {"mode": "curve", "curve": [[round(w * 1000, 4), round(v, 3)] for w, v in zip(wds, scores)],
                     **({"warning": "the sharpest image was at the edge of the range: widen range_mm"} if edge else {})}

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
        self.need_device("Sem")
        set_ = self.setup(s)
        acq = self._field(s, set_)
        self.sed_for(acq["detector"])
        cb = self.cb_for(acq["detector"], s)
        if cb:
            set_["auto_contrast"] = cb
        f = s.get("focus") if "focus" in s else None
        pts = s.get("points") or []
        if not pts:
            focus = self.focus(f, s) if f else None
            res, dt = self._acquire(acq)
            files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt, "focus": focus})
            out = {"ok": True, "kind": "image", "files": files, "setup": set_, "seconds": dt, "meta": res.get("meta")}
            if focus:
                out["focus"] = focus
            return out
        every = int((f or {}).get("every_n", 0))
        shots = []
        self._partial = {"name": name, "kind": "image", "setup": set_, "points": shots, "of": len(pts)}
        for i, (x, y) in enumerate(pts):
            pos = self.goto(float(x), float(y))
            focus = self.focus(f, s) if f and (i == 0 or (every and i % every == 0)) else None
            res, dt = self._acquire(acq)
            pn = f"{name}_p{i + 1:02d}"
            files = self._save(pn, res, {"setup": set_, "acquire": acq, "seconds": dt, "point": pos, "focus": focus})
            shots.append({"point": i + 1, **pos, "files": files, "seconds": dt,
                          **({"focus": focus} if focus else {})})
            self.state(point=i + 1, points=len(pts))
        return {"ok": True, "kind": "image", "points": shots, "setup": set_,
                "files": {"png": [p["files"].get("png") for p in shots if p["files"].get("png")]}}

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
        t0 = time.time()
        pos = self.goto(x, y)
        out = {"ok": True, "kind": "move", **pos, "seconds": round(time.time() - t0, 2)}
        if m.get("stay") and not m.get("to_home"):
            st = self.a.stage()
            self.home = [st["x_m"], st["y_m"]]
            self.results["home_m"] = list(self.home)
            out["new_home_mm"] = [round(v * 1e3, 4) for v in self.home]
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
            problems.append(f"the instrument is in {st.get('instrument_mode')}: wake it in the Phenom UI")
        if st.get("door") == "Open":
            problems.append("the sample door is open")
        moves = any(self._offsets(s) for s in self.studies.values())
        if moves:
            try:
                if (self.a.stage() or {}).get("mode") == "NotHomed":
                    problems.append("the stage is not homed")
            except Exception:  # noqa: BLE001
                pass
        if problems:
            raise Refused("; ".join(problems))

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
            self.precheck()
            names = study_order(self.studies)
            policy = confirm_policy()
            self.results["confirm_policy"] = policy
            if policy == "request":
                self.confirm(names)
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
                if policy == "study":
                    self.confirm([name])
                s = self.studies[name]
                self.state(state="running", study=name, index=i, of=len(names), question=None)
                self.log(f"study {i}/{len(names)} {name} ({s['kind']})")
                t0 = time.time()
                self._partial = None
                try:
                    r = {"image": self.run_image, "navcam": self.run_navcam, "move": self.run_move,
                         "focus": self.run_focus}[s["kind"]](name, s)
                except Stop:
                    raise
                except Exception as e:  # noqa: BLE001 - one study fails, the request goes on
                    r = {"ok": False, "kind": s["kind"], "error": f"{type(e).__name__}: {e}"}
                    self.log(f"{name}: {r['error']}")
                r.setdefault("seconds", round(time.time() - t0, 2))
                self.results["studies"][name] = r
                self.allowed_modes = ()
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
            store.write_json(self.folder / "results.json", self.results)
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
