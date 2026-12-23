"""panel.py — the operator panel on the instrument PC (`phnt panel`; Start > phnt > phnt panel): a tkinter window.

In boxes, as ls6t's status window (2026.12.04.2, Nicola: easier to find a reading by where it sits):
  - Phenom: the instrument and operational modes, whether it can image, door, vacuum, exclusive access, the read;
  - Instrument held by: phnt's lock (which request, which account), the session, the request's state, study,
    time against its estimate, studies done, its survey;
  - Beam and detectors: kV, spot, detector, SED, charge reduction, emission, EDS;
  - Stage: x / y, under the SEM or the NavCam, WD, field, the sample holder;
  - Last checks: the EDS energy calibrations, the NavCam overview's mapping, the focus kept, the health flags;
  - Window: always on top, when it was read, phnt's version;
  - the warnings (red), the request with Yes / No and STOP (for the running request: the runner stops within about
    a second), and the latest image or plot of the latest request.
The instrument is read on the panel's own connection (quick reads every second, a full status every 15 s: the same
reads as `phnt report --watch`, read only).

Optional: without it, the runner asks in the chat and STOP is the `cancel` tool or `phnt stop`. With it, the
runner says the question can also be answered here, and the first answer counts (chat or panel). It writes
PHNT_HOME/panel/alive every second so the runner knows it runs.

Two ways to run it:
  phnt panel                      on the instrument PC (seen over remote desktop from another computer);
  phnt panel --ssh USER@PC        on another computer (a Mac): the same window, fed over one SSH connection by
                                  `phnt panel-feed` on the PC, which reads the instrument there and sends what the
                                  window shows once a second (JSON lines); STOP and Yes/No go back the same way. That
                                  computer needs phnt (pip) and a Python with tkinter, not PyPhenom.

The window's logic (rows, colours, the request line) is in plain functions, tested without a screen; the window
itself is thin.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__, adapter, api, config, profile, runner_lock as runner, store

OK, WARN, BAD, NONE = "ok", "warn", "bad", "none"
COLORS = {OK: "#1b7f3b", WARN: "#a86400", BAD: "#b3261e", NONE: "#555555"}
STOP_IDLE_BG = "#9e9e9e"     # STOP with nothing to stop: grey, not red
FULL_EVERY_S = 15.0
ALIVE_EVERY_S = 1.5          # panel_alive() checks < 5 s: no need to rewrite `alive` on every poll/click


def _f(x, fmt="{:.3g}"):
    return "–" if x is None else fmt.format(x)


def merge(full: dict | None, quick: dict | None) -> dict:
    """The last full status with newer quick reads over it, and its summary and warnings worked out again."""
    s = dict(full or {})
    for k, v in (quick or {}).items():
        if k not in ("summary", "warnings", "backend"):
            s[k] = v
    if s:
        s["summary"], s["warnings"] = adapter.summarise(s)
    return s


def rows(s: dict) -> list:
    """[(label, text, level)] for the instrument part of the window."""
    if not s:
        return [("Instrument", "not read yet", NONE)]
    sm = s.get("summary") or {}
    im, om = s.get("instrument_mode"), s.get("operational_mode")
    out = [("Instrument", f"{im or '–'} / {om or '–'}",
            OK if im == "Operational" and om in ("LiveSem", "AcquireSemImage") else
            WARN if im == "Operational" else BAD)]
    door = s.get("door")
    out.append(("Door", door or "–", OK if door == "Closed" else BAD if door == "Open" else NONE))
    p = sm.get("pressure_pa")
    vac = sm.get("vacuum_stable")
    out.append(("Vacuum", ("stable" if vac else "changing" if vac is False else "–")
                + (f", {_f(p)} Pa" if p is not None else ""), OK if vac else WARN if vac is False else NONE))
    out.append(("SED", str(sm.get("sed") or "–"), OK if sm.get("sed") == "Enabled" else NONE))
    sp = (s.get("spot") or {}).get("value")
    out.append(("Beam", f"{_f(sm.get('kv'), '{:g}')} kV, spot {_f(sp, '{:g}')}", NONE))
    out.append(("WD / field", f"WD {_f(sm.get('wd_mm'), '{:.3f}')} mm, field {_f(sm.get('hfw_um'), '{:.4g}')} µm",
                NONE))
    st = sm.get("stage_mm") or [None, None]
    nav = runner.stage_under_navcam(s)
    if nav:      # the NavCam's fixed reading is not the sample's (2026-12-07): the SEM's last position instead
        sp_ = nav.get("sem_stage_mm")
        out.append(("Stage", (f"under the SEM last at x {sp_[0]:.3f} mm, y {sp_[1]:.3f} mm ({nav['recorded'][11:]})"
                              if sp_ else "NavCam reading only (no SEM position recorded)"), NONE))
    else:
        out.append(("Stage", f"x {_f(st[0], '{:.3f}')} mm, y {_f(st[1], '{:.3f}')} mm", NONE))
    t = (s.get("spectrometer") or {}).get("temperature_k")
    eds = sm.get("eds")
    out.append(("EDS", f"{eds or '–'}" + (f", detector {t:.1f} K" if t is not None else ""),
                OK if sm.get("eds_ready") else WARN if eds == "busy elsewhere" else NONE))
    ex = s.get("exclusive") or {}
    out.append(("Exclusive", f"held: {ex.get('message') or '(no message)'}" if ex.get("held") else "free",
                WARN if ex.get("held") else NONE))
    out.append(("Can image", "yes" if sm.get("can_image") else "no", OK if sm.get("can_image") else WARN))
    return out


def _when(t) -> str:
    """'HH:MM' today, else 'MM-DD HH:MM', from 'YYYY-MM-DD HH:MM:SS' or epoch seconds."""
    try:
        if isinstance(t, (int, float)):
            t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
        d, hm = str(t).split(" ", 1)
        return hm[:5] if d == time.strftime("%Y-%m-%d") else f"{d[5:]} {hm[:5]}"
    except (ValueError, TypeError):
        return str(t or "–")


def _ago(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s} s" if s < 90 else f"{s // 60} min" if s < 5400 else f"{s // 3600} h {s % 3600 // 60} min"


def elapsed(st: dict) -> float | None:
    """Seconds since the request started, counted on while it runs or waits for an answer (the runner writes its
    state only when something changes: at the XL, 2026-12-04, the question showed 0 s for a minute)."""
    el = st.get("elapsed_s")
    if el is None:
        return None
    if st.get("state") not in runner.FINAL and st.get("updated"):
        try:
            el += max(0.0, time.time() - time.mktime(time.strptime(st["updated"], "%Y-%m-%d %H:%M:%S")))
        except (ValueError, OverflowError):
            pass
    return el


_EST: dict = {}
_EST_MAX = 256


def _estimate_s(folder) -> float | None:
    """The request's estimate (seconds), worked out once per request."""
    if not folder:
        return None
    key = str(folder)
    if key not in _EST:
        if len(_EST) >= _EST_MAX:
            _EST.pop(next(iter(_EST)))
        try:
            req = store.read_json(Path(folder) / "request.json")
            if req.get("estimate_min") is not None:
                _EST[key] = float(req["estimate_min"]) * 60.0
            else:
                from . import format as fmt
                studies = req.get("studies") or {}
                v = fmt.validate(studies, profile.load())
                _EST[key] = sum((r.get("estimate") or {}).get("seconds", 0) for r in v.values())
        except Exception:  # noqa: BLE001 - the panel shows no estimate rather than failing
            _EST[key] = None
    return _EST[key]


