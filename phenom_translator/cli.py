"""cli.py — the command line. Every command prints JSON; '-' reads the studies from stdin.

  phnt --version
  phnt status                        versions, settings, PyPhenom here or not, the profile
  phnt format                        the study format (kinds, blocks, conventions, example, profile)
  phnt validate studies.json         static checks and time estimates
  phnt instrument status             the instrument now, read only (modes, door, holder, stage, kV, spot, WD,
                                     HFW, SED, vacuum, EDS detector, licenses) with a summary and warnings
  phnt instrument discover           the same plus the instrument's properties, saved; a profile proposal
  phnt profile show | default        the profile in use; write the default one (unreviewed)
  phnt profile propose [DISCOVERY]   profile.proposed.json from the newest (or the given) discovery
  phnt profile import FILE [--who NAME]
                                     the edited proposal, checked and marked reviewed (a person only)
  phnt profile set KEY VALUE         one value (JSON), e.g. limits.kv_max 20
  phnt report [--watch S] [--every S] [--no-ppisim] [--out FILE]
                                     everything for a test session in two files (a short text to paste, and the
                                     full JSON next to it): versions, the instrument now and the time a status read
                                     takes, the profile and its proposal, PyPhenom's simulator; --watch S reads the
                                     status every --every S (0.5; quick reads, a full status every 30 s) for S seconds
                                     while someone uses the Phenom UI and
                                     lists every change and read error (read only); changes are printed as
                                     they happen, the text at the end. Nothing on stderr (PowerShell ISE).
  phnt run studies.json              runs the studies (phase 3: image ... particles): a request folder and a runner in the
                                     background; prints the request (then: phnt request status)
  phnt request status [ID] [--wait S]
                                     the request's state (the newest without ID), its question, its results;
                                     --wait: until it ends or asks (at most 50 s)
  phnt request confirm ID yes|no     the operator's answer to the request's question
  phnt request cancel [ID]           STOP the request (the newest without ID)
  phnt jobs                          the latest requests, who holds the instrument, whether the panel runs
  phnt stop                          STOP whatever request runs (as the panel's STOP)
  phnt sample unload|load [--sem]    admins: the sample unloaded or loaded (its Yes in the session window
                                     at the PC; ADMIN_GUIDE section 7)
  phnt panel                         the operator panel (tkinter): the SEM's state live, the request, STOP, Yes/No
  phnt panel --ssh USER@PC [--python PATH]
                                     the same window on another computer (a Mac), fed over SSH by the PC
  phnt panel --web [--ssh USER@PC] [--port N] [--no-browser]
                                     the same panel in a web browser (on this computer only, with a random key in
                                     its address), on the PC or, with --ssh, on another computer; no tkinter needed
  phnt panel --web --network         also reachable from other computers: HTTPS on port 8773, entered with a
                                     one-time link from the chat (panel_access) or from phnt panel-code
  phnt panel-code                    the network panel's address, a one-time code (5 min) and its fingerprint
  phnt panel-feed                    (on the PC, started by panel --ssh) what the panel shows, as JSON lines
  phnt admin [--ssh USER@PC] [--python PATH] [--port N] [--no-browser]
                                     the facility's admin page (policy, users, usage): on the PC in a console run as
                                     Administrator, or with --ssh on the admin's own computer, fed over SSH
  phnt admin init                    (an elevated Administrator, once) the facility folder (C:/ProgramData/phnt): this
                                     account's phnt data copied in, a first policy with nobody allowed
  phnt admin-feed                    (on the PC, started by admin --ssh) the admin page's data over stdin/stdout
  phnt session [--no-window] [--port N] [--network-host NAME]
                                     a facility user's session at the PC: a line to type in the chat on their own
                                     computer (address, one-time code, certificate fingerprint); MCP on port 8773
  phnt view [--check]                the view window, beside the session window (labt's): the newest EDS spectrum of
                                     this account's requests, with the plot page's tools | --check: Tk and the data
  phnt connect [--user U] [--host H] [--json]
                                     how the Claude app on another computer starts phnt's MCP server here over SSH:
                                     the check command and the app's config entry, with this installation's paths
  phnt connect check                 starts this installation's MCP server as an app would and lists its tools
  phnt fake state | set KEY=JSON ... | reset
                                     the fake XL's state (PHNT_MODE=fake), for practice and tests

PHNT_MODE: phenom (the XL, default), ppisim (PyPhenom's simulator), fake (phnt's own, any OS).
"""
from __future__ import annotations

