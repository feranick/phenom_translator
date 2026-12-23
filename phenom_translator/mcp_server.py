"""mcp_server.py — MCP server: lets LLM-based tools read a Thermo Scientific Phenom XL and prepare SEM studies.

Tools (all JSON), phase 1:
  study_format      the study format, this instrument's choices and limits, phnt's state. Read it first.
  validate_studies  static checks of {name: study} with time estimates (fix every error)
  instrument        status: the instrument now (read only); discover: the same plus a profile proposal

Run:  phnt-mcp            (stdio, what the Claude app starts)
      phnt-mcp --http 8772 [--host 127.0.0.1]
Needs the MCP Python SDK: pip install "mcp>=1.2".
"""
from __future__ import annotations

import argparse
import functools
import inspect

from . import __version__, api

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import Image, MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    _V2 = True
except ImportError:  # 1.x
    from mcp.server.fastmcp import FastMCP as _Server, Image
    from mcp.server.fastmcp.exceptions import ToolError
    _V2 = False

INSTRUCTIONS = """phenom-translator (phnt, phase 5) runs SEM/EDS studies on a Thermo Phenom XL via PyPhenom on the PC,
while an operator can watch (PC panel) and stop it. Call study_format(kind=...) for a kind's schema (image, navcam,
move, focus, montage, series, calibration, particles, eds_point, eds_grid, select, wake, standby). EDS gives raw spectra (.msa),
peaks, identified elements, net counts, and approximate standardless wt%/at% (absorption-corrected; full quantification
needs Thermo's Spectroscopy license — always report compositions as approximate). Spectra cannot stop early: STOP waits
for the active one. Stage positions: µm from home (+x right, +y up; scan_center/eds.spots: fractions of field width,
+y down); settings and stage restore at the end (unless a move stayed). An image without points is taken where the
stage is (after a move or a points study, where that ended): points [[0, 0]] for the start. Switching NavCam <-> SEM
takes ~30 s each way.

Only these tools reach the instrument. Never use scripts, shell commands, or PyPhenom directly: they bypass phnt's
limits and the operator. If no tool does it, say so; do not look for a way.

Workflow: study_format once (use `kind` to save context); instrument status (summary.can_image, warnings); write
{name: study} (number names 1_..., 2_... when order matters); validate_studies and fix every error; run_studies;
study_status(request, wait_s=50) until final (done, stopped, failed, refused, not_confirmed, interrupted; final: true);
get_image to look.
A list named in an answer's `compacted` is shown in part: never take it as every value.
Reporting: each value by itself under its own name and unit (no cause, no link, no "as expected"): follow `reporting`
in instrument and study_status.
Plot pages: show an EDS result's plot_file via get_file, exactly as returned (an HTML artifact); never redraw it.
Confirmation: when study_status says awaiting_confirmation, show its question word for word and call confirm only
with the person's own answer, never on your own (they may also answer in the panel: wait with study_status wait_s).
sample_exchange (admins): its question is answered only in the session window at the PC, never through confirm.
STOP: cancel at any time. Remote panel: panel_access only when asked (give link + fingerprint; never open it).
Surveys: see survey_format (holder_map, NavCam, start_survey for one Yes, run_studies(..., survey=<id>),
survey_status, end_survey); inside a survey no question is asked: never present its steps as approved by anyone but
the person who answered its question.

Limits come from the profile a person reviewed; you cannot change them: when one is in the way, give the person the
command (phnt profile set KEY VALUE). Units: µm, mm, kV, s. On a facility PC (status.facility), the policy sets kinds
and caps: on a policy refusal ("ask the instrument's admin"), tell the person to ask the admin (never work around it);
only this account's requests are reachable."""