def context() -> dict:
    """What the boxes show besides the instrument's reads: the request, phnt's lock, the session, the records."""
    from . import images
    st = current_request()
    sess = {}
    if config.facility_active():
        from lab_translator.sessions import Files
        from .facility import FAC
        sess = store.read_json(Files(FAC).session_path())
    req_meta = store.read_json(Path(st["folder"]) / "request.json") if st.get("folder") else {}
    return {"request": st, "request_meta": req_meta, "holder": runner.lock_holder(), "session": sess,
            "facility": config.facility_active(), "eds": store.read(runner.CALIBRATION),
            "navcam": store.read(images.MAP), "focus": store.read(runner.MEMORY)}


def groups(s: dict, ctx: dict | None = None, when: str = "", _rows: list | None = None) -> list:
    """[{title, rows: [(label, text, level)]}]: the boxes of the window (the web page draws the same)."""
    ctx = ctx or {}
    r = {n: (t, lv) for n, t, lv in (_rows if _rows is not None else rows(s))}
    sm = s.get("summary") or {}
    om = s.get("operational_mode")
    g = []
    g.append({"title": "Phenom", "rows": [
        ("Instrument", *r.get("Instrument", ("–", NONE))), ("Can image", *r.get("Can image", ("–", NONE))),
        ("Door", *r.get("Door", ("–", NONE))), ("Vacuum", *r.get("Vacuum", ("–", NONE))),
        ("Exclusive", *r.get("Exclusive", ("–", NONE))),
        ("Read", when or "not read yet", BAD if "could not read" in when else NONE)]})
    st = ctx.get("request") or {}
    h = ctx.get("holder")
    held = []
    if h:
        held.append(("Holder", (f"{h['user']}" if h.get("user") else "a request")
                     + f", since {_when(h.get('since'))}", WARN))
    else:
        held.append(("Holder", "nobody: the instrument is free", OK))
    se = ctx.get("session") or {}
    if not ctx.get("facility"):
        held.append(("Session", "– (single mode)", NONE))
    elif se.get("started_at") and not se.get("ended") and runner.record_alive(se):
        held.append(("Session", f"{se.get('user')}, {'paired' if se.get('paired') else 'waiting for the code'}"
                     + (f", until {se['until']}" if se.get("until") else ""), OK))
    else:
        held.append(("Session", "none" + (f" (the last ended {_when(se.get('ended_at'))})" if se.get("ended_at")
                                          else ""), NONE))
    rv = request_view(st)
    if st.get("request"):
        held.append(("Request", st["request"], NONE))
        held.append(("State", str(st.get("state")), rv["level"]))
        held.append(("Study", f"{st.get('index')}/{st.get('of')} {st['study']}" if st.get("study") else "–", NONE))
        est = _estimate_s(st.get("folder"))
        el = elapsed(st)
        held.append(("Running / estimate", (_ago(el) if el is not None else "–")
                     + (f" / ~{_ago(max(est, 1))}" if est is not None else ""), NONE))
        done = st.get("studies_ok")
        extra = "".join(f", {st[k]} {w}" for k, w in (("studies_stopped", "stopped"), ("studies_failed", "failed"))
                        if st.get(k))
        held.append(("Studies done", f"{done} of {st['of']}{extra}" if done is not None and st.get("of") else "–",
                     BAD if st.get("studies_failed") else NONE))
        req_meta = ctx["request_meta"] if "request_meta" in ctx else (
            store.read_json(Path(st["folder"]) / "request.json") if st.get("folder") else {})
        sv = (req_meta or {}).get("survey")
        held.append(("Survey", str(sv) if sv else "–", NONE))
    else:
        held += [("Request", "none", NONE), ("State", "–", NONE), ("Study", "–", NONE), ("Running / estimate", "–", NONE),
                 ("Studies done", "–", NONE), ("Survey", "–", NONE)]
    g.append({"title": "Instrument held by", "rows": held})
    vm = s.get("viewing_mode") or {}
    cr = s.get("charge_reduction") or {}
    em = (s.get("emission") or {}).get("current_a")
    kv, sp = sm.get("kv"), (s.get("spot") or {}).get("value")
    g.append({"title": "Beam and detectors", "rows": [
        ("kV", _f(kv, "{:g}"), NONE), ("Spot", _f(sp, "{:g}"), NONE), ("Detector", vm.get("detector") or "–", NONE),
        ("SED", *r.get("SED", ("–", NONE))), ("Charge reduction", cr.get("target") or "–", NONE),
        ("Emission", f"{em * 1e6:.1f} µA" if em else "–", NONE), ("EDS", *r.get("EDS", ("–", NONE)))]})
    stg = sm.get("stage_mm") or [None, None]
    hd = s.get("holder") or {}
    under = ("SEM" if om in ("LiveSem", "AcquireSemImage", "SelectingSem") else
             "NavCam" if om in ("LiveNavCam", "AcquireNavCamImage", "SelectingNavCam") else "–")
    g.append({"title": "Stage", "rows": [
        ("X / Y", f"{_f(stg[0], '{:.3f}')} / {_f(stg[1], '{:.3f}')} mm", NONE), ("Under", under, NONE),
        ("Moving", (s.get("stage") or {}).get("mode") or "–", NONE),
        ("WD", f"{_f(sm.get('wd_mm'), '{:.3f}')} mm", NONE), ("Field", f"{_f(sm.get('hfw_um'), '{:.4g}')} µm", NONE),
        ("Holder", f"{hd.get('type_name') or '–'}" + (f" ({hd['status']})" if hd.get("status") else ""),
         NONE if hd.get("status") in (None, "Present") else WARN)]})
    eds = ctx.get("eds") or {}
    cal = sorted(((v.get("when") or "", k) for k, v in eds.items() if isinstance(v, dict)), reverse=True)
    nav = (ctx.get("navcam") or {}).get(str(hd.get("type"))) if hd.get("type") is not None else None
    foc = (ctx.get("focus") or {}).get(str(hd.get("id"))) if hd.get("id") else None
    hl = s.get("health") or {}
    bad = [k for k, v in hl.items() if (k.endswith("OK") and v is False) or (k == "DoorOpen" and v)]
    g.append({"title": "Last checks", "rows": [
        ("EDS energy", ", ".join(f"{k} kV {_when(w)}" for w, k in cal[:2]) + (" …" if len(cal) > 2 else "")
         if cal else "none yet (calibration eds_energy)", NONE if cal else WARN),
        ("NavCam overview", f"mapped {_when(nav.get('when'))}, within {nav.get('residual_mm')} mm" if nav else
         "not mapped (calibration navcam_offset)", NONE),
        ("Focus kept", f"WD {foc['wd_m'] * 1e3:.3f} mm ({foc.get('how')}, {_when(foc.get('time'))})"
         if foc and foc.get("wd_m") else "–", NONE),
        ("Health", ("not OK: " + ", ".join(bad)) if bad else "all OK" if hl else "–",
         BAD if bad else OK if hl else NONE)]})
    return g


