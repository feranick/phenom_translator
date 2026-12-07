"""sessionui.py — the session window on the PC (`phnt session`, Start > phnt > phnt session): tkinter, no console.

Top to bottom (ls6t's layout, after its field tests): who has the Phenom and until when; the line to type in the chat
with Copy, New code, the code's time left and a QR code; whether a chat is paired; the Phenom now and the request,
with the operator's question (Yes and No side by side on the left: a Yes at the right edge was not seen); STOP, large
and red, at once (a confirmation dialog delayed two STOPs by 15-25 s in ls6t); a message line cleared after 15 s; End
session (asks first: the chat loses access, a running request keeps running); and the reminder to lock the screen,
not to log off.
"""
from __future__ import annotations

import base64
import io
import time

from . import __version__, panel, sessions

USER_GUIDE = "https://github.com/feranick/phenom_translator/blob/main/USER_GUIDE.md"
CLIENT_LINKS = ("The client for your computer, from github.com/feranick/phenom_translator/releases/latest: "
                "Claude desktop phnt-client.mcpb; other chat apps phnt-client-setup.exe (Windows) or "
                "install-phnt-client.sh (Mac, Linux). Guide: USER_GUIDE.md")


def qr_png(text: str, scale: int = 5) -> bytes | None:
    try:
        import segno
    except ImportError:
        return None
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=scale, border=2)
    return buf.getvalue()