# A facility user's session (labt's, `phnt session`): what its chat reads, and the tools it serves
SESSION_INSTRUCTIONS = """phnt session: a Thermo Phenom SEM (its name: pair's instrument_name) at a shared facility, through a session the person started at
the microscope with their own account. Pairing: call pair only with the line the person gives you from the session
window (address, code, fingerprint); never guess, reuse or invent a code. Then study_format once (this account's
kinds and caps), instrument, validate_studies, run_studies, study_status until final (final: true: done, stopped,
failed, refused, not_confirmed, interrupted), get_image to look. A refusal
that names the facility's policy or ends "ask the instrument's admin": tell the person to ask the instrument's admin,
never try to get round it. When study_status says awaiting_confirmation, show its question to the person word for
word and call confirm only with their own answer. STOP: cancel. Only this account's requests are reachable.
panel_access only when the person asks, and never open the link yourself. Read warnings and checks before numbers.
Reporting: each value by itself, as returned, under its own name and unit (no link, no cause, no "as expected"):
follow `reporting` in instrument and study_status.
An EDS spectrum's plot_file is an interactive page of it: offer it; to show it, get_file(request, plot_file) and give
the page exactly as returned (an artifact of that HTML), never a plot of your own and never a changed page.
Every tool answers within 40 s; poll study_status with wait_s rather than often (each call costs tokens). A running
request goes on after the session ends; a new session and jobs / study_status reach it."""
USER_TOOLS = ("study_format", "validate_studies", "instrument", "run_studies", "holder_map", "survey_format",
              "validate_survey", "start_survey", "survey_status", "end_survey", "study_status", "confirm", "cancel",
              "jobs", "panel_access", "get_image", "get_file", "overlay", "element_colors", "sample_exchange")

try:  # serverInfo.version: phnt's own (labt 2026.12.18.1's template: it was "")
    server = _Server("phenom-translator", instructions=INSTRUCTIONS, version=__version__)
except TypeError:  # SDK 1.x: FastMCP takes no version; its low-level server does (else it gives mcp's own)
    server = _Server("phenom-translator", instructions=INSTRUCTIONS)
    server._mcp_server.version = __version__


def _session():
    """labt's session in this process (`phnt session`), or None (the admin's SSH entry)."""
    try:
        from lab_translator import sessions
        return sessions.active()
    except ImportError:
        return None


def wait_cap(limit: float) -> float:
    """In a facility session a tool answers within labt's TOOL_WAIT_S (40 s: labt-client gives up after 70 s); over
    SSH, phnt's own limit (as dsxt's)."""
    if _session() is None:
        return limit
    from lab_translator import sessions
    return min(limit, sessions.TOOL_WAIT_S)


def _by() -> str:
    return "chat (session)" if _session() is not None else "chat"


