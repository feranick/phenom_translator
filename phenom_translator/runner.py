"""runner.py — runs a request in its own process: `phnt run-request <folder>` (started by api.run_studies).

Phase 2a: `image` (at the current spot) and `navcam` (the sample already under the NavCam, or the Phenom's overview).
Nothing here moves the sample: stage moves, NavCam <-> SEM switching (which moves the sample) and focus are phase 2b.

A request, in order:
  1. phnt's instrument lock (one request at a time on this PC; PHNT_HOME/instrument.lock; a dead holder is cleared);
  2. the instrument checked (Operational, door closed, SEM or NavCam as the studies need);
  3. the operator's Yes (PHNT_CONFIRM: request (default), study, never): asked in the chat (the `confirm` tool, with
     the person's answer) and, if it runs, in the panel on the PC (`phnt panel`); the first answer counts;
  4. PyPhenom's exclusive access ("phnt: <request>"; PHNT_EXCLUSIVE=off skips it);
  5. the settings a study may change (kV, spot, HFW, WD) read as found;
  6. each study, with the watchdog running beside it;
  7. always, whatever happened: the settings put back as found, exclusive access and the lock released, results.

The watchdog (a thread with its own connection to the instrument) stops the request on: STOP (the `cancel` tool,
`phnt stop`, the panel), the door opening, the instrument leaving Operational, a health flag, or the operating mode
changing under the study (someone switched to NavCam in the Phenom UI). It sets the stop and asks PyPhenom to abort
the acquisition; whether a running SemAcquireImage ends at once is Q24 (TESTING H3); otherwise the request stops
when it returns (limits.image_s_max bounds that).
"""
from __future__ import annotations

import json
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
        try:
            if self.a is not None:
                self.a.abort()
        except Exception as e:  # noqa: BLE001
            self.log(f"abort: {type(e).__name__}: {e}")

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
    def question(self, names) -> str:
        parts = []
        for n in names:
            s = self.studies[n]
            setup = s.get("setup") or {}
            what = "the Phenom's NavCam overview" if (s.get("navcam") or {}).get("overview") else \
                "a NavCam image" if s["kind"] == "navcam" else "an SEM image at the current spot"
            extra = ", ".join(f"{k} {v}" for k, v in setup.items())
            parts.append(f"{n}: {what}" + (f" ({extra})" if extra else ""))
        return (f"phnt request {self.id}: " + "; ".join(parts) + ". The stage does not move; kV, spot, field width "
                "and WD are put back at the end. Go ahead?")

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

    def run_image(self, name: str, s: dict) -> dict:
        self.allowed_modes = SEM_MODES
        q = self.a.quick()
        if q.get("operational_mode") not in SEM_MODES:
            raise RuntimeError(f"the sample is not under the SEM ({q.get('operational_mode')}): select the SEM in the "
                               "Phenom UI (phnt switches only from phase 2b)")
        set_ = self.setup(s)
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
        self.check()
        self.a.keep_awake()
        t0 = time.time()
        try:
            res = self.a.acquire_sem(acq)
        except Exception:
            self.check()                   # an abort from the watchdog: a Stop, not a failure
            raise
        self.check()
        dt = round(time.time() - t0, 2)
        files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt})
        return {"ok": True, "kind": "image", "files": files, "setup": set_, "seconds": dt, "meta": res.get("meta")}

    def run_navcam(self, name: str, s: dict) -> dict:
        nc = s.get("navcam") or {}
        t0 = time.time()
        if nc.get("overview"):
            res = self.a.navcam_overview()
        else:
            self.allowed_modes = NAVCAM_MODES
            q = self.a.quick()
            if q.get("operational_mode") not in NAVCAM_MODES:
                raise RuntimeError(f"the sample is not under the NavCam ({q.get('operational_mode')}): select the "
                                   "NavCam in the Phenom UI, or ask for the overview (phnt switches only from 2b)")
            self.a.keep_awake()
            res = self.a.acquire_navcam(nc.get("size_px") or [912, 912], int(nc.get("frames", 1)))
        self.check()
        dt = round(time.time() - t0, 2)
        files = self._save(name, res, {"navcam": nc, "seconds": dt})
        return {"ok": True, "kind": "navcam", "files": files, "seconds": dt, "meta": res.get("meta")}

    # ---- the request -------------------------------------------------------------------------------------------
    def precheck(self):
        st = self.a.quick()
        problems = []
        if st.get("instrument_mode") != "Operational":
            problems.append(f"the instrument is in {st.get('instrument_mode')}: wake it in the Phenom UI")
        if st.get("door") == "Open":
            problems.append("the sample door is open")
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
            self.found = self.a.as_found()
            self.results["as_found"] = self.found
            self.watch_start()
            for i, name in enumerate(names, 1):
                self.check()
                if policy == "study":
                    self.confirm([name])
                s = self.studies[name]
                self.state(state="running", study=name, index=i, of=len(names), question=None)
                self.log(f"study {i}/{len(names)} {name} ({s['kind']})")
                t0 = time.time()
                try:
                    r = (self.run_image if s["kind"] == "image" else self.run_navcam)(name, s)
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
                if exclusive:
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