_LATEST_IMAGE_CACHE: dict = {}


def latest_image(st: dict | None, cache: dict | None = None) -> dict | None:
    """The newest PNG of the latest request (an image, a mosaic, a sheet or a plot): {key, label, png (a small copy,
    base64)}, or None."""
    import base64
    from . import render
    if cache is None:
        cache = _LATEST_IMAGE_CACHE
    folder = (st or {}).get("folder")
    if not folder:
        return None
    p, mt = None, -1.0
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not entry.name.lower().endswith(".png"):
                    continue
                try:
                    m = entry.stat().st_mtime
                except OSError:
                    continue
                if m > mt:
                    p, mt = Path(entry.path), m
    except OSError:
        return None
    if p is None:
        return None
    key = f"{Path(folder).name}/{p.name}@{mt:.0f}"
    if cache.get("key") != key:
        try:
            a = render.thumbnail(render.read_png(p.read_bytes()))
            cache.clear()
            cache.update(key=key, label=f"{Path(folder).name}/{p.name}  ({time.strftime('%H:%M:%S', time.localtime(mt))})",
                         png=base64.b64encode(render.png_bytes(a)).decode("ascii"))
        except (OSError, ValueError, Exception):  # noqa: BLE001 - no picture rather than no panel
            return {"key": key, "label": f"{Path(folder).name}/{p.name} (no preview)", "png": None}
    return dict(cache)


