"""panel.py — the operator panel on the instrument PC (`phnt panel`; Start > phnt > phnt panel): a tkinter window.

  - the SEM now: modes, door, vacuum and pressure, SED, kV and spot, WD and field width, stage, EDS detector,
    exclusive access, whether it can image, the warnings; read on its own connection (quick reads every second, a
    full status every 15 s: the same reads as `phnt report --watch`, read only);
  - the request that runs (from the runner's status file): its state, study and time;
  - STOP (for the running request: the runner stops within about a second), and Yes / No when the runner asks.

Optional: without it, the runner asks in the chat and STOP is the `cancel` tool or `phnt stop`. With it, the
runner says the question can also be answered here, and the first answer counts (chat or panel). It writes
PHNT_HOME/panel/alive every second so the runner knows it runs. Seen over remote desktop when phnt is used from
another computer. The window's logic (rows, colours, the request line) is in plain functions, tested without a
screen; the window itself is thin.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from . import __version__, adapter, api, config, runner, store

OK, WARN, BAD, NONE = "ok", "warn", "bad", "none"
COLORS = {OK: "#1b7f3b", WARN: "#a86400", BAD: "#b3261e", NONE: "#555555"}
FULL_EVERY_S = 15.0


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


def request_view(st: dict | None) -> dict:
    """The request part: {line, level, question, can_stop, can_answer, request}."""
    if not st or not st.get("request"):
        return {"line": "No request", "level": NONE, "question": "", "can_stop": False, "can_answer": False,
                "request": None}
    state = st.get("state")
    line = f"{st['request']}: {state}"
    if state == "running" and st.get("study"):
        line += f", study {st.get('index')}/{st.get('of')} {st['study']}"
    if st.get("elapsed_s") is not None:
        line += f" ({st['elapsed_s']:.0f} s)"
    if state in runner.FINAL and st.get("message"):
        line += f": {st['message']}"
    level = (OK if state == "done" else BAD if state in ("failed",) else WARN if state in runner.FINAL else
             WARN if state == "awaiting_confirmation" else OK)
    asking = state == "awaiting_confirmation"
    return {"line": line, "level": level, "question": (st.get("question") or "") if asking else "",
            "can_stop": state not in runner.FINAL, "can_answer": asking, "request": st["request"]}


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


def answer(request: str, yes: bool) -> dict:
    return api.confirm(request, "yes" if yes else "no", by="panel")


class Reader(threading.Thread):
    """Reads the instrument on its own connection (quick reads, a full status now and then), so the window never
    waits on PyPhenom (a read took 6 s during a Standby transition, 2026-11-23)."""

    def __init__(self, every_s: float):
        super().__init__(name="panel-reader", daemon=True)
        self.every_s = every_s
        self.full, self.quick, self.error, self.when, self.read_s = None, None, None, None, None
        self.done = threading.Event()

    def run(self):
        a, next_full = None, 0.0
        while not self.done.is_set():
            t0 = time.monotonic()
            try:
                if a is None:
                    a = adapter.get()
                if t0 >= next_full:
                    self.full, self.quick = a.status(), None
                    next_full = t0 + FULL_EVERY_S
                else:
                    self.quick = a.quick()
                self.error, self.when = None, time.strftime("%H:%M:%S")
                self.read_s = time.monotonic() - t0
            except Exception as e:  # noqa: BLE001
                self.error = f"{type(e).__name__}: {e}"
                a = None
                self.done.wait(5.0)
            self.done.wait(max(0.0, self.every_s - (time.monotonic() - t0)))


def main(every_s: float = 1.0, close_after_s: float | None = None) -> int:
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except ImportError as e:
        print(f"phnt panel needs tkinter ({e}): the installer includes it; with another Python, install its tkinter")
        return 1
    reader = Reader(every_s)
    reader.start()
    root = tk.Tk()
    root.title(f"phnt {__version__}: Phenom XL" + (f" ({config.mode()})" if config.mode() != "phenom" else ""))
    root.attributes("-topmost", True)
    base = tkfont.nametofont("TkDefaultFont")
    big = base.copy()
    big.configure(size=base.cget("size") + 2, weight="bold")
    pad = {"padx": 8, "pady": 2}

    top = tk.BooleanVar(value=True)
    head = tk.Frame(root)
    head.pack(fill="x", **pad)
    tk.Label(head, text="The SEM now", font=big).pack(side="left")
    tk.Checkbutton(head, text="always on top", variable=top,
                   command=lambda: root.attributes("-topmost", top.get())).pack(side="right")
    grid = tk.Frame(root)
    grid.pack(fill="x", **pad)
    labels = {}
    for i, (name, _, _) in enumerate(rows({"summary": {}, "instrument_mode": "x"})):
        tk.Label(grid, text=name, anchor="w", width=12).grid(row=i, column=0, sticky="w")
        v = tk.Label(grid, text="–", anchor="w", width=46)
        v.grid(row=i, column=1, sticky="w")
        labels[name] = v
    warn = tk.Label(root, text="", fg=COLORS[WARN], justify="left", anchor="w", wraplength=460)
    warn.pack(fill="x", **pad)
    when = tk.Label(root, text="", fg=COLORS[NONE], anchor="w")
    when.pack(fill="x", **pad)

    tk.Label(root, text="Request", font=big, anchor="w").pack(fill="x", padx=8, pady=(10, 2))
    req = tk.Label(root, text="No request", anchor="w", justify="left", wraplength=460)
    req.pack(fill="x", **pad)
    q = tk.Label(root, text="", anchor="w", justify="left", wraplength=460, fg="#0b3d91")
    q.pack(fill="x", **pad)
    buttons = tk.Frame(root)
    buttons.pack(fill="x", padx=8, pady=8)
    state = {"request": None}
    yes = tk.Button(buttons, text="Yes, go ahead", width=14, command=lambda: answer(state["request"], True))
    no = tk.Button(buttons, text="No", width=8, command=lambda: answer(state["request"], False))
    stp = tk.Button(buttons, text="STOP", width=12, bg="#b3261e", fg="white", activebackground="#8c1d18",
                    font=big, command=lambda: stop(state["request"]))
    yes.pack(side="left")
    no.pack(side="left", padx=6)
    stp.pack(side="right")

    def refresh():
        try:
            touch_alive()
        except OSError:
            pass
        s = merge(reader.full, reader.quick)
        for name, text, level in rows(s):
            if name in labels:
                labels[name].configure(text=text, fg=COLORS[level])
        warn.configure(text="\n".join("• " + w for w in (s.get("warnings") or [])))
        errs = s.get("read_errors")
        when.configure(text=(f"read {reader.when}" + (f" in {reader.read_s:.2f} s" if reader.read_s else "")
                             if reader.when else "reading…")
                       + (f"   could not read: {reader.error}" if reader.error else "")
                       + (f"   read errors: {errs}" if errs else ""))
        rv = request_view(current_request())
        state["request"] = rv["request"]
        req.configure(text=rv["line"], fg=COLORS[rv["level"]])
        q.configure(text=rv["question"])
        yes.configure(state="normal" if rv["can_answer"] else "disabled")
        no.configure(state="normal" if rv["can_answer"] else "disabled")
        stp.configure(state="normal" if rv["can_stop"] else "disabled")
        root.after(500, refresh)

    def close():
        reader.done.set()
        try:
            (runner.panel_dir() / "alive").unlink()
        except OSError:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    if close_after_s:
        root.after(int(close_after_s * 1000), close)       # a smoke test (the installer's workflow)
    refresh()
    root.mainloop()
    return 0