import argparse
import functools
import json
import sys
from pathlib import Path

from . import __version__


def _dumps(o) -> str:
    return json.dumps(o, indent=1, ensure_ascii=False, default=str)


def _studies(arg: str):
    text = sys.stdin.read() if arg == "-" else Path(arg).read_text(encoding="utf-8-sig")
    return json.loads(text)


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="phnt", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"phnt {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("format")
    v = sub.add_parser("validate")
    v.add_argument("file")
    i = sub.add_parser("instrument")
    i.add_argument("action", choices=["status", "discover"])
    p = sub.add_parser("profile")
    p.add_argument("action", choices=["show", "default", "propose", "import", "set"])
    p.add_argument("args", nargs="*")
    p.add_argument("--who", default="")
    hd = sub.add_parser("holder", help="the holder map (a person records it): show, here, set, exclude, remove")
    hd.add_argument("action", choices=["show", "here", "set", "grid", "exclude", "remove"])
    hd.add_argument("args", nargs="*")
    hd.add_argument("--type", default=None, help="the holder type (default: the profile's)")
    hd.add_argument("--d", type=float, default=None, help="stub diameter, mm (default 10)")
    hd.add_argument("--name", default="")
    hd.add_argument("--who", default="")
    hd.add_argument("--layout", default="xl-36", help="grid: the holder's layout (xl-36)")
    hd.add_argument("--pitch", type=float, default=None, help="grid: the pitch, mm (without references)")
    r = sub.add_parser("report")
    r.add_argument("--watch", type=float, default=0.0, metavar="S")
    r.add_argument("--every", type=float, default=0.5, metavar="S")
    r.add_argument("--no-ppisim", action="store_true")
    r.add_argument("--out", default=None, metavar="FILE")
    ov = sub.add_parser("overlay", help="an eds_grid's overlays and 3D page again from its saved files, other choices")
    ov.add_argument("target", help="<request>/<study>, or a request with one eds_grid")
    ov.add_argument("--elements", default="", help="up to four, e.g. W,O (default: those that change most)")
    ov.add_argument("--color", action="append", default=[], metavar="EL=COLOUR",
                    help="e.g. W=#e69f00 or O=vermillion (repeat for more)")
    ov.add_argument("--opacity", type=float, default=None, help="0.05-1 (default 0.6)")
    ov.add_argument("--cells", choices=["blocks", "smooth"], default="")
    ov.add_argument("--relief", choices=["brightness", "topography"], default="",
                    help="the 3D page's heights (default: as the run had them)")
    co = sub.add_parser("colors", help="the overlays' element colours: show, set EL=COLOUR ..., reset EL ... | all")
    co.add_argument("action", nargs="?", choices=["show", "set", "reset"], default="show")
    co.add_argument("args", nargs="*", help="set: O=red N=blue ('#rrggbb' or a name); reset: O N, or all")
    rn = sub.add_parser("run")
    rn.add_argument("file")
    rq = sub.add_parser("request")
    rq.add_argument("action", choices=["status", "confirm", "cancel"])
    rq.add_argument("args", nargs="*")
    rq.add_argument("--wait", type=float, default=0.0, metavar="S", help="status: wait up to S s (50) for the end")
    sx = sub.add_parser("sample", help="unload or load the sample (admins; its Yes in the session window at the PC)")
    sx.add_argument("action", choices=["unload", "load"])
    sx.add_argument("--sem", action="store_true", help="load: on under the SEM (else the NavCam, where loading ends)")
    sub.add_parser("jobs")
    sub.add_parser("stop")
    pn = sub.add_parser("panel")
    pn.add_argument("--every", type=float, default=1.0, metavar="S")
    pn.add_argument("--close-after", type=float, default=None, metavar="S", help=argparse.SUPPRESS)
    pn.add_argument("--ssh", metavar="USER@PC", help="run the panel here, fed by the instrument PC over SSH")
    pn.add_argument("--python", metavar="PATH", help="phnt's Python on the PC (default: phnt on its PATH; a per-user "
                    "install of before 2026.12.03.17: C:\\Users\\<you>\\AppData\\Local\\Programs\\phnt\\python\\python.exe)")
    pn.add_argument("--web", action="store_true", help="in a web browser instead of a tkinter window")
    pn.add_argument("--port", type=int, default=0, help="--web: the local port (default: any free one)")
    pn.add_argument("--no-browser", action="store_true", help="--web: print the address, do not open it")
    pn.add_argument("--network", action="store_true",
                    help="--web: also reachable from other computers (HTTPS, a one-time link from the chat)")
    pn.add_argument("--network-port", type=int, default=None, metavar="N", help="--network: the port (8773)")
    sub.add_parser("panel-code")
    pf = sub.add_parser("panel-feed")
    pf.add_argument("--every", type=float, default=1.0, metavar="S")
    rr = sub.add_parser("run-request")
    rr.add_argument("folder")
    ad = sub.add_parser("admin")
    ad.add_argument("action", nargs="?", choices=["init"])
    ad.add_argument("--ssh", metavar="USER@PC", help="run the page here, fed by the instrument PC over SSH")
    ad.add_argument("--python", metavar="PATH", help="phnt's Python on the PC (default: phnt on its PATH)")
    ad.add_argument("--port", type=int, default=0)
    ad.add_argument("--no-browser", action="store_true")
    sub.add_parser("admin-feed")
    se = sub.add_parser("session")
    se.add_argument("--no-window", action="store_true", help="in this console instead of a window")
    se.add_argument("--port", type=int, default=None, metavar="N", help="the port (8773)")
    se.add_argument("--network-host", default=None, metavar="NAME", help="the address the line shows")
    vw = sub.add_parser("view", help="the view window: the newest EDS spectrum (beside the session window)")
    vw.add_argument("--check", action="store_true", help="Tk and the data checked, no window")
    vw.add_argument("--close-after", type=float, default=None, help=argparse.SUPPRESS)
    c = sub.add_parser("connect")
    c.add_argument("action", nargs="?", choices=["check"])
    c.add_argument("--user")
    c.add_argument("--host")
    c.add_argument("--json", action="store_true")
    f = sub.add_parser("fake")
    f.add_argument("action", choices=["state", "set", "reset"])
    f.add_argument("pairs", nargs="*")
    ub = sub.add_parser("ui-bridge", help="desktop-session UI Automation bridge for the Phenom Pure (PHNT_MODE=ui)")
    ub.add_argument("--bridge", default=None, metavar="DIR", help="bridge folder (default: PHNT_UI_BRIDGE or live/ui_bridge)")
    ub.add_argument("--gallery", default=None, metavar="DIR", help="Phenom gallery folder (default: PHNT_UI_GALLERY or ~/Pictures)")
    ub.add_argument("--fake", action="store_true", help="serve the simulated Pure UI backend (tests / practice)")
    return ap