def request_view(st: dict | None) -> dict:
    """The request part: {line, level, question, can_stop, can_answer, request}."""
    if not st or not st.get("request"):
        return {"line": "No request", "level": NONE, "question": "", "can_stop": False, "can_answer": False,
                "request": None}
    state = st.get("state")
    line = f"{st['request']}: {state}"
    if state == "running" and st.get("study"):
        line += f", study {st.get('index')}/{st.get('of')} {st['study']}"
    el = elapsed(st)
    if el is not None:
        line += f" ({_ago(el)})"
    if state in runner.FINAL and st.get("message"):
        line += f": {st['message']}"
    level = (OK if state == "done" else BAD if state in ("failed",) else WARN if state in runner.FINAL else
             WARN if state == "awaiting_confirmation" else OK)
    asking = state == "awaiting_confirmation"
    return {"line": line, "level": level, "question": (st.get("question") or "") if asking else "",
            "can_stop": state not in runner.FINAL, "can_answer": asking, "request": st["request"],
            "question_id": st.get("question_id") if asking else None, "updated": st.get("updated")}


# A Yes in the panel only after the question has been on screen YES_DELAY_S, and never from the keyboard: two
# mistaken Yes clicks within ~3 s of the question appearing (H6 2026-12-01, K1 2026-12-02)
YES_DELAY_S = 2.0


def current_request() -> dict:
    """The runner's status file, refreshed from the request's own state.json (the newest word)."""
    st = store.read_json(runner.panel_dir() / "status.json")
    if st.get("folder"):
        fresh = store.read_json(Path(st["folder"]) / "state.json")
        if fresh:
            st.update(fresh)
    return st


def touch_alive():
    p = runner.panel_dir() / "alive"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(time.time()), encoding="utf-8")


def stop(request: str | None):
    runner.write_stop(request or "*", by="panel")
    if request:
        api.cancel(request, by="panel")