def main(port: int | None = None, network_host: str | None = None) -> int:
    import tkinter as tk
    from tkinter import messagebox

    from . import netpanel
    src = panel.Local(1.0)
    try:
        s = sessions.Session(port or netpanel.PORT, network_host, src=src)
    except (sessions.Refused, RuntimeError) as e:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("phnt session", f"No session:\n\n{e}")
        src.close()
        return 2
    import threading
    threading.Thread(target=s.server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()

    root = tk.Tk()
    root.title(f"phnt session: {s.display}")
    root.minsize(640, 560)
    big = ("Consolas", 18) if root.tk.call("tk", "windowingsystem") == "win32" else ("Menlo", 17)
    pad = {"padx": 14, "pady": 4}

    hdr = tk.Label(root, font=("Segoe UI", 15, "bold"), anchor="w")
    hdr.pack(fill="x", **pad)
    sub = tk.Label(root, anchor="w", fg="#555")
    sub.pack(fill="x", padx=14)

    box = tk.LabelFrame(root, text="Type this line in the chat (Claude)", padx=10, pady=8)
    box.pack(fill="x", padx=14, pady=8)
    line = tk.Entry(box, font=big, relief="flat", readonlybackground=root.cget("bg"))
    line.pack(fill="x")
    row = tk.Frame(box)
    row.pack(fill="x", pady=4)
    msg = tk.StringVar()

    def copy():
        root.clipboard_clear()
        root.clipboard_append(s.line())
        say("copied")

    def new_code():
        s.new_code()
        draw_line()
        say("a new code: the previous one no longer works")
    tk.Button(row, text="Copy", command=copy, width=10).pack(side="left")
    tk.Button(row, text="New code", command=new_code, width=10).pack(side="left", padx=6)
    code_left = tk.Label(row, fg="#555")
    code_left.pack(side="left", padx=8)
    qr = tk.Label(box)
    qr.pack(anchor="w", pady=4)
    paired = tk.Label(box, anchor="w")
    paired.pack(fill="x")
    reach = tk.Label(root, anchor="w", fg="#b00020", wraplength=600, justify="left")
    reach.pack(fill="x", padx=14)
    tk.Label(box, text=CLIENT_LINKS, anchor="w", fg="#777", wraplength=600, justify="left").pack(fill="x")

    now = tk.LabelFrame(root, text="The Phenom now", padx=10, pady=6)
    now.pack(fill="both", expand=True, padx=14, pady=4)
    inst = tk.Label(now, anchor="w", justify="left", font=("Segoe UI", 10))
    inst.pack(fill="x")
    req = tk.Label(now, anchor="w", justify="left", font=("Segoe UI", 11, "bold"))
    req.pack(fill="x", pady=(6, 0))
    q = tk.Label(now, anchor="w", justify="left", wraplength=600, fg="#8a4b00")
    q.pack(fill="x")
    qrow = tk.Frame(now)
    qrow.pack(fill="x", pady=4)
    state = {"asked": None, "asked_at": 0.0, "req": None}

    def ans(yes: bool):
        if state["req"]:
            src.answer(state["req"], yes)
            say("answered yes" if yes else "answered no")
    yes_b = tk.Button(qrow, text="Yes, go ahead", width=14, command=lambda: ans(True))
    no_b = tk.Button(qrow, text="No, do not run", width=14, command=lambda: ans(False))
    yes_b.pack(side="left")
    no_b.pack(side="left", padx=6)

    def stop():
        src.stop(state["req"])                       # at once: no dialog (ls6t T9.53)
        say("STOP sent")
    stop_b = tk.Button(root, text="STOP", command=stop, bg="#c62828", fg="white", activebackground="#8e0000",
                       font=("Segoe UI", 16, "bold"), height=1)
    stop_b.pack(fill="x", padx=14, pady=6)
    tk.Label(root, textvariable=msg, anchor="w", fg="#333").pack(fill="x", padx=14)
    said = {"t": 0.0}

    def say(t: str):
        msg.set(t)
        said["t"] = time.time()

    def end_session():
        if messagebox.askyesno("phnt session", "End this session? The chat loses access at once. A request that is "
                                               "running keeps running; its results stay in your folder."):
            finish("ended at the Phenom")
    tk.Button(root, text="End session", command=end_session).pack(anchor="e", padx=14, pady=4)
    tk.Label(root, text="Leaving the Phenom: lock the screen (Windows + L). Do not log off or switch user: that ends "
                        "this session and your measurements.", fg="#c25e00", wraplength=600, justify="left",
             anchor="w").pack(fill="x", padx=14)
    tk.Label(root, text=f"phnt {__version__}", fg="#999", anchor="e").pack(fill="x", padx=14, pady=(0, 6))

    img = {"qr": None, "text": None}

    def draw_line():
        t = s.line()
        line.configure(state="normal")
        line.delete(0, "end")
        line.insert(0, t)
        line.configure(state="readonly")
        if img["text"] != t:
            png = qr_png(t)
            if png:
                img["qr"] = tk.PhotoImage(data=base64.b64encode(png).decode())
                qr.configure(image=img["qr"])
            img["text"] = t

    def finish(reason: str):
        s.end(reason)
        hdr.configure(text="Session ended")
        sub.configure(text=f"{reason}. A running request goes on; a new session reaches it.")
        root.after(int(sessions.END_ANSWER_S * 1000), close)

    def close():
        try:
            s.close(wait=False)
        finally:
            src.close()
            root.destroy()

    def on_close():
        if s.ended:
            close()
        else:
            end_session()
    root.protocol("WM_DELETE_WINDOW", on_close)

    def refresh():
        if not s.ended:
            r = s.tick()
            if r:
                finish(r)
        hdr.configure(text=f"Phenom session for {s.display}")
        if not s.ended:
            sub.configure(text=f"Since {sessions._hm(s.started)} · until {s.until_text()} · "
                               + ("unsupervised runs allowed" if s.unsupervised else
                                  "your requests must end within the session"))
        cs = s.code_state()
        code_left.configure(text=(f"code valid {cs['left_s'] // 60}:{cs['left_s'] % 60:02d}" if cs["live"] else
                                  "code expired or used: press New code for another chat"))
        paired.configure(text=(f"Paired with a chat at {sessions._hm(s.paired_at)}" if s.token_hash and s.paired_at
                               else "No chat paired yet"))
        rc = s.reach
        reach.configure(text=("" if rc is None or rc.get("ok") else f"{sessions.REACH_NOTE}. ({rc.get('error')})"))
        try:
            v = src.view()
        except Exception as e:  # noqa: BLE001
            v = {"rows": [], "request": {"line": f"could not read: {e}", "question": "", "can_answer": False,
                                         "can_stop": False, "request": None}}
        inst.configure(text="\n".join(f"{r[0]}: {r[1]}" for r in v.get("rows", [])[:8] if len(r) >= 2))
        rv = v.get("request") or {}
        state["req"] = rv.get("request")
        req.configure(text=rv.get("line", ""))
        q.configure(text=rv.get("question") or "")
        key = (rv.get("request"), rv.get("question")) if rv.get("can_answer") else None
        if key != state["asked"]:
            state["asked"], state["asked_at"] = key, time.time()
        ready = bool(key) and time.time() - state["asked_at"] >= panel.YES_DELAY_S
        yes_b.configure(state="normal" if ready else "disabled")
        no_b.configure(state="normal" if key else "disabled")
        stop_b.configure(state="normal" if rv.get("can_stop") else "disabled",     # grey when idle (ls6t .07.1)
                         bg="#c62828" if rv.get("can_stop") else panel.STOP_IDLE_BG)
        if msg.get() and time.time() - said["t"] > 15:
            msg.set("")
        if not s.ended:
            draw_line()
        root.after(1000, refresh)

    draw_line()
    refresh()
    root.mainloop()
    return 0
