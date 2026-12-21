# phenom-translator (phnt): planning and session context

A new chat starts with: "Read planning.md and start." Follow ~/Software/llm-translators/docs/create_new_translators.md
(the template; read 2026-11-23, decisions below under "Following the template"), with ~/Software/labspec_translator
(ls6t) as the model: a *local* translator on the Windows instrument PC, with an installer, `connect` for the LLM
apps, operator confirmations, an instrument lock, a simulator with benchmarks and a test mode for bring-up. No SLURM,
no router, no llmt-runtime dependency.

## Names

| Thing | Value | Note |
|---|---|---|
| Repository | github.com/feranick/phenom_translator | underscore, like labspec_translator (the template says `<name>-translator`) |
| Package | `phenom_translator` | |
| Key = command | `phnt` | ends in t, like the others |
| MCP server | `phnt-mcp` | |
| Settings prefix | `PHNT_` | |
| HTTP port | 8772 | 8766–8770 llm-translators, 8771 ls6t |
| Output folder | `~/phnt_runs` (`PHNT_OUT`); state in `~/phnt` (`PHNT_HOME`) | as ls6t |

## Scope and typical requests

First version: imaging (BSD all, segments, N–S, E–W, SED, mix), focus, stage moves, NavCam; montages, series,
particles, calibration; EDS spectra at spots or on grids, with element identification. Out of scope: quantification
and EDS maps (licensed), calibration / alignment / power / users / licenses (never), beam writing (patterning),
loading and unloading inside a study (operator only).

Typical requests:
1. "Image the middle of the sample at 500 µm and at 50 µm, BSD, 15 kV." (`image` with two studies, or `points`)
2. "Make a 2 × 1.5 mm overview of the sample." (`montage`)
3. "Find the particles in this powder and give me their size distribution." (`particles`)
4. "Which elements are in these three spots / in that bright phase?" (`eds_point`, spots picked from an image)
5. "Where is the P in this Ni–P coating? A coarse map is fine." (`eds_grid`)
6. "The same spot every 30 s for 10 minutes: does the beam damage it?" (`series`)
7. "Is the stage repeatable / is the pixel size right on the grid / is the EDS energy axis right?" (`calibration`)
8. "What state is the Phenom in, and can I image now?" (`instrument status`)

## Following the template (create_new_translators.md), decisions of 2026-11-23

- **Not part of llm-translators** (decided by Nicola, 2026-11-23), like p3dt (Mac only) and ls6t: phnt runs only on
  the instrument PC, one request at a time, so no llmt-runtime, no SLURM, no router, no `run` key, no
  `translators.json` entry, and Part 2 of the template does not apply.