def _errors_said(fn):
    """A tool's failure with its text (SDK 2.x otherwise answers 'Error executing tool X' only)."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"{fn.__name__} failed: {type(exc).__name__}: {exc}"[:2000]) from exc
    assert not inspect.iscoroutinefunction(fn)
    return wrapper


_tool = server.tool


def _tool_said(*a, **k):
    deco = _tool(*a, **k)
    return lambda fn: deco(_errors_said(fn))


server.tool = _tool_said


@server.tool()
def study_format(kind: str = "") -> dict:
    """The study format (kinds with the phase that runs them, blocks with types, units, ranges and defaults,
    conventions, an example), this instrument's ranges, presets, limits and licenses from its profile, and phnt's
    status (version, phase, mode, whether the profile is reviewed). Optional kind (e.g. 'image' or
    'image,eds_point') returns only those kinds and their blocks."""
    return api.study_format(kind=kind or None)


@server.tool()
def validate_studies(studies: dict) -> dict:
    """Static checks of {name: study}: {name: {ok, kind, errors (each says the fix), warnings, estimate (minutes,
    parts, which timings are still assumed), runs_from_phase}}."""
    return api.validate(studies)


@server.tool()
def instrument(action: str = "status") -> dict:
    """status: the instrument now, read only: instrument and operational mode, door, sample holder, stage position
    and stroke, kV, spot, emission, WD, HFW, SED, vacuum / charge reduction, exclusive access, EDS detector
    temperature, health, PPI licenses; with a summary (can_image, eds_ready) and warnings. discover: the same plus
    the instrument's properties (presets, EDX geometry), saved, and a profile proposal for a person to review
    (it does not change the profile in use)."""
    return api.instrument(action)


# Tables the chat needs whole: an EDS study's spectra, one record per spot (its position, the elements found, their
# counts); cut, the spots left out would be analyses the chat never sees (2026.12.12.4). Everything else long (a
# montage's tiles and points, a series' frames) is cut to evenly spaced items.
WHOLE_IN_CHAT = ("spectra",)


def compacted(res):
    """The answer with every list longer than labt's 30 items cut to evenly spaced ones, the first and the last among
    them (labt's compact, 2026.12.12.3: phnt's own cut only a montage's tile_files and a focus curve). `compacted` says
    which and from what length; the full data stays in the request's results.json on the Phenom PC, and the command
    line there answers in full."""
    from lab_translator import compact
    out = compact.answer(res, keep=WHOLE_IN_CHAT)
    if isinstance(out, dict) and out.get("compacted"):
        where = res.get("folder") if isinstance(res, dict) else None
        out["compacted_note"] = (
            f"lists longer than {compact.MAX_ITEMS} items are shown as {compact.MAX_ITEMS} evenly spaced items, the "
            "first and the last among them (compacted: each list's path, shown and of): never take them as every "
            "value; anything not in compacted is whole (an EDS study's spectra always are). The full data: the "
            "request's results.json" + (f" in {where}" if where else "")
            + " on the Phenom PC (phnt request status <request> there answers in full).")
    return out


@server.tool()
def run_studies(studies: dict, survey: str = "") -> dict:
    """Run {name: study} (image, navcam, move, focus, montage, series, calibration, particles, eds_point, eds_grid, select, wake, standby): validated, then a request folder and a runner in the background.
    Returns at once with the request id; follow it with study_status. The runner asks the operator first
    (study_status: awaiting_confirmation). With survey (the active survey's id): each study names its stub
    ("stub": socket code), its positions are offsets from the stub's centre, the stub's settings apply, and it runs
    without a new question (the survey's Yes); anything outside the survey is refused."""
    return compacted(api.run_studies(studies, survey or None))


@server.tool()
def holder_map() -> dict:
    """The holder's sockets (codes, stage centres in mm, stub diameters, sockets that exclude each other), as a
    person recorded them. Read only."""
    return api.holder_map()


@server.tool()
def survey_format() -> dict:
    """The survey format (phase 5: go through the stubs in a holder, approved once), the workflow and an example."""
    return api.survey_format()


@server.tool()
def validate_survey(survey: dict) -> dict:
    """Static checks of a survey (each error says the fix) and its time estimate per stub."""
    return api.validate_survey(survey)


@server.tool()
def start_survey(survey: dict) -> dict:
    """Ask the operator once for a whole survey. Returns a request: follow it with study_status, show the question
    word for word and confirm only with the person's own answer. A Yes makes it the active survey."""
    return api.start_survey(survey)


@server.tool()
def survey_status() -> dict:
    """The active survey: its state, per stub the studies done and minutes used against the estimate, the time left
    and the expected end."""
    return api.survey_status()


@server.tool()
def sample_exchange(action: str, then: str = "navcam") -> dict:
    """Unload or load the sample, a request of its own (never with studies or in a survey), for the instrument's
    admins only. Its question is answered only in the session window at the PC, by the person at the instrument:
    never answer it, and confirm refuses it from the chat; tell the person, then study_status(request, wait_s=50).
    action unload: the sample to the loading position (~33 s from the SEM, ~5 s from the NavCam), then the door
    opens (the XL's motor); from Standby it wakes the Phenom first (~2 min). The person swaps the sample. action load: the door closes (the XL's motor), the sample
    under the NavCam (~10 s); then="sem" on under the SEM (about a minute, pumping)."""
    return compacted(api.exchange(action, then))


@server.tool()
def end_survey() -> dict:
    """End the active survey: a short request puts back what was found at its start (stage, kV, spot, WD, charge
    reduction) and writes its summary. Follow it with study_status."""
    return api.end_survey()


@server.tool()
def study_status(request: str = "", wait_s: float = 0) -> dict:
    """A request's state (queued, starting, awaiting_confirmation with its question, running with the study,
    done, stopped, failed, refused, not_confirmed), its results per study (files, settings read back, seconds),
    what was put back at the end. The newest request when none is given. wait_s (up to 50): wait until the request
    is final or asks a new question; use it after showing the question (the person may answer in the panel) and
    while it runs, instead of calling again and again."""
    return compacted(api.study_status(request or None, wait_cap(float(wait_s or 0))))


@server.tool()
def confirm(request: str, answer: str, question_id: str = "") -> dict:
    """The person's own answer (yes or no) to the request's question, as they gave it in the chat. Never answer
    for them. question_id: study_status's question_id for the question the person was shown (refused if another
    question waits by then)."""
    return api.confirm(request, answer, by=_by(), question_id=question_id or None)


@server.tool()
def cancel(request: str = "") -> dict:
    """STOP a request (the newest when none is given): the runner stops within about a second, puts the settings
    back and releases the instrument."""
    return api.cancel(request or None, by=_by())


@server.tool()
def jobs() -> dict:
    """The latest requests and their states, which request holds the instrument, whether the panel runs on the PC."""
    return api.jobs()


@server.tool()
def panel_access() -> dict:
    """Only when the person asks to open the operator panel from their own computer's browser: a one-time link to the
    panel running on the PC for the network (5 minutes, one use, one browser) and the certificate's SHA-256
    fingerprint to check the first time. Give both to the person."""
    return api.panel_access()


@server.tool()
def get_image(request: str, name: str):
    """A study's image (its preview PNG) to look at: request id and study name (a series or a study of several
    points: its last image; <study>_005 for another). With it, where it lies on the stage: to go to a point seen on
    it, a move study with image "<request>/<name>" and at [fx, fy], the point's fractions of the image's width and
    height (not pixels: the image may reach you smaller)."""
    img = Image(data=api.image_png(request, name), format="png")
    where = api.image_where(request, name)
    return [img, where] if where else img


@server.tool()
def get_file(request: str, path: str) -> dict:
    """A file of a request's results, whole, as text: {text, path, kind, bytes}. A plot page (.html: the plot_file an
    EDS spectrum's result names: an interactive page of its counts, background and fit in keV, its data whole, with a
    readout, zoom, marks, peaks above a threshold and the CSV), a .csv or a .json, at most 512 KB, only from that
    request's folder (path as the result gives it). Show a plot page to the person exactly as returned (in the Claude
    app: an artifact of that HTML); never draw a plot of these data of your own in its place, and never change the
    page, not a number, a label or its script: it checks its own data and says when they differ from phnt's."""
    return api.get_file(request, path)


@server.tool()
def overlay(target: str, elements: str = "", colors: dict | None = None, opacity: float = 0.0, cells: str = "",
            relief: str = "") -> dict:
    """An eds_grid's element overlays and 3D page drawn again from its saved maps, with other choices; no
    instrument, no question. target "<request>/<study>"; elements up to four of its maps, comma separated (default:
    those that change most); colors {element: "#rrggbb" or an Okabe-Ito name}; opacity 0.05-1 (0: 0.6); cells blocks
    or smooth; relief brightness or topography (default: as the run had). Writes <study>_r<N>_... beside the run's."""
    return api.overlay(target, elements, colors or None, opacity or None, cells, relief)


@server.tool()
def element_colors(colors: dict | None = None, reset: str = "") -> dict:
    """The colour each element gets in the overlays and 3D pages (the same in every picture): phnt's defaults with
    the person's own. To change them when the person asks ("oxygen red, nitrogen blue"): colors {element: "#rrggbb"
    or a name}; reset "O,N" (or "all") puts the defaults back. With neither: the table, to show or check."""
    return api.element_colors(colors or None, reset or None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--http", type=int, help="serve MCP over streamable HTTP on this port (default: stdio)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--access", choices=["user"], help="act as a facility user whatever this account is (an admin "
                    "trying user mode; only lowers rights): PHNT_ACCESS=user")
    a = ap.parse_args()
    if a.access == "user":
        import os
        os.environ["PHNT_ACCESS"] = "user"
    from . import lifecycle
    lifecycle.watch_exit()                      # the setup's request to end (it may not see this process)
    if a.http is None:
        lifecycle.watch_parents()               # stdio (over SSH too): end with the connection that started it
        server.run()
    elif _V2:
        server.run(transport="streamable-http", host=a.host, port=a.http)
    else:
        server.settings.host, server.settings.port = a.host, a.http
        server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
