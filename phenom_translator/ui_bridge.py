"""ui_bridge.py — desktop-session bridge for Phenom Pure UI Automation, built on `lab_translator.bridge`.

Runs in the interactive Windows desktop session where `PhenomUserInterface` is open (`phnt ui-bridge`, or started
automatically inside `phnt session` when `PHNT_MODE=ui`). The CLI, MCP server, runner, and panels (including over
SSH) talk to it through files in `config.ui_bridge_dir()` (`cmd_<seq>.json`, `res_<seq>.json`, `heartbeat.json`).

Non-blocking STOP / Abort: while `acquire_sem` or `autofocus` holds `Bridge._io`, `UiAdapter.abort()` writes
`abort.json` in the bridge folder; the running verb checks `abort_requested()` every 250 ms and clicks the visible
`Cancel` button immediately.

The cross-platform simulated backend (`FakeUiBackend`) lives in `ui_fake.py` and is re-exported lazily here.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from lab_translator import bridge as B

from . import __version__, config, store, ui_map

PROTOCOL = 1
WATCH_S = 2.5
START_HINT = "start the Pure UI bridge in the desktop session (`phnt ui-bridge` or `phnt session`)"


def abort_path(folder: str | Path) -> Path:
    return Path(folder) / "abort.json"


def request_abort(folder: str | Path, reason: str = "STOP") -> Path:
    p = abort_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    return store.write_json(p, {"time": time.time(), "reason": reason})


def clear_abort(folder: str | Path) -> None:
    try:
        abort_path(folder).unlink()
    except FileNotFoundError:
        pass


def abort_requested(folder: str | Path, since: float = 0.0) -> str | None:
    d = store.read_json(abort_path(folder))
    if not d:
        return None
    if float(d.get("time") or 0.0) >= since - 0.5:
        return str(d.get("reason") or "STOP")
    return None


# ---- Bridge wiring --------------------------------------------------------------------------------------------------
def _make_verbs(backend, folder: Path) -> dict[str, B.Verb]:
    def v_status(ctx):
        if ctx.args.get("sync_stage") and hasattr(backend, "sync_stage"):
            backend.sync_stage()
        st = backend.read_state()
        ctx.publish(st)
        return st

    def v_set_presets(ctx):
        a = ctx.args
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "setting_presets"})
        st = backend.set_presets(
            kv=a.get("kv"),
            spot=a.get("spot"),
            detector=a.get("detector"),
            averaging=a.get("averaging"),
            size_px=a.get("size_px"),
        )
        ctx.publish(st)
        return st

    def v_set_topo_dial(ctx):
        a = ctx.args
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "setting_topo_dial"})
        st = backend.set_topo_dial(float(a["angle_deg"]), float(a.get("strength", 1.0)))
        ctx.publish(st)
        return st

    def v_set_hfw(ctx):
        ctx.publish({"busy": "setting_hfw"})
        st = backend.set_hfw(float(ctx.args["hfw_m"]))
        ctx.publish(st)
        return st

    def v_set_label(ctx):
        st = backend.set_label(str(ctx.args.get("label") or ""))
        ctx.publish(st)
        return st

    def v_auto_contrast(ctx):
        ctx.publish({"busy": "auto_contrast"})
        st = backend.auto_contrast()
        ctx.publish(st)
        return st

    def v_autofocus(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "autofocus"})
        st = backend.autofocus(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(10.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_acquire_sem(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "AcquireSemImage", "busy": "acquiring"})
        res = backend.acquire_sem(
            dict(ctx.args.get("acq") or {}),
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        base = backend.cached_state() if hasattr(backend, "cached_state") else None
        pub = dict(base) if isinstance(base, dict) else {}
        pub.update({
            "instrument_mode": "Operational",
            "operational_mode": "LiveSem",
            "sem_mode": "Imaging",
            "busy": None,
        })
        if res.get("stage_m") is not None:
            pub["stage_m"] = list(res["stage_m"])
        ctx.publish(pub)
        return res

    def v_acquire_navcam(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "AcquireNavCamImage", "busy": "acquiring"})
        res = backend.acquire_navcam(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        base = backend.cached_state() if hasattr(backend, "cached_state") else None
        pub = dict(base) if isinstance(base, dict) else {}
        pub.update({
            "instrument_mode": "Operational",
            "operational_mode": "LiveNavCam",
            "sem_mode": "Blank",
            "busy": None,
        })
        ctx.publish(pub)
        return res

    def v_select_sem(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "SelectingSem", "busy": "moving_to_sem"})
        st = backend.select_sem(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_select_navcam(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "SelectingNavCam", "busy": "moving_to_navcam"})
        st = backend.select_navcam(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_activate(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "StandbyOrUnloaded", "operational_mode": "Unavailable", "busy": "waking"})
        st = backend.activate(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(30.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_standby(ctx):
        since = time.time()
        clear_abort(folder)
        ctx.publish({"busy": "going_standby"})
        st = backend.standby(
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        ctx.publish(st)
        return st

    def v_move_stage(ctx):
        a = ctx.args
        since = time.time()
        clear_abort(folder)
        ctx.publish({"instrument_mode": "Operational", "operational_mode": "LiveSem",
                     "sem_mode": "Imaging", "busy": "moving"})
        raw_ya = a.get("y_aspect")
        ya = None if raw_ya in (None, "", "auto") else float(raw_ya)
        res = backend.move_stage(
            float(a["x_m"]),
            float(a["y_m"]),
            y_aspect=ya,
            y_sign=int(a.get("y_sign", ui_map.DEFAULT_Y_SIGN)),
            settle_s=float(a.get("settle_s", ui_map.DEFAULT_STEP_SETTLE_S)),
            hfw_range_um=tuple(a.get("hfw_range_um") or (3.0, 2500.0)),
            allow_hfw_zoom=bool(a.get("allow_hfw_zoom", True)),
            abort_check=lambda: abort_requested(folder, since) is not None,
            publish=ctx.publish,
            timeout_s=max(15.0, ctx.remaining()),
        )
        base = backend.cached_state() if hasattr(backend, "cached_state") else None
        pub = dict(base) if isinstance(base, dict) else {}
        pub.update({
            "instrument_mode": "Operational",
            "operational_mode": "LiveSem",
            "sem_mode": "Imaging",
            "busy": None,
            "stage_m": [float(res["x_m"]), float(res["y_m"])],
            "stage_mode": str(res.get("mode") or pub.get("stage_mode") or "KeySteps"),
        })
        ctx.publish(pub)
        return res

    return {
        "status": B.Verb(v_status, allowance_s=15.0, tier=0, doc="read Phenom UI state"),
        "set_presets": B.Verb(v_set_presets, allowance_s=45.0, tier=1, doc="set kV, spot, detector, averaging, size"),
        "set_topo_dial": B.Verb(v_set_topo_dial, allowance_s=30.0, tier=1, doc="set BSD Topological imaging dial (angle, strength)"),
        "set_hfw": B.Verb(v_set_hfw, allowance_s=30.0, tier=1, doc="set databar FW via SetValue + Enter"),
        "set_label": B.Verb(v_set_label, allowance_s=15.0, tier=1, doc="set databar sample label via SetValue + Enter"),
        "auto_contrast": B.Verb(v_auto_contrast, allowance_s=20.0, tier=1, doc="click SemContrastBrightnessButton"),
        "autofocus": B.Verb(v_autofocus, allowance_s=45.0, tier=1, doc="click SemFocusButton and wait"),
        "acquire_sem": B.Verb(v_acquire_sem, allowance_s=180.0, tier=1, doc="click AcquireButton and locate new TIFF"),
        "acquire_navcam": B.Verb(v_acquire_navcam, allowance_s=60.0, tier=1, doc="click AcquireButton in LiveNavCam and locate new image"),
        "select_sem": B.Verb(v_select_sem, allowance_s=120.0, tier=2, doc="click MoveToSemButton and wait for LiveSem"),
        "select_navcam": B.Verb(v_select_navcam, allowance_s=120.0, tier=2, doc="right-click SemEjectButton -> Move to NavCam and wait for LiveNavCam"),
        "activate": B.Verb(v_activate, allowance_s=240.0, tier=3, doc="wake Pure from Standby via verified Start imaging button -> LiveNavCam"),
        "standby": B.Verb(v_standby, allowance_s=120.0, tier=3, doc="put Pure into Standby via Settings -> Status -> Standby"),
        "move_stage": B.Verb(v_move_stage, allowance_s=120.0, tier=2, doc="move stage via Arrow / Ctrl+Arrow keys"),
    }


def make_backend(gallery_dir: str | Path | None = None, *, fake: bool = False):
    gdir = Path(gallery_dir) if gallery_dir else config.ui_gallery_dir()
    if fake:
        from .ui_fake import FakeUiBackend
        return FakeUiBackend(gdir)
    from . import ui_win

    return ui_win.WinPureBackend(gdir)


def __getattr__(name: str):
    if name == "FakeUiBackend":
        from .ui_fake import FakeUiBackend
        return FakeUiBackend
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _UiBridge(B.Bridge):
    """Bridge subclass that keeps the Windows desktop awake while serving and restores power policy on exit."""

    def __init__(self, *args, backend=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._backend = backend

    def serve(self, poll: float = 0.1, stop: threading.Event | None = None) -> None:
        start_ka = getattr(self._backend, "start_keep_awake", None)
        stop_ka = getattr(self._backend, "stop_keep_awake", None)
        if callable(start_ka):
            try:
                start_ka()
            except Exception:  # noqa: BLE001
                pass
        try:
            super().serve(poll=poll, stop=stop)
        finally:
            if callable(stop_ka):
                try:
                    stop_ka()
                except Exception:  # noqa: BLE001
                    pass


def make_bridge(folder: str | Path | None = None, *, backend=None, gallery_dir: str | Path | None = None,
                fake: bool = False, kind: str = "console") -> B.Bridge:
    bdir = Path(folder) if folder else config.ui_bridge_dir()
    bk = backend if backend is not None else make_backend(gallery_dir, fake=fake)
    return _UiBridge(
        "phnt",
        _make_verbs(bk, bdir),
        bdir,
        backend=bk,
        version=__version__,
        protocol=PROTOCOL,
        info=bk.info,
        mode=getattr(bk, "mode", "ui"),
        kind=kind,
        watch=bk.read_state,
        every_s=WATCH_S,
    )


def client(folder: str | Path | None = None) -> B.Client:
    bdir = Path(folder) if folder else config.ui_bridge_dir()
    return B.Client("phnt", bdir, protocol=PROTOCOL, start_hint=START_HINT)


def start_background(folder: str | Path | None = None, *, backend=None, gallery_dir: str | Path | None = None,
                     fake: bool = False, kind: str = "session") -> tuple[B.Bridge, threading.Thread]:
    """Start the UI bridge in a daemon thread (used by `phnt session` when PHNT_MODE=ui, and by tests)."""
    br = make_bridge(folder, backend=backend, gallery_dir=gallery_dir, fake=fake, kind=kind)
    br.heartbeat()
    t = br.serve_in_background(poll=0.05)
    return br, t


def main_serve(folder: str | Path | None = None, *, gallery_dir: str | Path | None = None, fake: bool = False) -> int:
    from . import lifecycle, runner_lock

    br = make_bridge(folder, gallery_dir=gallery_dir, fake=fake, kind="console")
    return B.main_serve(br, lifecycle=lifecycle, holding=lambda: runner_lock.request_active() is not None)