def answer(request: str, yes: bool, question_id: str | None = None) -> dict:
    """The operator's answer to the question the panel showed (question_id: refused if another waits by then)."""
    return api.confirm(request, "yes" if yes else "no", by="panel", question_id=question_id)


class Reader(threading.Thread):
    """Reads the instrument on its own connection (quick reads, a full status now and then), so the window never
    waits on PyPhenom (a read took 6 s during a Standby transition, 2026-11-23)."""

    def __init__(self, every_s: float):
        super().__init__(name="panel-reader", daemon=True)
        self.every_s = every_s
        self.full, self.quick, self.error, self.when, self.read_s = None, None, None, None, None
        self._lock = threading.Lock()
        self.done = threading.Event()

    def snapshot(self) -> tuple[dict | None, dict | None, str | None, str | None, float | None]:
        """Consistent (full, quick, error, when, read_s) read under the lock, never waiting on PyPhenom."""
        with self._lock:
            return self.full, self.quick, self.error, self.when, self.read_s

    def run(self):
        a, next_full = None, 0.0
        while not self.done.is_set():
            t0 = time.monotonic()
            try:
                if a is None:
                    a = adapter.get()
                skip = adapter.QUIET_WHILE_RUNNING if runner.request_active() else None
                if t0 >= next_full:
                    full = a.status(skip)
                    when, read_s = time.strftime("%H:%M:%S"), time.monotonic() - t0
                    with self._lock:
                        self.full, self.quick, self.error, self.when, self.read_s = full, None, None, when, read_s
                    next_full = t0 + FULL_EVERY_S
                else:
                    quick = a.quick(skip)
                    when, read_s = time.strftime("%H:%M:%S"), time.monotonic() - t0
                    with self._lock:
                        self.quick, self.error, self.when, self.read_s = quick, None, when, read_s
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
                with self._lock:
                    self.error = err
                a = None
                self.done.wait(5.0)
            self.done.wait(max(0.0, self.every_s - (time.monotonic() - t0)))


# --------------------------------------------------------------------------------------------- what the window shows

def view(reader: "Reader") -> dict:
    """Everything the window shows, ready to draw: what the PC sends to a panel on another computer, too."""
    full, quick, error, read_when, read_s = (
        reader.snapshot() if hasattr(reader, "snapshot")
        else (reader.full, reader.quick, reader.error, reader.when, reader.read_s)
    )
    s = merge(full, quick)
    errs = s.get("read_errors")
    when = ((f"read {read_when}" + (f" in {read_s:.2f} s" if read_s else "")) if read_when
            else "reading…") + (f"   could not read: {error}" if error else "") \
        + (f"   read errors: {errs}" if errs else "")
    ctx = context()
    r = rows(s)
    return {"rows": r, "groups": groups(s, ctx, when, _rows=r), "warnings": s.get("warnings") or [], "when": when,
            "request": request_view(ctx["request"]), "latest": latest_image(ctx["request"]),
            "mode": config.mode(), "version": __version__, "instrument": profile.instrument_name()}


class Local:
    """The panel on the instrument PC: reads here."""

    def __init__(self, every_s: float):
        self.reader = Reader(every_s)
        self.reader.start()
        self.where = "this PC"
        self._alive_at: float | None = None

    def view(self) -> dict:
        now = time.monotonic()
        if self._alive_at is None or now - self._alive_at >= ALIVE_EVERY_S:
            try:
                touch_alive()
                self._alive_at = now
            except OSError:
                pass
        return view(self.reader)

    def stop(self, request):
        stop(request)

    def answer(self, request, yes: bool, question_id: str | None = None) -> dict:
        return answer(request, yes, question_id)

    def close(self):
        self.reader.done.set()
        try:
            (runner.panel_dir() / "alive").unlink()
        except OSError:
            pass


