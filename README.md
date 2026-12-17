# phenom-translator (phnt)

SEM studies written as JSON -> a Thermo Scientific **Phenom XL** with EDS, through **PyPhenom** (the Phenom
Programming Interface) on the Windows PC connected to the microscope; checked results, a command line (`phnt`) and
an MCP server (`phnt-mcp`) that LLM apps (the Claude desktop app and others) run locally on that PC.

It is a translator in the sense of llm-translators (`docs/create_new_translators.md`): the LLM writes a study in the
user's terms; phnt validates it (every error says the fix), turns it into PyPhenom calls itself, checks every run and
says `reliable: false` with the reasons when a check fails. Like [labspec_translator (ls6t)](https://github.com/feranick/labspec_translator)
for the HORIBA Raman, and print3d_translator (p3dt) for OrcaSlicer, it lives outside llm-translators: it runs only on
the instrument PC, one request at a time, with no SLURM and no router. Design and state: [planning.md](planning.md);
the evidence behind every fact about the instrument: [docs/discovery](docs/discovery/README.md).

On a shared facility PC, users work from their own computers: a session started at the PC and labt-client in their
chat app ([USER_GUIDE.md](USER_GUIDE.md)); the admin sets who may run what ([ADMIN_GUIDE.md](ADMIN_GUIDE.md)). The
facility layer (policy, usage, sessions, the admin page, the network panel, the client) is
[labt](https://github.com/feranick/lab_translator), shared with ls6t and dsxt; phnt pins its version.

**Scope.** Imaging (BSD, SED), focus, stage moves, NavCam; montages, series, particles, calibration; EDS spectra at
spots or on grids with element identification and an approximate standardless composition (phnt's own, `eds.py`).
Out of scope: Thermo's calibrated EDS quantification and its EDS maps (licenses this XL does not have), anything
that changes the instrument's calibration, alignment, power, users or licenses.

## Status

| Phase | What | State |
|---|---|---|
| 1 | Read the instrument (read only), machine profile from discovery, study format, validation and estimates, CLI, MCP server, fake XL | **done** |
| 2a | Requests (a runner in the background, one at a time), the operator's Yes (chat, or the panel), STOP, the watchdog, settings put back; `image` at the current spot, `navcam`; the operator panel (tkinter) | **done**: tested at the XL, H0–H8 (2026-12-01) |
| 2b | `move` (from the start, back, or a new start), `image` at points, `focus` (autofocus, fine, fixed WD, phnt's focus curve), NavCam <-> SEM as a study needs, the SED | **done**: tested at the XL, J0–J7 (2026.12.01.25) |
| 3 | `montage` (phnt's own stitching), `series`, `calibration` (grid, stage repeatability), `particles` | **written** (2026.12.01.26); K0, K1 passed, K2 to repeat (2026.12.02.4), K3–K5 to test; `navcam_offset` later |
| 4 | `eds_point` (field or spots), `eds_grid` (element maps from spot spectra), particles with EDS, the `eds_energy` calibration; phnt's own analysis (`eds.py`: background, peaks, identification, net counts) | **written** (2026.12.02.5), to test at the XL (TESTING L0–L7) |
| 5 | Windows installer and `phnt connect` (**done early**, 2026.12.01.2), first release | |
| 2c | User mode for the facility: sessions, the window, the admin page, the network panel, the client | **on labt** from 2026.12.09.9 ([lab_translator](https://github.com/feranick/lab_translator) 2026.12.10.3, pinned; phnt's releases carry labt-client-phnt); at the XL: TESTING F1–F8 |

Phase 2b moves the stage and the sample (tier 2: backlash-corrected `MoveTo`, `SelectImagingDevice`). Tier 3 only
by a person's Yes and never inside a study: waking from Standby (the wake study) and, from 2026.12.17.1, the sample
exchange for the instrument's admins (unload, the XL's door, load; its Yes only in the session window at the PC,
ADMIN_GUIDE.md section 7); never Standby. Every position is checked against
`limits.max_move_mm` from the start and the stroke; the tests check the adapter's source against the lists of allowed
and forbidden PyPhenom names and tiers.

## Install

On the instrument PC: **`phnt-setup-<version>.exe`** from the repository's *Releases* page (built for every version
tag). It installs for your Windows account, with no administrator rights, a private Python 3.12 with every package
and the `phnt` commands; then `phnt instrument status`. The Claude app does not run on the XL's PC (Windows 10): it
runs on another computer and starts phnt here over SSH; the installer writes the app's entry for that
(`connect.txt`, `phnt connect`). Everything in [INSTALL.md](INSTALL.md): the installer, the SSH setup, building
the installer, installing from source.

PyPhenom is not on PyPI and not in the installer: it comes from Thermo Fisher with the PPI license and is a
compiled module for one Python version. On this XL's PC: PyPhenom 2.1.0, `C:\Program Files\Python312\DLLs\
PyPhenom.pyd`, so phnt runs on **Python 3.12**. phnt finds it with a plain import, then `PHNT_PYPHENOM` (the folder
holding the `.pyd`), then the DLLs folder of the Python a venv was made from, then the usual Windows installs of
that Python version (`C:\Program Files\Python312\DLLs` first): the installer's Python loads it from there.

On any other machine (development, CI), with the fake XL:

```
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[mcp,test]"
PHNT_MODE=fake phnt instrument status
pytest
```

Each chat that uses phnt starts its own server on the instrument PC; it ends when the chat's connection closes. The
operator panel of phase 2 (STOP, Yes/No) must then reach the person at the other computer, not only the instrument
PC's screen (planning.md, Q23).

## Use

| Command | What it does |
|---|---|
| `phnt status` | Versions, PyPhenom found or not, how it runs, the settings, the profile (JSON) |
| `phnt format` | The study format: kinds (with the phase that runs them), blocks, units, ranges, presets, limits |
| `phnt validate studies.json` | `{name: {ok, errors, warnings, estimate}}`; each error says the fix; `-` reads stdin; exit 1 if any fails |
| `phnt instrument status` | The instrument now, read only, with a summary (`can_image`, `eds_ready`) and warnings |
| `phnt instrument discover` | The same plus the instrument's properties, saved; writes `profile.proposed.json` |
| `phnt profile show / default / propose / import FILE / set KEY VALUE` | The machine profile; only a person imports or changes it |
| `phnt report [--watch S] [--every S] [--out FILE]` | Everything for a test session in two files (short text, full JSON): versions, the instrument now, the profile and proposal, the simulator; `--watch` reads every 0.5 s (a full status every 30 s) and lists every change of state and read error while someone uses the Phenom UI |
| `phnt holder show / here CODE / set CODE X_MM Y_MM / grid / exclude A B / remove CODE` | The holder map (phase 5): a person records socket centres (`here`: the stage now, under the SEM); `grid` writes every socket of the layout (`--layout xl-36`, the XL multi-stub holder: 1-36 and a-q as engraved), fitted to the centred ones; `--d MM` stub diameter (default 10), `--type`, `--who` |
| `phnt run studies.json` | Runs the studies (2b: `image`, `navcam`, `move`, `focus`) in the background; prints the request id |
| `phnt request status / confirm ID yes\|no / cancel [ID]` | A request's state and results; the operator's answer; STOP |
| `phnt jobs`, `phnt stop` | The latest requests and who holds the instrument; STOP whatever runs |
| `phnt overlay <request>/<study> [--elements W,O] [--color W=#e69f00] [--opacity 0.6] [--cells smooth] [--relief topography]` | An `eds_grid`'s element overlays and 3D page drawn again from its saved maps, with other choices: nothing from the instrument; written as `<study>_r<N>_...` beside the run's own |
| `phnt colors`, `phnt colors set O=red N=blue`, `phnt colors reset O \| all` | The colour each element gets in the overlays and 3D pages, the same in every picture: phnt's defaults with your own, kept in `element_colors.json` in your runs folder (also from the chat: `element_colors`) |
| `phnt view [--check]` | The view window beside the session window (labt's): the newest EDS spectrum of this account's requests (its plot page's counts, background and fit), with a readout, zoom, marks and peaks; read only, from files |
| `phnt panel` | The operator panel on the PC (tkinter): the SEM's state live in boxes (Phenom, held by, beam, stage, last checks), the request with STOP and Yes/No, the latest image |
| `phnt panel --ssh USER@PC` | The same window on another computer (a Mac), fed over SSH by `phnt panel-feed` on the PC (INSTALL.md) |
| `phnt panel --web [--ssh USER@PC]` | The panel in a web browser, on the PC or (with `--ssh`) on another computer; local only, with a random key in its address |
| `phnt panel --web --network`, `phnt panel-code` | The PC's browser panel also from other computers: HTTPS (port 8773), opened with a one-time link from the chat (`panel_access`) or `panel-code` |
| `phnt connect [check]` | The Claude app's SSH entry for another computer; starts the MCP server here to check it |
| `phnt fake state / set KEY=JSON / reset` | The fake XL's state (`PHNT_MODE=fake`) |

## A study

```json
{"three_spots": {"kind": "eds_point", "sample": {"name": "C-Ni"},
                 "setup": {"kv": 15, "spot": "Map", "wd_mm": 6.3},
                 "eds": {"live_s": 2, "repeats": 2, "spots": [[0, 0], [0.2, -0.1], [-0.25, 0.15]],
                         "elements": ["C", "O", "Ni", "P"]}}}
```

Kinds: `image`, `navcam`, `move`, `focus`, `montage`, `series`, `calibration`, `particles`, `eds_point`, `eds_grid`
([examples/studies.json](examples/studies.json) has one of each; all validate). Blocks: `sample`, `setup` (kV and spot
as numbers or the Phenom's preset names, emission, charge reduction, detector, WD), `acquire`, `focus`, `points`,
`move`, `navcam`, `montage`, `series`, `calibration`, `particles`, `eds`, `eds_grid`; `expect` and `images` at the top.
An `eds_grid` draws its element maps in colour over its image and on a 3D page; a `montage` with `montage.eds_grid`
and an `eds` block takes a grid on each tile and draws the maps over the stitched mosaic (phase 7).

Conventions: stage positions are offsets in µm from the home spot (where the operator left the stage), stage axes
(+y up); the scan centre and EDS spots are fractions of the field **width** in image axes (+x right, +y down);
kV positive. Units are in the key names (µm, mm, kV, s).

**Results** (from phase 2) follow the llm-translators contract: `ok`, `reliable`, `unreliable_because`, `warnings`,
`checks`, `expect` (`{quantity, value, got, tol, pass}`), the results under dotted keys, `images`, `files`, `seconds`,
`execution`. Every image keeps a JSON sidecar with the instrument's own metadata (pixel size, stage position, kV, WD,
spot, dwell, detector, pressure, holder, time); every spectrum an `.msa` file, a PNG and an interactive plot page
(`<tag>.html`, labt's plotpage: counts, background and fit; the result's `plot_file`).

## The checker

Each run checks itself (from phase 2): settings read back after every change (PyPhenom clips values silently,
`OM_CLIPPED`); the stage within tolerance of its target; focus curves with an interior maximum; no saturated or
empty images; drift and charging between frames; EDS spectra whose real time matches the time asked (a running total
is refused), a cold detector, dead time within its cap, enough counts, the WD inside the EDX window; door, mode,
health or vacuum changes during the run. A failed check gives `reliable: false` with the reason, and the model is
told not to report those numbers. The reference for the tests is the fake XL, which answers with the values measured
on this instrument; benchmarks with known answers come with each phase.

### Assumptions about PyPhenom (and what catches each one if it is wrong)

| Assumption | Catches it |
|---|---|
| PyPhenom 2.1.0 for Python 3.12; `ppi.Phenom()` connects with the license installed on the PC | `phnt status` (`pyphenom`), TESTING T0–T1 |
| High tension is reported negative (−15000 V); the EDS metadata has it positive | `adapter.kv()`; the stub test; TESTING T2 against the Phenom UI |
| Enums print as `PyPhenom.<Enum>.<Name>` | `adapter.short()`; the stub test; TESTING T1 |
| `GetProperty<Type>` raises for the wrong type | `properties()` tries each; the stub test; TESTING T4 |
| Reads may be refused while the Phenom UI works (`OM_CONTEXT`) | status reports each failed read instead of failing; TESTING T3 |
| The EDS detector reads kelvin, ~234.7 K when ready | `eds_ready` below 245 K; TESTING T2 |
| The stage is accurate to ~35 µm point to point, better with backlash correction | every move uses `BacklashOnly`; the `stage_repeatability` calibration (phase 3) |
| The scan centre and EDS spots are fractions of the field width, +x right, +y down; no signal past the field's edge | measured (docs/discovery, rounds 1–2); validation limits; image registration in the `grid` calibration (phase 3) |
| `Application.ToWorld` ignores the scan centre | measured (round 2); phnt adds the offset and checks it on images (phase 2) |
| `StartAcquireSpectrum` adds to the previous spectrum unless `Spectrometer.ClearSpectrum()` comes first | measured (round 3); every spectrum's real time checked against the time asked (phase 4) |
| A spectrum cannot be stopped early | measured (round 2); `limits.eds_live_s_max` per spectrum; the watchdog's worst case is one spectrum |
| The energy axis comes with each spectrum (the map preset: 9.8616 eV/channel, −56.23 eV) and reads ~12 eV low | measured (round 1); the `eds_energy` calibration (phase 4) |
| The simulator enforces the PPI license, the XL does not for raw EDS | measured; a "Missing license" at run time turns the EDS kinds off with the reason (phase 4); TESTING T5 |

## How it works

| Module | What it does |
|---|---|
| `adapter.py` | The only module that imports PyPhenom: fixed verbs by tier (0 read, 1 imaging and EDS, 2 stage, 3 operator only), the tables of allowed and forbidden PyPhenom names, finding PyPhenom, the status summary and warnings |
| `fake.py` | phnt's own XL for any OS, answering with the values measured on 2026-11-23 |
| `profile.py` | The machine profile: defaults, the proposal from a discovery, import and set by a person |
| `format.py` | One schema per block and kind: validation and `study_format` from the same source |
| `plan.py` | Time estimates from the measured timings |
| `runner.py` | A request in its own process: the lock, the operator's Yes, exclusive access, the studies, the watchdog (STOP, door, mode, Standby), the settings put back, results |
| `panel.py` | The operator panel (tkinter): the SEM's state on its own connection, the request, STOP, Yes/No |
| `render.py` | PNG previews (Pillow) and the fake XL's TIFFs (tifffile); text and lines for plots (Pillow) |
| `eds.py` | EDS without Thermo's licensed analysis: the line table, SNIP background, peaks, identification (a heavier family that should show must), a least-squares fit of each element's lines (net counts, errors), the energy calibration, `.msa` files, the spectrum and map PNGs, the plot pages' series (`plot_series`) |
| `webpanel.py` | The panel in a web browser: a local web server (127.0.0.1, a random key) over the same sources as `panel.py` |
| `facility.py`, `facility_session.py` | phnt on labt (lab_translator): the instrument's limits, kinds and live files for labt's facility layer (policy, usage, admin page, network panel, certificate); `phnt session` as labt's session and window, with phnt's part of it |
| `connect.py`, `winsetup.py` | The Claude app's entry for another computer; the installer's setup step |
| `viewer.py` | What `phnt view` draws (labt's view window): the newest spectrum, from files only |
| `api.py`, `cli.py`, `mcp_server.py` | The functions, the command line, the MCP server |
| `config.py`, `store.py` | Settings; the small JSON files phnt keeps, written atomically |

## For LLM tools: the MCP server

`phnt-mcp` (stdio; `--http 8772` for HTTP). It answers the handshake at once and reads the instrument only when a
tool asks. Tools: `study_format`, `validate_studies`, `instrument` (status, discover); from 2a `run_studies` (returns
at once with the request id), `study_status` (the state; `awaiting_confirmation` with the question the person
answers; `wait_s` up to 50 s waits for the end or a new question), `confirm` (the person's own yes or no), `cancel` (STOP), `jobs`, `get_image` (a study's preview PNG, and where it lies on the stage), `overlay` (an `eds_grid`'s or a montage's overlays and 3D page again from its saved maps, other elements, colours, opacity, cells or heights; no instrument), `element_colors` (each element's colour in the overlays, phnt's defaults with the person's own: "oxygen red, nitrogen blue"), `panel_access` (a one-time link to the network panel and the certificate's
fingerprint, when the person asks); from phase 5 `holder_map` (the holder's socket codes and centres),
`survey_format`, `validate_survey`, `start_survey` (the operator's one Yes for a whole survey), `survey_status`
(per stub: studies, minutes against the estimate, time left) and `end_survey` (puts back what was found); inside a
survey, `run_studies(studies, survey=<id>)` with each study's `stub` runs without a new question. `get_file`
(2026.12.17.4): a request's `.html`, `.csv` or `.json`, whole (at most 512 KB), from its own folder: an EDS
spectrum's plot page (`plot_file`), which the chat shows as it is. Later: `run_benchmarks`.

**A request**: the runner takes phnt's lock (one request at a time), checks the instrument (Operational, door
closed), asks the operator (`PHNT_CONFIRM`: in the chat, and in the panel if it runs; the first answer counts), takes
PyPhenom's exclusive access, reads kV, spot, field width and WD as found, runs the studies with the watchdog beside
it, and always puts those settings back and releases everything at the end. Each image: `<study>.tiff` (PyPhenom's,
with the Phenom's metadata), `<study>.png` (a preview), `<study>.json` (settings read back, metadata, time);
`results.json` and `state.json` for the request; `runner.log`. STOP (`cancel`, `phnt stop`, the panel) and the
watchdog (door, Standby, health, the operating mode changed in the Phenom UI) end the request within about a
second; an image being acquired may finish first (Q24), which `limits.image_s_max` bounds.

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `PHNT_MODE` | `phenom` (the XL), `ppisim` (PyPhenom's simulator, Windows), `fake` (phnt's own, any OS) | `phenom` |
| `PHNT_PYPHENOM` | the folder holding `PyPhenom.pyd`, when this Python does not import it by itself | unset |
| `PHNT_HOME` | profile, discovery, remembered state | `~/phnt` |
| `PHNT_OUT` | request folders; the simulators' records (`sim_*`) | `~/phnt_runs` |
| `PHNT_PROFILE` | the machine profile | `$PHNT_HOME/profile.json` |
| `PHNT_MAX_MINUTES` | ceiling for one study's estimate (below `limits.study_minutes_max`) | unset |
| `PHNT_CONFIRM` | the operator's Yes: before each `request`, each `study`, or `never` | `request` |
| `PHNT_CONFIRM_TIMEOUT_S` | how long the runner waits for the answer | `600` |
| `PHNT_EXCLUSIVE` | take PyPhenom's exclusive access for a request (`off` to skip) | `on` |

phnt has no setting for credentials: PyPhenom connects with the PPI license installed on the instrument PC, and phnt
never reads, stores or prints license details.

## Files

```
phenom_translator/   adapter.py, fake.py, profile.py, format.py, plan.py, runner.py, panel.py, render.py, api.py,
                     cli.py, mcp_server.py, connect.py, winsetup.py, config.py, store.py
installer/           build_installer.py, phnt.nsi, bin/ (launchers); the workflow in .github/workflows
tests/               pytest: the fake XL, and PhenomAdapter on a PyPhenom stand-in (tests/ppi_stub)
examples/            studies.json
docs/discovery/      the PyPhenom dumps, the probe, the EDS bring-up scripts and their results
planning.md          design and state; planning_log.md: the dated log; TESTING.md: tests at the XL
```

## Versions

`YYYY.MM.DD.N`, N counting the releases of that day, set only in `phenom_translator/__init__.py` (`phnt --version`);
what changed in each: [CHANGELOG.md](CHANGELOG.md).

| Version | Phase | Notes |
|---|---|---|
| 2026.12.07.6 | 7 | The 3D page: counts, % of range, counts/s or an approximate weight % (no matrix correction), and each cell's values under the pointer |
| 2026.12.07.5 | 7 | Overlapping EDS families told apart by their fit (MoS2: Mo and S, not Tl); overlays take an element strong where it is; a field beyond the range narrowed; the question names the elements given |
| 2026.12.07.4 | 7 | A select to the SEM keeps the SEM's WD and field; a message for each step after the switch (W1 b passes) |
| 2026.12.07.3 | 7 | After a wake the SEM is "offline" until the chamber has pumped down: phnt waits for it (W1) |
| 2026.12.07.2 | 7 | After a wake (or whenever the Phenom shows neither view), phnt puts the sample under the NavCam itself, as the UI's switcher does (W1); a message from Justin for paper bills under 100 USD |
| 2026.12.07.1 | 7 | `wake` (Standby -> Operational, asked first) and `select` (the sample under the SEM or the NavCam) study kinds; the status stops sending the switch and the wake to the Phenom UI |
| 2026.12.06.1 | 7 | An eds_grid's image in the live view's shape: the cells fill it (R1) |
| 2026.12.05.17 | 7 | Caches keep only good reads: one failed read no longer puts the default profile in use or refuses every facility user (the bug found in ls6t) |
| 2026.12.05.16 | 7 | Audit phase 5: `runner.py` split into runner_lock, runner_focus, runner_imaging, runner_eds (see docs/AUDIT_2026-12-05_SUMMARY.md) |
| 2026.12.05.15 | 7 | Audit phases 3-4: image, montage, relief, overlay and render hot paths; static hygiene |
| 2026.12.05.13 | 7 | Audit phase 2: EDS and spectral hot paths (`fit_batch`, SNIP slicing, cached lines, two-stage locate) |
| 2026.12.05.12 | 7 | Audit phase 1: stat-keyed caching, panel deduplication, bounded JSONL tailing |
| 2026.12.05.11 | 7 | study_format's budget 15 kB; the move descriptions in full |
| 2026.12.05.10 | 2 | The last few µm of each move by image shift, as the Phenom UI does; home put back with its image shift |
| 2026.12.05.9 | 2 | `move.mode` auto or raw (to test finer stage moves); the image shift and its range in the status |
| 2026.12.05.8 | 3 | The XL's stage lands on a 10 µm grid (O7): montage steps are whole multiples of it; the correcting move taken out |
| 2026.12.05.7 | 3 | A montage tile far from its place gets a correcting move; small overlaps warned (O5's stitch) |
| 2026.12.05.6 | 7 | O6 at the XL: blocked points judged against points of the same main element; trace elements (under 3 %) out of the automatic pictures |
| 2026.12.05.5 | 7 | Each element its own colour, the person's own (`phnt colors`, MCP `element_colors`); counts per point and blocked points; `phnt overlay` for montage grids; phnt's own TIFF reader |
| 2026.12.05.4 | 7 | EDS grids on a montage (`montage.eds_grid`): maps placed where the tiles were stitched, on the mosaic and its 3D page |
| 2026.12.05.3 | 7 | O4 at the XL: a redrawn element keeps the run's colour unless given one |
| 2026.12.05.2 | 7 | `overlay` reads the run's PNGs without Pillow (O4 at the XL) |
| 2026.12.05.1 | 7 | `phnt overlay` / MCP `overlay`: a grid's overlays and 3D page again from its saved maps, other choices; the grid estimate learns its time per point |
| 2026.12.04.23 | 7 | O2/O3 at the XL: the 3D page in each cell's strongest element's colour (mix and smooth as buttons); the question names the topography images |
| 2026.12.04.22 | 7 | The 3D page with element layers; eds_grid relief: topography |
| 2026.12.04.21 | 7 | O1: the overlay at the XL (W crystals); trace elements not coloured; one colour per element throughout |
| 2026.12.04.20 | 7 | Element maps in colour over the grid's image (blend, dominant, per element) |
| 2026.12.04.19 | 7 (plan) | Plan for element overlays in 2D and 3D |
| 2026.12.04.18 | 5 | A warning when there is nothing to focus on (flat or featureless surface); a saturated focus check gets the automatic contrast |
| 2026.12.04.17 | 5 | M10a passes; the arrival never stays at the false autofocus end; dwell_us works; field restore clamped; a series flags white images |
| 2026.12.04.16 | 6 | U2, U3, U6 pass on the Pure; the admin page shows an admin's own row; Edit starts allowed |
| 2026.12.04.15 | 6 | M12 passes across two PCs (the Pure on PyPhenom's simulator, next to the XL) |
| 2026.12.04.14 | 6 | `tools/probe_pyphenom.py`; the XL's and the Pure's PCs probed; phnt on a PC without the license, on PyPhenom's simulator |
| 2026.12.04.13 | 5 | Survey question names the instrument and the resume; the report covers the resumed parts and carries its images; a stub's time counts its arrival |
| 2026.12.04.12 | 2b | The Phenom's false autofocus end (3.3 mm) undone; the focus check images kept |
| 2026.12.04.11 | 6 | The instrument's name everywhere; `phnt-client install --name` for a second instrument; a far autofocus that ends blurred is undone |
| 2026.12.04.10 | 2b | The sharpness score measures the noise between lines (scan noise had scored as detail: M11 kept the false 3.3 mm focus) |
| 2026.12.04.9 | 5 | `calibration.stubs` removed (no height shift: M9 passes on the stubs' tops); edges on the overview ~0.6 mm inside |
| 2026.12.04.8 | 2c | `setup.topo` [angle, strength] with detector Mix: the UI's topo dial, mapped at the XL |
| 2026.12.04.7 | 2a | Status reads the detector mix and contrast/brightness (to map the UI's topo dial); `navcam_offset` measures the shift at the stubs' height (`calibration.stubs`) |
| 2026.12.04.6 | 5 | `limits.max_move_mm` up to 145 mm (the whole holder from the overview) |
| 2026.12.04.5 | 5 | Moves beyond the limit refused before the question; a failed move stops the request; the focus check's black image gets the automatic contrast; M9 passes at the XL |
| 2026.12.04.4 | 2a | The panel's running time counts on while a request waits for its Yes; H0c steps 1-2 pass at the XL |
| 2026.12.04.3 | 2a | A request waits for the Phenom to finish changing mode (it failed on GetSEMHFWRange); panel: the estimate and studies done |
| 2026.12.04.2 | 2a | The operator panel in boxes as ls6t's status window (Phenom, held by, beam, stage, last checks, window), the buttons kept, the latest image |
| 2026.12.04.1 | 2c, 5 | A run cut short marked `interrupted`; the session checks it reaches the Phenom; autofocus falls back to the WD sweep; surveys: stub size, health between studies, resume, report; a point on the NavCam overview (`navcam_offset`) |
| 2026.12.03.19 | 2c | The admin page marks an admin's row as admin (it showed the defaults' "Allowed: no") |
| 2026.12.03.18 | 2c | A session is known by an id of its own, not its start time (CI: two sessions in one millisecond were taken for one) |
| 2026.12.03.17 | 2c | User mode, step 4: the per-machine installer (Program Files, every account's Start menu and PATH, the facility folder with the Admins page, the firewall rule for sessions; the per-user phnt removed, its data kept); the SSH entry is now `phnt-mcp` (INSTALL.md) |
| 2026.12.03.16 | 2c | The client as one program with no Node.js, and installers that add it to the chat apps: `phnt-client-setup.exe` (Windows), one `curl … \| sh` line (Mac, Linux); `phnt-client install / uninstall / status` (USER_GUIDE.md 1b; for ls6t: docs/CLIENT_INSTALLER_FOR_LS6T.md) |
| 2026.12.03.15 | 2c | The Claude desktop extension starts under Claude's built-in Node (it loaded and never answered); a plain message for this computer's own address |
| 2026.12.03.14 | 2c | User mode, step 3: the phnt client (`phnt-client.mcpb` for Claude desktop, `phnt-client.js` for other chat apps, the Python client): the certificate checked before the code is sent, the token kept, the PC's tools listed before pairing (USER_GUIDE.md) |
| 2026.12.03.13 | 2c | `live\`: the only folder of the facility folder users may change (session, lock, panel files, survey, learned data); the rest read-only; `phnt admin init` moves files there and sets the permissions (ADMIN_GUIDE.md §1) |
| 2026.12.03.12 | 2c | User mode, step 2: `phnt session` (window or console): one line for the chat (address, one-time code, certificate fingerprint), a token, MCP at `https://<pc>:8773/mcp` with the user's tools; the session's end leaves a running measurement running (ADMIN_GUIDE.md §6) |
| 2026.12.03.11 | 2c | User mode, step 1: the facility folder, admin/user modes, the policy and its admin page (`phnt admin`), refusals in the policy's words, the usage log (ADMIN_GUIDE.md) |
| 2026.12.03.10 | 5 | The Phenom's autofocus checked before and after (a worse result undone); the WD put back before the field |
| 2026.12.03.9 | 5 | The SED settles 5 s before its contrast is set; a saturated or black image gets auto contrast and is taken again (`retaken`) |
| 2026.12.03.8 | 5 | `detector: "Mix"`: phnt sets the BSD/SED mix itself (`setup.sed_fraction`, default 0.5) and puts the stored one back |
| 2026.12.03.7 | 5 | The dead BSD pair's cut-off set from the XL (0.7) |
| 2026.12.03.6 | 5 | Topography: difference images in their own passes with their own contrast, a dead BSD segment pair found and left out, slope and height PNGs; the question counts moves to picked points |
| 2026.12.03.5 | 5 | Montages also at full resolution, tile brightness matched; a point picked on an image gone to (`move.image`, `at`); a montage in 3D (`_3d.html`, `_relief.png`) from brightness or the BSD's topography |
| 2026.12.03.4 | 5 | The WD search picks the focus over the signal's trend (the BSD's signal rising toward short WD had drawn it there) |
| 2026.12.03.3 | 5 | A stub's first arrival always searches the WD; the arrival check's sharpness bars raised (0.45 / 0.35) |
| 2026.12.03.2 | 5 | From the second survey: contrast set again after a kV change and on arrival, a failed arrival's WD not kept, arrival focus from the overview field (sharpest kept), low-vacuum warning on particle spectra |
| 2026.12.03.1 | 5 | From the first survey: arrival focus checked, noise-aware tile scores, low-signal frames and low-vacuum EDS warned, a better EDS calibration kept, particles `dim`, `eds.at_um`, the estimate |
| 2026.12.02.26 | 5 | **phase 5**: holder map, surveys approved once (stubs, settings per stub, time estimate), contact sheets, scale bars |
| 2026.12.02.25 | 4 | Particle spectra at the point deepest inside each particle; max_spots filled from the particles inside the live frame |
| 2026.12.02.24 | 4 | Particle labelling in one pass (minutes before on a dense powder); short spectra not re-read for long; STOP's record in the status; faster grids |
| 2026.12.02.23 | 4 | Spectra read only once their live time is in; STOP watched on its own and its timing recorded; a busy detector refused before the question; La2 and crowded lines in the calibration; W M not taken for Sr, W Mz not for Se |
| 2026.12.02.22 | 4 | Energy calibration with every resolved line of a family; PyPhenom's line names for the line table |
| 2026.12.02.21 | 4 | L2 passes; W M2-N4 line added and sum peaks recognised before elements (a W crystal was given S and Sb) |
| 2026.12.02.20 | 4 | The version in step with the tags (the .19 tag read .18); as .19 |
| 2026.12.02.19 | 4 | Spot plot titles show their brackets; each spectrum's real time in the results |
| 2026.12.02.18 | 4 | Fix: EDS spots park the beam as the Phenom UI does (scale 0, 128 x 128, 1 frame); the scan put back as it was |
| 2026.12.02.17 | 4 | EDS: `eds.method` (phenom, sync, detector) to compare at the XL why spots give the field's spectrum |
| 2026.12.02.16 | 4 | fix: EDS spots could hang the runner (the live-image check removed); the beam unparked after each spot; spots validated against the live frame |
| 2026.12.02.15 | 4 | EDS spots in the live view's frame, as the Phenom UI's (L2: phnt's in the image's frame did not park the beam) |
| 2026.12.02.14 | 4 | EDS spots: the live view's structure tells whether the beam is parked; a Yes read while Windows held the file is no longer a No |
| 2026.12.02.13 | 4 | EDS spots: the beam's parking read back and required, 0.5 s settle (L2: spots alike on W and on carbon) |
| 2026.12.02.12 | 4 | EDS: a residual on a known element's line is not another element (W M-zeta as Se) |
| 2026.12.02.11 | 4 | the version in step with the tags again (.10 carried `__version__` .9); no change to phnt |
| 2026.12.02.9 | 4 | installer: old files moved aside, and phnt does not start while its files are replaced (the `_bz2.pyd` error) |
| 2026.12.02.8 | 4 | EDS: the heavier elements' weaker lines (W M-zeta and L-beta2 were named Se and Ge in L0); background lift outside peaks |
| 2026.12.02.7 | 4 | particles: Otsu by default, `threshold: "low"` for rough particles on banded backgrounds (tungsten at the XL) |
| 2026.12.02.6 | 4 | K2-K4 passed; particles: bands removed, threshold halfway to Otsu's, holes filled (K5); drift spread fix; question in µm |
| 2026.12.02.5 | 4 | **phase 4**: EDS spectra over the field or at spots, element maps from spot grids, EDS on particles, the energy calibration; phnt's own peak analysis (no quantification) |
| 2026.12.02.4 | 3 | after K2: one autofocus after a switch for a field under 200 µm; drift measured on binned, low-passed frames |
| 2026.12.02.3 | 3 | fix: the tkinter panel crashed on opening (02.2) |
| 2026.12.02.2 | 3 | the panel's Yes waits 2 s and takes only a click; montage false-overlap check by leave-one-out; per-tile timings; per-move time from K0/K1 |
| 2026.12.02.1 | 3 | montage after K0: false overlap matches rejected, the detector's shading taken out when the overlaps confirm it |
| 2026.12.01.26 | 3 | **phase 3**: montage (stitched by phnt), series (drift, brightness), calibration (grid, stage repeatability), particles |
| 2026.12.01.25 | 2b | J5 passes; the start taken under the SEM; the live view on the SED for its contrast (J6); a wait for the vacuum after a switch |
| 2026.12.01.24 | 2b | fix: after a switch to the SEM, phnt starts the live scan itself (`SetSemViewingMode` Imaging), as the UI does (J5) |
| 2026.12.01.23 | 2b | fix: field widths in the focus search kept inside the range at each WD (J5); the question names the focus step |
| 2026.12.01.22 | 2b | fix: after a switch to the SEM, the WD remembered for the holder or found by a focus search (J5: the image at the NavCam's WD 3 mm) |
| 2026.12.01.21 | 2b | fix: exclusive access let go during NavCam <-> SEM so the Phenom can start the live scan (J5: no signal); phnt waits for the image to show the sample |
| 2026.12.01.20 | 2b | after J0-J7 at the XL: automatic contrast after a switch to the SEM or the SED (J5, J6), the SED in the question, STOP keeps finished points |
| 2026.12.01.19 | 2b | **phase 2b**: stage moves from the start and back, images at points, focus (autofocus, fine, fixed WD, focus curve), NavCam <-> SEM, the SED |
| 2026.12.01.18 | 2a | fix: phnt's processes end themselves when the setup asks (`phnt-exit`); otherwise the setup offers to end them as administrator |
| 2026.12.01.17 | 2a | fix: the setup ends phnt's processes started over SSH too (CIM), with grace times as ls6t |
| 2026.12.01.16 | 2a | fix: the network panel's certificate in `PHNT_HOME/panel/tls` in every mode (the installer workflow failed) |
| 2026.12.01.15 | 2a | the PC's browser panel from other computers: HTTPS, a one-time link from the chat (`panel_access`) |
| 2026.12.01.14 | 2a | the operator panel in a web browser (`phnt panel --web`, on the PC or with `--ssh`; at log-in as an installer option) |
| 2026.12.01.13 | 2a | colour images (NavCam) handled; a failed preview no longer fails a study; studies run in the order of their names |
| 2026.12.01.12 | 2a | the panel's No and Yes buttons apart; H6 passed |
| 2026.12.01.11 | 2a | H5: exclusive access locks the Phenom UI (Q3 corrected); the status wait no longer returns early |
| 2026.12.01.10 | 2a | the installer ends phnt's running processes itself (a running request stopped cleanly first) |
| 2026.12.01.9 | 2a | H2–H4 passed (kV and spot set and put back; STOP ends a running image; exclusive access shows phnt's message in the Phenom UI (it locks it: H5, .10)); dwell estimate 0.21 µs |
| 2026.12.01.8 | 2a | `study_status` waits for the end (a panel answer reaches the chat); H1 passed: the first image |
| 2026.12.01.7 | 2a | the Mac panel with the main Python (docs); image estimates without a focus; H0, H0b passed |
| 2026.12.01.6 | 2a | the operator panel on another computer: `phnt panel --ssh USER@PC` |
| 2026.12.01.5 | 2a | requests, the operator's Yes (chat or panel), STOP, watchdog, settings put back; `image` and `navcam`; the operator panel (tkinter, in the installer) |
| 2026.12.01.4 | 1 | placeholders for the sample user and PC name in the code and tests |
| 2026.12.01.3 | 1 | T6 passed from the Mac over SSH: phase 1 complete |
| 2026.12.01.2 | 1 | Windows installer (`phnt-setup-<version>.exe`, built on GitHub for every tag), `phnt connect`, INSTALL.md |
| 2026.12.01.1 | 1 | remote use from another computer over SSH; no vacuum warning in Standby, `eds_ready` needs a beam |
| 2026.11.23.7 | 1 | SED warning only under the SEM, largest field only in SEM; T1 (Standby) passed |
| 2026.11.23.6 | 1 | the Phenom UI's EDS and mode-dependent HFW reported as states (`unavailable`), `eds` in the summary; watch without repeated lines |
| 2026.11.23.5 | 1 | the watch reads every 0.5 s and logs changes of state only, with the pressure trace; largest field interpolated by WD |
| 2026.11.23.4 | 1 | `phnt report` shows its progress, nothing on stderr (PowerShell ISE) |
| 2026.11.23.3 | 1 | `phnt report` (one command, two files) for test sessions at the instrument |
| 2026.11.23.2 | 1 | first run on the XL: field range by WD, vacuum and SED warnings, the holder's real name |
| 2026.11.23.1 | 1 | read-only adapter (with the PyPhenom finder), fake XL, profile, study format, validation and estimates in the llm-translators contract's shapes, CLI, MCP server |
