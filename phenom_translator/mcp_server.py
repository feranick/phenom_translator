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

from . import api

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import Image, MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    _V2 = True
except ImportError:  # 1.x
    from mcp.server.fastmcp import FastMCP as _Server, Image
    from mcp.server.fastmcp.exceptions import ToolError
    _V2 = False

INSTRUCTIONS = """phenom-translator (phnt) runs SEM studies on a Thermo Scientific Phenom XL with EDS, through
PyPhenom on the instrument PC, while a person can watch (the panel on the PC) and stop it.
This is phase 5: surveys of a holder's stubs (below), and it runs `image` (an SEM image at the current spot, or one at each stage point, with kV, spot, WD,
field width, detector (BSD or SED) and frames as asked, focusing first if a focus block says so), `navcam` (a NavCam
image, or the Phenom's overview), `move` (the stage to an offset from the start, back to it, or a new start with
stay), `focus` (the Phenom's autofocus, fine, a fixed WD, or a focus curve), `montage` (tiles centred on the start,
stitched by phnt: one mosaic), `series` (images at one spot over time: drift and brightness), `calibration` (grid:
pixel size, rotation and the stage axes on a grid of known pitch; stage_repeatability; eds_energy: the EDS energy
axis from known elements, kept per kV), `particles` (sizes, shapes and stage positions from one BSD image; a CSV;
with an eds block, a spot spectrum on each particle and its elements), `eds_point` (an image, then EDS spectra at
spots in it, or over the field) and `eds_grid` (an image, then spot spectra on a grid: element maps). EDS gives raw
spectra (.msa), peaks, the elements identified (with what else a peak could be), net counts per element, and an
approximate standardless composition (wt%/at% with absorption correction; full calibrated quantification needs
Thermo's Spectroscopy license — always report compositions as approximate). A spectrum cannot be stopped early: STOP waits for the one in progress. It moves the sample under the SEM or
the NavCam when a study needs it. Stage positions are offsets in µm from where the stage was when the request
started; at the end the stage goes back there (unless a move stayed) and the sample under the device it was under.
An image without points is taken where the stage is (after a move or a points study, where that ended): give
points [[0, 0]] for the start. Stage +y moves the view up in the image. Switching NavCam <-> SEM takes ~30 s each
way.
Only these tools reach the instrument. Never use scripts, shell commands or PyPhenom directly: they bypass phnt's
limits and the operator. If no tool does it, say so; do not look for a way.
Workflow: study_format once (kinds, blocks, units, ranges, presets, limits); instrument status (summary.can_image,
warnings); write {name: study}; validate_studies and fix every error (each says the fix); run_studies; then
study_status until the state is final (done, stopped, failed, refused, not_confirmed); get_image to look.
Confirmation: when study_status says awaiting_confirmation, show its question to the person word for word and call
confirm only with the person's own answer, never on your own. The person may answer in the panel instead: if you
can keep working while they read it, call study_status with wait_s 50 (again while it is not final), and report the
result when it comes; otherwise end your turn with the question, and when they reply (an answer, or "done in the
panel"), confirm with their answer or call study_status with wait_s.
STOP: cancel, at any time; also when the person asks to stop.
Panel from the person's own computer: when they ask for it, panel_access gives a one-time link (with its code)
and the certificate's fingerprint: give both (the link is for them only; never open it yourself).
At the end the runner puts kV, spot, field width, WD, the stage and the device back as it found them; report what
study_status says.
Studies run in the order of their names (numbers as numbers): number them (1_..., 2_...) when the order matters.
Surveys (phase 5): to go through the stubs loaded in a holder, see survey_format: holder_map, one NavCam overview,
then start_survey (the operator's one Yes for the whole survey), then run_studies(..., survey=<id>) with each
study's stub, survey_status, end_survey. Inside a survey no question is asked: never present a survey's steps as
approved by anyone but the person who answered its question.
Conventions: scan_center as fractions of the field width (+x right, +y down); kV positive; presets by name
(setup.kv "Analysis", setup.spot "Map"). Limits come from the profile a person reviewed; the LLM cannot change them:
give the person the command (phnt profile set KEY VALUE) when a limit is in the way. Units: µm, mm, kV, s.
Facility PC: study_format's status.facility says whom you act for. As a facility user, the admin's policy sets the
kinds and caps: a refusal that names the facility's policy or ends "ask the instrument's admin" means tell the person
to ask the instrument's admin (never try to get round it); only this account's own requests are reachable."""

# A facility user's session (labt's, `phnt session`): what its chat reads, and the tools it serves
SESSION_INSTRUCTIONS = """phnt session: a Thermo Phenom SEM (its name: pair's instrument_name) at a shared facility, through a session the person started at
the microscope with their own account. Pairing: call pair only with the line the person gives you from the session
window (address, code, fingerprint); never guess, reuse or invent a code. Then study_format once (this account's
kinds and caps), instrument, validate_studies, run_studies, study_status until final, get_image to look. A refusal
that names the facility's policy or ends "ask the instrument's admin": tell the person to ask the instrument's admin,
never try to get round it. When study_status says awaiting_confirmation, show its question to the person word for
word and call confirm only with their own answer. STOP: cancel. Only this account's requests are reachable.
panel_access only when the person asks, and never open the link yourself. Read warnings and checks before numbers.
Every tool answers within 40 s; poll study_status with wait_s rather than often (each call costs tokens). A running
request goes on after the session ends; a new session and jobs / study_status reach it."""
USER_TOOLS = ("study_format", "validate_studies", "instrument", "run_studies", "holder_map", "survey_format",
              "validate_survey", "start_survey", "survey_status", "end_survey", "study_status", "confirm", "cancel",
              "jobs", "panel_access", "get_image", "overlay", "element_colors")

server = _Server("phenom-translator", instructions=INSTRUCTIONS)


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
def study_format() -> dict:
    """The study format (kinds with the phase that runs them, blocks with types, units, ranges and defaults,
    conventions, an example), this instrument's ranges, presets, limits and licenses from its profile, and phnt's
    status (version, phase, mode, whether the profile is reviewed)."""
    return api.study_format()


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


@server.tool()
def run_studies(studies: dict, survey: str = "") -> dict:
    """Run {name: study} (image, navcam, move, focus, montage, series, calibration, particles, eds_point, eds_grid, select, wake): validated, then a request folder and a runner in the background.
    Returns at once with the request id; follow it with study_status. The runner asks the operator first
    (study_status: awaiting_confirmation). With survey (the active survey's id): each study names its stub
    ("stub": socket code), its positions are offsets from the stub's centre, the stub's settings apply, and it runs
    without a new question (the survey's Yes); anything outside the survey is refused."""
    return api.run_studies(studies, survey or None)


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
    return api.study_status(request or None, wait_cap(float(wait_s or 0)))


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