def feed(every_s: float = 1.0, out=None, inp=None) -> int:
    """`phnt panel-feed`, on the PC for a panel on another computer: one JSON line per second (view()), and
    commands read from stdin ({"cmd": "stop", "request": ID} or {"cmd": "answer", "request": ID, "yes": true});
    ends when stdin closes (the SSH connection ends)."""
    out = out or sys.stdout
    inp = inp or sys.stdin
    from . import lifecycle
    lifecycle.watch_exit()
    reader = Reader(every_s)
    reader.start()
    done = threading.Event()

    def commands():
        for line in inp:
            try:
                c = json.loads(line)
                if c.get("cmd") == "stop":
                    stop(c.get("request"))
                elif c.get("cmd") == "answer" and c.get("request"):
                    r = answer(c["request"], bool(c.get("yes")), c.get("question_id"))
                    if not r.get("ok"):
                        print(json.dumps({"error": r.get("error")}), file=out, flush=True)
            except Exception as e:  # noqa: BLE001 - a bad line must not end the feed
                print(json.dumps({"error": f"{type(e).__name__}: {e}"}), file=out, flush=True)
        done.set()
    threading.Thread(target=commands, name="feed-commands", daemon=True).start()
    sent = None
    alive_at: float | None = None
    try:
        while not done.is_set():
            now = time.monotonic()
            if alive_at is None or now - alive_at >= ALIVE_EVERY_S:
                try:
                    touch_alive()
                    alive_at = now
                except OSError:
                    pass
            v = view(reader)
            lt = v.get("latest")
            if lt and lt.get("key") == sent:
                v["latest"] = {k: x for k, x in lt.items() if k != "png"}      # the picture once, when it changes
            elif lt:
                sent = lt.get("key")
            print(json.dumps(v, default=str), file=out, flush=True)
            done.wait(every_s)
    except (BrokenPipeError, OSError):
        pass
    finally:
        reader.done.set()
    return 0


def remote_cli(python: str | None, args: str) -> str:
    """The command line for phnt on the PC: `phnt <args>` (the per-machine installer puts phnt on every account's
    PATH, 2026.12.03.17), or that Python's when --python is given."""
    return f'"{python}" -m phenom_translator.cli {args}' if python else f"phnt {args}"


def ssh_command(target: str, python: str | None = None) -> list:
    """The SSH command that starts the feed on the PC (as the Claude app's entry: -T, -x, BatchMode)."""
    return ["ssh", "-T", "-x", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", target,
            remote_cli(python, "panel-feed")]


class Remote:
    """The panel on another computer: fed by `phnt panel-feed` on the PC over one connection (SSH, or any command
    that runs it: tests run it locally)."""

    def __init__(self, cmd: list, label: str):
        self.cmd, self.where = cmd, label
        self.latest, self.error, self.proc = None, None, None
        self._png = {}                                 # the latest picture, by its key (sent once)
        self.done = threading.Event()
        self.lock = threading.Lock()
        self._state_lock = threading.Lock()
        threading.Thread(target=self._run, name="panel-remote", daemon=True).start()

    def _run(self):
        while not self.done.is_set():
            try:
                self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
                for line in self.proc.stdout:
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    d = json.loads(line)
                    if "rows" in d:
                        lt = d.get("latest") or {}
                        if lt.get("png"):
                            self._png = {lt["key"]: lt["png"]}
                        elif lt.get("key") in self._png:
                            lt["png"] = self._png[lt["key"]]
                        with self._state_lock:
                            self.latest, self.error = d, None
                    elif d.get("error"):
                        with self._state_lock:
                            self.error = d["error"]
                err = (self.proc.stderr.read() or "").strip().splitlines()
                if any("invalid choice: 'panel-feed'" in e for e in err):
                    # 2026-12-01: the Mac's panel against a PC still on 2026.12.01.5
                    msg = ("the phnt on the PC is older than 2026.12.01.6 (no panel-feed): install the "
                           "latest phnt-setup there; this window connects again by itself")
                else:
                    msg = "the connection ended" + (f": {err[-1]}" if err else "")
                with self._state_lock:
                    self.error = msg
            except Exception as e:  # noqa: BLE001
                with self._state_lock:
                    self.error = f"{type(e).__name__}: {e}"
            with self._state_lock:
                self.latest = None
            self._png = {}
            self.done.wait(5.0)                        # then connect again

    def _send(self, cmd: dict):
        p = self.proc
        if p and p.poll() is None and p.stdin:
            with self.lock:
                p.stdin.write(json.dumps(cmd) + "\n")
                p.stdin.flush()

    def view(self) -> dict:
        with self._state_lock:
            latest, error = self.latest, self.error
        if latest:
            v = dict(latest)
            if error:
                v["when"] = f"{v.get('when', '')}   {error}"
            return v
        return {"rows": rows({}), "groups": groups({}, {}, ""), "warnings": [], "request": request_view({}),
                "when": f"connecting to {self.where}…" + (f"   {error}" if error else "")}

    def stop(self, request):
        self._send({"cmd": "stop", "request": request})

    def answer(self, request, yes: bool, question_id: str | None = None) -> dict:
        self._send({"cmd": "answer", "request": request, "yes": bool(yes), "question_id": question_id})
        return {"ok": True}                       # the PC's refusal, if any, comes back as the feed's error line

    def close(self):
        self.done.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=3)
            except Exception:  # noqa: BLE001
                p.kill()


