"""panel.py — the operator panel on the instrument PC (`phnt panel`; Start > phnt > phnt panel): a tkinter window.

  - the SEM now: modes, door, vacuum and pressure, SED, kV and spot, WD and field width, stage, EDS detector,
    exclusive access, whether it can image, the warnings; read on its own connection (quick reads every second, a
    full status every 15 s: the same reads as `phnt report --watch`, read only);
  - the request that runs (from the runner's status file): its state, study and time;
  - STOP (for the running request: the runner stops within about a second), and Yes / No when the runner asks.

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
import subprocess
import sys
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


# --------------------------------------------------------------------------------------------- what the window shows

def view(reader: "Reader") -> dict:
    """Everything the window shows, ready to draw: what the PC sends to a panel on another computer, too."""
    s = merge(reader.full, reader.quick)
    errs = s.get("read_errors")
    when = ((f"read {reader.when}" + (f" in {reader.read_s:.2f} s" if reader.read_s else "")) if reader.when
            else "reading…") + (f"   could not read: {reader.error}" if reader.error else "") \
        + (f"   read errors: {errs}" if errs else "")
    return {"rows": rows(s), "warnings": s.get("warnings") or [], "when": when,
            "request": request_view(current_request()), "mode": config.mode(), "version": __version__}


class Local:
    """The panel on the instrument PC: reads here."""

    def __init__(self, every_s: float):
        self.reader = Reader(every_s)
        self.reader.start()
        self.where = "this PC"

    def view(self) -> dict:
        try:
            touch_alive()
        except OSError:
            pass
        return view(self.reader)

    def stop(self, request):
        stop(request)

    def answer(self, request, yes: bool):
        answer(request, yes)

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
                    answer(c["request"], bool(c.get("yes")))
            except Exception as e:  # noqa: BLE001 - a bad line must not end the feed
                print(json.dumps({"error": f"{type(e).__name__}: {e}"}), file=out, flush=True)
        done.set()
    threading.Thread(target=commands, name="feed-commands", daemon=True).start()
    try:
        while not done.is_set():
            try:
                touch_alive()
            except OSError:
                pass
            print(json.dumps(view(reader), default=str), file=out, flush=True)
            done.wait(every_s)
    except (BrokenPipeError, OSError):
        pass
    finally:
        reader.done.set()
    return 0


def default_remote_python(user_at_host: str) -> str:
    """The per-user installer's Python on the PC (before 2026.12.03.17), for the user in USER@PC: give it with
    --python on a PC that still has that install."""
    user = user_at_host.split("@", 1)[0] if "@" in user_at_host else "%USERNAME%"
    return f"C:\\Users\\{user}\\AppData\\Local\\Programs\\phnt\\python\\python.exe"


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
        self.done = threading.Event()
        self.lock = threading.Lock()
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
                        self.latest, self.error = d, None
                    elif d.get("error"):
                        self.error = d["error"]
                err = (self.proc.stderr.read() or "").strip().splitlines()
                if any("invalid choice: 'panel-feed'" in e for e in err):
                    # 2026-12-01: the Mac's panel against a PC still on 2026.12.01.5
                    self.error = ("the phnt on the PC is older than 2026.12.01.6 (no panel-feed): install the "
                                  "latest phnt-setup there; this window connects again by itself")
                else:
                    self.error = "the connection ended" + (f": {err[-1]}" if err else "")
            except Exception as e:  # noqa: BLE001
                self.error = f"{type(e).__name__}: {e}"
            self.latest = None
            self.done.wait(5.0)                        # then connect again

    def _send(self, cmd: dict):
        p = self.proc
        if p and p.poll() is None and p.stdin:
            with self.lock:
                p.stdin.write(json.dumps(cmd) + "\n")
                p.stdin.flush()

    def view(self) -> dict:
        if self.latest:
            v = dict(self.latest)
            if self.error:
                v["when"] = f"{v.get('when', '')}   {self.error}"
            return v
        return {"rows": rows({}), "warnings": [], "request": request_view({}),
                "when": f"connecting to {self.where}…" + (f"   {self.error}" if self.error else "")}

    def stop(self, request):
        self._send({"cmd": "stop", "request": request})

    def answer(self, request, yes: bool):
        self._send({"cmd": "answer", "request": request, "yes": bool(yes)})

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
    root.title(f"phnt {__version__}: Phenom XL" + (f" via {src.where}" if src.where != "this PC" else "")
               + (f" ({config.mode()})" if config.mode() != "phenom" and src.where == "this PC" else ""))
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
    when = tk.Label(root, text="", fg=COLORS[NONE], anchor="w", justify="left", wraplength=460)
    when.pack(fill="x", **pad)

    tk.Label(root, text="Request", font=big, anchor="w").pack(fill="x", padx=8, pady=(10, 2))
    req = tk.Label(root, text="No request", anchor="w", justify="left", wraplength=460)
    req.pack(fill="x", **pad)
    q = tk.Label(root, text="", anchor="w", justify="left", wraplength=460, fg="#0b3d91")
    q.pack(fill="x", **pad)
    buttons = tk.Frame(root)
    buttons.pack(fill="x", padx=8, pady=8)
    state = {"request": None, "key": None, "asked": time.monotonic()}
    # No first and apart from Yes, each with its own colour and words: they were easy to mix up (2026-12-01, H6)
    no = tk.Button(buttons, text="No, do not run", width=14, bg="#e8e8e8", takefocus=0,
                   command=lambda: src.answer(state["request"], False))
    yes = tk.Button(buttons, text="Yes, go ahead", width=16, bg="#d8f0dc", fg="#1b5e20", takefocus=0,
                    command=lambda: src.answer(state["request"], True)
                    if time.monotonic() - state.get("asked", 0.0) >= YES_DELAY_S else None)
    for b in (no, yes):                    # the mouse only: Space and Enter do nothing on them
        b.bind("<KeyPress-space>", lambda e: "break")
        b.bind("<Return>", lambda e: "break")
    stp = tk.Button(buttons, text="STOP", width=12, bg="#b3261e", fg="white", activebackground="#8c1d18",
                    font=big, command=lambda: src.stop(state["request"]))
    no.pack(side="left")
    yes.pack(side="left", padx=(40, 0))
    stp.pack(side="right")

    def refresh():
        v = src.view()
        for name, text, level in v["rows"]:
            if name in labels:
                labels[name].configure(text=text, fg=COLORS.get(level, COLORS[NONE]))
        warn.configure(text="\n".join("• " + w for w in v.get("warnings") or []))
        when.configure(text=v.get("when", ""))
        rv = v["request"]
        state["request"] = rv.get("request")
        req.configure(text=rv["line"], fg=COLORS.get(rv["level"], COLORS[NONE]))
        q.configure(text=rv["question"])
        key = (rv.get("request"), rv["question"]) if rv["can_answer"] else None
        if key != state.get("key"):
            state["key"], state["asked"] = key, time.monotonic()
        wait = YES_DELAY_S - (time.monotonic() - state["asked"])
        ready = rv["can_answer"] and wait <= 0
        yes.configure(state="normal" if ready else "disabled",
                      text="Yes, go ahead" if ready or not rv["can_answer"] else f"Yes, go ahead ({math.ceil(wait)})")
        no.configure(state="normal" if rv["can_answer"] else "disabled")
        stp.configure(state="normal" if rv["can_stop"] else "disabled")
        root.after(250 if rv["can_answer"] and wait > 0 else 500, refresh)

    def close():
        src.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    if close_after_s:
        root.after(int(close_after_s * 1000), close)       # a smoke test (the installer's workflow)
    refresh()
    root.mainloop()
    return 0