- **The contract is kept** so the model and the tools treat it like the others: `study_format()` compact (11.9 kB,
  a test kept it under 13 kB; 15 kB since 2026.12.05.11, Nicola's choice: phnt does much more now) with `status`; `validate` -> `{name: {ok, errors, warnings, estimate}}` with every
  error saying the fix (`estimate` has minutes; `procs` / `mem_mb` mean nothing here and are left out);
  `tool_status()` with `translator`, the backend key `pyphenom` (found: `{version, path}`, missing: `{error}`) and
  `executor: {kind: local}`; `phnt status` prints JSON; `<key>-mcp`; `initialize` answered at once.
- **Phase 2 adds the rest of the contract**: `run(studies, wait)`, `start`, `status(request, wait)`, `jobs`,
  `cancel(request, names)` (a `cancel` flag file in the study folder, read by the runner between steps), `read_file`
  (under `PHNT_OUT` only), `inputs` (the PyPhenom calls of one study, without running: `get_inputs`), `bench` and
  `bench_status`; request folders `PHNT_OUT/run_<date>_<time>_<id>/` with `request.json`, `studies.json`,
  `<name>/<name>.json` written atomically; results with `ok`, `reliable`, `unreliable_because`, `warnings`, `checks`,
  `expect` (`{quantity, value, got, tol, pass}`), dotted result keys, `images`, `files`, `seconds`, and `execution`
  (`{executor: "local", lock, instrument: {id, software}}`); clock times with the PC's UTC offset; MCP `wait_s` ≤ 50.
- **Deliberate differences**: the version is set only in `__init__.py` (ls6t's 2026.11.23.4 decision), not in every
  module's docstring and `pyproject.toml`; the MCP wrapper is ls6t's, not `llmt_runtime.server.Server`; the tests are
  split by subsystem (adapter, profile, format, CLI/MCP), with a PyPhenom stand-in (`tests/ppi_stub`) instead of
  "backend tests that skip"; the benchmarks run on the fake XL (and later the PPI simulator), never on the instrument.
- **Research items** (template, "Research first"): backend version and finding: "The instrument" and README
  "Install"; inputs and outputs: "What PyPhenom offers" and "EDS on this XL"; assumptions, each with what catches it:
  README "Assumptions about PyPhenom"; checks: "What phnt checks"; size and cost: `plan.py` estimates from measured
  timings (the instrument, not CPU, is the cost; a request holds it for its whole time); interconnections: none with
  llm-translators; with ls6t an open idea (correlative Raman–SEM on the same sample, shared fiducials).

## What this is

SEM studies (JSON) -> Thermo Scientific Phenom XL (with EDS) through PyPhenom (the Phenom Programming Interface), on
the Windows PC connected to the microscope, with checked results, a CLI (`phnt`) and an MCP server (`phnt-mcp`) that
the Claude app runs locally on that PC, like ls6t.

Unlike LabSpec, PyPhenom *is* a Python API: there is no bridge script. The runner calls PyPhenom directly, but only
through one adapter class with a fixed set of verbs (the equivalent of ls6t's bridge protocol): nothing else in phnt
imports PyPhenom, so the guarantee "only fixed verbs reach the instrument" still holds.

## The instrument (discovery, 2026-11-23)

From `pyphenom_api.txt`, `pyphenom_modules.txt` and `phenom_probe.txt` (keep them in `docs/discovery/`, with the
license username removed from the probe before committing).

- PyPhenom **2.1.0**, a compiled `PyPhenom.pyd` for **Python 3.12** (`C:\Program Files\Python312\DLLs\`). phnt targets
  3.12; 3.14 is not possible with this build. The `.pyd` is proprietary and licensed to the instrument: never bundled,
  never committed.
- The PPI license is installed on the PC: `ppi.Phenom()` with no arguments connects to the XL. The simulator:
  `ppi.Phenom('Simulator', '', '')`. Credentials never appear in the repo, logs or answers.
- Activated instrument feature: "XL 100 x 100 mm stage". Stage stroke under the SEM: X and Y −50 … +50 mm.
- Sample holder: type 100 = `XlManualHeight` (height set by hand at loading), status Present. No multi-axis stage.
- High tension: reported **negative** (−15000 V now; range −20500 … −4800 V). Studies use positive kV; the adapter
  converts, and the sign of `SetSemHighTension` is checked on the simulator first (TESTING Q2).
- Spot size range 0 … 5.8 (PyPhenom's unit, A/√V); presets as properties: `SpotSize.Image / Point / Map`,
  `EmissionCurrent.Nominal / Low`, `HighTension.AllMaterials / HighResolution / Analysis`,
  `SamplePressure.High / Medium / Low`. Measured: `HighTension.AllMaterials` 5.3 kV, `HighResolution` 10 kV,
  `Analysis` 15 kV (reported negative); the spot and emission values are in `results.json` (Q8).
- `TransitionTime.StandbyToOperational` 30 s (the API docstring's "about 5 minutes" is generic),
  `OffToOperational` 52200 s; `SpotPosition.Accuracy` 0.005 (likely a fraction of the field).
- Operational, at WD 6.3 mm: HFW 2.47 µm … 877 µm; at WD 3.9 mm: … 755 µm (**the largest field shrinks at short
  WD**), and at WD 3.3 mm: … 726 µm; close to linear, ~560 µm + 50.4 µm per mm of WD; validation interpolates.
  Live view 960×540, 4 frames. `SampleHolderType.Name(100)` is "XL Manual Height".
- Vacuum: right after the 16:08 run the charge reduction read target Off but not stable at ~12.9 Pa, and the SED
  was `NotAllowed` (it needs high vacuum) while BSD imaging went on. A pump-down seen by the watch (.3): 18.8 → 0.1 Pa
  in ~36 s, stable at ~50 s; the SED went from `NotAllowed` to `Disabled` (allowed, off) between 2.5 and 1.8 Pa.
- A full status read takes 0.39 s mean, 0.92 s max on the XL (0.9 s with the properties): the watch and the
  phase-2 watchdog read only what changes quickly (`Adapter.quick()`) and a full status every 30 s.
- **The Phenom UI's EDS holds the detector**: while it took a spot spectrum (~7 s, scan mode `Spot`, after a 0.5 s
  `AcquireSemImage`), `Spectrometer.GetStatus` from phnt was refused (`Access denied trying to open Spectrometer
  device - is another application using it?`); every other read went on. So phnt and the UI cannot both use the EDS;
  phnt reports it as `eds: busy elsewhere`. phnt's status read every 0.5 s did not disturb the UI's spectrum (Q22). A phase-4 EDS study takes the instrument lock (exclusive access) first.
- A sample exchange from the UI, as the watch saw it: `Unloading` 33 s (the pressure reads ~0 while venting), `Loadpos`
  with the door open, `SelectingNavCam` 3 s, `LiveNavCam`, `SelectingSem` more than 40 s (pumping, 0.65 Pa).
  `GetHFWRange` is refused outside NavCam/SEM. A quick read takes 0.17 s mean (0.99 s max).
- **Standby** (watch of 2026-11-23 17:10): set from the UI's Settings > Status; woken by the box at the bottom left of
  the UI or the button on the microscope. Entering it, the instrument mode turns `Standby` at once but the operational
  mode keeps its last value (`LiveNavCam`) for ~20 s, then `Unavailable`: phnt must judge readiness by the instrument
  mode first (it does). The reported pressure went to ~60 Pa and the chamber pumped down again (1.85 Pa after ~90 s);
  Operational about 7 s after that, NavCam 20 s later. All reads worked in Standby. One quick read took **6.0 s**
  during the transitions: the phase-2 watchdog must allow a slow read (several seconds) before calling the
  instrument unreachable.
- The SED reads `NotAllowed` in NavCam whatever the vacuum (0.1 Pa, stable): only with the sample under the SEM does
  `NotAllowed` mean the vacuum is not ready.
- Largest field at WD 8.7 mm: 1003.2 µm (the four points 3.3, 3.9, 6.3, 8.7 mm: ~50–52 µm per mm of WD).
- PyPhenom's simulator differs from the XL: holder `XL1 Motorized Height`, 42 Pa, 5.3 kV, `can_image` false; it
  refuses the spectrometer (license) and the activated features (it tries a network host).
- WD range 1 … 60 mm. SED present. Vacuum charge reduction: Off / Low / High.
- EDS: an SDD (`FastSDD_C2`, 25 mm²) on an Amptek digital pulse processor, at 234.7 K (−38.5 °C). Take-off angle
  28.5°; EDX working distance optimal 4.5 … 10 mm, acceptable 3 … 12 mm. Details below.
- State at the probe: instrument Standby, operational mode Unavailable, door closed, no exclusive access held.
  HFW range 16.7 … 100 mm (the NavCam's; to re-read when operational).
- **PPI license: base only.** `ppi.HasLicense` is False for all nine add-on features (Spectroscopy, EdsMap,
  FastSpectrum, Stitching, ParticleMetric, RoughnessReconstruction, ResolutionMeasurement, AsbestosDetection,
  LiveVideo). On the simulator: `SemAcquireImage`, `SemAutoFocus` and `Application.RoughFocus` work;
  `Spectrometer.GetStatus`, `AcquireSpectrum` and `Spectroscopy.Identify` raise
  `RuntimeError('Missing license: Spectroscopy')`. **On the XL, raw EDS works without the license** (Q1b,
  2026-11-23): `p.AcquireSpectrum(1.0)` while imaging returned 25743 counts in 1 s, `metadata.highTension` 15000.0.
  The simulator enforces the license and the instrument does not, so EDS paths are tested on `fake.py` and the XL,
  never the PPI simulator. A later PyPhenom or Phenom software update could start enforcing it: a
  "Missing license" error at run time turns the EDS kinds off with that reason, it is not a crash.
- Sign of high tension: `GetSemHighTension` reports −15000 V, the EDS metadata +15000.0 V for the same setting.

### What PyPhenom offers that phnt builds on

- **Lock**: `GetExclusiveAccess(message)` / `ReleaseExclusiveAccess()`: one request at a time holds the XL, and the
  message probably shows on the Phenom's screen (Q3).
- **Errors**: `ppi.Error` with codes: `OM_CONTEXT` (busy: retry, `SetApiRetryCount`), `OM_CLIPPED` (value clipped:
  every setting is read back), `EXCLUSIVE`, `OM_UNCAL`, `ACCESSDENIED`, `UNREACHABLE`.
- **Imaging**: `SemAcquireImage(Ex)` (≤ 2048², frames, dwell, drift correction, interlace, 16-bit HDR raw),
  `BeginSemAcquisition` / `SemGetAcquisition` / `AbortAcquisition` (cancellable), `SemGetAcquisitionTimeEstimate`
  (estimates for validation), detectors (BSD all / segments / N-S / E-W, SED, mix factors).
  `Acquisition.metadata` records pixel size, stage position, kV, WD, spot, dwell, detector, pressure, holder, time:
  the JSON sidecar comes from it. `ppi.Save` writes the TIFF with Phenom metadata.
- **Focus**: `SemAutoFocus`, `Application.AutoFocus / FineFocus / RoughFocus` (RoughFocus returns the focus curve,
  with 15 focus criteria), `SemAutoStigmate`, `SemAutoContrastBrightness`, `Processing.GetFocusCriteria`.
- **Stage**: `MoveTo / MoveBy` with `NavigationAlgorithm.BacklashOnly`. The docstring: point-to-point about 35 µm,
  much better with backlash correction, and only if the previous moves also used it. phnt uses BacklashOnly for
  every move. `GetStageStroke`, `GetStageModeAndPosition` (NotHomed, moving), XL holder maps
  (`MakeXLSampleHolderMap`, the 2×2 and 3×3 filter inserts, `GetSampleHolderMap(type)`).
- **NavCam**: `NavCamAcquireImage` (912² native), `NavCamGetOverviewImage`, `SelectImagingDevice`,
  `Application.FindInOverview(overview, tile)` (where an SEM image sits in the NavCam overview).
- **EDS**: `AcquireSpectrum(time, LiveTime|AcquisitionTime)`, `Spectrometer.GetStatus()` (detector temperature,
  fast/slow counts), `Spectroscopy.Identify / Quantify / QuantifyEx` (composition, weight or atomic),
  `WriteMsaFile`, `DuaneHuntLimit` (effective beam energy: charging), `EstimateIcr` (input count rate: dead time),
  `Application.EdsLiveMap` (map streaming, identify, quantify, per-element images, `StreamTo` a file),
  `EdsGridSpectrum` (line and area sums from a map). `Spectroscopy.Simulate` makes a spectrum from a composition.
- **Free vs licensed in practice** (eds_tests.py on the XL): free: `AcquireSpectrum`, `StartAcquireSpectrum` /
  `StopAcquireSpectrum` / `GetSpectrum`, `Spectrometer` status and settings, pulse-processor presets, spot mode,
  `Spectroscopy.WriteMsaFile`, `Spectroscopy.LineEnergy` (line tables), `Spectroscopy.EstimateIcr`,
  `Processing.GetShift`, `Processing.GetFocusCriteria`, `Application.ToWorld`, `Application.RoughFocus`.
  Refused ("Missing license: Spectroscopy"): `Identify`, `Quantify`, `DuaneHuntLimit`. `EdsLiveMap(phenom)` not yet
  tried (EdsMap is not licensed).
- **Analysis**: `Application.ParticleFinder` (particles with area, axes, centroids in stage coordinates),
  `Stitch` / `TileStitcher` (optimal tile placement, DZI output), `Processing.GetShift` (drift), `MakeStatistics`,
  `GetResolutionIso20xx`, `Application.ToWorld` (pixel -> stage).
- **Simulator**: `Phenom.Simulate(acquisition)` feeds an image to the PPI simulator: phnt's synthetic samples can run
  through the real PyPhenom API (Q14).
- **Events**: door, operational mode, instrument mode, health, SED state, vacuum: the watchdog subscribes to them.
- `ppi.Features` lists the PPI license features; `ppi.HasLicense(feature)` says which this license has. None of them
  here (above), so **everything under EDS, the particle finder and the Stitch module is licensed and not available**
  unless Thermo adds the feature. phnt's own code covers particles and stitching; EDS depends on Q1b.
  `Application.TileStitcher(nx, ny, tileSize: int, overlap=0.1, encoding=Unsigned16)` for the record.
- At startup phnt reads `HasLicense` for every feature into the profile, and the study format offers only the kinds
  the license (or phnt's own code) supports: a newly bought feature turns its kinds on without a code change.

### EDS on this XL (measured 2026-11-23 with eds_tests.py, 15 kV, spot 5.1, WD 6.3 mm, live imaging)

- **Energy axis**: spectra come with the `map` pulse-processor preset's calibration: 2048 channels,
  9.8616 eV/channel, offset −56.23 eV (0 … ~20.1 keV); MnKα resolution 127.95 eV. The spectrometer's nominal
  settings say 10 eV/channel, offset 0, 135 eV: phnt always takes the axis from each spectrum, never from settings.
- **Times**: the time asked is approximate. 1 s acquisition time gave real 1.207 s, live 1.14 s; 2 s live time gave
  real 2.215 s, live 2.105 s. phnt normalises by the spectrum's own `liveTime` and records both times.
- **Dead time** (1 − live/real): 5–5.5 % on the field, 3–5 % in spot mode; input count rate ~21,400 cps
  (`EstimateIcr`). Repeat 1 s spectra: 24,715 / 24,742 / 24,659 / 24,901 counts, within Poisson noise: the beam
  current is stable.
- **Overhead**: each `AcquireSpectrum` call takes ~5 s of wall time for 1–2 s of counting (~4 s overhead). The
  asynchronous path does not have it: it counts from the first poll (0.495 s accumulated at 0.5 s), and polling gives
  live progress (fast/slow counts, accumulated time) for the watchdog and the ETA. phnt uses it, with a clear before
  each start (below).
- **Nothing stops a spectrum early** (Q19): `StopAcquireSpectrum` and `Spectrometer.Stop()` both *block* until the
  spectrum ends (called 1.5 s into a 5 s spectrum, each returned after 3.5 s; real time 5.001 s). A cancel waits for
  the spectrum in progress, so phnt keeps single spectra short (a few seconds; long ones as sums of short ones,
  which also gives drift and stability checks) and the watchdog's worst-case stop time is one spectrum.
- **Only Phenom-level EDS calls**, plus `Spectrometer.ClearSpectrum`: after `StopAcquireSpectrum` the pulse
  processor read empty (`Spectrometer.GetSpectrum`: 4096 channels at 10 eV, 0 counts) while `Phenom.GetSpectrum`
  still had the data. phnt never calls `Spectrometer.Start / Stop / GetSpectrum / ApplySettings`.
- **Spectra accumulate unless cleared** (Q21, eds_tests3.py): without a clear, each `StartAcquireSpectrum` adds to
  the previous spectrum: counts, live time and real time are all running totals (1 s each: 26,829 -> 53,354 ->
  79,533 -> 105,837 counts, live 1.09 -> 2.19 -> 3.28 -> 4.38 s), even right after a synchronous `AcquireSpectrum`
  (B2: 53,076). **`Spectrometer.ClearSpectrum()` before each `StartAcquireSpectrum` gives fresh spectra** (26,334 /
  26,513 / 26,396 counts in 1.09–1.10 s live) at 1.26–1.28 s of wall time per 1 s spectrum, against ~5 s for
  `AcquireSpectrum`. phnt's one EDS path: clear, start, poll (progress and watchdog), get; and it checks that every
  spectrum's real time is about the time asked (a multiple means a running total: refused).
- **Count rate** on the C–Ni field at 15 kV, spot 5.1 (Map): 24,100–24,500 counts per live second, dead time
  5–9 %, stable to Poisson noise across 12 spectra.
- **Presets** (Q20): the spectra use the `map` preset (1 µs peaking, 127.95 eV) even in spot mode.
  `Spectrometer.ApplySettings(presets.spot)` changes what the spectrometer *reports* (4 µs, 9.8914 eV/channel,
  offset −34.47 eV) but nothing measurable: the same count rate (21,981 vs 22,148 cps), dead time (6.1 %), line
  widths (Ni Kα 145 vs 140 eV) and peak positions as the map preset. phnt does not use presets.
- **Calibration** (Q18, the C–Ni sample, all eight spectra summed, 334,558 counts, Gaussian fits): the gain is right
  (Ni Lα, Kα, Kβ: slope 1.0004) and the axis reads **~12 eV low** everywhere (Ni Lα −11.9, Ni Kα −14.6, Ni Kβ
  −10.5 eV; C Kα −19.2 eV, a few eV more as usual for C). Resolution: Ni Kα FWHM 144 eV, MnKα-equivalent ~130 eV,
  as the preset says. Identification is unaffected (a channel is 9.9 eV); phnt still keeps an energy correction per
  preset and kV, measured by an EDS `calibration` study on a known sample (like ls6t's spectral zero), and applies
  it to its own peak positions, never to the raw spectrum.
- **Sample seen**: C Kα, Ni L and K lines, O Kα, a clear peak at 2.004 keV (2.014 after the correction: **P Kα**, as
  in electroless Ni–P), weak Al Kα, Si Kα and Cl Kα. Good test material for identification.
- **.msa files** from `Spectroscopy.WriteMsaFile` are standard EMSA/MAS 1.0 with kV, elevation angle 28.5°, live and
  real time, WD, detector distance, MnKα FWHM: readable by HyperSpy/exspy and other tools.
- **Spot mode**: `SetSemViewingMode` with `ScanMode.Spot` and `scanParams.center` works, reads back what was set,
  and the live view comes back on restoring the saved mode. 2 s live at two spots: 44,034 and 43,170 counts.
- **Pixels to stage**: `Application.ToWorld(acq)` is license-free and gives the affine map from image pixels
  (column, row from the top left) to stage metres: for a 512² image at HFW 877 µm, 1.7133 µm/px, the image centre
  at the stage position, and **row down = stage −Y**. Checked against the metadata's position.
  **`ToWorld` ignores the scan centre**: two half-size 960×540 images at centres (0, 0.25) and (0.25, 0) got the
  same transform, centred on the stage position. phnt adds `scanCenter × field` itself (and checks it on images).
  960×540 at HFW 877 µm: 0.9138 µm/px, square pixels: the HFW is the width.
- **Scan centre** (Q6): `ScanParams.center` (images and the EDS spot) is in fractions of the field, in **image
  axes: +x = image right, +y = image down** (= stage −Y). Registered: the half-size image at (0.25, 0) sits at
  +0.250 field widths to the right (correlation 0.99), the one at (0, 0.25) +0.250 field heights down (0.90). So a
  point picked in an image goes to the spot as ((col − w/2)/w, (row − h/2)/**w**), and to the stage through
  `ToWorld` plus the scan centre.
  **Both x and y are fractions of the field width** (Q6b): on 960×540, the half-size image at (0, 0.25) starts 239 px
  below the top of the full one's lower half, i.e. 0.25 × 960 px down (correlation 0.97), not 0.25 × 540. Beyond the
  field's bottom edge the scan returns no signal (that image is black past the edge). So the valid spot and image
  centres are |x| ≤ 0.5 and |y| ≤ 0.5·h/w (±0.28 for 16:9, minus half the scanned area); phnt validates both (the
  round-2 spot grid went to x = 0.7, outside the field, without an error from PyPhenom).
- **Presets measured** (Q8): spot `Low` 2.1, `Image` 3.3, `Point` 4.3, `Map` 5.1 (in use); emission `Nominal`
  40.3 µA, `Low` 20 µA; sample pressure `High` 60 Pa, `Medium` 10 Pa, `Low` 0.1 Pa. The EDS detector is an Amptek
  DP5 (USB), window C2, 25 mm².

## Phase 2c: user mode for the facility (decided 2026-12-01; step 1 in 2026.12.03.11)

The XL is a shared facility instrument; SSH keys and accounts on the PC for every user are too much. Decisions
(Nicola, 2026-12-01):

- **Two modes, chosen at install (which needs admin rights):** *admin* (today's: SSH, all tools, the person who runs
  the PC) and *user* (the default for facility users).
- **Option A:** the user's own computer runs a small local bridge in the **Claude desktop app** (local MCP servers
  use the computer's own network; custom connectors are brokered from Anthropic's cloud and cannot reach a PC on
  MIT's network). claude.ai in a browser is not supported, and need not be.
- **The user is at the microscope** to start a session (the code is shown on the PC's screen, typed in the chat).
  Some runs (maps) then go on **unsupervised**.
- **Every user has their own Windows account** on the PC.
- **An admin page** sets the limits and each user's permissions.

### Design (draft)

1. **Two installs, for two people** (Nicola, 2026-12-01):
   - **The PC installer is the admin's tool:** per machine (Program Files, admin rights; today's installer is per user,
     in `%LOCALAPPDATA%\Programs`, and must change). It installs everything that runs on the PC for every account: the
     session server, the panel (tkinter and browser), the network panel, `phnt admin`, the All Users Start menu
     (*phnt session*, *phnt panel*; *phnt admin* for Administrators), the firewall rule, the policy in
     `C:\ProgramData\phnt\policy.json` (Administrators write, Users read). Each user's data stays in their own profile (`phnt`, `phnt_runs`). Admin mode
     adds SSH access (today's `connect`) for the accounts the admin names.
   - **Users install only the bridge**, on their own computer (Windows or Mac): one `.mcpb` file, opened with the
     Claude desktop app. No Python, no pip, no phnt. The panel they need is the browser one (`panel_access`).
   - `pip install` stays for development and for an admin's own computer (`phnt panel --ssh`, `phnt admin --ssh`).
2. **Session** (on the PC, as the logged-in user): *Start > phnt > phnt session* opens a window with the user's name,
   a pairing code (8 characters, 5 minutes, *New code*), the panel (state, request, Yes/No, STOP) and *End session*.
   One HTTPS server on 8773, the network panel's (same certificate, one port, one firewall rule), serves the panel
   and `/mcp` (MCP over Streamable HTTP, the user-mode tools). One session on the PC at a time; another account's
   start is refused while a session or a request is active.
3. **Pairing, everything through the chat:** the session window shows one line to type, e.g.
   `sem-pc.mit.edu K7QM-3XRA 3AF9-C046-B2BF-E618`: the PC's address, the one-time code, and the first 16 hex digits
   of its certificate's fingerprint. The user types it in the chat ("connect to the Phenom: ..."); the bridge's `pair`
   connects to that address, checks the certificate against the digits (so the code goes to the PC on the screen, not
   to whoever answers), sends the code, and gets a session token (bearer on every call) for that session. The window
   also shows the line as a QR code (Nicola, 2026-12-01; `segno`, pure Python, drawn in tkinter as a PNG): scanned with
   a phone, the text can be pasted on the computer (Universal Clipboard between iPhone and Mac, or any phone-to-computer
   copy). The typed line stays the main way: the code is short, dashes and case do not matter, and a photo of the QR
   attached to the chat is not a reliable way in (the chat would have to read it by eye, and the image goes to Claude,
   not to the bridge). Before
   pairing only `pair` and `study_format`. Ending the session, or the admin ending it, revokes the token.
4. **Unsupervised runs:** a request keeps running after the user walks away (the runner is detached already). The
   user locks the screen; logging off or switching user would end their processes (the session window says so).
   The first beam-on still needs the Yes; the watchdog still stops on the door, a mode change, STOP. Per user in the
   policy: unsupervised allowed, the longest request, the longest session. The session window shows who has the XL
   and until when, for the next person. The user can follow from their own computer while the token is valid and
   they can reach the PC (MIT network or VPN).
5. **The bridge:** a Claude Desktop extension (`.mcpb`), the only thing a user installs: one file for Windows and Mac,
   double-clicked to open in the Claude desktop app, which ships its own Node.js (checked: no runtime to install). It
   forwards the tools the PC offers, so it rarely changes. **Where users get it: the GitHub release**, as is, at a
   fixed link to the latest one (`https://github.com/feranick/phenom_translator/releases/latest/download/phnt-bridge.mcpb`;
   the workflow builds it and attaches it). **The file holds nothing specific** (Nicola,
   2026-12-01): no PC address, user, session, code or certificate, and no settings at install; the same file serves
   every PC and user. The address, the code and the certificate check all come through the chat when pairing (3).
   What the bridge keeps at run time, in its own data folder on the user's computer: the session's token while it
   lasts (so an app restart keeps it) and the fingerprint seen for each address (a later change is refused). The
   PC's installer keeps no copy of the file.
6. **The admin page:** `phnt admin` on the PC (Administrators only; writes the policy), from the admin's computer
   through SSH as the panel (`phnt admin --ssh`). Sections: limits (the profile: kV, spot, image time, frames; later
   moves and EDS), users (accounts seen; per user allowed or not, study kinds, unsupervised, request and session
   hours, lower caps), sessions (now; end one), usage (who, when, beam time; CSV), and the address and fingerprint users enter in the bridge (with the link to it).
7. **What the limits are:** guardrails on what Claude does through phnt. Not a boundary against a person with a
   Windows login at the PC, who can use the Phenom UI anyway.
8. **User mode sees only that user's requests and files.**
9. **Instrument data is shared, request data is per user** (from the ls6t review, 2026-12-01; applies to phnt as
   is). Today everything that describes the XL sits in `PHNT_HOME` = `%USERPROFILE%\phnt`; with one account per
   user each would get their own profile and, worse, **their own instrument lock: two accounts could drive the XL
   at once.** So:
   - **Shared, `C:\ProgramData\phnt`:** the profile, `instrument.lock`, the panel folder (the runner's
     `status.json`, `stop`, `alive`), everything phnt learns about the XL (NavCam to SEM offsets, focus maps,
     stage and EDS checks), `session.json`, the usage logs, the certificate, and `pairing.json`. The policy and
     the profile: Administrators write. The lock, the panel folder, the learned stores and the logs: Users modify
     (phnt is what writes them; a person with a login could too, which is lab policy, as 7).
   - **Per user, `%USERPROFILE%`:** `phnt_runs` (requests, images, results) and `connect.txt` (admin mode).
   - `config.home()` splits into a machine folder and a user folder; `store.path` names which one each record
     uses. A per-user install (today's, and development) keeps both in the user's folder, as now.
10. **The Phenom software in another account.** If the last user left the Phenom UI open and only switched
    accounts, the next account's phnt may or may not reach the XL. The session window checks at start (connect,
    read the mode) and says so plainly rather than failing at the first request. To find out at the XL (U-row): does
    PyPhenom connect from account B while the UI runs in account A, and is the PPI license installed per machine or
    per user (if per user, every account needs it, or phnt runs where it is).
11. **Tools in user mode:** `pair`, `study_format`, `validate_studies` (with the user's effective limits),
    `instrument` (status only), `run_studies` (the user's allowed kinds), `study_status`, `confirm` (only with the
    person's own answer, as now), `cancel`, `jobs`, `get_image` and `get_file` (the user's own requests),
    `panel_access` (only for the paired session's panel). Profile and discovery stay CLI-only, as now; any later
    tool that changes the XL's settings outside a study (tier 3) is admin only.
12. **A run killed by a log-off:** the runner already outlives the MCP server and a session, but a log-off ends it.
    Today `study_status` adds a warning when the runner's pid is gone; it should mark the request `interrupted`,
    free the lock (it does), mark the studies not done, and show it to that user at their next session.
13. **Timings:** 30 minutes of grace after an unsupervised run, 4 h as the longest session (defaults in the policy).

### Built the way ls6t built it (2026-12-03)

ls6t (the Raman's translator) built this design first, from the same decisions, and wrote down what it learned
(USER_MODE_FOR_PHNT.md, ls6t 2026.12.03.14; removed from ls6t in its Cleanup of 2026-12-07, last in commit 96cc18c: `git -C ~/Software/labspec_translator show 96cc18c:docs/USER_MODE_FOR_PHNT.md`). phnt follows it, so users and admins see the same on both instruments,
with its field fixes from the start:

- **Step 1 (2026.12.03.11): done.** `facility.py` (the facility folder; three modes; `PHNT_ACCESS=user` /
  `phnt-mcp --access user`, which only lowers rights, because an SSH login on Windows is elevated; the policy, its
  check, `effective`, `apply_limits`, `save_policy` atomic, logged and protected again; `admin init`; the usage log),
  validation against the account's caps with refusals in the policy's words, the request keeping the caps it was
  validated with, the lock with its account, surveys owned by their account, `status.facility` and a template with
  only the account's kinds, the admin page (`adminpanel.py`, local and `--ssh`), and one HTTP base for every server
  (`http_util.py`: the common headers with a CSP, a bounded JSON body reader, the loopback and POST checks;
  the network panel's exclusive bind, naming who holds the port).
- **Step 2 (2026.12.03.12): done.** `sessions.py` (the Session: refusals, the line, the code, pairing to a token,
  `/mcp` routed by the network panel, the user toolset from signatures and docstrings, `tick()`, `end()`,
  `run_console`), `sessionui.py` (the window), `phnt session`, api's check of a request against the session's end
  and `req["session"]`, the runner's `session_ended_during_run`. Decided: ending a session does not stop its
  measurement (Nicola, 2026-12-03, as ls6t). For step 4: the facility folder needs Modify for Users on the session
  and usage files (a user's session replaces another account's session.json and removes the admin's
  session_end.json; ProgramData's default gives Users only their own files).
- **Step 4 (2026.12.03.17): done.** The per-machine installer: `installer/phnt.nsi` (admin, Program Files, HKLM,
  every account's Start menu with administrators-only shortcuts, the Admins page, the firewall rule, the per-user
  phnt removed), `winsetup install --machine --admins` (facility folder, machine PATH, connect.txt with
  `phnt-mcp`, permissions last), `phnt-end.ps1` ending a session first, `phnt panel/admin --ssh` on the PATH,
  `tools/ci_session_check.py`, CI on an elevated runner. Next: **step 5, U0–U7 at the XL**.
- **2026.12.03.16, the client installer** (Nicola: one executable with no Node; NSIS on Windows; a one-line
  `curl | sh` on macOS for now, no Apple Developer ID; phnt only; a document for ls6t). `install`/`uninstall`/
  `status` in the client itself (`mcpb/server/index.js`), `installer/build_client_exe.py` (Node SEA),
  `installer/phnt-client.nsi`, `installer/install-phnt-client.sh`, CI on the three OSes,
  `docs/CLIENT_INSTALLER_FOR_LS6T.md`. Later, if wanted: a signed and notarized `.pkg` (an Apple Developer ID),
  Windows code signing, VS Code.
- **Step 3 (2026.12.03.14): done.** `phenom_translator/client.py` (the reference, standard library),
  `mcpb/server/index.js` (Node, no packages), `installer/build_mcpb.py` (the `.mcpb` and the standalone `.js`),
  `client_tools.json` (equal to `sessions.tool_list()`, tested), USER_GUIDE.md, the CI `client` job attaching both
  files to each release. Next: step 4, the per-machine installer (it calls `phnt admin init` for the folder, `live\`
  and the ACLs; adds the firewall rule for 8773 and Start > phnt > phnt session).
- **2026.12.03.13: `live\`** (Nicola: users get write access to as little as possible). The facility folder is
  read-only for Users except `live\` (session.json, the lock, the panel files, the survey, the learned focus and
  calibration) and their own usage file; `phnt admin init` migrates and sets the ACLs (`facility.acl_plan`); the
  certificate in `tls\`, made by an admin; a session writes only `live\session.json` and deletes nothing; the end
  request outside `live\`; the lock held open while a request runs. Step 4's installer calls the same `init`.
- ~~Step 2, the session server~~, as planned, on the network panel's server and port (8773): `phnt session` (window and
  `--no-window`), the line (address, code, 16 fingerprint digits), QR, pairing to a token (only its hash kept; a new
  pairing replaces it), `/mcp` (Streamable HTTP, JSON; 405, 415, 403 Origin/Host, 202, 401 with WWW-Authenticate;
  params checked as objects), only `pair` and `study_format` before pairing, the user toolset answering within 40 s,
  `tick()` with `session_end.json` (a file of its own: never two processes read-modify-writing one file), the longest
  session held by a running request plus 30 min of grace, no unsupervised: a request past the session's end refused,
  STOP at once, who stopped it, `session_ended_during_run`, session usage lines. To decide first: **does ending a
  session stop its running measurement?** ls6t decided no (2026-12-03), with "also stop" on the admin page.
  Keep the port answering a "session ended" 401 for a few seconds after the end (ls6t's T9.64: a definite reason
  beats a timeout).
- **Step 3, the client**: the Python reference first, then Node without packages (`phnt-client.mcpb` for Claude
  Desktop, the same `phnt-client.js` for other apps), `~/.phnt-client`, the pin checked before anything is sent,
  `check_connection`, the PC's tools listed before pairing (a cached list merged with the shipped one; the Claude app
  ignores list_changed), 10 s connect, distinct messages for an ended session, DNS and the panel answering.
- **Step 4, the per-machine installer** (Program Files, HKLM, the Admins page, the old per-user install removed with
  its data kept, ACLs by well-known SIDs in ls6t's order, the firewall rule, the end step asking a session to end).
- **Step 5, U0-U7 at the XL** with a second account and computer.

### Order (after H7 and H8)

1. Policy file and the admin page (local, then `--ssh`). 2. The session server: `/mcp` and pairing on the network
panel's server; the session window. 3. The bridge and its `.mcpb`. 4. The per-machine installer with the two modes.
5. TESTING rows U0–U*. Then 2b (moves, focus) inside the session framework.

## Phase 5: automated survey of loaded samples (planned 2026-12-02; 5a written in 2026.12.02.26)

**The aim** (Nicola, 2026-12-02): the operator loads a holder with several stubs and starts; Claude, through phnt,
goes through them, chooses representative images, takes EDS where it helps, and writes a report. Decided:

- **One NavCam image at the start, then the SEM only.** No going back and forth between the NavCam and the SEM during
  a survey: the holder's overview, with the stubs' positions mapped, is enough to find each stub.
- The stubs' positions come from a **holder map** (what the holder's sockets are, where) and the NavCam image (which
  sockets hold a stub, what is on it).
- **Every socket has a code** (Nicola, 2026-12-02). The stubs are the standard ~1 cm round ones; the holder has many
  sockets, not all usable at once. The codes are fixed in the holder map; which sockets hold a stub changes with
  each load, and Claude refers to the stubs by their sockets' codes.
- **An estimate of the time, no cap for now** (Nicola, 2026-12-02): a plan says how long it should take from the
  number of stubs and what is asked for each; no limit on how long a survey may run unsupervised (a time limit stays
  possible per plan).
- **Settings change per stub** (Nicola, 2026-12-02): the samples differ a lot, so kV, spot, detector and charge
  reduction may be set per stub inside a plan (within the profile's limits).

### Design (draft)

1. **The holder map.** The profile gains, per holder type (`GetSampleHolder`: type 100 = XL Manual Height, ...), its
   sockets: a code for each (e.g. A1, A2, ... as the holder is laid out), the stage position of its centre (mm), the
   stub diameter (~10 mm), and which sockets cannot be used together. A person records it (CLI, as the profile; once
   per holder type), from the SEM: the stage reading at each socket's centre. The LLM reads it, never changes it.
   **The XL multi-stub holder** (NavCam, 2026-12-02): codes engraved, 1-36 in a 6 x 6 grid at ~15.35 mm and a-q
   between them; its whole layout (`xl-36`) is generated and fitted to three or four sockets centred under the SEM
   (`phnt holder grid`), not recorded socket by socket; the NavCam's 100 mm field puts 'i' at the stage's origin.
   **Which sockets hold a stub** is set per load: by the operator in the plan, or proposed by Claude from the NavCam
   image and confirmed in the plan's Yes.
2. **The NavCam overview -> stage** (written in 2026.12.04.1), the `navcam_offset` calibration put off since phase 3: a feature's NavCam pixel
   to its stage position (offset, scale, rotation), measured once per holder type by a person (fiducials seen in the
   NavCam overview and at low magnification in the SEM: the sockets' edges, a mark), kept with the holder map. Then
   the survey needs no switch: the overview at the start (taken by the operator in the UI, or a `navcam` study
   before the plan) says which sockets are full and where on each stub the material is.
3. **A plan, approved once.** A new `plan` (`run_plan`): the stubs to survey (by socket name), the study kinds
   allowed (image, montage, series, focus, eds_point, eds_grid, particles, calibration eds_energy), the limits (kV,
   spot, the longest EDS, at most N moves; a time limit optional, none by default), the settings per stub (kV, spot,
   detector, charge reduction: each stub its own, within the profile's limits), and whether it may run
   unsupervised. **The plan comes with an estimate of its time**, from the stubs and what is asked for each (the
   per-study estimates phnt already makes, plus focus and moves per stub), updated as it runs (`plan_status`: done,
   left, expected end). **The operator's Yes is given once, for the plan as a whole**, with its envelope spelled out. Each
   request inside the plan is then checked against the envelope by the runner and goes ahead without a new question
   (`confirmations: by plan <id>`); anything outside it is refused (unsupervised) or asked (someone there). The plan
   ends at its last stub, its time limit, a STOP, or a fault; it can be resumed (a new Yes). Nothing tier 3 (load,
   unload, door) in a plan, ever. Claude still never answers a question for the person: the plan's Yes is theirs.
4. **Focus per stub.** On the Manual Height holder each stub sits at its own height: at each stub, a focus search at
   a wide field from the last WD, then autofocus; the WD kept per socket for the plan (the focus map, short-lived).
   A stub with no focus found is skipped and said.
5. **The survey, per stub, chosen by Claude with phnt's help:**
   - an overview montage at a wide field (e.g. 3 x 3 at ~500 µm), stitched;
   - **a contact sheet**: one PNG of the stub's tiles, numbered, small enough to look at in one `get_image`, with
     numbers per tile that help the choice: sharpness, contrast, the fraction covered, particles found;
   - the regions Claude picks: images at two or three magnifications;
   - EDS where it helps: a field spectrum per region, particles with EDS for a powder, a grid map for a flat
     two-phase area; the `eds_energy` calibration once per kV per plan.
6. **Long runs.** Between studies: the standby timer reset (`ResetStandbyTimer`), the vacuum, emission, health and
   detector read; charging seen (frame-to-frame shift, streaks; EDS Duane-Hunt low) said, and charge reduction set
   for that stub (the settings may change per stub). Changing kV between stubs: the EDS calibration for that kV
   (once per kV per plan) and a wait for the beam to settle. A fault (a lock, 'analysis mode', a study failing twice) ends the plan
   cleanly, with what was done kept and what was not, listed; `plan_status` says where it stands; `resume` takes it
   up at the next stub after a new Yes.
7. **The report's material.** Per plan, `PHNT_OUT\plan_...`: `index.json` (the stubs, their WD, the studies done,
   the images Claude marked as chosen with its caption, the EDS results, settings, calibrations, warnings, times),
   chosen images as PNG **with a scale bar** and a label, and `plan_summary` returning it. Claude writes the report
   from it (a doc, with the images); phnt does not write prose.
8. **At the end:** settings put back as now, the stage to the holder's centre (or the plan's start), the plan
   closed; unloading stays the operator's.
9. **With phase 2c:** a plan is how an unsupervised run is approved in user mode; the policy's per-user limits cap
   every plan's envelope.

### To find out first

- The holder's sockets and their codes: its layout, which sockets exclude which, and whether each socket's stage
  position repeats from load to load (the standard ~1 cm stubs, decided).
- How the Phenom maps the NavCam overview to the stage (the UI moves by a click on it: is that mapping exposed in
  PyPhenom, or measured?) and how well it holds across loads.
- (Decided 2026-12-02: no cap on a survey's time for now, an estimate instead; settings may change per stub.)

### Order

**Written in 2026.12.02.26 (5a):** the holder map (M0), surveys approved once with their estimate, requests inside
them, arriving on a stub (focus, charge reduction), status, STOP, the end (M2, M3, M5, M6), contact sheets and scale
bars (M4). **To do:** `navcam_offset` (M1, at the XL), the plan folder's report material (index of chosen images
with captions), long runs (standby timer, health between studies, resume of a stopped survey's remaining stubs).

1. The holder map and `navcam_offset` (TESTING M0-M1). 2. Plans: the envelope, the one Yes, the checks, status and
resume (M2). 3. Focus per stub (M3). 4. Contact sheets, image numbers, scale bars (M4). 5. Long runs: standby, health
between studies, faults, resume (M5). 6. `plan_summary` and the plan folder (M6). 7. A whole holder, end to end (M7).

## Phase 7: element overlays in 2D and 3D (planned 2026-12-04, Nicola's request)

**Goal.** An SEM image (BSD, SED or Mix) with the EDS element maps over it in colour: a picture (PNG) and the 3D page
draped with it, one field first, then a montage. Asked after the topo dial and the 3D relief: "take a BSD/SED map and
an EDS map and produce colorized 3D overlays".

### What phnt has already

- `eds_grid`: an image of the field, then spot spectra on a grid (the XL has no EdsMap license: a spot at a time,
  ~0.66-0.70 s a point at 0.5 s live, L2/L4); one map per element found in the sum (fitted counts per point), saved as
  `<name>_maps.npy` / `.json` (with the spots' x, y in fractions of the field width) and a grey panel per element
  (`eds.map_panel`). The maps are already on the image's own frame: same request, same field, no stage move between.
- `montage` with `relief`: `relief.from_brightness` or `from_slopes` (the BSD's NorthSouth and EastWest images,
  Frankot-Chellappa); `relief.shaded` and `relief.page` (one offline HTML page, WebGL 1, 256x256 heights, the texture a
  grey PNG; the shader reads only `.r`).
- Detectors: All, single segments, NorthSouth/EastWest, Mix, `setup.topo`; the SED under the SEM in high vacuum only
  (`NotAllowed` in NavCam or at >~2 Pa).

### Design (draft)

1. **The overlay (2D).** Up to 4 elements (default: the strongest by net counts in the sum; `overlay.elements` to
   choose), each a colour from a fixed colour-blind-safe set (Okabe-Ito: blue, orange, bluish green, vermillion;
   `overlay.colors` to change). Each map scaled to its own 2-98 % range (or `overlay.scale: "common"`: counts on one
   scale, to compare elements). Composite: the grey SEM image, and over it each element's colour with an opacity
   proportional to its map (`overlay.opacity`, default 0.6), clamped. A second mode, `dominant`: each cell the colour of
   its strongest element (a phase-map look). The maps drawn as their cells (blocks, honest about the grid), or
   `overlay.smooth: true` (bilinear, labelled "interpolated"). A legend: swatches, element names, each range in counts,
   the grid (n x m points, cell size in µm), the scale bar. Files: `<name>_overlay.png`, one `<name>_overlay_<El>.png`
   each, `<name>_overlay.json` (palette, ranges, settings). Computed at the end of `eds_grid`, without the beam.
2. **The 3D page with elements.** `relief.page` with an RGB-capable texture: the SEM image in one texture, the element
   maps packed into a second one (one element per channel, 8 bit, the grid's own size), their colours and ranges as
   uniforms. The shader composes them, so the page has a checkbox per element and an opacity slider (live, nothing
   recomputed), besides the present SEM / Copper / Height buttons. Heights for one field: `brightness` (the image
   smoothed: a picture, not a measurement) or `topography` (three images at the field: All, NorthSouth, EastWest; with
   BSD C and D weak on this XL, relief in one direction only: said on the page, as for montages).
3. **The request.** A block on `eds_grid`: `overlay: {elements, colors, opacity, scale, mode, smooth, relief}`
   (`relief: none | brightness | topography`, default brightness): no new kind. study_format grows by a few lines
   (it must stay under 13 kB: docs trimmed elsewhere if needed). `validate` adds the topography's images to the
   estimate.
4. **Again from the saved data.** `phnt overlay <request>/<name> [--elements Fe,Ti] [--mode dominant] ...` and an MCP
   tool `overlay` (read only, no instrument): another choice of elements or colours without a new grid. ls6t's
   `reanalyse` is the model.
5. **A montage (later).** A grid per tile, run in the montage's loop (the beam parked on each tile's own image), the
   maps placed where the tiles were stitched; the montage's relief page draped with them. Time: tiles x points (3x3
   tiles of 16x16 = 2,304 points, ~27 min). Not chosen: one grid over the montage by stage moves (a move and settle per
   point: ~1 s more each, and the stage error, ~3-7 µm, larger than a cell).

### Limits to say in the outputs

- The maps are fitted counts in each element's peaks at each point: no quantification; overlapping peaks are flagged as
  the spectra are (eds.analyse).
- Coarse: a 32x32 grid ~12 min, 64x64 ~45 min (the study cap is 60 min). The cell is field/n: on a 100 µm field and 32
  points, ~3 µm, larger than the beam's interaction volume at 15 kV is wide.
- BSD brightness mixes composition and slope; `brightness` heights are a picture; `topography` heights are relative,
  uncalibrated, and one-directional on this XL until Thermo looks at segments C and D.

### Tests and order

Fake XL: the fake's EDS gives Cu on its grid's bars and Fe or Ni on its particles (phase 4): each colour sits on those
cells and nowhere else; `dominant` picks it; the legend's ranges; the page carries both textures and the element names, and
stays one file. Then at the XL: O1 an overlay of stub j's crystals (2D), O2 its 3D page, O3 `topography` at one field,
O4 the re-render tool, O5 a 2x2 montage with grids.

1. The 2D overlay on `eds_grid` (O1). 2. The 3D page with element layers, brightness heights (O2). 3. Topography at one
field (O3). 4. `phnt overlay` and the MCP tool (O4). 5. Montage grids (O5).

### Decided with Nicola (2026-12-04)

Stub j first; Okabe-Ito; cells as blocks by default; the SED offered as the base (an `eds_grid` with `setup.detector
"Sed"` already takes its image with it).

**Step 1 written in 2026.12.04.20:** every `eds_grid` writes `<name>_overlay.png` (the elements blended),
`<name>_overlay_dominant.png`, one `<name>_overlay_<El>.png` each and `<name>_overlay.json`, with no `overlay` block
yet (study_format stays as it is: the choices come with the re-render command, step 4). The elements chosen by how
much their maps change across the field ((p98 - median) / p98), not by their summed counts: on the fake XL the summed
counts picked the tape's C, O and Si over the particles' Fe and Ni. The colours mixed by weight, the opacity from the
strongest (layered, the last element hid the first).

**Steps 2 and 3 written in 2026.12.04.22:** every `eds_grid` also writes `<name>_3d.html`: the grid's image draped
over heights, the same elements as layers (a checkbox each, an opacity slider; the maps packed into one RGBA texture,
an element a channel, coloured in the shader as overlay.compose colours them; blocks drawn with NEAREST). Heights from
the image's brightness, or with `eds_grid.relief: "topography"` from the BSD's EastWest and NorthSouth images taken at
the field after the grid (2 images more, in the estimate), a dead segment pair left out as for montages. Checked in
a browser (WebGL, SwiftShader) on the fake XL: the layers sit on the particles and the copper grid, and turn off.

**O2/O3 at the XL (2026.12.04.23):** O3 passes. O2: the colours mixed by weight came out olive and teal where W and O
overlap, not the legend's; the page now colours each cell in its strongest element's colour (as the 2D dominant
picture), with Mix colours and Smooth cells as buttons, and the mixed opacity as in 2D. Placement checked (within
1-2.5 µm).

**Step 4 written in 2026.12.05.1:** `phnt overlay <request>/<study>` and the MCP tool `overlay` (and the session's):
`overlay.again` reads the run's files and calls `overlay.write`, the same function the runner now uses; other
elements, colours, opacity, cells or heights; written as `<study>_r<N>_...`, the run's own files untouched. A
topography grid keeps its heights (`_heights.npy`); older runs get them from the slope PNGs. With it, the grid's
estimate learns its time per point (live\point_times.json, the median of the last five grids). O4 at the XL next;
then step 5 (montage grids).

**Step 5 written in 2026.12.05.4:** `montage.eds_grid: [nx, ny]` with an `eds` block: each tile's grid after its
image, covering the tile less the overlap (the grids meet; no point twice), at most the live view's frame in height
(a warning when square tiles leave a band). One set of elements from the sum of all points; the maps placed by the
stitched positions (`overlay.montage_index`), drawn on the mosaic and its 3D page (layers over the whole mosaic,
blocks). Not chosen: grids over the overlaps too (points twice, 30 % more time for a 2 x 2). Checked on the fake XL
(3 x 2 tiles of 10 x 10: each Cu cell on a bar, each Fe or Ni cell on its particle). O5 at the XL next. Later: `phnt
overlay` for a montage's grids; a measured time per point in the PC's estimate from the first grids since .1.

**O5 at the XL and 2026.12.05.5 (Nicola: "go ahead with all of them"):** O5 passes (W on the crystals across the four
tiles, the grids meeting at the seams, 1.02 s a point). From its findings: each element its own colour in every
picture, the person's own on top (Nicola: kept in a file the LLM can set through phnt: `element_colors.json` in the
runs folder, the `element_colors` tool, `phnt colors`); each point's total counts kept and a warning when many came back
nearly empty (blocked on the way to the detector), a montage's `_counts.png`; `phnt overlay` for a montage's grids,
with phnt's own TIFF reader (the planned fallback, needed for the montage's mosaic). Open: the stitch measured none of
O5's overlaps on the streaky tape (stage positions used): to look at with the stitching, not the grids.

**Planned, when needed: a TIFF reader of phnt's own** (Nicola, 2026-12-05). phnt installs no Pillow (numpy only); the
redraw starts from the grid's 1024 px PNG, the size its pictures and 3D page are drawn at anyway. If the redraw's
quality ever falls short, or a feature has to read full-size images from disk after a run (e.g. TIFFs taken in the
Phenom UI), `render.read_tiff`: the Phenom's uncompressed TIFFs (8/16-bit grey, strips; refuses compressed ones with
a message), about as long as `render.read_png`, used before the PNG in `overlay._base_image`. Not Pillow in the
installer: one more dependency on every PC for no visible gain (the same discussion).

## Architecture

```
Claude app -> phnt-mcp (Python 3.12) -> request folder + detached runner (`phnt run-request`)
                                          |
                                          v
                      adapter.py: fixed verbs, tiers, limits, read-back  <- the only module that imports PyPhenom
                          |                          |                          |
                   PyPhenom (the XL)      PyPhenom simulator (Windows)   fake.py (pure Python, any OS, CI)
operator panel (always-on-top window on the PC): STOP, Yes/No questions, who holds the instrument
```

- `config.py` settings (PHNT_*); `profile.py` machine profile (from discovery; limits set by a person only);
  `format.py` per-kind schemas that both validate and generate `study_format` (ls6t's deferred refactor 3, from day
  one); `plan.py` study -> adapter calls, estimates (`SemGetAcquisitionTimeEstimate` + stage + settle times);
  `adapter.py`; `fake.py`; `ppisim.py` (PPI simulator + injected images); `runner/` split from the start:
  `lifecycle.py` (request, lock, watchdog), `setup.py` (one instrument-setup path for studies and `instrument set`:
  ls6t refactor 1), `procedures/*.py` (one per kind), `analysis/` (images, focus, particles, stitching, EDS);
  `render.py` PNGs; `bench.py`; `api.py`, `cli.py`, `mcp_server.py`; `panel.py` (the operator window);
  `winsetup.py` + `installer/` (NSIS, as ls6t, but on the PC's Python 3.12 or a bundled 3.12 that finds the existing
  `PyPhenom.pyd`; the installer checks `import PyPhenom` and the version).
- Version: `YYYY.MM.DD.N`, set once in `phenom_translator/__init__.py`; CHANGELOG.md newest first;
  planning_log.md for the dated log (as ls6t).
- **Written so far (2026.11.23.1, phase 1)**: `config.py`, `store.py`, `profile.py`, `format.py`, `plan.py`
  (estimates only), `adapter.py` (tier 0, finding PyPhenom), `fake.py` (tier 0), `api.py`, `cli.py`,
  `mcp_server.py`; 65 tests (`tests/`: adapter incl. the static allow/forbid check of its PyPhenom names and
  `PhenomAdapter` on the PyPhenom stand-in `tests/ppi_stub`, profile, format, CLI, MCP over stdio).
  `PHNT_MODE=ppisim` is `PhenomAdapter(simulator=True)`; `ppisim.py` is needed only for image injection
  (`Phenom.Simulate`) in phase 2. Not yet: the runner and its lock, the operator panel, `connect`, the installer,
  test mode, `render.py`, `bench.py`.

### Adapter tiers (what PyPhenom calls phnt may make)

- **0, read**: modes, health, door, holder, stage position and stroke, ranges, current settings, SED and vacuum
  state, spectrometer status, properties, version, licenses (without the password), live image copies, overview,
  estimates. Always allowed.
- **1, imaging**: HFW, WD, autofocus / stigmation / contrast-brightness (each with its abort), detector and mix,
  gains, acquisitions (SEM, NavCam), spot mode for EDS, beam blank / unblank, spectra and EDS maps.
  kV, spot and emission preset, charge-reduction mode: in `setup`, within the profile's caps, read back.
  Inside a request that holds the instrument.
- **2, stage**: `MoveTo / MoveBy` (BacklashOnly) within the stroke, the holder map and the profile's
  `max_move_mm` from home; `SelectImagingDevice` (NavCam <-> SEM) after the operator's Yes the first time in a
  request.
- **3, operator only**, never in a study, each after the operator's Yes in the panel: `Load`, `UnloadSample`,
  `OpenDoor / CloseDoor`, `Activate` (Standby -> Operational, ~5 min), `Standby`. The exception, since 2026.12.07.1:
  `Activate` as the `wake` study, only as a request's first study, always asked (the chat or the panel), before the
  request reads anything.
- **Never**: calibration setters (`Set*Calibration*`, `SetVFWCalibrationRatio`), `SetSemSourceTilt`,
  `SemAutoSourceTilt` / `Application.AutoSourceTilt`, persistent stigmator, `PowerOff`, `Reboot`, `Hibernate`,
  `SetInstrumentMode`, users and passwords, `ActivateFeature`, licenses, `ConfirmBakeout`, `OverruleSafeStartupTime`,
  `ResetSpectrometer`, `SavePulseProcessorSettingsOnInstrument`, sample-holder registration and values, scan
  definitions and patterning (beam writing), `SemDegauss`, `CreateNewSourceStatistics`.

## Study kinds

A request is `{name: study}`; each study has a `kind`. All positions are offsets in µm (or mm) from the home spot
(where the operator left the stage, or where a `move` stayed); at the end the stage returns home.

| Kind | What it does |
|---|---|
| `image` | One SEM image at the current spot, or one per entry of `points` |
| `navcam` | A NavCam image, or the overview (no beam) |
| `select` | The sample under the SEM or the NavCam, left there (no image); any SEM or NavCam study switches by itself anyway (2026.12.07.1) |
| `wake` | Standby -> Operational (`Activate`), first study only, always asked; the rest runs once Operational (2026.12.07.1) |
| `move` | The stage to an offset, or onto a point picked in a snapshot or the overview; `stay` makes it home |
| `focus` | Autofocus (Phenom's), or a focus curve (`RoughFocus` with a criterion) with the best WD; the focus serves the rest of the request |
| `montage` | Tiles over an area with overlap, snake order, backlash-corrected moves, focus every N tiles or a focus map; stitched by phnt's own registration (phase correlation on the overlaps, then a global least-squares placement; the Stitch module only if Stitching is ever licensed) |
| `series` | Repeated images at one spot (time series: beam damage, drift, in-situ) |
| `calibration` | Pixel size and stage-to-image scale/rotation on a reference (grid); stage repeatability (BacklashOnly there and back); the NavCam -> SEM offset per holder (`FindInOverview`) |
| `particles` | Find particles in a BSD image with phnt's own segmentation (threshold, watershed, numpy/scipy): sizes, shapes, counts, positions in stage coordinates; optionally EDS on each when EDS exists |
| `eds_point` | Spectra at points (spot mode, placed from an image through `ToWorld`) or over the field; `.msa` written with `WriteMsaFile`; phnt's own background, peak fits and element identification using PyPhenom's free line energies (`LineEnergy`; a built-in table in `fake.py` off Windows); net intensities and ratios, no standardless quantification; with the Spectroscopy license some day: Thermo's identify and quantify |
| `eds_grid` | A coarse element map without the EdsMap license (`EdsLiveMap` is refused: "Missing license: EdsMap"): spot spectra on a grid with the clear-start-poll-get path (~0.2 s per point beyond the live time, moving the spot included: 32×32 points at 0.5 s live ≈ 12 min), per-element net-intensity maps |
| `eds_map` | *Only with EdsMap licensed.* An element map over the field (EdsLiveMap) |

Later: `ultrafocus` (focus stacking, height map) if it proves license-free; `roughness_3d` and `resolution` only if
licensed.

### EDS, three cases: **case 1 holds** (Q1b, 2026-11-23)

1. **Raw spectra work on the XL without the license** (this XL): `eds_point` with phnt's own analysis (line table,
   background, peak fits, identification, net intensities, ratios between points). Quantification stays out:
   standardless ZAF done badly is worse than none. Since 2026.12.07.6 (Nicola's request) the 3D page also offers an
   approximate weight % (sensitivities from first principles, no matrix correction), labelled so; the results'
   numbers stay net counts.
2. **Raw spectra are refused**: no EDS kinds; the Phenom's own EDS software stays the way to do EDS, and phnt can
   still drive the stage and imaging to the points an operator then analyses.
3. **Thermo adds Spectroscopy (and EdsMap)**: Thermo's identify, quantify and maps; ask for a quote for this XL's
   PPI license either way, to know the price of case 3.

### Options any study can use

| Key | What it does |
|---|---|
| `setup` | kV (or a preset name), spot preset or value, emission preset, charge reduction, detector and mix, WD; each read back |
| `acquire` | Size, frames, dwell, HDR, drift correction, interlace, HFW or pixel size; for EDS: time, live/acquisition, elements (or auto-identify) |
| `focus` | `auto`, `fine`, `curve`, `fixed_wd`; before the first point and every N points |
| `process` | Contrast normalisation, sharpness, particle segmentation, element lists for quantification |
| `expect` | Expected values (any result path) with tolerances, checked after the run |
| `images` | PNGs: images with scale bar, montages, focus curves, spectra with fits, element maps |
| `sample` | Name, notes (into the data bar label and sidecar), `sensitive` (lower kV and spot caps, charge reduction on) |

## What phnt checks

**Unreliable**: a setting clipped or not reached on read-back; the stage not within tolerance of its target; a
focus curve without an interior maximum or below the sharpness floor; saturated or empty images (HDR off);
charging (frame-to-frame shift, streaks; for EDS a Duane–Hunt limit well below the set kV); a door, mode, health or
vacuum change during the run; EDS with the detector not cold, dead time above the cap, too few counts, or WD outside
the acceptable EDX window; a stop before the end.

**Warnings**: WD outside the optimal EDX window; drift; low SNR; stale calibrations or NavCam offsets; a quantified
total far from 100 % before normalisation; elements found that were not asked for.

## Safety

- One request at a time holds the XL (`GetExclusiveAccess` with "phnt: <request>"; released on every path).
- The watchdog stops the request (abort acquisition, stop spectrum, blank the beam) on: the panel's STOP, a door or
  mode change, a health flag, the Phenom busy past a timeout, or the MCP client gone.
- Limits from the profile, set by a person: kV and spot caps (lower for `sensitive`), `max_move_mm` from home, the
  stroke and holder map, frames, dwell, EDS time, montage tiles, request minutes.
- The first beam-on of a request needs the operator's Yes (panel); so does every tier-3 command.
- The LLM can read the profile and remembered state, never change them (CLI only, as ls6t).

## What phnt remembers

Profile (`PHNT_HOME\profile.json`); NavCam -> SEM offsets per holder; scale/rotation and stage repeatability checks;
focus maps per holder position (short-lived); EDS detector history (temperature, resolution from fits); every
request under `PHNT_OUT\run_...` (studies, TIFFs with sidecars, `.msa`, maps, PNGs, results, PyPhenom's own log via
`Logging.LogToFile`).

## Testing

- `fake.py`: a pure-Python XL on any OS: a sample with particles of known size and composition on a substrate, a
  calibration grid, defocus vs WD, drift, charging, stage error with and without backlash correction, an operator who
  confirms or stops, and EDS spectra of known compositions (phnt's own simple model: `Spectroscopy.Simulate` is
  licensed too).
- The PPI simulator on the Windows PC (and Windows CI if PyPhenom can be installed there, which it probably cannot:
  then a manual `phnt bench --ppi` on the PC).
- Benchmarks with known answers: `image_basic`, `focus_curve`, `montage_stitch`, `backlash_revisit`,
  `particles_sizes`, `charging_detect`, `navcam_offset`, `operator_stop`, `door_open_stop`, `eds_point_lines`.
- TESTING.md with the maintainer at the XL (T0–Tn, questions Q1–Qn), `hardware_test` in test mode, as ls6t.

## Open questions for the instrument (seed of TESTING.md)

1. Q1 Which PPI features this license has. **Answered 2026-11-23: none** (all nine False).
   Q1b Does `AcquireSpectrum` work on the XL without the Spectroscopy feature? **Answered 2026-11-23: yes**
   (25743 counts in 1 s at 15 kV, while imaging). Still open for EDS: Q6 (spot mode and the units of the spot
   position), the spectrum's dimensions (offset, dispersion, bins), live vs acquisition time, dead time from
   `Spectrometer.GetStatus` (fast vs slow counts), and whether `EdsLiveMap` (licensed EdsMap) is refused.
   Q1c Which other non-instrument functions are license-free. **Answered 2026-11-23** on the XL (list above);
   `Application.UltraFocusAcquire` and `EdsLiveMap(phenom)` still to try.
2. Q2 **Answered** (2026-12-01, TESTING H2): `SetSemHighTension` takes the negative value, as `GetSemHighTension` reports it (10 kV set and read back; the reported range is −20500 … −4800 V). A kV change takes ~15–20 s on the XL.
3. Q3 **Answered** (2026-12-01, TESTING H4, corrected with H5): while phnt holds exclusive access the Phenom UI shows a panel "the Phenom is locked by your process" and none of its buttons act: the operator cannot intervene in the Phenom software during a request; phnt's STOP (chat, panel, `phnt stop`; H3: ~1–2 s) is the way, and the UI returns when phnt releases the access. Other clients keep reading meanwhile (the watchdog, the panel). **Design, phase 3**: long requests (montages, series) take exclusive access per study or per acquisition, not for the whole request, so the operator gets the UI back in between.
4. Q4 `Activate` from Standby: time to operational; ranges (HFW, spot) once operational.
5. Q5 Stage repeatability with BacklashOnly vs Auto (there-and-back, measured by image shift).
6. Q6 **Answered**: fractions of the field, +x right, +y down (above). Open: non-square fields (the live view),
   and `SpotPosition.Accuracy`'s meaning.
7. Q7 **Answered**: `EdsLiveMap(phenom)` raises "Missing license: EdsMap".
8. Q8 **Answered** (above). Open: the spot-size unit (A/√V per the docstring).
9. Q9 **Answered**: kelvin (234.7 K). Open: the "ready" threshold (record the temperature at every spectrum;
   flag a rise of more than a few K).
10. Q10 Do PPI acquisitions show in the Phenom UI's live view (operator visibility)?
11. Q11 Standby during long runs: does a request need `ResetStandbyTimer`?
12. Q12 What `GetSampleHolderMap(100)` returns for the manual-height holder (stub positions?).
13. Q13 Does `RequiresLogin` matter with a user logged in at the Phenom UI?
14. Q14 `Phenom.Simulate(acq)` on the simulator: which sizes, and does the next acquisition follow HFW and position?
15. Q15 `Application.ToWorld`: **answered** for the metadata (pixels -> stage m, row down = −Y). Open: does a
    `MoveTo` to a `ToWorld` point put that feature at the image centre (stage accuracy, rotation)?
16. Q16 Charge-reduction switching time and `isStable`; SED enabling time.
17. Q17 **Answered**: ~0.15–0.2 s per point on the asynchronous path, moving the spot 0.01–0.03 s.
18. Q18 **Answered**: gain right, axis ~12 eV low (above).
19. Q19 **Answered**: no call stops a spectrum early (above).
20. Q20 **Answered**: the spot preset has no measurable effect; not used.
21. Q21 **Answered**: `Spectrometer.ClearSpectrum()` before every start.
22. Q6b **Answered**: x and y are fractions of the field width.

EDS bring-up is complete for phnt's design (eds_tests.py, eds_tests2.py, eds_tests3.py and their folders go into
`docs/discovery/`). Left for TESTING.md at build time: the energy correction on a second known sample, spectra at
other kV and spot settings (count rate and dead time against spot size), and charging on an uncoated insulator.

Q22 **Answered** (2026-11-23): phnt reading `Spectrometer.GetStatus` every 0.5 s did not disturb the Phenom UI's
EDS: its spot spectrum ran and finished normally, no message in the UI. (One spectrum: watch for it in later runs.)

Q23 (2026-12-01): the Claude app runs on the Mac and starts `phnt-mcp` on the instrument PC over SSH (the PC is
Windows 10, where the app does not run). An SSH session has no desktop: the phase-2 operator panel (STOP, Yes/No,
prompts) cannot be a window on the instrument PC opened by that server. Options: a small panel process started in the
desktop session (logon task) that the server talks to through files in PHNT_HOME, as ls6t's bridge does; or STOP and
prompts in the chat itself plus a STOP file. To decide at the start of phase 2.

Q24 **Answered** (2026-12-01, TESTING H3): yes: a STOP ended a 20 s acquisition within about a second or two, and the watchdog thread kept reading meanwhile (PyPhenom releases the GIL while it acquires). `limits.image_s_max` stays as a bound. (Was: does `AbortAcquisition` (called by the watchdog thread on the runner's connection) end a
running `SemAcquireImage`, or does a STOP wait for the image? Does
PyPhenom release Python's GIL while it acquires (otherwise no other thread runs until it returns)? TESTING H3.
`limits.image_s_max` (120 s) bounds the wait until this is known.

Q25 **Answered** (2026-12-01, H1): yes, numpy reads PyPhenom's Image. (Was: `np.asarray(acquisition.image)`: does PyPhenom's Image give its pixels to numpy (the PNG preview,
later the analysis)? Otherwise read them another way (Save to a raw format and read back). TESTING H1.

## State log

The dated log of what was done, found at the instrument and decided: [planning_log.md](planning_log.md) (add new
entries at its end).

## To do next

1. ~~The repo: `docs/discovery/`, this file, README~~ (2026-11-23).
2. EDS is case 1. Optionally, a quote from Thermo for Spectroscopy + EdsMap (quantification and maps).
3. ~~Phase 1~~ (2026.11.23.1): read-only adapter, fake XL, profile, study format,
   validation, estimates, CLI, MCP server. **At the XL: TESTING.md T0–T6** (install into Python 3.12, status in Standby and live, status while the
   Phenom UI acquires, discover and import the profile, the PPI simulator, the Claude app).
4. **Phase 2a done** (written 2026.12.01.5; H0–H8 passed at the XL 2026-12-01). **Phase 2b done** (written 2026.12.01.19; J0-J7 passed at the XL with .25, 2026-12-01): move, points, focus (auto, fine, fixed_wd, curve), NavCam <-> SEM, the SED; TESTING J0–J7. Earlier: **Phase 2a written (2026.12.01.5)**: requests, the runner, the lock, the Yes (chat; the tkinter panel, which
   also shows the SEM's state live, as Nicola asked 2026-12-01), exclusive access, the watchdog, settings put back,
   `image` at the current spot and `navcam`; TESTING H0–H8 at the XL. Decided 2026-12-01: the Yes and STOP in the
   chat by default, the panel optional (Q23); 2a without any sample movement, 2b after it is tested.
   Phase 2 (the rest, 2b): the request lifecycle (request folders, the detached runner, `run_studies` / `study_status` / `cancel` /
   `jobs`, the instrument lock with `GetExclusiveAccess`), the operator panel (STOP, Yes/No) and the watchdog
   (events), `image`, `navcam`, `move`, `focus` on tiers 1–2; the fake XL's images (a sample with particles and a
   grid, defocus vs WD, drift, stage error with and without backlash); `ppisim.py`; `render.py`, `get_image`,
   `get_file`; first benchmarks; test mode (`hardware_test`) and TESTING.md phase 2.
4c. **Phase 2c, user mode for the facility** (decided 2026-12-01; design above): sessions paired with a code shown
   on the PC, a Claude Desktop extension as the bridge, the admin page for limits and permissions; after H7 and H8.
5. **Phase 3 written (2026.12.01.26)**: montage, series, calibration (grid, stage_repeatability), particles; TESTING K0-K5; navcam_offset in 2026.12.04.1 (phase 5 item 2). Phase 3: `montage`, `series`, `calibration`, `particles`.
6. **Phase 4 written (2026.12.02.5)**: `eds_point` (field or spots), `eds_grid` (maps from spot spectra), particles with EDS, calibration `eds_energy`; `eds.py` (phnt's line table, Bearden's, checked against PyPhenom's `LineEnergy` by L1; SNIP background; peaks; identification with the heavier-family rule and a residual search; non-negative least-squares net counts; calibration by least-squares line fits above 0.5 keV; .msa; plots). TESTING L0-L7. No quantification (case 1).
7. ~~Installer, `connect`, first release~~ (done during phases 2-4).
8. **Phase 5, automated survey of loaded samples** (planned 2026-12-02; design above): the holder map and
   `navcam_offset`, plans approved once, focus per stub, contact sheets, long runs, the plan's summary for a report.
   2026.12.04.1: `navcam_offset` (an affine fit of sockets picked on the overview) and a move to a point on the
   overview; the long runs' standby timer and health between studies; `resume`; a stub size per stub; the report's
   material (`report.md`, `report.html`); for user mode, a run cut short marked `interrupted` and the session's check
   that it reaches the Phenom. To confirm at the XL: TESTING M9-M11, U6's addition, U8.
9. **Phase 6, more than one instrument** (planned 2026-12-04 with Nicola; the Phenom Pure next, each instrument on
   its own PC). On each PC its own phnt: profile, holder maps, limits, calibrations, facility, runs, session server;
   nothing shared. The chat side:
   - SSH: one MCP entry per instrument, with distinct names (`phnt-xl`, `phnt-pure`): the app prefixes the tools
     with the entry's name, so two entries called `phnt` would collide.
   - User mode: one client entry per instrument (`phnt-client install --name phnt-pure`), each run with `--instance
     NAME`, its session and pins in `~/.phnt-client/NAME` (2026.12.04.11). The `.mcpb` stays one instrument (one
     extension); a second instrument uses the installed client. Not chosen: one client holding several sessions with
     an `instrument` argument on every tool (every tool changes; the app does not reliably refresh tool lists).
   - Naming, for safety: the profile's `instrument.name` (default: the model) in every question ("phnt request ...
     on the Phenom Pure: ..."), study_format's status, `instrument` status, the pairing's answer, the session's and
     panels' titles (2026.12.04.11). A Yes must never be given for one instrument's request shown as the other's.
   - Capabilities from each profile (EDS kinds already refused when `edx.enabled` is false): to check on the Pure by
     discovery: stage and holders (surveys?), kV, detectors (the BSD's segments, the topo mix), licenses, the
     PyPhenom and Phenom software versions.
   - Next, once Thermo sends the Pure's PPI license: phnt on the Pure's PC; `instrument discover` (read only); its
     profile reviewed (`instrument.name "Phenom Pure"`); a fake Pure next to the fake XL, for the tests; its own
     TESTING rows.
   - **Probed on both PCs** (2026-12-04, `tools/probe_pyphenom.py`, read only; the files in Nicola's
     `Desktop/PyPhenom/xl` and `pure`):
     - Both PCs: Windows 10 build 17763, Python 3.12.2 in `C:\Program Files\Python312`, PyPhenom 2.1.0
       **byte-identical** (sha256 `46e2a8cb…4519d`, 34,668,720 bytes; the API listings match line for line). The
       Pure's copy came from the XL; nothing was lost in the copy.
     - Licenses: the XL's store holds one, for its own instrument ID; the Pure's store is empty ("No license"). The
       nine PPI add-on features are off on both.
     - Each PC finds its own Phenom at 192.168.200.101 (a private link per PC): the XL is MVE082023-10818-L, **the
       Pure MVE093710-60515-S**, the ID Thermo's license for it must name.
     - **PyPhenom's simulator answers the same on both** (71 of 80 reads, same values): phnt can run on the Pure's
       PC now with `PHNT_MODE=ppisim` (installer, session, pairing, panel, a second client entry: M12 across two
       PCs), before the license. Not for imaging: the simulator is not a Pure (holder type 868, 5.3 kV, kV 2-25,
       BSD gain 0-26, SED reads allowed where the XL refuses them, WD 0-50 mm).
     - The XL read: `GetActivatedFeatures` ["XL 100 x 100 mm stage"] (on the Pure, once licensed, the same read says
       its stage: the profile's stroke and limits); `GetStandbyTimeout` 3600 s (readable: M10a can confirm the
       short timer and its restore); SED reads refused ("not allowed"); `GetStemSegmentSelection` not implemented.
     - M12 passes across the two PCs (2026-12-04): the Pure's PC on the simulator paired as `phnt-pure` next to the
       XL, each named in its answers.
     - To do with the license: the probe again on the Pure (its instrument part), then `instrument discover`.

## Future: EDS on charging samples (noted 2026-12-07, Nicola: a note now, no code yet)

From the ungrounded carbon films on glass (5 kV, high vacuum; E3 and the pilot run_20261207_180520_4eecd3):

- **Parked beam vs scanned field.** Spot spectra (the beam parked) charged the film at once: the count rate fell
  51 000 -> 9 000 cps within a spectrum, the continuum ended near 1.2-2.8 keV at 5 kV (the beam landing slower), the
  images white or streaked. A field-scanned spectrum (`eds_point` with no spots) over 700 µm at the same 5 kV and
  spot Map stayed usable (91 000 -> 86 000 cps, continuum past 3 keV, the image with detail): the charge spreads over
  the scanned area instead of building up under one point.
- **Pile-up decides the current, not charging alone.** At spot Map (~90 000 cps, 11.5 % dead time) O/C came out
  0.117 against 0.042 at spot Image (~3 100 cps) on the same film, N/C equal: C+C pile-up (0.554 keV) lands on O Ka
  (0.525 keV); the fit marked "unexplained" peaks near 0.55 and 0.8 keV (C+C, C+O). Light-element ratios need a low
  count rate.
- **What phnt could do** (to design): (1) when a sample charges (`charging` signs, or `sample.sensitive` /
  a new `sample.insulating`), suggest or default to field-scanned spectra over a wide field, with `eds.spots`
  replaced by small scanned sub-fields (`scan_center` / `scan_scale`, a raster around each spot instead of a parked
  beam) so spot-level positions keep working; (2) a pile-up check in `eds.analyse`: the sum peaks (2 x the strongest
  line, its sum with the next) fitted or at least flagged, and a warning when the input rate is high enough for them
  to touch a light element's line (C+C on O, O+O on Na...); (3) a suggested spot / current for a target count rate
  (from the first repeat's cps), for light-element work ~5-20 kcps; (4) record the stage frame of each field
  (`sem_stage`) so a charged area is not measured again by mistake; (5) TESTING rows on a known insulator (glass,
  a polymer) and a grounded reference.

## Next steps from the 7 Dec session (agreed with Nicola, 2026-12-07 evening; in this order, a commit each)

1. **Bugs** (done in 2026.12.07.9). (a) `eds_point` / `eds_grid` with `eds.at_um` as a request's first SEM study, sent under the NavCam,
   failed with "no start position yet": `_eds_go` moved before `_prepare` put the sample under the SEM. Select the SEM
   first. (b) The question does not name `eds.at_um` moves (it gave only "up to N mm from the start" from move and
   points studies): name each with its position in mm, as move studies are. (c) A focus curve whose best WD sits at
   either end of its sweep (S1 left place a: 6.1 mm, the lower end; the 100 µm image out of focus) came back with no
   word: warn, and say that the focus is not found.
2. **EDS on charging samples:** the section above (done in 2026.12.07.10: raster round spots, `sample.insulating`, the pile-up estimate, charged fields remembered; eds_grid and particles still park the beam).
3. **Light-element quantification** (done in 2026.12.07.11: (a) the absorption with `mac_table.json`, an approximate composition in every spectrum; (b) `calibration.target: light_elements`, Kapton or melamine; (c) the 0.93 keV peak is most likely Cu La, now hinted; whether the Cu is in the films or the chamber is for the XL). (a) phnt's approximate weight % (`eds.approx_composition`, 2026.12.07.6) has no
   matrix correction; for C, N, O in carbon at 5 kV absorption decides it (N Ka and O Ka just above carbon's K edge:
   mu/rho 24 000 and 12 000 cm2/g, against 2 600 for C Ka; the absorption factors f ~ 0.28 N, 0.47 O, 0.81 C). Add a
   Philibert-Duncumb-Heinrich absorption correction, iterated, with a small table of mass absorption coefficients for
   the common elements' lines (xraylib is not on the instrument PC; the table taken from it, its source said). This
   chat's report (the carbon films) used exactly that. (b) The detector efficiency (`eds.detector_eff`) is a rough
   form; one spectrum of a C-N-O reference (Kapton or melamine) at 5 kV would calibrate it: a calibration target
   `light_elements`. (c) A peak near 0.93 keV, "unexplained", in every spectrum of the films: find what it is (Cu L
   from the chamber, a sum peak) and fit or name it.
4. **Usage and navigation** (done in 2026.12.07.12: beam-on time from the watchdog's reads; a plain NavCam image fitted to the holder by its socket holes, 29 sockets, rms 0.27 mm on the 7 Dec image). (a) Beam-on time in the usage line and CSV (ls6t has the same open): the time the sample
   is under the SEM during a request (Nicola, 2026-12-07); phnt cannot blank the beam on the XL. (b) Move targets on
   a plain NavCam image (`move.image` refuses one now): the holder's sockets visible in it give the mapping (an affine
   fit; by hand on 2026-12-07, 31 sockets, rms 0.3 mm).
5. **At the XL** (done 2026-12-07 evening with .12 on the bare holder: TESTING E4, S1-S4; fixes in .13. Still to try (8 Dec: S1 (c) and S2 (b) passed; S3 (b)'s refusal passed, the calibration itself on Kapton coated ~5 nm Au/Pd or Pt; the unexplained-peak hint to offer main lines only: 1.03 keV was hinted Zn Lb); and the holder map's references from the measured holes). E4 (2026.12.07.8's start in the question, status under the NavCam: shown right in
   run_20261207_183943_8a974c's question), and TESTING rows for 1-4.

## Sample exchange from phnt (decided 2026-12-17, Nicola; built in 2026.12.17.1)

Why: used through a chat, the Phenom UI is needed only to unload and load the sample. Whoever swaps it is at the PC
anyway, so the rule that matters is who says Yes, not whether phnt may call `UnloadSample()` and `Load()`.

The decisions:
1. **Unload and load are their own requests**, never inside a study or a survey plan; `Unload()` stays forbidden.
   **The door too** (changed 2026-12-17, Nicola: the XL's door has a motor and opens only so, from the UI's button):
   `OpenDoor()` after unloading and `CloseDoor()` before loading, each its own step with the Yes in the session
   window ("hands clear of the door"), so an exchange needs no UI. **Per instrument**: the Phenom Pure's door is
   manual (Nicola, 2026-12-17), so there phnt calls neither: the person opens and closes it, and Load waits for the
   door to read `Closed`. Which kind a Phenom has comes from its profile (set once, checked by the probe on each).
2. **The Yes is given only in the session window at the PC**, by the person at the instrument: never from a chat,
   the SSH panel or a facility user's client, whoever asked. The window's own **Unload sample** and **Load sample**
   buttons (2026.12.17.2, on labt 2026.12.17.1's panel actions): `facility_session.Panel.actions()` from the window's
   own reads and a cached admin check (read every 5 min off the window's thread: actions() never waits), `act(id)` ->
   `api.exchange(id)`, which refuses for a user or a busy instrument by itself (labt hides the buttons while a
   request runs, but a chat's may start at the click). Besides, a chat asks (`sample_exchange`) or `phnt sample
   unload|load` at the PC, and the window's Yes runs it.
3. **Load checks first**: the door closed and a holder present; after, it waits through pumping and reports the holder
   type read and where the sample is (NavCam or SEM).
4. **Admins only** (Nicola, 2026-12-17): disabled for users on the admin page, enabled for admin accounts; no per-user
   override turns it on for a user.
5. **STOP** does not interrupt the Phenom's own sequence: phnt stops waiting and reports the state.
6. **Probe first** (TESTING X1, `docs/discovery/scripts/load_unload_probe.py`): how the two calls behave on the XL
   (blocking or not, errors, exclusive access, the modes and their times) before any phnt code. From the UI
   (2026-11-23): `Unloading` ~33 s while venting, `Loadpos` with the door open; after loading `SelectingNavCam` 3 s,
   `LiveNavCam`, `SelectingSem` more than 40 s while pumping.
   X1 run 1 (2026-12-17, from the NavCam): `UnloadSample()` 4.0 s and `Load()` 3.8 s, each blocking until about
   done, neither needing exclusive access; Load ends under the NavCam (SEM blanked). So a load request is: Load,
   then the device the person chose (the NavCam by default, the SEM after pumping like any `select`). The Phenom must
   be Operational: from Standby, wake first (the wake study) or refuse. 2026.12.17.3 (Nicola): an unload from Standby
   wakes it first itself (`activate`, as the wake study), after the same Yes, its question saying so; a load from
   Standby is still refused.
   X1b (from the SEM): `UnloadSample()` 32.9 s (blanking, then `Unloading`; the UI's ~33 s), `Load()` 3.1 s, both
   without exclusive access, Load again under the NavCam; the door read `Closed` throughout (not opened: its motor
   is the UI's button).
   X1c (from the SEM, with the door): `OpenDoor()` and `CloseDoor()` return at once (0.04 s); the door reads `Open`
   0.3 s after opening, `Closed` 4.7 s after closing (the motor). The holder reads `Absent` (type -1) while out and
   `Present` with its id when back. **On the XL, closing the door starts the load by itself** (`SelectingNavCam`
   0.2 s after `Closed`, `LiveNavCam` ~3.5 s later); `Load()` after that returns at once. None needs exclusive access.
   So, on the XL: **unload** = `UnloadSample()` (blocks: 31 s from the SEM, 4 s from the NavCam), then `OpenDoor()`,
   waiting for the door to read `Open`; **load** = check the holder reads `Present`, then `CloseDoor()` ("hands
   clear"), wait for `Closed`, then for `LiveNavCam` (the XL loads itself; `Load()` only if it stays at `Loadpos`),
   then the device the person chose. The holder's id says whether the same holder came back. The Pure: X1d.
7. **Built (2026.12.17.1):** `adapter.unload_sample/open_door/close_door/load_sample` (tier 3, the only places the four
   PyPhenom calls appear: tests/test_adapter.py checks it); `api.exchange` (MCP `sample_exchange`, `phnt sample`), an
   `exchange` request of its own, run by `Run.run_exchange` (the XL's sequence above; Load only if the sample stays at
   the loading position); `api.confirm` refuses its answer from anywhere but the session window; admins only by
   `facility.is_user()` (not a kind: no user row can allow it; a user's session does not list the tool); the profile's
   `instrument.door` (`profile.door_kind`); after a load the holder's stage and focus records are dropped. To try at
   the XL: TESTING X2.

## Plot pages and the view window (labt 2026.12.17.5; built in 2026.12.17.4)

labt's plotting features (labt 2026.12.17.2-.5, duettat's request for every translator) are optional for phnt;
Nicola took both (2026-12-17).

1. **A plot page per EDS spectrum.** Every spectrum written by `runner_eds._spectrum_out` (spots, field, the grid's
   and the map's sum, calibration, particles) gets `<tag>.html` from labt's `plotpage.write`: the series of
   `eds.plot_series` (counts, background, fit; keV; the channels the PNG draws) and `eds.plot_meta` (beam, counting,
   elements, the peaks named as on the PNG). The result names it as `plot_file`. The PNG stays: the panel, the
   overlays and get_image use it.
2. **get_file** (MCP, in USER_TOOLS): labt's `requests.read_output` over this account's request folders
   (`config.out_dir()`), the request's own folder only; on a facility PC the request's `user` must be this account.
   The instructions' "Plot pages" paragraph is the template's, worded for EDS spectra.
3. **phnt view** (labt's `viewer.main`): `viewer.collect()` reads the newest `.msa` among this account's 10 newest
   requests and draws its page's own series (the `.msa`'s counts without a page); its record in `config.out_dir()`,
   so one window per account. A spectrum cannot be read while it counts (Q19), so "live" only says an EDS request
   is counting. Start-menu shortcut in builds with Tk.

Not done: plot pages for other data (a line profile across an image, the focus curve): each would be a series of its
own when wanted.

## The Phenom Pure without PyPhenom: a UI route? (asked 2026-12-19, Nicola; probe written, testing on hold)

The Pure still waits for its PPI license (MVE093710-60515-S, "Phase 6" above). Nicola asked how hard it would be to
drive the Pure the way the research translators drive their software, through the instrument software's own UI.

- **What carries over.** phnt reaches the instrument only through `adapter.py`: `Adapter` has 68 verbs (reads, kV,
  spot, HFW, WD, stage moves, SEM and NavCam images, autofocus, contrast, EDS, the door), `PhenomAdapter` makes them
  PyPhenom calls. Studies, surveys, the runner, labt's facility layer, the MCP tools, the panels and the tests sit
  above it. A UI route is a second adapter, with the Pure's profile turning off what the UI cannot do.
- **The models.** ftirt drives OMNIC by OMNIC's own DDE scripting (its planning ranks: an SDK, then scripting, then UI
  Automation "only if 1 and 2 fail"); dsxt is the one driven by UI Automation, at the cost its notes record (a map of
  the controls per software version, the desktop session, slow reads).
- **What is hard for an SEM.** (1) Unknown: whether the Phenom UI exposes its controls to UI Automation at all; a
  touch UI that draws its own leaves one opaque window (then only screenshots: no). (2) Numbers: PyPhenom sets and
  reads back stage positions, kV, HFW; a touch UI has presets, sliders and click-to-navigate, and surveys, montages,
  holder maps and EDS spots rest on exact coordinates. (3) Data: images through the UI's own save and the file it
  writes, not an array with metadata. (4) No exclusive access: nothing keeps a hand at the PC off the controls during
  a request. (5) State and STOP read off the screen instead of PyPhenom's events. (6) A UI map to check at every
  Phenom software update.
- **Decided (2026-12-19):** write the read-only probe now, hold the testing. `tools/probe_phenom_ui.ps1` (Windows
  PowerShell 5.1 and .NET's UIAutomationClient: nothing to install): every top-level window; the Phenom UI's process
  (path, version, the UI libraries it loaded: Qt, WPF, WinForms, a browser engine); each element of its windows (type,
  name, id, class, framework, enabled, position, patterns, the value of Value / RangeValue / Toggle / SelectionItem /
  ExpandCollapse); a JSON, an outline and a first verdict (readable, partly readable, opaque). Read only: it never
  invokes, sets, focuses or clicks, nor touches PyPhenom. Not yet parsed by PowerShell (none here): its first run is
  also its syntax check.
- **When the testing resumes:** at the Pure's PC or in Remote Desktop to it (not over SSH: no desktop), the Phenom UI
  open, `-Tag start`, `-Tag sem_live` (settings shown), `-Tag navcam`, and `-Raw` once if the control view shows
  little. Readable (named fields for kV, spot, HFW, stage, buttons, a status text): sketch a reduced UI adapter
  (images where the stage is, presets, autofocus, NavCam, save, door) and weigh it against the license's arrival, which
  would replace it. Opaque: the Pure waits for the license; meanwhile phnt runs on its PC on PyPhenom's simulator (M12).

**First probe at the Pure (2026-12-20, Nicola; data only, the plan unchanged: license or new system still open).**
phnt 2026.12.20.2 on the Pure's PC (BRKRSPC-SEM2, Windows 10 1809); `probe_phenom_ui.ps1` ran without a parse error
(its first syntax check) in four states: start, NavCam, SEM live, SEM live `-Raw`. The outlines are in Nicola's
`phenom_xl/Probe_pure`.

- **The UI:** Phenom User Interface 1.10.6-rel [52b3d18], a Qt 5 Qt Quick (QML) app (Quick Controls 2, Material
  style, Qt 3D; OpenGL/Direct3D). **Readable:** 52 elements at the start screen, 81 in NavCam, 96 in SEM live (raw view
  94: the control view hides nothing), all framework Qt, read in under a second.
- **Read, in SEM live (the databar):** magnification (`560` ×), field width (`1240` µm), WD (`7.116` mm), the sample's
  label, as Edit fields; HV (`10 kV`), beam intensity (`Point`), detector (`BSD 45°`), vacuum (`7.7 Pa`), date and
  time, as texts. In NavCam the databar has magnification, FW (mm) and WD.
- **The settings panel, by stable Qt ids:** `highTensionButton(-5300)` / `(-10000)` (5 and 10 kV: the Pure's two
  presets), `spotSizeButton(Image|Point)`, `detectorModeButton(All|Topo)` (BSD Full / Topo; `Sed` and `Mix` are plain
  buttons, not toggles: likely not on this Pure), live averaging and scan size (720×405 to 1920×1080),
  `averagingButton(Live|Medium|High|Best)` and `acquireSizeButton(960×540 … 7680×4320)` for acquisition; each a
  CheckBox with its on/off state (Toggle). "Time estimate", "Remaining time" as texts.
- **Buttons, unnamed but by class:** `AcquireButton`, `SemFocusButton` / `NavCamFocusButton`,
  `SemContrastBrightnessButton` / `NavCamContrastBrightnessButton`, `SemMagnifyButton`, `MoveToSemButton` (NavCam),
  `SemEjectButton` / `EjectButton`, `SettingsButton`, `OpenFilterMenuButton`, three `ProbarButton`s; all with Invoke
  (a press without the mouse). The class names end in `_QMLTYPE_<n>`, which may change between UI versions: match on
  the name before it.
- **Writable in principle (not tried: no write was made):** the databar's Edits report `IsReadOnly` false (Value
  pattern); the sliders (magnification, focus, contrast, brightness, rotation) report RangeValue with min = max = 0
  and a value in 0..1: Qt's range is not filled in, so setting them is doubtful.
- **Not there:** the stage's position and any way to move it (no X/Y field, no arrows: navigation is clicks on the
  NavCam and SEM images, which UI Automation does not see); the images themselves (acquired through `AcquireButton`
  to the UI's own gallery, then a file to find); the door; a status for "busy" beyond the BusyIndicators; any lock
  against a hand at the PC.
- **The Pure itself (Nicola, 2026-12-20):** a single-sample mount, not the XL's large stage with a holder of many
  stubs; and its door is opened and closed by hand (as the profile's `door: manual` already says). So the XL's holder
  maps, surveys across stubs and returns to a socket do not apply to the Pure at all, and its exchange is the person's
  (the UI's Eject, the door by hand; how the Pure loads once its door closes was measured only on the XL). Moving to
  another part of the sample is, as far as Nicola knows, by beam shift only (to be confirmed; it is not: the arrow
  keys move a motorized stage, below). The probe found no
  shift control in the UI's tree. The image cannot be dragged (Nicola): a held left button draws a box and zooms
  into it on release. The UI's own shortcut list (below) moves the field from the keyboard instead. PyPhenom has the
  shift (`SetSemImageShift`, phnt's `set_image_shift`, its range read by `GetSemImageShiftRange`), as on the XL,
  where it places only the last few µm.
- **What this would allow, if pursued:** a reduced adapter over the UI: the state (mode by which buttons exist, kV,
  intensity, detector, mag/FW/WD, vacuum), the presets (kV, intensity, detector, averaging, scan size), focus and
  contrast/brightness by their buttons, an acquisition at the current position, NavCam → SEM, unload. **Not:** stage
  moves. On a single mount that costs less than on the XL (no stubs to go between), but still: no montages, no several
  areas of one sample and nothing that needs a known position. The Pure has no EDS (Nicola), so none of phnt's EDS
  studies apply. Next tests, when wanted: a
  write (an Edit's SetValue for magnification, a preset's Toggle) watched on screen, and where `AcquireButton` saves
  (folder, TIFF metadata).

**Watch run (2026-12-20 15:24, 180 s; `-Watch`, phnt's probe after the `$logs`/`-Logs` fix).** Record
`ui_BRKRSPC-SEM2_20261220_152433_clicks_watch.txt`. No notes were recorded: a note needs the console's focus, and keys
typed while the Phenom UI has it go to the UI (where the arrows move the field, below). What the tree shows, in order:

- 15:24:38 SEM live, 560 ×, FW 1240 µm, WD 7.070 mm; until 15:24:50 only the vacuum changes (2.0 → 1.7 Pa). A click
  made in that time left no trace in the tree.
- 15:24:50 560 → 1550 ×, FW 1240 → 450 µm, WD unchanged: a box zoom (Nicola's held left button). The watch sees the
  databar change within one read (0.5 s).
- 15:24:55 to 15:25:16 "Moving to NavCam" with a countdown from 0:17 (a text `<h2>Moving to NavCam</h2><br><h3>0:17</h3>`),
  then NavCam: 58 ×, FW 12 mm, WD 6.755 mm. The trip between NavCam and SEM is a mechanical move of the sample, about
  20 s each way.
- 15:26:03 to 15:26:10 the Settings window (Phenom, Plugins, Customize, Status, System, Help, Credits; Disconnect,
  Standby, SysInfo, the UI and Phenom versions and ids). Its **shortcut list**: Toggle center cross Ctrl+X; Degauss
  Ctrl+D; Open operational settings O/T; Open sidepanel S; Focus SEM right mouse drag; Zoom to rectangle (in
  Magnification mode) left mouse drag; Live ruler Ctrl + left mouse drag; next/previous app Ctrl+Tab /
  Ctrl+Shift+Tab, app n Alt+n; **Move 50 % left/right/up/down: the arrow keys; Move 10 %: Ctrl + arrow; Double
  magnification: +/=**.
- 15:26:13 to 15:26:43 "Moving to SEM" (0:19), "Preparing for imaging" (10 s), then SEM live and "Performing Auto
  Focus" (about 4 s; WD 6.755 → 8.555 → 7.092 mm). 910 × during the autofocus, then 560 ×, FW 1240 µm: the value
  before the box zoom, not 1550 × (restored by the UI or set by hand: the record cannot tell). Vacuum 39 Pa after the move, down to 7 Pa within a
  minute, with a "Remaining time" countdown (from 1:43) in the settings panel beside it.
- 15:26:47 to 15:26:56 a transient text `0.407` (the brightness slider's value) and the tooltip "Auto Contrast
  Brightness": auto contrast/brightness, sliders moving by about 0.001.
- 15:27:24 Acquire: the live toolbar goes, `AcquireButtonPlaceholder` comes; 15:27:33 "Acquiring image" with a
  countdown (0:25 at 3840×2160, High), FW shown as `1` mm and WD empty while it runs. The record ends at 15:27:41,
  during the acquisition.
- Logs: none. No .log/.txt modified in the last two days under ProgramData or the account's AppData in folders
  matching Phenom|Thermo|FEI: the UI's log, if any, is elsewhere.
- The record's noise: each time the databar is rebuilt (every mode change, autofocus, auto C/B) every element after
  it is listed as removed and added, because the probe keyed an element by its index path. Fixed after this run
  (below).

**What this changes.** The field can be moved, and the magnification doubled, from the keyboard: the arrow keys
(50 %), Ctrl + arrows (10 %), `+`. A UI route could send those keys to the Phenom UI's window, no mouse. Keys need
the window's focus, so they take the desktop (as dsxt's do) and a hand at the PC would interfere. Still not known:
whether an arrow moves the beam (image shift, with a limited range) or the sample (the Pure moves it mechanically
between NavCam and SEM), and how far it goes. A position is still not read anywhere, so moves are relative and
uncounted: a few neighbouring fields of view, not a montage with known coordinates. Next test at the Pure: in SEM
live, several presses of Right, then of Left; if the view stops moving after a few presses it is the beam shift's
range, if it keeps going it is the sample. And `+` once. F9 after each action (below).

**The probe after this run (2026-12-20, Nicola: all of it).** (1) An element is keyed by its ancestry (type, class and
id of it and each element above it) and its order among like siblings, not by its index among all its children nor
by its name: a part rebuilt with the same content records nothing, a changed text or value is one `~` line. (2) A
read with more than `-Burst` (40) elements added or removed prints one line per part of the window
(`+12 -0 under Pane.Databar_QMLTYPE_395`) on screen; every line still goes to the record. (3) **F9 from any window**,
the Phenom UI included, writes a numbered `MARK n` (read with `GetAsyncKeyState`, every 50 ms, not taken from the
window); notes typed in the probe's own window as before. Still read only; first run at the Pure is again its syntax
check (no PowerShell here). Case-only name clashes: none (scanned).

**Arrow keys at the Pure (2026-12-20 15:48, Nicola; record `ui_BRKRSPC-SEM2_20261220_154844_arrows_watch.txt`).** The
new probe ran (syntax check passed) and recorded no noise: in two minutes of SEM live only the clock changed. Right
and Left, single presses: **the image moves** (Nicola, on screen), without clicking the image first. `+` and `=`
(with and without Shift): nothing, the magnification stayed at 560 ×. A click on the image: nothing in the tree. None
of these shows in the UI's elements (no position anywhere), so a move made by key would be sent blind and seen only
in the next image. Still open: whether repeated presses keep moving (the sample) or stop (the beam shift's range).

**Answered (Nicola, 15:57): the arrows move the sample.** Repeated presses keep going, well past the stub, out to the
edge of the NavCam image: the Pure has a motorized stage over the whole NavCam field, not beam shift only (this
corrects "moving is by beam shift only" above). The NavCam view shows where the SEM is with a blue cross (Nicola's
screenshot: the cross at the stub's right edge; the NavCam image a mosaic of tiles, black where none was taken). The
cross and the image are pixels, not UI elements: the position is still not readable through UI Automation.

What it changes for a UI route: moves are known in size though not read back. A press moves 50 % of the field
(Ctrl + arrow 10 %, by the UI's shortcut list), and the field width is in the databar, so a position can be counted
from the start (dead reckoning): an arrow press is a step of 0.5 × FW. That allows several areas of one sample and a
grid of neighbouring fields (a montage), with the stage's own step error unmeasured and no read-back to correct it.
Next, if pursued: measure a step (an image, Right ×4, Left ×4, the same image again; the offset between the two by
phase correlation is the error over 8 steps), and whether the step is 50 % of FW at every magnification.

**Step test (2026-12-20 16:02-16:05, Nicola; `Ni-post-flash16`-`19.tiff` in `phenom_xl/Probe_pure`).** An image,
Right ×4, Left ×4, the same image again; at 550 × (16, 17) and at 2600 × (18, 19); 3840×2160 BSD, 200 ns, 16
integrations. Offset between each pair by phase correlation (numpy, Hann window, image area above the databar; peak
well clear of the next: 0.44 vs 0.002 at 550 ×, 0.054 vs 0.003 at 2600 ×; the same within 0.1 px with a 1-2 px blur):

| Pair | FW | Travel (8 × 0.5 FW) | Offset after returning |
|---|---|---|---|
| 16 → 17 (550 ×, 329 nm/px) | 1264 µm | about 5 mm | -2.35, +1.10 px = **-0.77, +0.36 µm** |
| 18 → 19 (2600 ×, 69.7 nm/px) | 268 µm | about 1.1 mm | -8.8, +1.1 px = **-0.61, +0.08 µm** |

So a there-and-back of 8 key steps returns within about 0.6-0.8 µm, mostly along the axis travelled (backlash-like),
at both magnifications: 0.06 % of the field at 550 ×, 0.2 % at 2600 ×. Drift over the minute between the images is
in that number too. Small against a field, so neighbouring fields by key steps would overlap as planned; a montage
would still want its tiles registered by image (as phnt's do on the XL).

**And the TIFF has what the UI does not show.** The Pure's saved TIFF (`AcquireButton`, tag 34683, `FeiImage` XML)
holds `samplePosition` x, y (m), `pixelWidth`/`pixelHeight` (nm), `workingDistance`, `highVoltage`, spot,
detector, dwell, integrations, `beamShift`, contrast/brightness, time, the Pure's id (`MVE093710-60515-S`, "G6 Phenom
Pure2019"), its software 6.8.2 and **PPI 1.22.0_release** (PPI is installed; the license is what is missing). So
a UI route reads the position back, after each acquisition, from the file. Here `samplePosition` was the same in all
four images (-316.583, 361.809 µm) while the images moved by up to 0.8 µm: it is the position the stage was sent to
(or read to a coarser step), not the true one. `beamShift` was 0.005 × `samplePosition` in those four, but not in
20 and 21 below: not a fixed coupling, not understood. Next: an image, Right once, an image: the `samplePosition`
difference should be 0.5 FW if the metadata follows the keys.

**One step (2026-12-20 16:10, Nicola; `Ni-post-flash20`, `21`: 2600 ×, FW 267.6 µm, an image, Right once, an
image).** `samplePosition` x -401.031 → -267.252 µm, y unchanged (363.324): **+133.779 µm = 0.5000 FW exactly**. So
the metadata follows the keys, and each saved image carries the position it was sent to: a UI route has absolute
positions, read from its own files. The images (the right half of 20 against the left half of 21, phase correlation,
the same within 2 px with a 1-4 px blur; peak 0.029 against 0.007): the field moved by 0.5 FW to within about 10 px
(0.7 µm) in x, and by **52 px (3.6 µm) in y**, which the position does not show: the stage's x is turned about 1.6°
from the image's x (52 / 1910 px), or the step carries that much y error. On a montage that is 3.6 µm of shear per
step at this magnification, to be registered by image or corrected with a measured angle (an image, Right ×4, an
image: if the y offset is 4 × 52 px, it is the angle; a flawed test, below). `beamShift` changed too (x -1.031 →
-2.252 µm, y -1.676 both times).

**Four steps, and what the position is made of (2026-12-20 16:17, Nicola; `Ni-post-flash22`, `23`: 2600 ×, an
image, Right ×4, an image).** `samplePosition` x -337.068 → 198.046 µm: **+535.114 µm = 2.000 FW**, y unchanged. The
two fields are 2 FW apart and do not overlap, so their y offset cannot be measured from them (the test as proposed
could not work: 4 half-field steps leave no common area). What the eight images show instead, with `samplePosition`
minus `beamShift`:

| Image | samplePosition (µm) | beamShift (µm) | difference (µm) |
|---|---|---|---|
| 16-19 | -316.583, 361.809 | -1.583, 1.809 | -315.000, 360.000 |
| 20 | -401.031, 363.324 | -1.031, -1.676 | -400.000, 365.000 |
| 21 | -267.252, 363.324 | -2.252, -1.676 | -265.000, 365.000 |
| 22 | -337.068, 374.246 | -72.068, 9.246 | -265.000, 365.000 |
| 23 | 198.046, 374.246 | -1.954, -0.754 | 200.000, 375.000 |

**The difference is always on a 5 µm grid: the stage is placed in 5 µm steps and the beam shift supplies the rest**
(here up to 72 µm). Between 21 and 22 the stage did not move (-265, 365) and the field moved 70 µm by beam shift
alone: **a single click on the image** (Nicola) moves the field by beam shift only, here 70 µm in x and 11 µm in y
(about a quarter of the field: the click re-centres on the point clicked, as it looks); the next key steps moved the
stage and brought the shift back to a few µm. A click is a mouse event at a place on the image, which a UI route
could only send blind (SendInput at screen coordinates of the live view), not through UI Automation. So the Pure
has both, as PyPhenom's `SetSemImageShift` suggested, and its metadata separates
them. The 0.6-0.8 µm return error of 16 → 17 and 18 → 19 is then the stage's repeatability on its own grid (beam
shift unchanged), and the 3.6 µm y offset of 20 → 21 came with the stage's x moving 135 µm and the beam shift's y
unchanged: mechanical, the stage's x turned about 1.5° from the image's x if it is an angle.

**An angle, not a step error (2026-12-20 16:26, Nicola; `Ni-post-flash25`, `26`: 550 ×, FW 1264 µm, an image, Right
once, an image).** Ctrl+Right was left out: over RDP from a Mac, macOS keeps Ctrl+arrows for its Spaces. Instead
one plain step at a second magnification: an angle gives the same y offset in pixels at both, a fixed step error
the same in µm. Position +632.146 µm = 0.5000 FW in x (stage 200 → 830 µm, beam shift -1.954 → 0.192 µm). The
images, matched where they overlap after the expected 1920 px (phase correlation, peak 0.17 against 0.004, the same
within 0.2 px with a 1-4 px blur):

| Step | FW | x beyond the expected 1920 px | y offset |
|---|---|---|---|
| 20 → 21, 2600 × | 268 µm | +10 px = 0.7 µm (0.5 % of the step) | **+52 px** = 3.6 µm |
| 25 → 26, 550 × | 1264 µm | +19 px = 6.4 µm (1.0 % of the step) | **+50 px** = 16.5 µm |

The y offset is the same in pixels (52 and 50 over a 1920 px step) and five times larger in µm: **the stage's x is
turned 1.5° from the image's x** (1.55° and 1.51°). Fixed and measurable once, so a UI route could correct it: plan
moves in the stage's frame, or turn the scan by 1.5° (the Rotation slider, untested), or register tiles by image as
phnt's montages do. The x step lands within 0.5-1 % of 0.5 FW in the image (0.7-6 µm), the stage's own step error
or a slightly different scale; a montage with registration absorbs both.

**Write probe at the Pure (2026-12-21, Nicola; `tools/probe_phenom_ui_write.ps1`, separate from the strictly read-only
`probe_phenom_ui.ps1`).** Two interactive, operator-confirmed runs on `BRKRSPC-SEM2` (`PhenomUserInterface 1.10.6-rel`,
2560×1440): run 1 (`write_BRKRSPC-SEM2_20261221_093927`, W0–W4) and run 2 (`write_BRKRSPC-SEM2_20261221_095452_w5`, W5),
plus read-only snapshots of Standby (`ui_BRKRSPC-SEM2_20261221_100100_standby`) and Loadpos/ejected
(`ui_BRKRSPC-SEM2_20261221_100232_loadpos`). Every control path needed for a UI adapter is now proven:

- **Databar FW & Magnification (W1):** `ValuePattern.SetValue` alone updates only the text box (`844 → 928`, `830 → 747`)
  without committing; focusing `PhenomUserInterface` + `SetFocus` on the `Edit` + Win32 `SendInput(Enter)` commits it
  to the microscope (`FW 844 → 928 µm` updated `Mag 830 → 750 ×`; `Mag 830 → 747` snapped to `750 ×` and `FW 936 µm`),
  and restores cleanly (`830 ×`, `844/842 µm`).
- **Qt 5 QML quirk on UIA `Toggle()` / `Invoke()` (W2, W3, W5a):** UIA `InvokePattern.Invoke()` on toolbar buttons
  (`SemContrastBrightnessButton`, `SemFocusButton`, `AcquireButton`) returns OK but does nothing (Qt Quick `MouseArea`
  buttons). Similarly, background UIA `Toggle()` or `Invoke()` on offscreen `OperationalSettings` `CheckBox` presets
  flips the QML checkbox state without calling the microscope backend (`Det.` stayed `BSD Full`). **Rule:** UIA is for
  reading state and finding live bounding rectangles; every write uses real Win32 input (`SendInput` keys/clicks or
  `SetValue` + `Enter`), with zero hardcoded pixel coordinates.
- **Settings presets by open-drawer `'O'` + UIA-rect mouse click (W5b):** `SetForegroundWindow` + `Esc` (clears edit
  focus) + `'O'` opens `OperationalSettings` cleanly (`offscreen=False`); clicking `detectorModeButton(Topo)` at its live
  UIA `rect` center `(1259, 229)` switched the databar `BSD Full → BSD 45°` and clicking `detectorModeButton(All)`
  restored `BSD Full`. Clicking `averagingButton(Live)` updated `Time estimate: 0:26 → 0:01` and clicking
  `averagingButton(High)` restored `0:26`. Pressing `'O'` closes the drawer (`offscreen=True`). Every click verified
  `WindowFromPoint` PID == `PhenomUserInterface` and saved/restored the user's cursor.
- **Action buttons, completion signals, gallery TIFF and STOP/Abort (W5c–W5f):**
  - `SemContrastBrightnessButton` click: transient slider text (`0.401`, ~1 s), contrast & brightness sliders update
    (`0.60251 → 0.60244`, `0.40150 → 0.40134`).
  - `SemFocusButton` click: `"Performing Auto Focus"`, `PhenomBusyIndicator`, and a visible `Cancel` button appear (~3.6 s);
    WD updated `7.129 → 7.122 mm`.
  - `AcquireButton` click: `AcquireButton` disappears, `TimedProgressIndicator` (`"Acquiring image"`, countdown `0:25 → 0:00`)
    and a visible `Button 'Cancel'` (`Pane.TimedProgressIndicator`, `rect=[1306, 839, 74, 48]`) appear; after `27.9 s`
    `AcquireButton` returns and `C:\Users\ferralis\Pictures\Ni-post-flash27.tiff` (`6.05 MB`, `stable=True`,
    `FeiImage=True`) is found in <1 s.
  - **Abort (W5f):** clicking the visible `Cancel` button mid-acquisition aborts cleanly with no partial/extra TIFF written
    (`27` stayed the last file).
  - **Polling cost during acquire:** a full ~93-node UIA tree walk slows to ~5–7 s while `PhenomUserInterface` is acquiring;
    the real UI bridge must poll with targeted `FindFirst` lookups (`TimedProgressIndicator` / `AcquireButton` / `Cancel`)
    and cache live state in `heartbeat.json` so polling and STOP stay sub-second.
- **Local Win32 `SendInput` `Ctrl+Arrow` (W4):** `SetForegroundWindow` + 40-byte x64 `INPUT` `SendCtrlKey` (`VK_RIGHT` /
  `VK_LEFT`, `win32_err=0`) moved ~10 % FW and returned (bypassing macOS RDP's `Ctrl+Arrow` capture). Note: W4/W5 ran in
  an elevated PowerShell window; non-elevated `SendInput` vs `PhenomUserInterface` (normal user process) to be confirmed
  in Stage U1 testing.
- **Standby vs Loadpos vs Start (read-only snapshots, 2026-12-21):** all three produce the exact same 52-element UIA tree
  (`LiveToolbar` has only `EjectButton` and `SettingsButton`, both `enabled=True, offscreen=False`; no `Databar`, no
  `AcquireButton`, no `MoveToSemButton`). The UI adapter therefore has four unambiguous states: `LiveSem` (ready),
  `Busy/Transitioning`, `LiveNavCam`, and `StandbyOrUnloaded` (`can_image=False`, never clicking `EjectButton`). Also
  confirmed: `detectorModeButton(Sed)` and `(Mix)` are plain non-toggle `Button`s (this Pure is BSD-only: `All` and
  `Topo`).

**Architecture decision (2026-12-21, Nicola):** keep **one single `phnt` repository** supporting both instruments without
forking or duplicating analysis/MCP/facility code:

- **XL** keeps `PHNT_MODE=phenom` (`PhenomAdapter` over PyPhenom, completely untouched).
- **Pure** adds `PHNT_MODE=ui` (`UiAdapter` talking to a desktop-session `lab_translator.bridge` process that drives
  `PhenomUserInterface` via `comtypes` UIA reads + Win32 `SendInput` writes, plus `tifffile` / `FeiImage` XML ingestion).
  If a PPI license is later purchased for the Pure, switching it to PyPhenom is just `PHNT_MODE=phenom`.
- **Profile capabilities (`profile.json`):** `format.py` and `study_format()` gate unsupported capabilities per instrument
  (`eds`, `stage_moves`, `navcam_overview`, `charge_reduction`, `sed`, `continuous_kv_spot`) so the Pure advertises only
  the presets and study kinds it actually supports, with clear refusals otherwise.
- **Two stages:** **Stage U1** (no stage movement: status/reads, presets, FW/Mag, autofocus, auto C/B, `image` at current
  position, `focus`, `series`, `particles`, `calibration: grid`, `select` NavCam↔SEM, `Cancel`/STOP, `FeiImage` TIFF
  reading, full mock UI tests) first; **Stage U2** (arrow / `Ctrl+Arrow` dead-reckoning + `FeiImage` `samplePosition`
  readback + 1.5° stage-rotation compensation for `move`, `image.points`, and `montage`) after U1 is verified at the Pure.

## Moving onto labt (ADOPTING_LABT.md v2026.12.09.2; started 2026-12-09)

Nicola, 2026-12-09: follow the white paper's steps in order from step 0; leave labt alone and send what labt needs
back to its chat. The pin: labt **2026.12.09.16** (the white paper v2; dsxt 2026.12.09.21 pins .15). Baseline at
2026.12.09.6: 599 passed, 1 skipped.

### Step 0: the inventory (2026-12-09, phnt 2026.12.09.6)

**The modules labt replaces** (lines): `facility.py` 756, `sessions.py` 722, `sessionui.py` 214, `netpanel.py` 361,
`adminpanel.py` 450, `http_util.py` 116, `lifecycle.py` 53, `client.py` 472, `mcpb/server/index.js`, the client's
installers (`installer/phnt-client.nsi`, `install-phnt-client.sh`, `build_mcpb.py`, `build_client_exe.py`).
`connect.py` (the admin's own SSH entry) stays.

**Calls into them from the rest of phnt:**

| Module | Calls |
|---|---|
| `api.py` | `facility.for_request` 3x (study_format, validate, run_studies; survey start), `status`, `ASK` 2x, `user_errors` 2x, `is_user` 2x, `norm` 4x, `current_user` 4x, `policy_for_request` 2x; `sessions.ACTIVE` 2x (run_studies, survey start) |
| `runner.py` | `facility.apply_limits`, `facility.record_usage(facility.request_usage(...))`, `lifecycle.exit_requested`, `sessions.ended_info` |
| `runner_lock.py` | `facility.record_usage(facility.request_usage(..., "interrupted"))`, the lock's `user` |
| `survey.py` | `facility.norm`, `current_user` |
| `profile.py` | `facility.is_user`, `ASK` |
| `winsetup.py` | `facility.init`, `load_policy`, `save_policy`, `norm`, `current_user`, `acl_plan`, `apply_acls` |
| `cli.py` | `netpanel.access` (panel-code), `facility.init` (admin init), `adminpanel.main`/`feed`, `sessions.run_console`, `sessionui.main` |
| `mcp_server.py` | `netpanel.access` (panel_access), `lifecycle.watch_exit` |
| `panel.py` | `sessions.session_path`, `lifecycle.watch_exit` 2x |
| `webpanel.py` | `http_util.local_ok`, `send`, `read_json`, `post_ok`; `netpanel.make_server`, `firewall_command`, `PORT`, `clear_status`; `lifecycle.watch_exit` |
| `config.py` | the facility folder and `facility.json` (stays: labt's `facility_dir` callable) |

**The 19 session wrappers** (`sessions._t_*`) against the MCP tools (step 4's audit):

| Wrapper | Differs from the MCP tool | Where it goes |
|---|---|---|
| `pair` | labt's own | labt |
| `study_format`, `validate_studies`, `run_studies(studies, survey)`, `holder_map`, `survey_format`, `validate_survey`, `start_survey`, `survey_status`, `end_survey`, `jobs`, `overlay`, `element_colors` | the same api call | go |
| `study_status(request="", wait_s)` | wait capped at 40 s (`TOOL_WAIT_S`); the MCP tool lets 50 | the cap into api for a session (or the tool) |
| `confirm`, `cancel` | `by="chat (session)"` (the MCP tool: "chat") | `by` from `sessions.active()` |
| `instrument()` | status only; the MCP tool takes `action` (discover refused to users in api already) | goes |
| `get_image` | `{"_image", "text"}`; the MCP tool returns [Image, where] | goes (labt passes the MCP content through) |
| `panel_access` | phnt's `netpanel.access()` | `lab_translator.netpanel.access(FAC.live_dir(), code_file)` |

Requests are in each account's own output folder (`PHNT_OUT`, `C:\Users\<account>\phnt_runs`): "this account's own"
holds without the wrappers.

**Tests:** labt's machinery (go in step 12): `test_netpanel.py` (8), `test_client_install.py` (9), `test_mcpb.py`
(9), `test_lifecycle.py` (5, labt's part), most of `test_session.py` (15); phnt's use of it (kept, rewritten):
`test_facility.py` (14), `test_session.py`'s window and tools parts, `test_webpanel.py` (9, on `labt.web`),
`test_panel_window.py` (2), `test_machine_install.py` (3), `test_install.py` (8).

### Steps 1-3 (2026.12.09.7-.8)

Step 1 in .7 (pinned .16). Steps 2-3 in .8, pinned .17: `facility.py` is the Instrument, `FAC` and a facade with every name the rest of phnt and the tests used. To send labt's chat (section 6 of the white paper): `spot_max` lowers `spot_max_sensitive` as `kv_max` lowers `kv_max_sensitive`; phnt's title is 'the Phenom' (its refusals said so); its live names include `point_times.json`.

### Steps 4-7 and 9.1 (2026.12.09.9)

Step 4: the session is labt's `Session(FAC, ...)` with phnt's MCP server's tools (`MCPTools(mcp_server.server,
USER_TOOLS)`, loaded lazily); the wrappers' extras are in the tools themselves: `wait_cap` (40 s in a session),
`by` "chat (session)", `panel_access` through the session's own server. Step 5: the window is labt's sessionui with
`facility_session.Panel` (phnt's panel.Local behind labt's view/stop/answer); 5.7 holds (no other window). Step 6.1:
`phnt panel --web --network` is labt's netpanel with phnt's page (`webpanel.NetPanel`); the local `--web` server is
still phnt's (6.2 next, with http_util). Step 7: labt's admin page and feed. Step 9.1: `facility.ensure_cert` adopts
phnt's own cert.pem/key.pem (labt's `tls.adopt_self_made`) at `admin init` and at a session's start.

**For labt's chat** (found here; labt not changed):
1. `Session` calls `netpanel.make_server` without `code_file`, so `netpanel.access(status_dir, code_file)` (the SSH
   chat's `panel_access`) cannot mint a code that a session's server takes. phnt works round it in-process
   (`s.server.codes.new()`, the MCP tool runs inside the session). A `code_file` in the live folder for a session, or a
   `Session.panel_link()`, would let a tool outside the session's process do it.
2. The panel's `view()` is called with no query, so a page cannot say what it already has: phnt's page sent
   `?have=<key>` to skip resending the latest picture (a PNG, tens of kB, every second). `view(query)` or a
   `view(have=...)` would keep that.
3. From .8 (section 6.1): `spot_max` lowers `spot_max_sensitive` as `kv_max` lowers `kv_max_sensitive`; phnt's title is
   'the Phenom'; its live names include `point_times.json`. **Done in labt .18** (white paper version 4).

labt's chat (2026-12-09): 1 and 2 were real gaps; fixed in labt .19 (`live\\panel_codes.json`, `sessions.panel_link`)
and .20 (`view(query)`). phnt pins .20 from 2026.12.09.10 and uses both (its stopgaps dropped). Small, for labt's chat
when next writing: `sessions.panel_link(fac)` raises (TypeError in `live_dir`) on a PC with no facility folder instead
of answering ok False; phnt asks only when the facility folder is set. Fixed in labt .21 (not urgent: phnt stays
on .20 until it next has a reason to move; its check can then go).

### Steps 6.2, 8 and 9 (2026.12.09.10)

6.2: the local panel's server is `lab_translator.web` (`web.Handler`, `web.LocalServer`); http_util removed. 8:
`lifecycle.py` is dsxt's facade on `Lifecycle("phnt")` (Appendix A.3), with `watch_parents()` in the MCP server's
stdio mode. 9: `admin init` and a session's start adopt the old certificate (tested on a facility folder);
ADMIN_GUIDE says to run `admin init` again after the update and to check the fingerprint. At the PC: still to do.

### Step 10, first half (2026.12.09.11)

10.2: phnt's Node and Python clients pair with labt's session and call its tools (tests/test_mcpb.py, both forms,
against `sessions.Session(FAC)`), so they ship for one more release with the guides pointing at labt-client.
For labt's chat: labt's `client_tools/phnt.json` (labt .20) is the list from phnt's old session wrappers (their
shorter descriptions and schemas); the list from phnt's MCP server (white paper step 4.5's one-liner;
tests/test_20261209_11.py `labt_client_tools()`) replaces it. Its descriptions are cleaned (inspect.cleandoc):
Python 3.13 strips a docstring's indentation and 3.12 does not, so labt's `MCPTools.list()` gives different lists on
the two (worth doing in labt for every translator).

### Step 10.3 (2026.12.09.12)

phnt's client, its extension, its installers, their tests and CI jobs removed; labt .22 pinned (phnt's tool list
in labt as phnt's server makes it; descriptions cleaned by labt). The admin's own SSH entry (`connect.py`,
`connect.txt`) stays, as step 10.4 says.

### Steps 11 and 12 (2026.12.09.13)

12: labt's machinery left phnt's tests (test_facility: 4, test_phase1_cache_and_tail: 3); the translator's-use list of
12.2 is covered (test_facility, test_session, test_20261209_8's per-limit tests for 12.5); conftest's facility folder
a non-existent temporary one (12.3); the window driven whole under Xvfb (12.4, tests/test_session_window.py; CI's
Linux job). 11: TESTING F1-F8 (step 13's list), README's status row, ADMIN_GUIDE's admin page and firewall.

**Done when** (white paper section 9): facility.py is the Instrument and FAC (.8); sessions, sessionui, netpanel,
adminpanel, http_util, the client gone, lifecycle a facade (.9-.12); labt pinned and built from its tag (.7, now .22);
the suite passes with the facility tests and a session over HTTPS (.13); labt's client_tools/phnt.json is phnt's
(labt .22); the CHANGELOG names labt and what moved; the guides point at labt-client (.11). **Left: step 13 at the
XL** (TESTING F1-F8: `admin init` again, the fingerprint unchanged).

### Section 10: phnt's own client (2026.12.10.1, labt .26)

client_tools/phnt.json in phnt's repository (made from INSTRUMENT, its test), the `client` job calling labt's
reusable workflow at the pinned tag, `Instrument(repo=...)`, USER_GUIDE's two sources. Built here with labt .26's
builder: the extension lists pair, check_connection and the 18 tools. Also labt .24's body: each question numbered,
a click answers only the question it showed. **For labt's chat once 2026.12.10.1's release has its client files:**
phnt releases labt-client-phnt; labt can stop building it and delete its copy of phnt's tool list (10.1, item 8).

### Section 11: labt's request machinery (2026.12.10.4, labt 2026.12.10.7)

Adopted all five parts of 11.2's phnt row, phnt's names kept as layers (dsxt's way, 11.3): `api._spawn` ->
`procs.spawn_detached`; `winsetup` -> labt's helpers (phnt's "the MCP server loads" line kept for the CI);
`runner_lock.take_lock/release_lock/lock_holder` -> `InstrumentLock(lock_path())` (instrument.lock.lock live and in
init_skip); STOP -> `requests.cancel` (cancel.json) beside `write_stop`'s immediate file; the numbered question ->
`goahead` (question_id; the chat's confirm takes it). Kept phnt's own: `request.json` (its studies inside, `created`
as text, the run_/survey_ ids: RequestStore would change what every reader expects), `results.json`,
`partial_results.json`, `state.json` written by phnt's runner. At the XL: TESTING G1-G3.