def _run_direct(a) -> int | None:
    """Commands that run without importing api.py (returns exit code, or None to dispatch through api)."""
    if a.cmd == "panel":
        from . import panel
        if a.web:
            from . import webpanel
            src = panel.Remote(panel.ssh_command(a.ssh, a.python), a.ssh) if a.ssh else panel.Local(a.every)
            return webpanel.main(src, port=a.port, open_browser=not a.no_browser, close_after_s=a.close_after,
                                 network=a.network and not a.ssh, network_port=a.network_port)
        return panel.main(every_s=a.every, close_after_s=a.close_after, ssh=a.ssh, python=a.python)
    if a.cmd == "panel-feed":
        from . import panel
        return panel.feed(every_s=a.every)
    if a.cmd == "run-request":
        from . import runner
        return runner.main(a.folder)
    if a.cmd == "view":
        return _view(a)
    if a.cmd == "session":
        from . import facility_session
        return facility_session.main(a.port, a.network_host, console=a.no_window)
    if a.cmd == "ui-bridge":
        from . import ui_bridge
        return ui_bridge.main_serve(a.bridge, gallery_dir=a.gallery, fake=a.fake)
    if a.cmd == "admin-feed":
        from lab_translator import adminpanel
        from . import facility
        return adminpanel.feed(adminpanel.Local(facility.FAC))
    if a.cmd == "admin":
        from lab_translator import adminpanel
        from . import facility
        if a.action == "init":
            try:
                out = facility.init()
            except (PermissionError, RuntimeError) as e:
                out = {"ok": False, "error": str(e)}
            print(_dumps(out))
            return 0 if out.get("ok", True) else 1
        remote = None
        if a.ssh:
            from . import panel
            remote = panel.remote_cli(a.python, "admin-feed")
        return adminpanel.main(facility.FAC, ssh=a.ssh, port=a.port, open_browser=not a.no_browser, remote=remote)
    if a.cmd == "connect":
        from . import connect
        if a.action == "check":
            out = connect.check()
            print(_dumps(out))
            return 0 if out.get("ok", True) else 1
        info = connect.instructions(a.user, a.host)
        print(_dumps(info) if a.json else connect.text(info), flush=True)
        return 0
    if a.cmd == "stop":
        from . import runner_lock
        h = runner_lock.lock_holder()
        runner_lock.write_stop(h.get("request", "*") if h else "*", by="phnt stop")
        out = {"ok": True, "stopping": h, "note": "STOP sent" if h else "no request holds the instrument"}
        print(_dumps(out))
        return 0
    return None