# --------------------------------------------------------------------------------------------- the window

def main(every_s: float = 1.0, close_after_s: float | None = None, ssh: str | None = None,
         python: str | None = None, command: list | None = None) -> int:
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except ImportError as e:
        print(f"phnt panel needs tkinter ({e}): the installer includes it; on a Mac, a Python with tkinter "
              "(python.org's installer, or Homebrew: brew install python-tk)")
        return 1
    if command or ssh:
        src = Remote(command or ssh_command(ssh, python), ssh or "the feed")
    else:
        src = Local(every_s)
    from . import lifecycle
    lifecycle.watch_exit()
    root = tk.Tk()
    def title(name):
        root.title(f"phnt {__version__}: {name}" + (f" via {src.where}" if src.where != "this PC" else "")
                   + (f" ({config.mode()})" if config.mode() != "phenom" and src.where == "this PC" else ""))
    title(profile.instrument_name() if src.where == "this PC" else "Phenom")
    root.attributes("-topmost", True)
    base = tkfont.nametofont("TkDefaultFont")
    big = base.copy()
    big.configure(size=base.cget("size") + 2, weight="bold")
    bold = base.copy()
    bold.configure(weight="bold")
    PAD = {"padx": 6, "pady": 4}

    # the boxes, as ls6t's status window: three across, the Window box last; drawn again if what the PC sends
    # changes shape (a PC on another version)
    boxes = tk.Frame(root)
    boxes.pack(fill="x", padx=6, pady=(6, 0))
    for c in range(3):
        boxes.grid_columnconfigure(c, weight=1, uniform="box")
    cells, shape = {}, {"key": None}
    top = tk.BooleanVar(value=True)

    def build(gs):
        for w in boxes.winfo_children():
            w.destroy()
        cells.clear()
        n = 0
        for g in gs:
            f = tk.LabelFrame(boxes, text=g["title"], padx=6, pady=4)
            f.grid(row=n // 3, column=n % 3, sticky="nsew", **PAD)
            for i, (name, _, _) in enumerate(g["rows"]):
                tk.Label(f, text=name, anchor="w").grid(row=i, column=0, sticky="nw", padx=(0, 10))
                v = tk.Label(f, text="–", anchor="w", justify="left", font=bold, wraplength=200)
                v.grid(row=i, column=1, sticky="w")
                cells[(g["title"], name)] = v
            n += 1
        win = tk.LabelFrame(boxes, text="Window", padx=6, pady=4)
        win.grid(row=n // 3, column=n % 3, sticky="nsew", **PAD)
        tk.Checkbutton(win, text="always on top", variable=top,
                       command=lambda: root.attributes("-topmost", top.get())).pack(anchor="w")
        cells["when"] = tk.Label(win, text="", fg=COLORS[NONE], anchor="w", justify="left", wraplength=260)
        cells["when"].pack(anchor="w", pady=(6, 0))
        tk.Label(win, text=f"phnt {__version__}" + (f" · {config.mode()}" if config.mode() != "phenom" else ""),
                 fg=COLORS[NONE], anchor="w").pack(anchor="w")

    warn = tk.Label(root, text="", fg=COLORS[BAD], justify="left", anchor="w", wraplength=760)
    warn.pack(fill="x", padx=12, pady=(4, 0))

    rq = tk.LabelFrame(root, text="Request", padx=8, pady=4)
    rq.pack(fill="x", padx=12, pady=(6, 0))
    req = tk.Label(rq, text="No request", anchor="w", justify="left", wraplength=760, font=bold)
    req.pack(fill="x")
    q = tk.Label(rq, text="", anchor="w", justify="left", wraplength=760, fg="#0b3d91")
    q.pack(fill="x")
    buttons = tk.Frame(rq)
    buttons.pack(fill="x", pady=(6, 2))
    state = {"request": None, "key": None, "asked": time.monotonic(), "img": None, "img_key": None,
             "question_id": None, "note": ("", 0.0)}

    def answer(yes: bool):
        # the question shown (its id): another asked by the time of the click is not answered (2026.12.10.1)
        r = src.answer(state["request"], yes, state.get("question_id"))
        if isinstance(r, dict) and not r.get("ok", True):
            state["note"] = (r.get("error") or "not answered", time.monotonic())

    # No first and apart from Yes, each with its own colour and words: they were easy to mix up (2026-12-01, H6)
    no = tk.Button(buttons, text="No, do not run", width=14, bg="#e8e8e8", takefocus=0,
                   command=lambda: answer(False))
    yes = tk.Button(buttons, text="Yes, go ahead", width=16, bg="#d8f0dc", fg="#1b5e20", takefocus=0,
                    command=lambda: answer(True)
                    if time.monotonic() - state.get("asked", 0.0) >= YES_DELAY_S else None)
    for b in (no, yes):                    # the mouse only: Space and Enter do nothing on them
        b.bind("<KeyPress-space>", lambda e: "break")
        b.bind("<Return>", lambda e: "break")
    stp = tk.Button(buttons, text="STOP", width=12, bg="#b3261e", fg="white", activebackground="#8c1d18",
                    font=big, command=lambda: src.stop(state["request"]))
    no.pack(side="left")
    yes.pack(side="left", padx=(40, 0))
    stp.pack(side="right")

    lt = tk.LabelFrame(root, text="Latest image", padx=8, pady=4)
    lt.pack(fill="both", expand=True, padx=12, pady=(6, 10))
    lt_label = tk.Label(lt, text="none yet", fg=COLORS[NONE], anchor="w")
    lt_label.pack(fill="x")
    lt_img = tk.Label(lt)
    lt_img.pack()

    idle_ms = max(250, min(1000, int(every_s * 1000)))
    yes_job = [None]

    def update_yes():
        yes_job[0] = None
        can = bool(state.get("can_answer"))
        wait = YES_DELAY_S - (time.monotonic() - state.get("asked", 0.0))
        ready = can and wait <= 0
        yes.configure(state="normal" if ready else "disabled",
                      text="Yes, go ahead" if ready or not can else f"Yes, go ahead ({math.ceil(wait)})")
        if can and wait > 0:
            yes_job[0] = root.after(min(250, max(50, int(wait * 1000))), update_yes)

    def refresh():
        v = src.view()
        if v.get("instrument") and v["instrument"] != state.get("name"):
            state["name"] = v["instrument"]
            title(v["instrument"])                       # the PC's own name (a Mac panel learns it from the PC)
        gs = v.get("groups") or [{"title": "The SEM now", "rows": v["rows"]}]    # a PC before 2026.12.04.2
        key = tuple((g["title"], tuple(r[0] for r in g["rows"])) for g in gs)
        if key != shape["key"]:
            build(gs)
            shape["key"] = key
        for g in gs:
            for name, text, level in g["rows"]:
                c = cells.get((g["title"], name))
                if c is not None:
                    c.configure(text=text, fg=COLORS.get(level, COLORS[NONE]) if level != NONE else "black")
        cells["when"].configure(text=v.get("when", ""))
        note, at = state["note"]
        warn.configure(text="\n".join(list(v.get("warnings") or []) + ([note] if note and time.monotonic() - at < 8
                                                                        else [])))
        rv = v["request"]
        state["request"] = rv.get("request")
        state["question_id"] = rv.get("question_id")
        state["can_answer"] = bool(rv["can_answer"])
        req.configure(text=rv["line"], fg=COLORS.get(rv["level"], COLORS[NONE]))
        q.configure(text=rv["question"])
        key = (rv.get("request"), rv["question"]) if rv["can_answer"] else None
        if key != state.get("key"):
            state["key"], state["asked"] = key, time.monotonic()
        if yes_job[0] is not None:
            root.after_cancel(yes_job[0])
            yes_job[0] = None
        update_yes()
        no.configure(state="normal" if rv["can_answer"] else "disabled")
        # grey without a request: a disabled tk button keeps its red and looks pressable (ls6t 2026.12.07.1)
        stp.configure(state="normal" if rv["can_stop"] else "disabled",
                      bg="#b3261e" if rv["can_stop"] else STOP_IDLE_BG)
        la = v.get("latest") or {}
        if la.get("key") != state["img_key"] and (la.get("png") or not la):
            state["img_key"] = la.get("key")
            try:
                state["img"] = tk.PhotoImage(data=la["png"]) if la.get("png") else None
            except (tk.TclError, KeyError):
                state["img"] = None
            lt_img.configure(image=state["img"] or "")
        lt_label.configure(text=la.get("label") or "none yet")
        root.after(idle_ms, refresh)

    def close():
        src.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    if close_after_s:
        root.after(int(close_after_s * 1000), close)       # a smoke test (the installer's workflow)
    refresh()
    root.mainloop()
    return 0