def _cmd_request(a, api):
    if a.action == "status":
        return api.study_status(a.args[0] if a.args else None, a.wait)
    if a.action == "confirm":
        if len(a.args) != 2:
            return {"ok": False, "error": "usage: phnt request confirm ID yes|no"}
        return api.confirm(a.args[0], a.args[1], by="phnt request confirm")
    return api.cancel(a.args[0] if a.args else None, by="phnt request cancel")


def _cmd_overlay(a, api):
    cols = {}
    for c in a.color:
        el, _, v = c.partition("=")
        if not v:
            print(f"--color {c!r}: EL=COLOUR, e.g. W=#e69f00", file=sys.stderr)
            return 2
        cols[el.strip()] = v.strip()
    return api.overlay(a.target, a.elements, cols, a.opacity, a.cells, a.relief)


def _cmd_colors(a, api):
    if a.action == "set":
        pairs = [x.partition("=") for x in a.args]
        if not pairs or any(not v for _, _, v in pairs):
            print("phnt colors set EL=COLOUR ..., e.g. O=red N=blue W=#0072b2", file=sys.stderr)
            return 2
        return api.element_colors({el: v for el, _, v in pairs})
    if a.action == "reset":
        if not a.args:
            print("phnt colors reset EL ... | all", file=sys.stderr)
            return 2
        return api.element_colors(reset="all" if a.args == ["all"] else a.args)
    return api.element_colors()


def main(argv=None) -> int:
    a = _build_parser().parse_args(argv)
    direct = _run_direct(a)
    if direct is not None:
        return direct

    from . import api

    if a.cmd == "validate":
        out = api.validate(_studies(a.file))
        print(api.dumps(out))
        return 0 if api.all_ok(out) else 1
    if a.cmd == "report":
        # stdout only: PowerShell ISE shows anything on stderr as a red NativeCommandError (2026-11-23)
        say = functools.partial(print, flush=True)
        say("phnt report: reading the instrument..." + (f" then watching for {a.watch:g} s (a read every "
            f"{a.every:g} s): use the Phenom UI now; changes are shown as they happen" if a.watch > 0 else ""))
        out = api.report(a.watch, a.every, not a.no_ppisim, a.out, progress=say if a.watch > 0 else None)
        say("\n" + out["text"])
        return 0
    dispatch = {
        "status": lambda: api.tool_status(),
        "format": lambda: api.study_format(),
        "instrument": lambda: api.instrument(a.action),
        "run": lambda: api.run_studies(_studies(a.file)),
        "sample": lambda: api.exchange(a.action, "sem" if a.sem else "navcam"),
        "request": lambda: _cmd_request(a, api),
        "overlay": lambda: _cmd_overlay(a, api),
        "colors": lambda: _cmd_colors(a, api),
        "jobs": lambda: api.jobs(),
        "panel-code": lambda: api.panel_access(),
        "profile": lambda: _profile(a),
        "holder": lambda: _holder(a),
        "fake": lambda: _fake(a),
    }
    out = dispatch[a.cmd]()
    if isinstance(out, int):
        return out
    print(_dumps(out))
    return 0 if (not isinstance(out, dict) or out.get("ok", True)) else 1


def _view(a) -> int:
    """`phnt view`: labt's view window (lab_translator.viewer) on viewer.collect(), one per account (its record in
    this account's request folder, config.out_dir())."""
    from lab_translator import viewer as V
    from . import config, viewer
    if a.check:
        return V.check("phnt", viewer.collect)
    from .lifecycle import LIFE
    return V.main("phnt", viewer.collect, config.out_dir(), title="phnt view: the newest EDS spectrum", lifecycle=LIFE,
                  close_after=a.close_after)


def _profile(a) -> dict:
    from . import api
    if a.action == "show":
        return api.profile_show()
    if a.action == "default":
        return api.profile_default()
    if a.action == "propose":
        return api.profile_propose(a.args[0] if a.args else None)
    if a.action == "import":
        if len(a.args) != 1:
            return {"ok": False, "error": "usage: phnt profile import FILE [--who NAME]"}
        return api.profile_import(a.args[0], a.who)
    if len(a.args) != 2:
        return {"ok": False, "error": "usage: phnt profile set KEY VALUE (VALUE as JSON)"}
    return api.profile_set(a.args[0], a.args[1])


def _holder(a) -> dict:
    from . import api, profile
    usage = ("usage: phnt holder show | here CODE [--d MM] | set CODE X_MM Y_MM [--d MM] | grid [--layout xl-36] "
             "[--pitch MM] [--d MM] | exclude CODE CODE | remove CODE  [--type TYPE] [--name NAME] [--who NAME]")
    htype = a.type or str(profile.load()["instrument"].get("holder_type"))
    d = a.d if a.d is not None else profile.STUB_D_MM
    if a.action == "show":
        return api.holder_map()
    if a.action == "here" and len(a.args) == 1:
        return api.holder_here(a.args[0], d, a.name, a.who, htype)
    if a.action == "set" and len(a.args) == 3:
        try:
            x, y = float(a.args[1]), float(a.args[2])
        except ValueError:
            return {"ok": False, "error": usage}
        return profile.holder_set_socket(htype, a.args[0], x, y, d, a.name, a.who)
    if a.action == "grid" and not a.args:
        # every socket of the layout: fitted to the sockets centred under the SEM (holder here), or nominal
        return profile.holder_grid(htype, a.layout, a.pitch, d, None, a.who)
    if a.action == "exclude" and len(a.args) == 2:
        return profile.holder_exclude(htype, a.args[0], a.args[1], a.who)
    if a.action == "remove" and len(a.args) == 1:
        return profile.holder_remove(htype, a.args[0])
    return {"ok": False, "error": usage}


def _fake(a) -> dict:
    from . import config
    if config.mode() != "fake":
        return {"ok": False, "error": "the fake XL is used with PHNT_MODE=fake"}
    from . import fake
    if a.action == "reset":
        fake.reset_state()
    elif a.action == "set":
        over = {}
        for pair in a.pairs:
            k, _, v = pair.partition("=")
            try:
                over[k] = json.loads(v)
            except ValueError:
                over[k] = v
        fake.set_state(**over)
    return {"ok": True, "state": fake.state()}


if __name__ == "__main__":
    sys.exit(main())
