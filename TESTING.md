# Testing phnt at the Phenom XL

Tests on the instrument with the maintainer, phase by phase. Results go in the table at the end (date, version,
result, notes). The open questions (Q-numbers) are in [planning.md](planning.md); the bring-up answers so far are in
[docs/discovery](docs/discovery/README.md).

## Phase 1: read only (nothing moves, the beam is not touched)

**All of T1–T5 in one command** (from 2026.11.23.3), on the instrument PC in the repository folder:

```
python -m phenom_translator.cli report --watch 180 --out "$env:USERPROFILE\Desktop\phnt_report.txt"
```

During the 3 minutes, in the Phenom UI: take an image (T3), take an EDS spectrum (T3), then put the instrument in
Standby and wake it again (T1). The report lists each change with its time and any read that failed, in which mode.
Send `phnt_report.txt` (and `phnt_report.json` if asked). Changes are printed as they happen, with a line every
30 s when nothing changes. From 2026.11.23.5 the watch reads every 0.5 s (only what changes quickly; a full status
every 30 s), so a short acquisition is not missed between reads; leave about 10 s between the steps. (PowerShell ISE shows anything a program writes to stderr as a red NativeCommandError:
pip's warnings look like failures there; phnt writes nothing to stderr from 2026.11.23.4.)

**T0 Install.** On the instrument PC, in this repository: `py -3.12 -m pip install -e ".[mcp]"`.
Pass: `py -3.12 -m phenom_translator.cli --version` prints the version; `py -3.12 -m phenom_translator.cli status`
shows `"pyphenom": {"version": "2.1.0", "path": "C:\\Program Files\\Python312\\DLLs\\PyPhenom.pyd", ...}` and
`"PHNT_MODE": "phenom"`. Also in a venv made from that Python (`py -3.12 -m venv .venv`): `status` still finds
PyPhenom (`found_by` "import" or "folder"); if not, `set PHNT_PYPHENOM=C:\Program Files\Python312\DLLs` and note it.

**T1 Status, instrument in Standby.** `py -3.12 -m phenom_translator.cli instrument status` with the XL in Standby.
Pass: `ok` true, no `read_errors`; `summary.can_image` false; a warning names Standby; kV positive; holder
`XL Manual Height`; licenses all false.

**T2 Status, live SEM imaging.** The same while imaging a sample in the Phenom UI.
Pass: `summary.can_image` true, `eds_ready` true (detector ~234.7 K), `warnings` empty; kV, spot, WD and HFW as the
Phenom UI shows them; the viewing mode 960×540, 4 frames.

**T3 Status with the Phenom UI busy.** During an image acquisition, and during an EDS acquisition started in the
Phenom UI. Pass: no `read_errors`, or reads that fail say why (OM_CONTEXT, busy) without failing the whole status;
`spectrometer.acquiring` true during the EDS acquisition. (Answers: can phnt read while the UI works?)

**T4 Discover and profile.** `py -3.12 -m phenom_translator.cli instrument discover`, then read
`%USERPROFILE%\phnt\profile.proposed.json` with the maintainer: ranges, presets, EDX windows, licenses as the
discovery files show; limits as wanted (`limits.kv_max`, `spot_max`, `max_move_mm`, `eds_live_s_max`, …). Then
`py -3.12 -m phenom_translator.cli profile import %USERPROFILE%\phnt\profile.proposed.json --who NAME`.
Pass: `reviewed` true; `phnt format` shows the profile's values.

**T5 PyPhenom's simulator.** `set PHNT_MODE=ppisim` then `instrument status`. Pass: a status with `backend`
`ppisim`; note which reads the simulator refuses (licenses) for the record.

**T6 The MCP server in the Claude desktop app.** Add `phnt` to the app's configuration (README), restart it, ask
"what is the state of the Phenom?" and "validate a 32×18 EDS grid at 0.5 s per point". Pass: the app calls
`instrument` and `validate_studies` and reports `can_image`, the warnings and an estimate of about 7 minutes.
The Claude app does not run on the instrument PC (Windows 10): T6 is done from the Mac over SSH (README, "From another
computer, over SSH"). First, from the Mac's terminal, `ssh -x <user>@<instrument-pc> '"C:\Program Files\Python312\python.exe" -m
phenom_translator.cli instrument status'` must give the same status as at the PC (PyPhenom and its license work in an
SSH session); then the two questions in the app.

## Phase 2a: images and NavCam, no sample movement

From 2026.12.01.5, installed with its setup (I1), the Claude app on the Mac connected (T6). The sample under the
SEM in focus, in live imaging, unless a step says otherwise. Each step from the Mac's Claude app unless it says
`phnt` (the phnt PowerShell on the PC). Answers to Q2, Q3, Q10, Q24 go in planning.md.

**H0 The panel.** *Start > phnt > phnt panel* on the PC (over remote desktop). Pass: the window shows the SEM's
state as the Phenom UI does (modes, kV, spot, WD, field, vacuum, SED, stage, EDS) and follows a change made in the
Phenom UI (the field width) within a few seconds; no read errors. Note how it looks and what is missing.

**H0c The panel in boxes** (2026.12.04.2, as ls6t's status window). `phnt panel` on the PC, then `--ssh` and
`--web` from the Mac. Pass: the six boxes filled (Phenom, Instrument held by, Beam and detectors, Stage, Last checks,
Window), nothing cut off at the PC's display scaling (long values wrap); during a request, *Instrument held by* shows
the account, the study and the time against the estimate, the Request box asks with No / Yes (Yes counting down)
and STOP stops it; the latest image appears when the request saves one (over SSH within a few seconds, and not
sent again each second: the window stays responsive); Last checks shows the EDS calibration after an L1 and the
NavCam mapping after M9.
*2026-12-04 at the XL (2026.12.04.2):* boxes readable on the PC and the Mac (`--ssh`), the same on both; the first
request, sent while the Phenom went from the NavCam to the SEM, failed on GetSEMHFWRange (fixed in .3: it waits);
the second (09:22): Holder `WIN\ferralis, since 09:22`, the question with No / Yes, then done, 2 of 2, the latest
image (`wide.png`) shown, Holder back to nobody. The question's time stayed at "(0 s)" (fixed in .4). STOP (09:28,
four 2048 px images): stopped from the PC panel ("STOP (panel)"), `phnt jobs` stopped, the lock freed, the panel
running seen. **Pass** (the browser panel not tried).

**H0b The panel on the Mac.** As INSTALL.md, "The operator panel on another computer": `phnt panel --ssh
<user>@<pc>` on the Mac. Pass: the window shows the same as the panel on the PC, within a second or two; in H6, the
Yes/No and in H3 the STOP also work from this window.

**H1 The first image.** "Take a 1024×1024 image at the current spot, 2 frames, field as it is". Pass: the app
validates, runs, shows the question (the stage does not move); answer yes in the chat; `done` in a few seconds;
`get_image` shows the image; on the PC, `%USERPROFILE%\phnt_runs\run_...\` has the TIFF (it opens in the Phenom
software or ImageJ, with the Phenom's data bar or metadata), the PNG and the JSON (pixel size, kV, WD). If the
results say "no preview: the image's pixels were not readable", note the reason (numpy and PyPhenom's Image).

**H2 kV and spot, read back.** (PyPhenom's simulator starts Off, and phnt never switches an instrument on: on
the XL directly, 2026-12-01.) First on PyPhenom's simulator: `$env:PHNT_MODE="ppisim"; phnt run h2.json` with
`{"a": {"kind": "navcam", "navcam": {"overview": true}}, "b": {"kind": "image", "setup": {"kv": 10, "spot": 3.3}}}`
and `phnt request confirm <id> yes`: the kV read back 10 (the sign SetSemHighTension wants: Q2) even if the
simulator cannot image. Then on the XL: an image at 10 kV and spot "Image". Pass: the setup read back (10 kV,
3.3), the image taken, and after `done` the Phenom UI shows the kV and spot as before the request.

**H3 STOP.** A long image (2048×2048, 16 frames: about 20 s). After 3 s: "stop it" in the chat (cancel). Then again
with the panel's STOP, and with `phnt stop`. Note for each the seconds from STOP to `stopped` (Q24: does
AbortAcquisition end a running SemAcquireImage, or does the image finish first?), and that the settings came back.

**H4 Exclusive access.** While a request runs (a 20 s image), look at the Phenom UI: is phnt's message shown, can
the operator still act (Q3)? Does the panel keep reading (a second connection while the access is held)?

**H5 The watchdog.** A 20 s image; during it, select the NavCam in the Phenom UI. Pass: `stopped`, "the operating
mode changed" (or note what happened: the UI may refuse while phnt holds the access).

**H6 The Yes in the panel.** With the panel open: a request; the panel shows the question with Yes/No; answer No.
Pass: `not_confirmed`, nothing done. Again with Yes in the panel: `done`.

**H7 NavCam.** "The NavCam overview" (any time) and, with the sample under the NavCam (selected in the Phenom
UI), "a NavCam image". Pass: both saved and shown; with the sample under the SEM, the NavCam image says what to do.

**H8 The runner outlives the chat.** Start a 20 s image, answer yes, quit the Claude app at once. After a minute,
reopen it: `jobs` shows the request `done` (the runner was detached from the SSH session), or note that it ended.

## Phase 2b: stage moves, focus, NavCam <-> SEM, SED

A sample with features (a grid, particles, a scratched stub) under the SEM, in focus, at a spot with room around it.
The Yes names the moves and any switch. Each request must end with the stage where it started (or at a `stay`
move's position), the sample under the device it started under, and kV, spot, field width and WD as found.

**J0 A move and back.** "Move 500 µm right and take a 1024 image there; then one back at the start." Pass: the move's
`error_um` small (a few µm), the first image shows the field shifted by 500 µm (half the field at HFW 1 mm), the
stage back at the start afterwards (`instrument status` stage_mm as before).

**J1 Points.** "Images at (0,0), (200,0), (200,200) µm, HFW 300 µm." Pass: three images `_p01` to `_p03`, each with
its position in the JSON; neighbouring fields overlap as expected.

**J2 Autofocus.** In the Phenom UI, defocus by ~0.3 mm of WD. "Autofocus, then an image." Pass: the image is sharp;
the result's `wd_mm` near where the UI's own autofocus lands; afterwards the WD is put back (defocused again, as
found).

**J3 Focus curve.** The same defocus. "A focus curve over ±0.4 mm, 21 steps, HFW 50 µm." Pass: `wd_mm` within
~0.02 mm of J2's; the curve peaks inside the range; time per step noted (for the estimate).

**J4 STOP during a move (`Stop()`).** "Move 8 mm right" and STOP from the chat (or the panel) while it moves. Pass:
the stage stops within ~1 s of the STOP (PyPhenom's undocumented `Stop()`), then goes back to the start; or note that
the move finished first (then `Stop()` does not stop a move, and STOP waits for the move: noted for the limits).

**J5 NavCam -> SEM and back.** Select the NavCam in the UI. "An SEM image at the current spot." Pass: the Yes says the
sample is moved under the SEM and back; the image is taken; at the end the UI shows the NavCam again.

**J6 SED.** SED off in the UI (high vacuum). "An SED image." Pass: the SED is switched on, the image is an SED image,
and the SED is off again at the end. With charge reduction on (SED NotAllowed): the study fails with "not allowed".

**J7 Stage repeatability (BacklashOnly).** "Images at (0,0), (1000,0), (0,0), (1000,0), (0,0), HFW 100 µm." Pass:
the three images at (0,0) line up within a few µm (by eye, or `Processing.GetShift` later in phase 3): this is Q5.

## Phase 3: montage, series, calibration, particles

On metal (the holder, away from the holes) unless a row says otherwise; in focus under the SEM. Each request ends
with the stage at its start and the settings as found.

**K0 Montage.** "A 3 x 3 montage, HFW 300 µm, 15 % overlap." Pass: 9 tiles saved, one stitched mosaic (PNG and
TIFF) without visible seams or doubled features; `stitch.measured_pairs` equal to `all_pairs` (12) on a textured
area, `residual_px` below ~1. Note the time per tile.

**K1 Montage, bigger, with focus.** "2 x 1.5 mm, HFW 500 µm, autofocus every 4 tiles." Pass: the mosaic seamless;
the focus results along the way; the time against the estimate.

**K2 Series.** "10 images, one every 15 s, HFW 50 µm." Pass: the drift per image (µm) and `drift.um_per_min`
reported; between images the Phenom UI is usable (exclusive access let go during waits over 10 s) and locked again
for each image.

**K3 Calibration on a grid** (a TEM grid or a calibration grid of known pitch, under the SEM). "Grid calibration,
pitch <p> µm, a field with 5 or more periods across." Pass: `pixel_scale_error` within a few %, the grid's rotation,
`stage_x`/`stage_y` scale near 1 and their angles (how the stage axes sit in the image); written to
`calibration.json`. Then the same with twice the pitch: refused, "looks like <p> µm".

**K4 Stage repeatability.** "Stage repeatability, 5 repeats of 1000 µm, HFW 100 µm." Pass: `max_um` and `rms_um`
of the returns (J7 suggests well under 1 µm).

**K5 Particles** (a powder or particles on carbon tape). "Particles in a 400 µm field, at least 2 µm." Pass: a CSV
and the outlined PNG; the outlines on the particles; sizes plausible; `stage_mm` of a large particle: a 50 µm image
there (points from the start) shows it in the centre.

## Phase 4: EDS (raw spectra, peaks, elements, net counts; no quantification)

The C-Ni sample of 2026-11-23 (electroless Ni-P on carbon, with O, Al, Si, Cl) suits L0-L3; a metal of known lines
far apart (Cu with Al, or brass with Al) suits L1. At 15 kV, spot Map, WD 6.3 mm (the EDX window), under the SEM.

**L0 Field spectrum.** "An EDS spectrum over the field, 4 s live." Pass: the `.msa` opens (HyperSpy/exspy or the
Phenom's software); the PNG shows the spectrum with C, O, Ni (L and K) and P labelled; `dead_time` 5-9 %, counts
~24,000 per live second (Q18's); `axis.offset_seen_ev` about +-12 (the XL reads ~12 eV low); nothing in
`unidentified_kev` above 0.5 keV but what the Phenom's own EDS also shows (Al, Si, Cl were weak there).

**L1 Energy calibration.** "Calibration eds_energy on Cu and Al (or Ni, P), 3 x 10 s." Pass: `calibration.offset_ev`
about +12 and `gain` 1.000 +- 0.001, `rms_ev` under 5; `line_table`: PyPhenom's `LineEnergy` against phnt's table, all
`diff_ev` within 2 eV (phnt's table is Bearden's; a difference is a table to fix); `kept` at 15.0 kV. Then L0 again:
its `axis` names the calibration, and the Ni Ka peak sits within 5 eV of 7.472 keV.

**L2 Spots.** "An image, then spectra at three spots: a bright particle, the coating, the tape" (spots picked from
the image, fractions of its width). Pass: each spot's elements match what is there (the spots' PNG shows where they
went); the spot mode and the live view are back as found at the end (`restored.scan`); the Phenom UI's live view
normal again; repeats' `stability.spread_cps` within ~2x `poisson_cps`.

**L3 Spot frame on a square image** (Q6b: the live view is 16:9, an image may be square). "A 1024 x 1024 image,
then spots at [0, 0.4] and [0, -0.4]" on a feature at those places. Pass: the spectra see the features (phnt sets the
scan frame to the image's size for the spots); if they see the field's middle instead, report it: spots on square
images then need the live view's aspect.

**L4 Grid.** "An 16 x 16 EDS grid, 0.5 s live, over the field" on a two-phase area. Pass: ~3 min (0.66-0.70 s per
point, Q17); `_maps.png` shows each element where the image shows its phase; the summed spectrum's elements as L0.

**L5 Particles with EDS.** "Particles, then a 2 s spectrum on each of the 10 largest" (a powder). Pass: each
particle's `eds.elements` plausible; the CSV's `elements` column filled; the beam parked on each (the UI shows spot
mode during the spectra).

**L6 STOP during a spectrum.** "Spectra at 6 spots, 5 s live each"; STOP during the third. Pass: the request stops
when that spectrum ends (within ~5 s; nothing stops one early, Q19); `stopped_during` names an EDS spectrum; the
spectra done are kept; the live view back to Imaging.

**L7 Busy detector.** Start a spectrum in the Phenom UI's EDS, then run L0. Pass: refused ("counting for someone
else") with nothing touched; after the UI's spectrum, L0 runs.

## Phase 5: surveys of a holder's stubs (approved once)

A holder with two or more standard stubs of different samples (e.g. the W powder and a carbon-coated film), the
sample under the SEM. First a person records the holder's sockets; then Claude runs a survey through the chat.

**M0 The holder map.** The XL multi-stub holder (codes engraved: 1-36 and a-q; layout `xl-36`). Stubs in three or
four far-apart sockets (e.g. 1, 6, 31, 36); centre each in the SEM (by eye, in the UI) and record it: `phnt holder
here 1 --d 12.7 --who NAME` (the stub's diameter), then `phnt holder grid --d 12.7`. Pass: the fit's pitch ~15.35 mm,
rotation and offset small, residuals under ~0.2 mm; `holder_map` lists all 53 sockets; under the NavCam `holder
here` is refused. Then a socket not used in the fit (e.g. 'i' or 22): the stage sent to its computed centre shows its
stub centred (within ~0.3 mm); and after unloading and loading again, the same (repeatable).

**M1 The NavCam overview -> sockets.** A NavCam overview (navcam study) with stubs in some sockets. Pass: Claude names
the occupied sockets by their codes from the image and the map. (The `navcam_offset` calibration, a pixel to a stage
position, to measure here if the map alone is not enough.)

**M2 One Yes for the survey.** "Survey A1 and B1: A1 the W powder at 15 kV, spot Map, EDS on particles; B1 the film at
5.3 kV, charge reduction Low, no EDS." Pass: validate_survey shows an estimate per stub; start_survey asks once, the
question names each stub with its settings, the kinds, unsupervised or not and the estimate; after the Yes, requests
with survey=<id> run with no question (results: confirmations by survey); a study naming another stub, another kind,
other settings or a position outside the stub's disc is refused.

**M3 Arriving on a stub.** The first study on each stub. Pass: the stage at the socket's centre (results `arrivals`:
the move's error a few µm), charge reduction set and the vacuum waited for when the stub asks for it, the WD found
(a focus search when the image shows no detail, then the Phenom's autofocus) and kept for the stub; a sharp image. From 2026.12.03.1 `arrivals.<stub>.autofocus` lists the check images (snr, sharpness); from 2026.12.03.2 the stub's kV and spot are set and the contrast with them before the focus, the focus starts at the overview field, a black check image gets auto contrast, the sharpest try's WD is kept (`kept`), and a WD found on noise is not kept for the stub.
Coming back to a stub: its WD set again, no search.

**M4 The overview and the contact sheet.** A 3 x 3 montage at ~500 µm on a stub. Pass: `<study>_sheet.png` shows the
tiles numbered in reading order with S (sharpness), N (snr), C, F under each (a warning when most are noise); `sheet.tiles` gives each tile's offset from the stub's centre;
an image at a chosen tile's offset shows that tile's area; every preview PNG has a scale bar of the right length.

**M5 STOP inside a survey.** STOP during a survey's request. Pass: the request stops as any other; survey_status says
stopped; a further request in it is refused until a new survey is approved.

**M6 The end.** end_survey after a few stubs. Pass: the stage back where it was when the survey was approved (if under
the SEM then), kV, spot, WD and charge reduction as found; survey_summary.json in the survey's folder (stubs, studies,
WD per stub, minutes against the estimate); no survey active.

**M8 Mosaics at full resolution, a picked point, 3D** (2026.12.03.5). On a stub with a known raised feature (the penny's date): (a) a 10 x 10 montage: `<name>_full.tiff` at the tiles' pixel size (the 100-tile one ~9000 px), `stitch.tile_gains` and no tile-sized patches in the single image; (b) `get_image` on it gives its geometry; a `move` with `image` and `at` read off the shown copy lands on the feature (an image there shows it centred, within a few µm plus a tile's stitching); (c) `<name>_3d.html` opens on the PC with no network and turns, `<name>_relief.png` looks right; (d) `relief: "topography"` on a 3 x 3 montage: the NorthSouth and EastWest TIFFs per tile, the digits standing up in the 3D page with "Dark is high" off. If they come out sunk or as a saddle, the signs `relief.SIGN_NS` and `SIGN_EW` are wrong (one or both). From 2026.12.03.6: `relief.likeness_to_normal` for each difference mosaic (under 0.9; over it, a segment pair gives no signal: check the single segments A-D, auto contrast on each), the `_eastwest.png`/`_northsouth.png` slope mosaics and `_height.png` to look at.

**J7 Mix** (2026.12.03.8). With the Phenom software left on BSD Topo (its stored mix: four segments, no SED): an image with `detector: "Mix"` (default) and one with `sed_fraction: 0`. Pass: the first's TIFF metadata reads `<sed>0.5</sed>` and segments 0.125, its image a blend of BSD and SED (compare with Sed and All); the second's no SED and the SED not switched on; afterwards the software's own mix as it was (its BSD Topo unchanged). From 2026.12.03.9 the first SED or Mix image after the SED comes on is not white (or is `retaken`).

**M9 The NavCam overview -> stage** (2026.12.04.1, `navcam_offset`). A NavCam overview (navcam study, `overview:
true`) with the holder in; Claude picks the centres of three or four sockets in the holder map on it (fractions of
the width and height) and runs calibration `navcam_offset` with them. Pass: `residual_mm` under ~0.3 mm, `scale_mm`
near the overview's field (~100 mm); then a `move` with `image` the overview and `at` a feature on a stub (a
corner, a particle cluster seen in the overview) lands under the SEM within ~0.5 mm of it (a 1 mm image there shows
it). Again after unloading and loading the holder: the same calibration still lands within that.

*2026-12-04 at the XL (2026.12.04.2):* the Phenom's overview (`run_20261204_093152_7dc4dd/1_overview`: stubs in h,
the grid chip, and j, crystals on carbon); `navcam_offset` from the holes of sockets 1, 6, 31, 36 and i found on it:
residual 0.049 mm, scale 100.09 mm, rotation -0.04°. A move to the grid chip's corner (30.8 mm) was refused at the
move by `limits.max_move_mm` 10 mm, after the question (now refused before it, .5) and the image after it ran at the
old spot (now the request stops, .5). Within 10 mm: stub j's rim picked at (0.591, 0.500) -> stage (9.408, -0.125)
mm; the 850 µm image there shows the rim through its centre (within ~0.05 mm). Across the holder (limit raised to
145 mm, .6): the grid chip's top corner on stub h landed with x right, y ~0.7-1 mm low (the NavCam's oblique view:
the stub's top stands above the holes' face). From .7: `calibration.stubs` with the discs' centres of h and j;
then the chip's corner again: within ~0.3 mm expected. **Pass** at the holder's face; on the stubs' tops to redo.
*Stub j's rims (run_20261204_104958_814c6f):* columns of 700 µm images at the top and bottom rims picked on the
overview: the true rims at y 6.49 and -6.19 mm, against 5.91 and -5.51 picked: both ~0.6 mm outward, the centre
within 0.05 mm (diameter 12.68 mm). No height shift: the chip's corner was the same edge effect. **Pass** (.9
removes `calibration.stubs`; an edge picked on the overview lands ~0.6 mm inside the real one).

**T1 The topo dial** (2026.12.04.8). Read at the XL with .7 (`instrument` status's `mix_factors`, the dial set in
the Phenom UI): centre 0.05 each; 0° A +.25 B -.25 C +.25 D -.25; 90° A +.25 B +.25 C -.25 D -.25; 45° rim A +.498
D -.498 B, C ~0; 45° part-way A +.466 B, C +.004 D -.458; no SED. Model in `runner.topo_mix`. To check: images with
`setup: {detector: Mix, topo: [0|90|180|270, 1]}` at one spot: the shading from the four sides, as in the UI.
*Segments (run_20261204_103915_9b6588, 906 µm on stub j, 16-bit, no auto contrast):* A and B sharp (snr ~140-170 on
the previews), C and D noisy and soft (snr ~17-24), All ~ A + B (correlation 0.93 with A). C and D give a fraction of
A's and B's signal: relief works along A-B (the dial's 0°/180°, the UI's screenshots agree), barely along 90°/270°
(A + B against the weak C + D). Weighting C and D up would only raise their noise. **For Thermo: C and D weak.**
*With .8 (run_20261204_110131_2be6a6, 400 µm, stub j):* `setup.topo` [0|90|180|270, 1] set the mixes exactly as the
dial does and the mix was put back (0.05 each). 0° and 180°: relief, lit from opposite sides; 90°: A + B (bright
crystals on dark carbon, little shading); 270°: its negative. **Pass** (phnt's side); the XL's C and D as above.
Report for Thermo: Phenom_XL_BSD_segments_C_D_report.pdf (Justin Lavallee).

**M10 Long runs** (2026.12.04.1). (a) A survey of an hour or more with the Phenom's standby timer short (Settings):
the instrument never goes to Standby during it. (b) Open the door's interlock or let a health flag go false during
a survey (or simulate: the vacuum vented in the UI between two requests' studies): the request stops between
studies with `health` in its results. (c) STOP a survey after two stubs, `end_survey`, then `start_survey` with
`"resume": "<its id>"`: the new survey's Yes lists only the remaining stubs ("(resumes ...)"). (d) The report:
`report.html` in the survey folder opens on the PC with every stub's images and captions; `report.md` the same.
(e) A stub size: one stub given `d_mm: 25` (a large stub), its neighbours refused if they overlap it.

*2026-12-04 at the XL (2026.12.04.11):* (e) a 25 mm stub in h refused (overlaps i: 15.4 mm apart): **pass**. (c) a
survey of h and j, ended after h (survey_20261204_143629_16db0c); `resume`: only j offered, with its settings: **pass**
(the question did not say it resumes: .13). (d) report.html and report.md written with j's image and caption: **pass**,
with fixes in .13 (the earlier part's h missing, no images when the page is sent alone, "ended, ended", "kv 15",
"4.0 frames"; j's time shown 0.0 min). On arrival each stub's height was found (WD sweep, then the Phenom's
autofocus at 300 µm: 6.37 mm on h, 7.05 mm on j, both sharp). (a), (b): to do (a long run).
*(a) 2026-12-04 at the XL (2026.12.04.14), the standby timer at its 60 min (shortening it needs the Phenom UI's
password-protected Advanced settings):* survey_20261204_182618_c3eda9, supervised, Yes at 18:27:39, ended 19:27:08
(59.5 min): h (overview, 3 regions at 100 and 20 µm, a series of 13 images 2 min apart, 30 µm) and j (the same, the
series at 100 µm); between the series' images phnt lets go of the instrument, the Phenom only live-scanning.
`instrument` read **Operational, LiveSem** at 18:35, 18:43, 18:49, 18:55, 19:08, 19:16, 19:20 and 19:27: never
Standby: **pass**, with a caveat: the Phenom UI was used meanwhile (its EDS held the detector at 18:49 and 19:07), which
also resets the UI's timer; a clean repeat would leave the UI untouched for over an hour. Found and fixed in .17:
the arrival left the WD at the Phenom's false end (3.3 mm: h's overview blurred); `acquire.dwell_us` failed in
PyPhenom (the drift correction sent as a bool); a field restore out of range at the stub's WD; h's series turned
white from its 7th image (the 30 µm field charging under the live scan between images) and its summary read "0 µm
drift" from white images matching each other. j's series at 100 µm: brighter by 109 % over 24 min, unclipped, drift
1.29 µm (0.054 µm/min).
*With .17, the same evening:* `acquire.dwell_us` 1 µs at 1024 px: 2.2 s, the field put back exactly: **pass**. A survey
of h alone: the Phenom's autofocus went to 3.3 mm twice, both tries marked `false_end`, the WD put back to the WD
search's 6.94 mm (`false_end_undone`); the 500 µm overview in focus: **pass**. On the holder's machined trench beside
the stubs (−8.1, 12.3 mm), from WD 7.0 mm (3.3 mm out): the Phenom's autofocus to 10.300 mm in 6.4 s (sharpness 0.14 ->
0.68), phnt's sweep 10.295 mm (a 42 % peak): they agree. h's flat silicon at 500 µm had given flat sweeps (2-4 %):
nothing there to focus on, hence the warning in .18 (Nicola's request). A first try there with the UI's contrast
left a 89 % white check image that scored 0 ("still blurred" for a sharp focus): fixed in .18.

**M11 Autofocus fallback** (2026.12.04.1). On a sample where the Phenom's autofocus is refused (low contrast, the
paper at 5.3 kV): `focus {"mode": "auto"}`. Pass: the result's `fallback` shows phnt's WD sweep and its WD; the
image after it sharp. With `"fallback": "none"` the request goes on at the WD as it was, with the warning.
*2026-12-04 at the XL (2026.12.04.2):* on stub j the Phenom's autofocus was good (WD 17 -> 6.80 mm, sharpness
0.38 -> 2.9): not rejected. On bare carbon at 10 µm, from WD 6.80: the check images were black (the contrast set
for the crystals), sharpness 0 before and after, so nothing could be judged (fixed in .5: the automatic contrast
first). Not yet seen: a rejection at the XL. To try again with .5.
*2026-12-04 with .8 (run_20261204_111015_19ec65, carbon at 20 µm, from WD 7.5):* the Phenom went to 3.3 mm (its
false end); the check scored the pure-noise image there 3.1 against 0.9 before and kept it: **fail**. Cause: scan
noise correlated along the line counted as detail; fixed in .10 (that image now 0.0). To redo with .10.
*With .10 (run_20261204_135224_529759):* the Phenom went to 3.3 mm again; 0.25 after against 0.03 before (bare carbon
has nothing to focus on at either WD), so it was kept, with the "still blurred" warning, and remembered as the
holder's last focus: **fail**. Fixed in .11: a jump over 1 mm that ends blurred is undone, the sweep follows; a
blurred focus is not remembered. To redo with .11, then on a feature (a crystal's edge) for a real pass.
*With .11 (run_20261204_142159_dc1be6):* 3.3 mm again, and the check there scored 0.95 (its image not kept: unknown
why; the final image there is noise, scoring 0.0): kept: **fail**. .12: the false end (`ranges.autofocus_false_end_mm`
3.3) is undone whatever the check says; the check images are kept to see why it scored so. To redo with .12.
*With .12 (run_20261204_145429_4931ed):* 3.3 mm a fourth time: rejected (the false end), phnt's sweep focused at
7.23 mm (the carbon at ~7.1 mm). **Pass.** The kept after-check (focus_check_02_after.png) was 62 % white: the score
(0.91) misread it; fixed in .13 (clipped images score 0). Survey arrivals on h and j showed the Phenom's autofocus
right on features (M10).

**M12 Two instruments** (2026.12.04.11, before the Pure). `phnt profile set instrument.name "Phenom XL"` on the PC
(admin): the next question reads "phnt request ... on the Phenom XL: ...", the panel's title and `instrument` status
say it. On the Mac: `phnt-client install --name phnt-xl2 --apps claude-code` (or another app): a second entry next to
phnt-sem, `~/.phnt-client/phnt-xl2` made at its first start; pair both with the same session's line in turn: each
keeps its own pairing. `phnt-client uninstall --name phnt-xl2` removes only it.
*2026-12-04, across two PCs (2026.12.04.13 on the Pure's PC, PyPhenom's simulator, `PHNT_MODE=ppisim`, named "Phenom
Pure (simulator)"):* on the Mac a `phnt-pure` entry next to the XL's (here the SSH entry `phnt`); the Pure's session
line given to `phnt-pure`: the pairing answered "Phenom Pure (simulator)", admin; both `instrument` tools at once in
one chat, each with its own name and backend (`ppisim`, simulator Off, holder 868; `phenom`, the XL in NavCam, holder
100): **pass**. The .13 release had no macOS client binary (the installer's download: 404).

**O1 Element overlay** (2026.12.04.20, phase 7 step 1). On stub j: an `eds_grid` (e.g. 32 x 32, 0.5 s live, a
100 µm field, ~12 min). Pass: `<name>_overlay.png` shows the crystals' elements in Okabe-Ito colours over the image,
cells as blocks, each colour where that element's map is high; `_overlay_dominant.png` and one picture per element; the
legend's ranges match `range_per_point`; the scale bar right. Then `setup.detector "Sed"`: the same over the SED image.
*2026-12-04 at the XL (2026.12.04.20), run_20261204_221701_a6b41f:* stub j's crystals at 100 µm, 15 kV, spot 5.1, WD
6.88 mm (phnt's sweep, a clear peak), 32 x 32 at 0.5 s live: 20.6 min (1.15 s a point, more than the 0.7 s
estimated), 11.5 M counts, dead time 6 %. The crystals are **tungsten** (W M 5,825 cps, W L 919), on carbon tape
(C 2,593, O 381). The W map lies on the crystals and C on the tape between them, cell by cell (3.1 µm cells; the grid
over the live frame's 16:10, the image's middle band): **pass** for the overlay's place and the per-element picture.
Found: the combined picture coloured Pb and Cr (0.2 % of W's counts, scattered by the fit on W points) before O, which
muddied the W; and each per-element picture drew its element in the first colour, not its colour in the combined
one: both fixed in .21. To see again with .21 (or the re-render tool, step 4): W, C, O.

**O2 The 3D page with elements** (2026.12.04.22). The same `eds_grid` (or any after .22): open `<name>_3d.html` on
the PC or the Mac. Pass: the field in 3D, the elements' colours on it where the overlay has them, a checkbox each that
turns its colour off and on, the opacity slider, the page working offline.
Result 2026-12-04 at the XL with .22 (run_20261204_232119_288755, stub j, 16 x 16, WD 6.87 mm, 5.6 min; C, W, O):
**fail as first seen, fixed in .23.** The page worked offline, the field in 3D, the checkboxes and the slider worked;
but the colours, mixed by weight, came out olive and teal where W and O overlap (most crystals), colours not in the
legend, and in blocks ("pixelated colours that don't match the elements", Nicola). The placement was right (the W map's
best fit to the bright crystals within 1-2.5 µm of where it is drawn). Since .23 each cell takes its strongest
element's colour; Mix colours and Smooth cells are buttons. Checked in a browser with this run's data. To see again
on a new eds_grid with .23 (or the re-render tool, step 4). Seen in the maps: a band of points with almost no counts
for any element beside the tallest crystals, likely the crystals shading the EDS detector.
Seen again with .23 (run_20261204_235524_5cd32a, the same field, 5.9 min; C, W, O again, a trace of Fe not coloured):
**pass.** The page built on the PC opens with each cell in its legend colour (C in the tape gaps, W on the crystals,
O on some crystals' faces), Mix colours and Smooth cells work, no page errors; the maps nearly the same as the run
before, cell by cell.

**O3 Topography at one field** (2026.12.04.22). An `eds_grid` with `"eds_grid": {"relief": "topography"}`. Pass: two
images more (`_eastwest.png`, `_northsouth.png`), the page's heights from the slopes; on this XL NorthSouth likely left
out (segments C and D), the page saying "heights from the EastWest slope only".
Result 2026-12-04 at the XL with .22 (the same run as O2): **pass.** Both images taken after the grid; NorthSouth
came out as the plain image (likeness 0.936) and was left out, EastWest used, the page saying so. Found: the question
did not name the two images (fixed in .23).

**O4 Drawing a grid again** (2026.12.05.1, phase 7 step 4). On a finished `eds_grid` (e.g. run_20261204_235524_5cd32a,
which has topography; runs before .1 have no `_heights.npy`, so the heights come from the slope PNGs), from the chat
(`overlay` with "<request>/<study>") or on the PC: `phnt overlay run_20261204_235524_5cd32a/2_grid --elements W,O
--color W=vermillion --cells smooth`. Pass: no question, nothing moved or set; `2_grid_r1_overlay.png`, `_dominant`,
one per element, `_overlay.json` and `_r1_3d.html` written next to the run's own files, which are unchanged; W in
vermillion and O in its usual colour, smooth cells (Smooth cells pressed on the page); a second call writes `_r2_`; an
element the run did not map, or a colour that is not one, refused with what is allowed. Also: the next `eds_grid`'s
estimate gives `point_s` from the grids since .1 (`point_times.json` in live\), close to the ~1.1 s a point seen at
0.5 s live.
First try 2026-12-05 at the XL with .1: refused, "No module named 'PIL'" (the PC's phnt has no Pillow; nothing
written). Fixed in .2: phnt's own PNG reader.
Result 2026-12-05 with .2: **pass, one fix.** `2_grid_r1_*` written (W vermillion, smooth, heights from the
topography rebuilt from the EastWest PNG, NorthSouth kept out), no question, no request, the run's results unchanged;
Pb (not mapped) and "mauve" refused with what is allowed; run_20261204_232119_288755/2_grid (before .1) redrawn with
brightness heights. Found: O took orange (its place in the list), next to W's vermillion and hard to tell apart where
they blend; in the run it was bluish green. Since .3 an element keeps the run's colour unless given one.
Seen again with .3 (the same call, as `2_grid_r2_*`, r1 kept): W vermillion, O bluish green as in the run, the two
clear apart in the dominant picture: **pass.**

**O5 A montage with EDS grids** (2026.12.05.4, phase 7 step 5). On stub j, 2 x 2 tiles at 100 µm, tiles of the live
view's shape: `{"kind": "montage", "setup": {"kv": 15, "spot": "Map"}, "acquire": {"hfw_um": 100, "size_px": [1920,
1200], "frames": 2}, "focus": {"mode": "curve"}, "eds": {"live_s": 0.5}, "montage": {"tiles": [2, 2], "overlap":
0.15, "eds_grid": [12, 12]}}` (576 points, ~11 min at 1.1 s a point; add `"relief": "topography"` for its heights).
Pass: the question names the grids and their 576 points; the estimate within ~30 %; each tile's grid after its image;
`_maps.npy` (elements x 4 x 12 x 12), `_overlay.png` and the dominant picture with W on the crystals across tile
seams (no step at a seam: the grids meet), no band warning; the 3D page with the same colours over the whole mosaic.
Result 2026-12-05 at the XL with .4 (run_20261205_014950_b4c42f, 2 x 2 at 100 µm, 1920 x 1200 tiles, WD 6.98 mm
from the curve): **pass for the montage's grids**; findings below. The question named the grids and 576 points; 11.0
min (586.8 s of spectra: 1.02 s a point, now learned for the estimate; the estimate said 7.0 min from the PC's old
0.7 s); each tile's grid after its image (145-148 s each); area 0.85 x 0.531, the whole share, no band; C, O, W from
the sum; `_maps.npy`, the overlays and the 3D page written. W lies on the crystals in all four tiles and the cells meet
at the seams. Found: (1) carbon on the tape shows strongly only on the left tile and the right edge; the tape in the
middle and on the right has little of any element, as the middle band of the 16 x 16 grid at one field had: likely the
crystal piles shading the EDS detector, to be told apart by each point's total counts (saved for an eds_grid, not yet
for a montage). (2) The colours follow the order chosen for that picture (W blue here, orange in the single grids).
(3) The stitch measured none of its 4 overlaps (stage positions used, 3-6 µm off): the tape's streaks, not the grids.
(1) and (2) answered in .5 (total counts per point and their picture; each element its own colour).

**O6 Colours, counts and a montage drawn again** (2026.12.05.5). (a) From the chat: "oxygen red" (`element_colors`),
then `phnt colors` on the PC shows O #e41a1c as the person's own. (b) `overlay` on run_20261205_014950_b4c42f/1_mt
(the O5 montage): `1_mt_r1_*` written with W blue, C yellow, O red (the table now, not O5's order), the 3D page with
the same. (c) A new montage or grid on the crystal piles: `counts_per_point` and, on a montage, `_counts.png`: the
points that showed nothing pale or grey there too; a warning if more than 5 % of the points are under a quarter of the
median. Then "oxygen back to its default" (`reset`).
Result 2026-12-05 at the XL with .5: (a) **pass**: "oxygen red" from the chat, O #e41a1c as the person's own in
C:\Users\ferralis\phnt_runs\element_colors.json. (b) **pass**: 1_mt_r1 of the O5 montage, W blue, C yellow, O red,
its mosaic read with phnt's own TIFF reader (no Pillow). (c) run_20261205_135023_463646 (2 x 2, 8 x 8, a field near
13.83, 0.87 mm): 4.9 min against 4.6 estimated (1.02 s a point learned: pass); `_counts.png` and the warning written
("79 of 256 points (31%)"), but **the warning claims too much**: the picture shows the crystals bright, the carbon tape
dim because carbon gives far fewer X-rays than tungsten, and only some tape cells by the crystal piles nearly grey
(blocked); against the median of all points the plain tape counts as blocked. Also: Ca (0-203 counts a point, ~1 % of
W's) won cells on the crystal edges of the dominant picture, each element being scaled to its own range.
Both answered in .6 (each point against the points with the same main element; elements under 3 % of the strongest
left out unless asked for). (d) Oxygen back to its default (`reset`): **pass**. To see again with .6: the same
montage, the warning (if any) counting only the tape cells by the crystal piles; no Ca in the automatic pictures.
Result 2026-12-05 with .6 (run_20261205_142348_f7fddf; the stage had moved ~130 µm from the 13:50 field, a more crowded
one, 30-54 % of each tile crystals): **pass.** No Ca (C, O, W only); the warning now by main element ("55 of 256
(21%) ... median 8433 with C, 5130 with W"): the tape is no longer judged against the crystals. The W points' median
is below the tape's: crystal faces turned away from the detector count too, as the counts picture shows (dark cells
on crystals as well as on the tape beside the piles, and the empty cells of the dominant picture there). 21 % is what
this crowded field gives; estimate 4.6 min against 5.0; all four overlaps stitched this time (residual 1.5 px).

**O7 Correcting moves in a montage** (2026.12.05.7). A 3 x 3 montage at 100 µm, no EDS, 1920 x 1200 tiles, overlap
0.15 (validation warns: 9.4 µm between rows, overlap 0.24 gives 15). Pass: the tiles that land more than 2 µm off get
a second move (`first_error_um`, `corrected`): does it bring them closer (error_um under first_error_um, ideally under
2 µm)? If the second move lands as far off as the first, the stage's error is not systematic and the correction only
costs time: take it out again and keep the warning.
Result 2026-12-05 with .7 (run_20261205_150843_22fae8, 3 x 3 at 100 µm, 40 s): **the correction does not help**:
every read-back lies on a 10 µm grid (-90, -80, 0, 50, 60, 80, 90 µm); asked for 85 the stage went to 90, the second
move aimed at 80 went to 80 (5 µm off either way); in y from 50 (3.1 off) to 60 (6.9 off). Every stage error so far
is at most 7.07 µm, half the grid's diagonal. Taken out in .8; the steps made whole multiples of 10 µm instead (80 x 50
µm here). Stitch: 6 of 12 overlaps measured.

**O8 Montage steps on the stage's grid** (2026.12.05.8). The same 3 x 3 at 100 µm: steps 80 x 50 µm (`step_um`,
`overlap_um` [20, 12.5]); each tile's `error_um` the same for all tiles (home's own offset from the grid) and the
read-backs exactly 80 and 50 µm apart; more of the 12 overlaps measured than O7's 6, the residual small.
Result 2026-12-05 with .8 (run_20261205_153107_9adc52, 35 s): **pass.** Steps 80 x 50 µm, overlap_um [20, 12.5];
every tile 4.9 µm from its target, the same (-4.21, -2.51 µm: home's offset from the grid), the read-backs exactly 80
and 50 µm apart; 11 of 12 overlaps measured (O7: 6), residual 1.1 px, none rejected.

**O9 Finer stage moves** (2026.12.05.9). (a) `instrument status`: `image_shift` and its range (how far the beam can
shift the field). (b) One request at 50 µm fields, no stage on the grid assumed: an image where the stage is; `move` to
(3, 0) µm `raw`, an image; (7, 0) `raw`, an image; (13, 0) `auto`, an image; (3, 0) backlash, an image; home. Pass, or
the answer: whether the raw and auto read-backs lie off the 10 µm grid (3, 7, 13 µm) and the images moved by as much
(measured on the previews), and how accurate they are. Then whether fine montage steps are worth a mode of their own.
Result 2026-12-05 with .9: (a) **answered**: image_shift (4.21, 2.51) µm, range ±52 µm: O8's offset; the Phenom UI
makes the last few µm by image shift and the stage read-back includes it. (b) not run: not needed. Written in .10.

**O10 Fine moves by image shift** (2026.12.05.10). Before: note the view in the Phenom UI. (a) A 3 x 3 montage at 100
µm, overlap 0.15: steps 85 x 53.125 µm (not snapped), each tile's `error_um` under ~0.5 µm with `image_shift_um`;
overlaps measured, the stitched positions agreeing with the read-backs to ~1 µm. (b) After it: the view in the
Phenom UI exactly as before (home with its image shift: `restored.image_shift_um` ≈ the shift read at the start).
Result 2026-12-05 with .10 (run_20261205_190025_c2b03e, 36 s): **(a) pass**: steps 85 x 53.125 µm, every tile's
error_um 0.00 (read-backs -85, 0, 85 and 53.12, 0, -53.12 µm), image shifts of -0.79 or 4.21 µm across and -4.37, 2.51
or -0.62 µm down (the stage on its grid, the rest shifted); 12 of 12 overlaps measured (O8 11, O7 6), residual 1.2 px,
none rejected. (b) home put back at 13.86212058, 0.68969574 mm with its shift (4.21, 2.51) µm, as found; the view in
the Phenom UI: Nicola went on ("go ahead") without seeing it moved: **pass**.

**R1 After the audit** (2026.12.05.12-.17: EDS batch fit, two-stage peak search, stitching, overlays and relief rewritten,
tested offline only). Result 2026-12-06 with .17 (run_20261206_002051_a31efd, stub j near 13.65, 0.62 mm, 7.0 min):
**pass.** The 16 x 16 grid as before: C, O, W (and Pb at ~0.2 % of W's counts in the sum, left out of the pictures, as
O1's trace), ranges per point W 0-20 163, C 10-13 792, O 0-1 664 counts (last night W 0-20 935, C 3-14 007, O 0-1 705),
1.13 s a point, W blue on the crystals, C yellow on the tape; the blocked-points warning by main element (26 %). The
3 x 3 montage: every tile 0.00 µm off by image shift, 12 of 12 overlaps, residual 0.55 px. Home and its image shift
(4.23, -2.63 µm) put back as found. Seen, not new: the grid's cells cover a band across its square image (the spots
kept to the live view's frame, now 1920 x 1080, so 56 % of the height; last night's 62.5 % at 1920 x 1200).
Since 2026.12.06.1 the grid's image takes the live view's shape (1024 x 576 at 16:9) and the cells fill it: to see on
the next eds_grid at the XL.

**W1 Wake and select** (2026.12.07.1). (a) With the XL under the NavCam, `instrument status` from a new chat: the
warning says any SEM study moves the sample under the SEM itself (not "in the Phenom UI"). (b) A request
`{"sel": {"kind": "select", "select": {"device": "Sem"}}}`: the question says the sample goes under the SEM and stays
there; after the Yes, the live SEM image in the Phenom UI, and the request ends under the SEM. (c) Put the XL in
Standby (Settings > Status), then ask a new chat to wake it and take an image: the request is `1_wake` then the image;
the question says "a few minutes"; answer Yes once from the chat and once (another time) from the panel. Pass: the
instrument Operational, the image taken, the wake's seconds in its result (Q4: Standby -> Operational, the XL's own
TransitionTime reads 30 s; the estimate assumes 2 min). (d) A No leaves it in Standby; an image request in Standby
without a wake is refused, naming the wake study.
Result 2026-12-07 with .1 (run_20261207_100642_cd0148): (c) from the chat, **woken**: Operational in 1.59 s, the
chamber stable at 0.1 Pa a few minutes later. Then the operational mode stayed `Unavailable` (no view; the UI said ready
and showed nothing until its switcher put the sample under the NavCam), so phnt refused after 120 s: **fail**, fixed
in 2026.12.07.2 (phnt puts the sample under the NavCam itself, named in the question). To repeat with .2: (c) and (d).
With .2: (c) from the chat (run_20261207_103420_ffcf1a): woken in 2.1 s, the sample put under the NavCam, its image,
done 80 s after the Yes: **pass**. (a) under the NavCam the status says any SEM study moves the sample itself: **pass**.
(b)+(c) a wake then `select` Sem (run_20261207_103652_4f82e3), the Yes from the panel (`by: panel`): **pass** for the
panel and the wake (2.0 s); the select **failed**: "SelectImagingDevice: Command rejected, SEM offline" ~30 s after the
wake (the SEM GoingBlank, the vacuum not stable; the first wake's status a few minutes later: Blank, 0.1 Pa stable).
Fixed in 2026.12.07.3 (phnt waits for the SEM, up to 6 min). To repeat with .3: (b) from Standby, and (d).
With .3: (b) from Standby (run_20261207_105858_9f91c2): woken in 2.2 s, under the NavCam, the SEM offline (GoingBlank,
0.0 Pa) at 0.3 and 10.9 s, the step to the SEM done 58 s after the first try, the select done at 233 s (the vacuum,
focus and signal checks after the switch): **pass**. Seen: the WD found under the NavCam (14.1 mm) put back over the
SEM's focus at the end, and the status stuck on "waiting for the SEM to come online (11 s)" meanwhile: both fixed in
2026.12.07.4. Left: (d), and (b) once more to see the SEM's WD kept.
With .4: (d) (run_20261207_125048_6c2c9e) No: not_confirmed, nothing run, still in Standby: **pass**. (b) again
(run_20261207_125122_5a415d): woken 2.2 s, the SEM offline ~20 s, under the SEM 59 s after the first try, done in
~3.5 min with a message for each step; nothing put back, the SEM left at WD 7.4 mm, 836 µm, 0.1 Pa stable: **pass**.
**W1 passes in full.**

**E1 MoS2 on Si, EDS maps** (2026-12-07, .4). (a) The current view, 836 µm asked (run_20261207_132808_aed1b7): failed
on "SetSEMHFW ... Max 817 µm" before any spectrum. At 800 µm (run_20261207_132832_2b2ef6): 16 x 16 in 6.7 min; Si and
O coloured; the flakes' peak at 2.3 keV named S with Tl as the alternative; S coloured only when asked by name.
(b) A flake, 106 µm (run_20261207_134154_d392c8) with eds.elements Mo, S, Si, O, C: Mo up to 3,087 and S up to
4,678 counts a point, both on the flake; coloured only when asked (Mo, S, Si). The Phenom UI on the same flake: Mo
25.83, S 17.02 wt % (1 : 1.97 atomic). Fixed in 2026.12.07.5: overlapping families, the overlay's choice, the field,
the question. To repeat with .5: (b) without eds.elements: Mo and S found and coloured by themselves.

**E2 Approximate weight % on the 3D page** (2026.12.07.6). (a) `phnt overlay` on run_20261207_134154_d392c8/flake
(today's flake, before .6): the page has the selector; ≈ wt % on the flake's cells: Mo ~60, S ~40 (the Phenom UI's spot:
Mo 25.83, S 17.02 wt % with Si, C and O beside: Mo / S 1.52; MoS2 1.50). (b) Baking soda (NaHCO3: Na 27.4, C 14.3,
O 57.1 wt %; normalised without H: Na 27.7, C 14.5, O 57.8), an eds_grid on a large crystal: ≈ wt % on the crystal
against those, and the Phenom UI's own numbers on the same crystal. Light elements: no absorption correction, so C and O
may read off; how far says whether one is needed. Pass: (a) within 5 wt % for Mo and S; (b) recorded either way.
**E3 The detector beside the panel, and charging said** (2026.12.07.7; from the carbon films of 2026-12-07). (a) With
the operator panel open on the PC (`phnt panel`), an `eds_point` sent with the sample under the NavCam, and one under
the SEM: both run (no "Access denied"); during each the panel's EDS row reads "not read (a phnt request is running)",
and `instrument` status from the chat the same; after the request the panel reads the detector again. If it still
fails with the panel open and not with it closed, the panel is the other application after all and must stop sooner.
(b) The ungrounded carbon film at 5 kV, high vacuum, 3 spots x 4 x 5 s: each spectrum has `charging` (the continuum's
end near 1-1.5 keV, the count rate's spread) and the study a "probably charging" warning; a grounded film (tape to the
holder) or a conductive stub at 5 and 15 kV: none. (c) A field that stays white after the automatic contrast: the
study's warnings say "saturated even after the automatic contrast". Pass: (a) to (c); (b)'s continuum end on a sound
sample within 15 % of the kV (the threshold is 60 %).

**E3 results, 2026-12-07 (.7, Nicola at the XL, the ungrounded films):** (a) **pass**: run_20261207_174239_465dfc and
run_20261207_174841_acbcce, both sent under the NavCam with the panel open: spectra counted, no "Access denied"; the
panel's EDS row "not read" during the runs, STOP red during and grey after. (b) **partly**: on the film (the second run,
(7.450, 18.610) mm) spots 2 and 3 flagged (continuum end 2.8 and 2.6 keV at 5 kV; 60 186 -> 36 666 cps), spot 1 not
(71 020 -> 57 253 cps, a steady fall the spread test missed): fixed in .8. On the holder's edge (the first run, misplaced:
(4.641, 46.582) mm) three steady spectra at ~113 000 cps and no warning: right. (c) **pass**: the 250 µm image "64 %
saturated even after the automatic contrast"; the 40 µm image (a smooth grey film) no warning.

**E4 The start in the question** (2026.12.07.8). (a) Under the SEM, a request with a `stay` move: the question names
"the start is where the stage is: (x, y) mm; the new start (x, y) mm", matching `instrument` status. (b) Then under the
NavCam (`select` NavCam): `instrument` status warns that the reading is the NavCam's and gives `stage_under_navcam.
sem_stage_mm` (the position the last request left); the panel's Stage row shows it; a request with a move names that
start ("phnt's record of HH:MM") and the right new start. (c) (b)'s request run: it lands where the question said.
(d) E3 (b) again on the film: spot 1's kind of fall flagged; `continuum_end_kev` on a sound sample at 5 and 15 kV
(recorded, for the threshold). Pass: (a)-(c); (d) recorded.

**E4 results, 2026-12-07 (.12, Nicola at the XL, the bare 36-stub holder; its face is electroless NiP):** (a) **pass**:
run_20261207_214041_6028fe, under the SEM, a `stay` move of 500 µm: "the start is where the stage is: (-8.097, 2.196)
mm; the new start (-7.597, 2.196) mm", as status read; it ended there (error 0.0 µm). (b) **pass**: after
run_20261207_215041_9ea8b9 (`select` NavCam), status warned that the reading (0.007, -0.014) mm is the NavCam's and gave
`stage_under_navcam.sem_stage_mm` (-7.597, 2.196), recorded 21:53; run_20261207_215403_ce6288's question named "the
start is the stage's last position under the SEM (phnt's record of 21:53 ...): (-7.597, 2.196) mm". Its distance was
from the NavCam's reading ("up to 55.73 mm"; ~62 mm from the start) and its image moves gave fractions only: both fixed
in .13. (c) **pass**: its EDS study at `eds.at_um` [0, 0] went to (0, 0) µm from that start (error 0.0 µm), and the stage
was put back there. (d) **recorded** on the NiP face: `continuum_end_kev` 5.0 at 5 kV (three spectra), 14.6 at 15 kV;
the film's kind of fall not retried (no film loaded).

**S1-S4 The 7 Dec next steps at the XL** (2026.12.07.9-.12; planning.md). S1 (.9): (a) `eds_point` with `eds.at_um` as a
request's first SEM study, sent under the NavCam: counts; (b) the question names the `eds.at_um` move; (c) a focus sweep
with no detail: "focus not found", the WD put back. S2 (.10): (a) `eds.beam` raster on a conductive sample: the beam
reported scanned at raster_um / field, the count rate as a parked beam's; (b) `sample.insulating` on a film: no
charging signs where a parked beam had them; a field that charged is named by a later request there. S3 (.11): (a) every
spectrum has `approx_composition`; (b) a `light_elements` calibration on Kapton at 5 kV: kept, the reference reads back
within 1 wt %; (c) the films' 0.93 keV peak: where the Cu is. S4 (.12): (a) a plain NavCam image fitted to its sockets;
(b) moves picked on it land on the feature (hole edges measured under the SEM); (c) `beam_on_s` in results, status, the
usage line and CSV.

**S1-S4 results, 2026-12-07 evening (.12, the bare holder):** S1 (a) **pass** (run_20261207_215403_ce6288 a00_eds: the
SEM selected first, a spectrum counted); (b) **pass** ("the stage to (0, 0) µm from the start, then an SEM image ...");
(c) not tried (needs a featureless field). S2 (a) **pass** (run_20261207_214041_6028fe, 5 kV, spot Point, on NiP:
`3_raster5` scanned, Imaging at scale 0.1, 7 175-7 213 cps; `4_parked5` 7 208-7 293 cps: within 1 %); every spectrum
had `pileup` (C + C 0.2 cps here); (b) not tried (no insulator loaded). S3 (a) **pass**: NiP read Ni 73-80, C 14-20,
P 3-5 wt % at 5 and 15 kV (C from contamination). Found: at 5 kV O Ka (0.513 keV as read) was named V La, O the
alternative (V K not excited, nothing to rule V out); at 15 kV it was O: fixed in .13 (C, N, O K win over an L or M line
nothing confirms). (b) not tried (no Kapton or melamine). (c) **settled**: no Cu on the holder or anything the 15 kV
spectrum reached (no Cu Ka at 8.05 keV; Cu L at 5 kV would hide under Ni L), so the films' Cu La is theirs: they hold
copper phthalocyanine (Nicola). S4 (a) **pass**: run_20261207_214407_f162e8, the empty holder at 912 px, 46 sockets,
rms 0.204 mm, the worst 0.416 mm (27, 28, p, 32-35 left out: glass or debris in them). (b) **pass, to ~0.15-0.6 mm**:
run_20261207_215403_ce6288 moved to the points 1.5 mm E, W, N, S of holes i, 1 and 36 picked on it, an 800 µm image at
each; the bore edges fitted with a circle (radius 1.60 mm, rms 13 µm on hole 36): hole 36 0.14 mm from where it was
aimed, hole i ~0.4 mm (its north image too dark to use), hole 1 ~0.55 mm (its east and north edges outside their
images). The holder map is the nominal xl-36 grid: the holes measured lie up to ~0.4 mm from it and the corners ~1 %
further apart, which the fit takes as truth: recording i, 1 and 36 as the map's references (`holder_grid` with
references: i (0.06, 0.04), 1 (-38.72, 38.49), 36 (38.79, -38.59) mm) should remove most of it. (c) **partly**: the runs
wrote `beam_on_s` but `study_status` did not show it (fixed in .13); no facility here, so no usage line to check.

**S1-S4 results, 2026-12-08 morning (.13, Nicola at the XL; Kapton tape on a stub at socket e, its edge taped down
with carbon tape; the S1 film on its slide):** S1 (c) **pass**: on smooth Kapton both the Phenom's autofocus
(run_20261208_100945_a5cc14: "after the autofocus the image is still without detail") and a 9-16 mm sweep
(run_20261208_101132_00831f: "the focus curve is flat (3 %)") said so. Found: a 9-16 mm sweep on a feature
(run_20261208_101512_e4d27c) fell all the way from 9 mm and the trend fit set 15.43 mm: fixed in 2026.12.08.1; the 4-10
mm sweep (run_20261208_101950_99354f) peaked at 7.77 mm (the stub's top ~3.8 mm above the holder face). S3 (b) **not
passed, the reference unusable**: Kapton charges across its surface with its edge grounded (smeared terraces in the
images at spot 5.1); the calibration (run_20261208_102243_9a3864, 5 kV, spot Image, 800 µm field) ran with the beam
landing at 3.2 keV and kept N 0.271, O 0.488 (the 0.6 test passed it): file deleted by hand
(C:\ProgramData\phnt\live\eds_light.json); refused from 2026.12.08.1. To redo on Kapton coated with ~5 nm Au/Pd or
Pt. S2 (b) **not reached**: on the S1 film at spot Point (run_20261208_104000_d81367) neither the parked beam nor the
20 µm raster charged (continuum to 4.4 keV, 88 %, the field spectrum too), so no field was recorded as charged. Found:
the **parked beam drives O and N out of the film** (O not detected at either parked spot; N 172 and 280 cps against
285-313 cps in the rasters beside them): the raster's ~2 000x lower dose per area keeps them. To redo at spot Map (the
parked beam charged there on 7 Dec). S4 (c): `beam_on_s` in study_status **pass**; the time under the SEM while things
were put back not counted (2.4 s for ~2 min): fixed in 2026.12.08.1. Cu L is now identified on the films by itself
(C 89-90, N 7.0, Cu 2.2-2.4, O 1.0-1.5 wt %, C + C taken off O).

**S2 (b) at spot Map, 2026-12-08 late morning:** run_20261208_112318_42eaa9 (.13), a fresh 700 µm field of the S1 film
at 5 kV, spot Map (5.1): the parked beam charged at both spots (60 607 -> 34 031 cps, the beam landing at 3.0 keV;
18 694 -> 6 396 cps, at 1.8 keV) and so did the 20 µm raster (landing at 2.8 and 2.4 keV; 50 294 -> 35 554 cps at the
second): at Map current a 20 µm square (~1 200x the dose per area of the 700 µm field that stayed sound) is not enough
on this film; all four flagged. Pile-up at 30-60 kcps: the C + C estimate above the whole O peak (213-317 %), beyond
the rates tau was measured at (to 30 kcps). The field spectrum after them in the same request: continuum to 4.0 keV,
not flagged by .13 (0.6), and no overlap warning (by design: only another request's charged field is named). Then, with
**2026.12.08.1**, run_20261208_112955_eef201, a 3 s field spectrum there: **pass**: "this field overlaps one where a
spectrum charged (4_raster_s02, request run_20261208_112318_42eaa9, 2026-12-08 11:26)", and charging flagged at 4.2 keV
(0.84 x kV, the new 0.85 test); `beam_on_s` 35.5 s of a 47 s request, the restore's move included (the 2026.12.08.1 fix).

**S3 (b) refusal, 2026-12-08 (2026.12.08.1):** run_20261208_113443_926f30, the same calibration on a fresh patch of the
uncoated Kapton ~1 mm from the first: the beam landed at 3.0 keV of 5 (charging flagged), the factors as before (N
0.265, O 0.505: systematic, not noise), and **refused**: "the reference charged (the beam landed at ~3.0 keV of 5): a
polymer charges across its surface even with its edge grounded: coat it thinly (Au/Pd or Pt, ~5 nm; not carbon) and
ground the coat"; nothing kept. Found: an unexplained peak at 1.03 keV (C, N, O given) hinted "Zn Lb", where Zn La
(1.01 keV, stronger) would be; Na Ka (1.04 keV) is likelier: the hint should offer main lines only (Ka, La, Ma).

**M7 A whole holder, unattended.** Three or more stubs, unsupervised: true, Claude choosing regions from each stub's
contact sheet, images at two fields, EDS where planned, then the report. Pass: every stub done or said why not, the
time within ~30 % of the estimate, nothing outside the survey, everything put back at the end.

## Phase 2c: user mode for the facility

Step 1 (2026.12.03.11), at the XL PC. Before: note the profile's `reviewed` and the holder map; a second Windows
account (or `phnt-mcp --access user` from the Mac) for the user's side.

**U0 The per-machine installer** (2026.12.03.17), first, at the XL PC, logged in as the account the per-user phnt
was installed with. Before: note `phnt status` (profile `reviewed`) and your Claude app's `phnt` entry. Run
`phnt-setup-2026.12.03.17.exe` (administrator prompt), add on the Admins page the account your Mac logs in as if it
differs. Pass: the per-user phnt gone (`%LOCALAPPDATA%\Programs\phnt`, its Start menu); `C:\Program Files\phnt`;
`C:\ProgramData\phnt` with the profile still reviewed, the holder map, `live\`, `tls\`, the policy with you (and
the Admins page's accounts) as admins; *Start > phnt* has *phnt session* for everyone, *phnt admin* for
administrators; `icacls C:\ProgramData\phnt\live` shows `BUILTIN\Users:(OI)(CI)(M)`; `netsh advfirewall firewall
show rule name="phnt session"`; on the Mac, the entry changed to `"phnt-mcp"` (connect.txt) and a new chat reads the
instrument as before. Then U1 is already done (check its pass list) and U2–U7 follow.

**Results, 2026-12-04 (2026.12.03.18, Nicola at the XL, the Mac's Claude desktop with phnt-client.mcpb):**
U0 passes: the per-user phnt gone (`%LOCALAPPDATA%\Programs\phnt`: False); `live\` `BUILTIN\Users:(OI)(CI)(M)`,
`policy.json` `BUILTIN\Users:(R)`; the firewall rule *phnt session* enabled, inbound TCP 8773, Domain and Private;
the policy's admins `WIN\ferralis` and `WIN\jalavall`; the profile still reviewed and the holder known in the facility
folder; yesterday's requests in `jobs`. U4 and U7 in their admin form: *phnt session* gave
`brkrspc-sem1.mit.edu:8773 UKFZ-W6XA 2726-4A77-EA6E-2A5E`; from the Mac `check_connection` read the same fingerprint
and refused a wrong one with nothing sent; pairing as admin until 12:31 (a 12 h admin session); `instrument`,
`study_format` (status.facility: admin) and `jobs` through the session; *End session*: the next call, after the
port had closed, said "the session has probably ended ... pair again"; the usage line `"type": "session" ...
"requests": 0, "outcome": "ended at the Phenom"` and `session.json` kept with `"ended"`. Not yet: U2, U3, U5, U6 and
the user's side of U4/U7 (the second account), U7b (the client installer).

U2 passes (same night): *Start > phnt > phnt admin* opened the page with write access; kV max 25 refused with "the
policy is not valid: limits.kv_max 25 is above the instrument's own 15 (the profile's limits)" and nothing saved;
`WIN\testuser` added (allowed, image and navcam, kV cap 10), removed and added again, each a line in *Changes* with
its author, after the installer's "admins added by the installer: WIN\jalavall"; `phnt admin` in a non-elevated
PowerShell gave the read-only page; `phnt admin --ssh ferralis@brkrspc-sem1.mit.edu` from the Mac gave the writable
one. Found: an admin's row (from the usage log) showed the defaults' "Allowed: no": fixed in 2026.12.03.19.

**U1 The facility folder.** In a console run as Administrator: `phnt admin init`. Pass: `C:\ProgramData\phnt` with
facility.json, profile.json (still reviewed), the holder map, policy.json (nobody allowed, you an admin), `tls\` with
the certificate, `live\`; the output says `permissions: set`; `icacls C:\ProgramData\phnt\live` shows
`BUILTIN\Users:(OI)(CI)(M)` and `icacls C:\ProgramData\phnt\policy.json` shows `BUILTIN\Users:(R)`; as the second
account, `echo x > C:\ProgramData\phnt\x.txt` is refused and `echo x > C:\ProgramData\phnt\live\x.txt` works
(delete it); `phnt status` shows `facility_active: true`; an image from the Mac over SSH works as before (admin).

**U2 The admin page.** `phnt admin` (elevated) and `phnt admin --ssh you@pc` from the Mac. Pass: limits next to the
instrument's own; add `WIN\<second account>` allowed for image and navcam with kV 10; a cap above the instrument's is
refused with its reason; the change in Changes; a non-elevated admin account sees it read-only.
*2026-12-04 on the Pure's PC (2026.12.04.14, PyPhenom's simulator):* `phnt admin --ssh ferralis@brkrspc-sem2.mit.edu`
from the Mac, writable; an own kV cap of 25 refused (above the instrument's 15), nothing saved: **pass**. Found: Edit on
an account that already has a row opens with *allowed* unticked (Add starts ticked): the first saves went through
unallowed; and an admin's row shows only "admin, every kind", not its own settings.

**U3 A user's view.** A chat entry with `phnt-mcp --access user` (or the second account). Pass: before U2's row,
"not allowed ... ask the instrument's admin"; after it, study_format lists image and navcam only; an image at 15 kV is
refused in the policy's words; one at 10 kV runs; its usage line in `usage\<account>.jsonl` and the page's Usage;
the admin's own requests are not in the user's `jobs`; while the admin's request runs, the user sees "another
account's request".
*2026-12-04 on the Pure's PC (2026.12.04.14, PyPhenom's simulator), with no second account:* a `phnt-pure-user` entry
over SSH with `phnt-mcp --access user` (the admin's account acting as a user, its own policy row). Before the row:
every kind refused ("not allowed ... ask the instrument's admin"), study_format's status `allowed: false`. With the
row (allowed, image and navcam, kV cap 10): 15 kV refused in the cap's words, 10 kV and navcam valid, move and series
refused naming the allowed kinds; a 10 kV image run: refused before any question (the simulator is Off); `jobs` only
that request; its usage line (request, image, refused): **pass**. Not covered: the image taken (a real instrument);
another account's requests hidden (a second account).

Step 2 (2026.12.03.12), at the XL PC with the second account. U4 as first written uses `curl` from the Mac (`-k`: the
fingerprint is checked by hand against the line); with step 3, U7 does the same through the client.

**U4 A session.** Log in as the second account, `phnt session`. Pass: the window shows the line, the code's time
left, "No chat paired yet", the Phenom now; `C:\ProgramData\phnt\session.json` names the account; the admin page's
Session shows it. A second `phnt session` (or the admin's) is refused naming the account. From the Mac:
`curl -k https://<pc>:8773/mcp -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"jobs","arguments":{}}}'`
answers "pair first"; with `"name":"pair","arguments":{"code":"<code>"}` it gives a token; `jobs` with
`-H 'Authorization: Bearer <token>'` answers; the same code again: "used already"; `openssl s_client -connect
<pc>:8773 </dev/null | openssl x509 -noout -fingerprint -sha256` starts with the line's 16 digits.

**U5 The end.** Start a 3-minute series through the session, then End session in the window. Pass: the chat's next
call gets 401 "ended at the Phenom"; the series runs on to done; its results.json has `session_ended_during_run`;
usage has the session line (requests 1) and the request line. Again with the admin page's End this session and
"Also stop": the request stops, "by the admin" in its results.

**U6 Leaving.** Lock the screen (Windows + L) during a session: it goes on. Log off instead: the next `phnt session`
or the admin page clears it, with "ended without closing" in usage. From 2026.12.04.1: log off during a 3-minute
series instead: the next `study_status` (or `jobs`) says `interrupted`, with the studies done and not done; the
lock is free; the next session's pairing lists it.
*2026-12-04 on the Pure's PC (2026.12.04.14):* *phnt session* started, the screen locked: still listed on the admin page
(from the Mac), the window running on unlocking; signed out of Windows: the admin page cleared it, usage "ended
without closing (a log-off, or its process was ended)" (18:08-18:13); a new *phnt session* after logging back in
started normally: **pass**. The log-off during a series: to do at the XL (it needs imaging).

**U8 The Phenom out of reach** (2026.12.04.1). Leave the Phenom UI running in the other account (or the instrument
off) and start `phnt session`. Pass: within a few seconds the session window shows the red line (cannot reach the
Phenom), and the chat's first answer after pairing says so before anything else.

Step 3 (2026.12.03.14), the client, from the Mac (and a Windows computer if one is at hand), with a session of the
second account running at the XL.

**U7 The client.** Install `phnt-client.mcpb` from the release in Claude desktop (USER_GUIDE.md 1a); add
`phnt-client.js` to one other app (1b). Pass: before pairing the tools are listed and `jobs` answers "pair first";
"Connect to the Phenom: <line>" pairs (the window says paired); a line with one fingerprint digit changed gives "the
code was NOT sent" and the code still works afterwards; `instrument`, then a small image through the chat, and the
go-ahead question shown word for word and answered by you; quit and reopen the app: still paired; End session in the
window: the next call says the session ended, pair again; with the Wi-Fi off: "cannot find the Phenom PC's name" or
"cannot reach"; "check the connection to <address>" shows the window's 16 digits.

Done on the Mac, 2026-12-03 (Nicola), before a session existed: the Python client as a config entry lists the 18
tools, answers "pair first", and `check_connection` gives the plain messages; the `.mcpb` failed to start under
Claude desktop's built-in Node until 2026.12.03.15 (diagnostic builds 1-4), then listed its tools and answered
`check_connection`, in local and linked chats.

**U7b The client installer** (2026.12.03.16), on a computer with ChatGPT desktop or Gemini CLI or LM Studio
(Mac: the one line in Terminal, USER_GUIDE 1b; Windows: `phnt-client-setup.exe`). Pass: it lists each app found
with "added"; `phnt-client status` shows the entries; the app, reopened, lists the phnt tools and answers "pair
first"; running it again says "already there"; `phnt-client uninstall` (Windows: *Settings > Apps*) removes the
entries and the app no longer lists them; the `.phnt-backup` files are the settings as they were before.

## Libraries and the empty holder (2026-12-09)

**V1 The libraries at the XL (2026.12.08.8 / 2026.12.09.1, the empty holder).** (a) The NavCam socket fit; (b) a
second request while one runs is refused; (c) a spectrum on the NiP face: fitted and plotted (matplotlib); (d) an EDS
grid at spot Point with its maps and overlays; (e) images at spot Image and Point and a 2 x 2 montage (Pillow,
tifffile): the stitch measures its overlaps.

**V2 Charge reduction in a study (2026.12.08.7).** setup.charge_reduction Low in an eds_point study: the question
says so, the vacuum switches, the spectrum says to compare with a reference under the same vacuum, high vacuum is
back at the end.

**V3 Settling and noise (2026.12.08.5).** A spot change before a spectrum: the beam settles (BEAM_SETTLE_S); a low
first repeat is said; images that are only noise are said.

**V4 After 2026.12.09.2 (the empty holder, its face in focus at WD 9.23 mm).** (a) The 2 x 2 montage at fixed_wd
9.23 mm again: `stitch.measured_pairs` 4 of 4; (b) the scale bar reads "200 µm", not a box; (c) a NiP spectrum's
plot: the Ni labels above their peaks; (d) a request giving only setup.wd_mm with focus.mode fixed_wd: the question
says "WD 9.23 mm"; (e) a request sent under the NavCam after one that started under the SEM: the question calls the WD "the
WD the Phenom was at when an earlier request started", not "last in focus".

**V5 After 2026.12.09.3 (the empty holder, WD 9.23 mm).** (a) The 2 x 2 montage at 700 µm fields: at least 3
of 4 pairs measured, the mosaic's features continuous across the seams; (b) a NiP spectrum after the vacuum has
settled: Ni L-l at 0.74 keV in the fit (no residual there), C small.

**V6 After 2026.12.09.4 (the empty holder).** (a) A montage sent right after a kV change (leave the UI at 5.3 kV):
the tiles have detail, or the first is retaken after the wait (`retaken_first_tile.after_wait`); (b) the NiP spectrum:
Ni L-l's model at the data's height.

**V7 Particles (a powder on carbon tape, under charge reduction Low).** (a) The stage moved by a NavCam image; (b) a
particles study: the grains outlined one by one (`_outlines.png`), a spectrum on each of the largest, those outside
the frame reached by the stage (`eds.by_stage`), the beam rastered on an insulator.

**V8 Kapton.** Uncoated: the light-element calibration refused (charging). Coated (Au/Pd or Pt ~5 nm): kept.

**V9 After 2026.12.09.5.** (a) Reload the holder, then a request with a move by an offset: it stops before moving
(`start_check`); sent again, it goes where its question says; (b) V7 (b) again on the baking soda: grains split,
spectra rastered, the stage reaching particles outside the frame and coming back.

**V10 After 2026.12.09.6.** V9 (b) again: the baking soda's particles split, spectra rastered, those near the
frame's edge brought in by the stage, the study ok even if one particle is skipped.

## Onto labt: the facility tests at the XL (ADOPTING_LABT.md step 13; 2026.12.09.13)

phnt's facility layer is labt's from 2026.12.09.9 (sessions, the window, the network panel, the admin page, the
certificate, labt-client). In this order, with the admin's own account first; a second account only from F5. Press
only the session window's buttons. Before: write down the fingerprint a session showed before the update (or the one
`~/.phnt-client/pins.json` or the browser has for the PC), and install phnt 2026.12.09.13 or later.

**F1 `admin init` again** (ADMIN_GUIDE section 1, *After the update*), in a console run as Administrator:
`phnt admin init`. Pass: `C:\ProgramData\phnt\tls` holds `phnt-cert.pem` / `phnt-key.pem` (no `cert.pem`); the
learned files and `session.json` are in `live\`; `icacls C:\ProgramData\phnt\live` still `BUILTIN\Users:(OI)(CI)(M)`;
a second run changes nothing.

**F2 The admin page**: *Start > phnt > phnt admin*. Pass: the limits with their names and units (highest kV, ...),
the kinds, every admin listed, the usage table with `beam_on_s`; a change to an account's row saved and in the
changes list.

**F3 A session's window** (the admin's account): *Start > phnt > phnt session*. Pass: labt's window with the
Phenom's rows (instrument, door, vacuum, beam, stage, EDS), the line and its QR code; **the fingerprint the same as
before the update**; no other window opens during a request (step 5.7).

**F4 Pairing with labt-client** from the Mac: install labt-client (USER_GUIDE section 1; both entries in turn: the
one for any instrument from labt's release, then `labt-client-phnt.mcpb` from phnt's own release), pair with the
line. Pass: the PC's pins kept from the phnt
client (no new certificate question); with the entry for any instrument, the answer asks for one restart of Claude
desktop, after which the Phenom's tools are listed; `study_format`, `instrument` and an image through the session;
the question in the chat and in the window, answered in the window (with `PHNT_CONFIRM=study` and two studies: a
Yes clicked as the second question appears is refused, saying the question changed); `panel_access` gives a link that opens the
browser panel on the session's port, with the latest picture.

**F5 Refusals** (a second account, allowed `image` only with a lower `kv_max`): a study over `kv_max` and a
`montage`. Pass: each refused in the policy's words, ending "ask the instrument's admin", with no `limits.` and no
`phnt profile` in the text.

**F6 The admin's own SSH requests while a user's session runs**: from the Mac's SSH entry (`phnt-mcp`), `instrument`
status and `jobs` while F5's session is open. Pass: they answer; a request of the admin's while the user's request
runs is refused naming the account.

**F7 End session during a request**: a `series` of about 1 min, then *End session* in the window. Pass: the chat
loses access at once; the series finishes and the Phenom is put back (exclusive access freed); the request's results
say the session ended during it; the window closes.

**F8 The usage page and CSV**: in the admin page, the session's line (minutes, requests, `beam_on_s` summed) and the
requests' lines; the CSV downloaded with the same columns.

**F9 A session ended by a log-off** (after installing 2026.12.10.2: labt 2026.12.10.3): open a session, log the
account off (Start > the account > Sign out), log in again, start a session. Pass: it starts (no "... has the Phenom
(a session since ...)"); the admin page's Usage shows the old session "ended without closing". Before this release,
the operator's way out: rename `live\session.json` in phnt's facility folder (`C:\ProgramData\phnt\live`) to
`session.json.stale`.

**F10 A request cut short by a log-off** (2026.12.10.3): start a `series` of a few minutes, log the account off
during it, log in again. Pass: `jobs` shows no one holding the Phenom (the request marked `interrupted`, its studies
finished before kept), and a new request starts at once, also when Windows has given the old runner's process id to
another process (nothing to do by hand: a stale `live\lock.json` is taken over).

## labt's request machinery at the XL (2026.12.10.4; white paper 11.3, item 8)

The runner's start, the lock, STOP and the go-ahead are labt's from 2026.12.10.4; Windows' own locking cannot be
tested elsewhere. Each through a paired facility session, then G1 and G2 once more over the admin's SSH entry with
the operator panel (`phnt panel`) open.

**G1 Yes at the PC**: an image with `PHNT_CONFIRM=request`; answer Yes in the session window (never from the chat).
Pass: the request finishes; its results' confirmation says where it was answered and the question's id; `jobs` then
shows no holder; `instrument.lock` and `instrument.lock.lock` are in `live\`.

**G2 STOP at the PC**: a `series` of about a minute, STOP in the window. Pass: `stopped`, the request's
`cancel.json` says by whom, the images taken before are kept and counted, no holder after.

**G3 A whole session with one measurement**, then F4-F10 as they are.

**G4 After G1-G3's fixes** (2026.12.10.5): open a session; the window shows "No request" (not yesterday's). A
`series` of 20 frames, STOP after a few: the window's "Studies done" says "0 of 1, 1 stopped", not failed;
`get_image` with the study's name returns its last frame. A second `series`, STOP during its focus: results.json
still has the study, `stopped`, `points_done` 0. Then a `particles` request with EDS: End session; the usage line's
`acquisition_s` is above 0.

**G5 An EDS grid with the beam kept parked between its spots** (2026.12.10.12 on): an `eds_grid` of 6 x 6 at 0.5 s
on a field with two phases side by side (a Cu grid on carbon tape, a steel particle on carbon). The element maps show
the field's structure: the Cu (or Fe) map bright where the image is, C where the tape is; a map with no structure,
every point alike, means the beam stayed on the first spot (.12 moves a parked spot without going back to the
scan, untried at the XL before). After it, the live view scans again, the Phenom UI is not locked. If .11 is to
hand, the same field with it: the maps alike.

**G6 An image, then the NavCam, in one request** (2026.12.10.18): `image` at the widest field, then `navcam`, then
an `image` again. All three done; no "the operating mode changed to SelectingNavCam (the Phenom UI?)" (at 22:52 on
10 Dec, with .17, the NavCam study stopped so). A switch in the Phenom UI during a request cannot be tried: phnt
holds exclusive access while a request runs, and the UI shows "Phenom locked, Locked by: phnt: run_..." (tried at the
XL, 23:42 on 10 Dec). The watchdog's mode check guards the moments phnt lets the access go (around a device switch)
and other PyPhenom programs; the fake XL's test covers it (tests/test_20261210_18.py).

Results at the XL, 10 Dec (2026.12.10.18, labt 2026.12.10.18): **G6 first part pass**, run_20261210_233658_5dce4f,
done, 3 of 3 (and run_20261210_232337_5ebe5e before it): `1_wide_before` 877 µm, autofocus WD 11.17 mm; `2_navcam`
31 s, 47 socket holes placing it on the stage (rms 0.23 mm, worst 0.55 mm); `3_wide_after` 877 µm, the same top-left
corner (-8.3756, -2.6840) mm as before the NavCam. 189 s in all, most of it the vacuum settling after the move back
under the SEM; live SEM, WD, field, contrast and brightness put back. Run through the client's generic tools, all
reaching the SEM with two other instruments paired. A switch in the UI during a request: not possible, the UI is locked by phnt's exclusive access (above).

Results at the XL, 10 Dec (2026.12.10.4): **G1 pass** (Yes in the session window; the confirmation by "the session
window at the PC" with its question id; no holder after), **G2 pass** (STOP in 0.21 s, 8 of 30 frames kept, cancel.json
by the window), **G3 pass** (End session ended the request too; usage beam_on_s 80); over SSH with the panel **G1
and G2 pass** (by "the panel", cancel.json `"by": "panel"`, 5 frames kept). Found and fixed in .5: STOP counted as
failed, an early STOP left no record, `get_image` by a series' name failed, usage acquisition 0 s for particles and
EDS, the window showed an earlier day's request.

## Sample exchange: the discovery probe (2026-12-17, before any code)

**X1 Unload and load with phnt watching.** At the Phenom PC, by the person who swaps the sample, no phnt request
running: copy `docs/discovery/scripts/load_unload_probe.py` to the PC and run it with phnt's Python,
`& "C:\Program Files\phnt\python\python.exe" load_unload_probe.py`. Type UNLOAD, swap (or reseat) the sample and
close the door, type LOAD. It writes `load_unload_<time>\results.json` and `console.txt` next to itself: send both.
What it answers: whether `UnloadSample()` and `Load()` return at once or when done, what they raise, whether they
need exclusive access, every mode on the way with its time, the door, the holder and the pressure, and where `Load`
leaves the sample (NavCam or SEM).

Run 1 at the XL, 17 Dec, 00:09 (from the NavCam, the door left shut, the sample not swapped): **`UnloadSample()`
returned after 4.0 s** without exclusive access (`Unloading` from 1.4 s after the call, `Loadpos` 0.1 s after it
returned); **`Load()` returned after 3.8 s**, without exclusive access (`SelectingNavCam`, then `LiveNavCam` 0.3 s
after it returned, 0.65 Pa: pumping). Both block until about done. **Load leaves the sample under the NavCam**, the SEM
beam blanked. The door read `Closed` throughout and the holder `Present`. Not shown: the door open, and unloading from
the SEM (the UI's took ~33 s, venting). In Standby `UnloadSample()` does not work (Nicola). The probe's wait for the
SEM after loading (which Load never selects) was its own bug: results.json was not written; fixed (it stops at the
NavCam and writes its files on Ctrl+C).

**X1b The same from the SEM.** Run 2 at the XL, 17 Dec, 00:17 (live SEM, 10.1 Pa): `UnloadSample()` **32.9 s**
(the beam blanked, `Unloading`, `Loadpos` 0.3 s after it returned: the UI's ~33 s), `Load()` **3.1 s** (`LiveNavCam`
0.1 s after, 0.74 Pa), both without exclusive access; 292 reads, slowest 0.5 s. The door read `Closed` and the holder
`Present` throughout: the door was not opened, as it opens only by its motor (the UI's button, Nicola).

**X1c With the door.** From the SEM, the probe of 17 Dec 00:25 or later: UNLOAD; OPEN (`OpenDoor()`, keep clear);
take the holder out and put it back (or swap the sample); CLOSE (`CloseDoor()`, hands clear first); LOAD. At OPEN
and CLOSE, SKIP goes on without the call. It shows how long the door's motor takes and whether its calls block,
the door's and the holder's reads while open and out, and whether Load needs the door closed.

Run 3 at the XL, 17 Dec, 00:25 (from the SEM): `UnloadSample()` **31.3 s**, `Loadpos` 0.2 s after. `OpenDoor()`
**returned at once** (0.04 s), the door read `Open` 0.3 s later. With the holder out it read **`Absent`** (type -1)
within ~2 s; back in, `Present` with the same id (0183a2111d0000d3). `CloseDoor()` **returned at once** (0.04 s); the
door read `Closed` **4.7 s** later (the motor), and **the XL began loading by itself** 0.2 s after that
(`SelectingNavCam` before `Load()` was called); `Load()` then returned in 0.01 s, `LiveNavCam` 0.5 s later (0.66 Pa).
None of the four calls needed exclusive access; 223 reads, slowest 0.74 s. So on the XL closing the door is the
load; the door calls do not block (wait on the door's reads); the holder read shows it out and back, by its id.

**X2 The exchange from phnt** (2026.12.17.1, at the XL, a session open at the PC as an admin): from the chat,
`sample_exchange` unload, from the SEM. The question shows in the session window (not answerable in the chat: try,
it is refused); Yes there. Pass: about 33 s, then the door opens by itself; `exchange.steps` has `unload_s` and
`open_door_s`. Swap the sample, then `sample_exchange` load with then="sem": Yes in the window; the door closes, the
XL loads by itself (`loaded_by_itself` true), the sample under the SEM; an image after it works. Then a facility
user's session: `sample_exchange` is not among its tools.

**X3 The window's buttons** (2026.12.17.2, labt 2026.12.17.1): in an admin's session window, **Unload sample** under
the SEM; click it: the question in the same window, Yes; at the loading position the button turns into **Load
sample**; swap, click, Yes: the sample under the NavCam. While a request runs (an image from the chat) no button. In a
user's session window no button.

**X1d On the Phenom Pure** (a manual door; once the Pure has its PyPhenom license, which phnt needs: not yet on
17 Dec): the same probe at the Pure, typing SKIP at OPEN and at CLOSE and moving
the door by hand. It shows whether `UnloadSample()` unlocks the Pure's door, whether its door reads `Open` while open
and its holder while out, and the Pure's times.

## Plot pages and the view window (2026.12.17.4, labt 2026.12.17.5)

**P1 A spectrum's page in the chat.** From the chat, an `eds_point` (one spot is enough). Pass: each spectrum in the
result has a `plot_file`; asked to show it, the chat fetches it with `get_file` and shows the page unchanged (no red
line saying the data changed); the readout follows the mouse in keV and counts, a drag zooms, two clicks give Δx and
y2/y1, a threshold lists the peaks, CSV downloads. The meta under the plot names the elements the result names. In a
facility user's session the same, and `get_file` on another account's request id is refused.

**P2 The view window at the PC.** Start > phnt > *phnt view* (and `phnt view --check` in phnt PowerShell first: Tk
and the data). With the session window open, run an EDS request from the chat. Pass: while it counts the line says
"... is counting", the newest finished spectrum drawn; when it ends, its spectrum within a second or two, the same
curves as its page. A second *phnt view* brings the first window to the front. The installer's update ends the window
(like the session's; the setup's log: `phnt-end.ps1: exit code`). From 2026.12.17.5 (labt 2026.12.17.7): a window
that outlived an update says so in red in its footer, and the next *phnt view* replaces it.

## The session's firewall rule (2026.12.18.1, labt 2026.12.18.2)

**F1 After the setup on the Phenom PC.** The admin page's *For users*: the firewall row passes (no "a block rule wins",
no "this PC is on a Public network"). In a Command Prompt: `netsh advfirewall firewall show rule name="phnt session"
verbose` shows two rules, Profiles `Domain,Private,Public`, Program `C:\Program Files\phnt\python\pythonw.exe` and
`...\python.exe`, LocalPort 8773. Then a facility user's chat connects through *phnt session* (U4), and starting
`phnt session` from phnt PowerShell brings no Windows firewall question.

## Phenom Pure UI Automation (Stage U1: `PHNT_MODE=ui`, 2026-12-21)

Single-repo UI Automation backend for the Phenom Pure (without a PyPhenom license), driven through the desktop-session
bridge (`phnt ui-bridge` or `phnt session` with `PHNT_MODE=ui`). Pre-requisite: `PhenomUserInterface` (1.10.6-rel) open
and visible in the same Windows desktop session, `comtypes` installed (`pip install comtypes`), and `PHNT_MODE=ui` set.
During a run, **do not touch the Phenom UI** (there is no exclusive-access lock in UI mode; the confirmation warns so).

**U1a Non-elevated `SendInput` check.** Open a **normal** (non-Administrator) PowerShell on the Pure PC (`BRKRSPC-SEM2`)
with `PhenomUserInterface` in Live SEM, and start `phnt ui-bridge --gallery "C:\Users\ferralis\Pictures"`. Pass:
`SetValue` + `SendInput(Enter)` on databar FW, `Esc` + `'O'` drawer toggle, and UIA-rect mouse clicks succeed with zero
`win32 error 5` (Access Denied / UIPI). If `PhenomUserInterface` runs elevated, note that `phnt ui-bridge` / `phnt session`
must match its elevation.

**U1b Bridge, `instrument status`/`discover`, and state classification.** With `phnt ui-bridge` running on the Pure PC,
run `phnt status`, `phnt instrument status`, and `phnt instrument discover` (locally or from the Mac over SSH with
`PHNT_MODE=ui`). Review and import the proposed Pure profile (`phnt profile import <proposal.json>`). Pass: `phnt status`
shows the live `ui_bridge` heartbeat; `instrument status` reads kV, spot preset, BSD detector, HFW, WD, pressure, and
`can_image: true` in Live SEM; in Live NavCam it reports `LiveNavCam` (`can_image: false`); in **Standby** and **Loadpos**
it reports `StandbyOrUnloaded` (`can_image: false`) and never clicks `EjectButton`.

**U1c Single `image`, detector/kV change, `FeiImage` TIFF, and full restore.** From Live SEM (e.g. 10 kV, Point, BSD Full,
844 µm FW), run an `image` study at `5.3 kV`, `spot: "Image"`, `detector: "Topo"`, `hfw_um: 500`, `size_px: [1920, 1080]`,
`frames: 4`. Pass: the confirmation warns that the Phenom UI is not locked; the drawer opens with `'O'`, selects 5 kV,
Image, BSD Topo, Medium, 1920×1080, closes with `'O'`, sets FW to 500 µm, clicks `AcquireButton`, and picks up the new
LZW-compressed TIFF from `C:\Users\ferralis\Pictures`. `preview.png` has the burned-in databar cropped cleanly via
`cropHint`; `results.json` metadata (`pixel_m`, `wd_m`, `kv`, `spot`, `detector`, `stage_m`) matches tag `34683`
(`<FeiImage>` XML); at the end every changed setting (`kV`, `spot`, `detector`, `HFW`, `averaging`, `acquire_size`) is
restored as found.

**U1d `focus` (auto) and NavCam -> SEM switch.** Defocus slightly in the Phenom UI and run a `focus` study (`mode: "auto"`).
Pass: `SemFocusButton` runs, `PhenomBusyIndicator` completes, sharp WD is read back (no XL-only before/after 512 px check
frames). Next, put the sample under the NavCam in the UI and run an `image` study with `select: "Sem"`. Pass: `MoveToSemButton`
switches to `LiveSem` and the image completes cleanly.

**U1e `series` and `particles` (and `calibration: grid`).** Run a 3-frame `series` (15 s interval) and a `particles` study
on a textured or powder sample. Pass: `series` reports drift and brightness cleanly across frames; `particles` segments the
cropped Pure TIFF and writes the annotated PNG and CSV.

**U1f Mid-acquire `STOP` and Stage U1 capability refusals.** Start a `3840×2160`, `frames: 16` (`High`) image and send
STOP (`cancel` in chat, panel STOP, or `phnt stop`) ~3 s into acquisition. Pass: `abort.json` causes the bridge to click
the visible `Cancel` button inside `TimedProgressIndicator` within ~1 s, acquisition aborts with no extra TIFF saved,
`study_status` reports `stopped`, and changed presets are restored. Separately, run `validate_studies` on XL-only studies
(`eds_point`, `montage`, `points`, `navcam`, `wake`, `charge_reduction`, `detector: "SED"`, `kv: 15`, `focus.mode: "curve"`):
every one is refused before any confirmation with a clear Pure UI capability message.

### Stage U2: Pure stage moves (`Arrow` / `Ctrl+Arrow`), `image.points`, and `montage` (`PHNT_MODE=ui`, 2026-12-21)

Re-run `phnt instrument discover` and import the proposed profile (`capabilities.stage_moves: true`, `limits.max_move_mm: 5.0`),
and raise `max_move_mm` on `phnt admin` to `5` mm.

**U2a Axis sign and Y-step verification (`image.points`).** From Live SEM, run `image` with `hfw_um: 500`,
`frames: 4`, and `points: [[0, 0], [250, 0], [250, 140.625]]` (16:9) or `[250, 156.25]` (16:10) — one `Right` 50% step,
then one `Up` 50% step. Pass: compare `<FeiImage>` `<samplePosition>` across `_p01`, `_p02`, `_p03` (in their `.json`
sidecars): `_p02 - _p01` is `(+250, 0) µm`, and `_p03 - _p02` confirms `ui.stage_y_sign` (`+1`) and that `Up`/`Down`
follow the live viewport `acquire_size_px` height/width ratio (`0.5625` on 16:9, `0.625` on 16:10); stage returns to
`_p01` at the end.

**U2b `move` and picked-pixel `move.image`.** Run a `move` (`x_um: 125, y_um: -75` — exercises optional fine-zoom pass
and HFW restore), then pick a recognizable feature on `U2a`'s `_p01.png` (`move: {image: "<req>/..._p01", at: [fx, fy], stay: true}`)
followed by an `image` at the new spot. Pass: the picked feature lands near the centre of the new image (verifies
`<FeiImage>` anchor promotion between requests).

**U2c `2×2` registered `montage`.** Run a `2×2` `montage` (`hfw_um: 500`, `frames: 4`, `overlap: 0.15`).
Pass: `plan.montage_step` snaps to `[400, 225] µm` (16:9) or `[400, 250] µm` (16:10) with zero temporary FW changes
during tiling; all 4 tiles acquire and `analysis.stitch()` measures all 4 overlaps with low residual (`< 2 px`) despite
the Pure's ~1.5° stage-to-image angle; mosaic `.tiff`, `.png`, and `_sheet.png` are written; stage and presets restore cleanly.

**U2d `calibration: stage_repeatability` (and `montage.relief: "topography"` refusal).** Run `stage_repeatability`
(`distance_um: 500`, `repeats: 2`, `hfw_um: 500`, `size_px: [960, 540]`) and verify `validate` refuses
`montage.relief: "topography"` (BSD segments absent on Pure UI).

**U2e Mid-move `STOP`.** Start a multi-step `move` (`x_um: 2000, y_um: 1000`) and send `phnt stop` ~1 s after confirming.
Pass: `abort.json` halts between arrow presses, `study_status` reports `stopped`, and `restore()` returns the stage back
to the starting field.

### Stage U3: 3D topographic imaging via the Topological imaging dial (from 2026.12.21.4)

With all four Pure BSD segments active on a sample with raised 3D features (e.g. faceted crystals on carbon tape), under
`LiveSem` via `phnt-pure` MCP (`phnt session` hosting `ui-bridge`).

**U3a Single-field (`1×1`) 3D topography and `SIGN_NS` sign check.** Run `{"1_topo3d": {"kind": "montage", "montage":
{"tiles": [1, 1], "relief": "topography"}, "acquire": {"hfw_um": 500, "size_px": [960, 600], "frames": 4}}}`.
Pass: `ui_win.set_topo_dial()` opens `SidePanel` via `<`, expands `Topological imaging`, clicks `0°` (`BSD 0°` =
`NorthSouth`) and `270°` (`BSD 270°` = `EastWest`) with closed-loop Databar verification, and restores `SidePanel` and
the starting detector cleanly; `relief.likeness_to_normal["EastWest"]` and `["NorthSouth"]` are both well below `0.7`
(no `one_direction` warning); `_eastwest.png`, `_northsouth.png`, `_height.png`, `_relief.png`, `_heights.npy`, and
`_3d.html` are written; visually verify that raised crystals appear high (bright) in `_height.png` and `_3d.html`
(confirming both `relief.SIGN_EW` and `relief.SIGN_NS` on real 4-segment hardware).

**U3b `2×2` 3D topographic `montage` and arbitrary `setup.topo`.** Run a `2×2` topographic montage (`tiles: [2, 2]`,
`overlap: 0.15`, `relief: "topography"`) and an image with `setup: {"topo": [135, 0.9]}`.
Pass: each tile acquires `All`, `EastWest` (`BSD 270°`), and `NorthSouth` (`BSD 0°`), stitches cleanly into the 3D
mosaic and `_3d.html`; the `setup.topo` image reads `BSD 135°` on the Databar and restores the starting detector cleanly.

## The installer

**I1 Install.** On the instrument PC, `phnt-setup-<version>.exe` from the release (SmartScreen: *More info > Run
anyway*), defaults. Pass: it finishes without an error; `install.log` (and the details page) says
`PyPhenom 2.1.0: C:\Program Files\Python312\DLLs\PyPhenom.pyd (found by folder)`; `connect.txt` opens with this
PC's name and your user. Then *Start > phnt > phnt PowerShell*: `phnt status` (`pyphenom` found, `python` 3.12.10)
and `phnt instrument status` as before.

**I2 From the Mac.** The check command from `connect.txt` in the Mac's terminal, then the entry from `connect.txt` in
the Claude app's config in place of the old one (it now runs the installer's Python), quit and reopen the app; T6.

**I3 Update and uninstall.** The next version's setup over this one: the profile stays (`phnt profile show`),
`connect.txt` is the same. Uninstall from *Settings > Apps*: the program and the PATH entry go, `%USERPROFILE%\phnt`
stays.

## Results

| Test | Date | Version | Result | Notes |
|---|---|---|---|---|
| U3d (penny) | 2026-12-21 | 2026.12.21.6 | **caught FW readback quirk -> fixed in .7** | BRKRSPC-SEM2 (`PHNT_MODE=ui`): `run_20261221_205551_c11166` (`13×21` `b_penny_3d`) verified `±8.8 mm` stroke, `a_center_focus` (`wd_mm 7.593 mm`), locked contrast (`1.19` on `t01_01`), and `0.19 s` mid-move `STOP` (260/0 watchdog, clean restore to `[0.06, -0.03] mm`), while tile 1 revealed Phenom UI leaving rejected `"2.500"` uncommitted in Databar `FW` after `Enter+Esc` while `Mag.` stayed at `205×` (`stage_m (-3.64, +3.82) mm` = `1301/2500` of planned `(-7.03, +7.32) mm`) -> fixed in `2026.12.21.7` via `Mag. × FW` + paired-field cross-check and immediate Edit revert |
| U3c (penny) | 2026-12-21 | 2026.12.21.5 | **date pass; 476-tile stress test -> fixes in .6** | BRKRSPC-SEM2 (`PHNT_MODE=ui` installed via `phnt session` + `phnt-pure` MCP): (1) `2×2` crystals (`run_20261221_165141_daf4c6`, `88.84 s`, 4/4 stitched `0.213 px`, 159/0 watchdog): seamless seams; (2) `4×3` 2024 US Lincoln penny date 3D topography (`run_20261221_171946_5ec89a`, 36 images across `All`/`EastWest`/`NorthSouth`, `4.47 × 2.12 mm`, `10 kV`, `15/17` overlaps stitched `0.66 px`, `likeness_to_normal {NS: 0.021, EW: -0.051}`, 528/0 watchdog): razor-sharp raised `2 0 2 4` digits; (3) `17×28` (476-tile) full-penny stress test (`run_20261221_183052_7e69ba`, 100 min, **11,868 / 0 watchdog reads**): Pass 1 finished 476/476, then Pass 2 transition timed out (`114 s`) revealing physical stage stops at `(-8.96, +8.83)` / `(-8.86, -8.87)` mm (`±8.8 mm`, not `±12 mm`), off-coin dark-corner auto-contrast saturating copper (`1.13 → 13.86`), and `set_hfw(1262 µm)` from `105 µm` stuck below WD's min-Mag floor -> all fixed in `2026.12.21.6` |
| U3b | 2026-12-21 | 2026.12.21.4+u3 (`835a79f` / `35d9762`) | **pass** | BRKRSPC-SEM2 (`PHNT_MODE=ui`): `2×2` stitched 3D topographic montage (`run_20261221_161037_fc7551`, `500 µm`, `960×600`, `4 frames`, `overlap 0.15`, `76.39 s`, 12 images across `All`/`EastWest`/`NorthSouth`, watchdog 164 / 0): `1759×1112` mosaic (`916.1×579.2 µm`), **4 / 4 pairs stitched at `0.182 px` residual**, `likeness_to_normal {"NorthSouth": -0.073, "EastWest": -0.168}`, `1_topo2x2_3d.html` (`0.54 MB`), clean home & preset restore. Re-run with `relief.align_slope()` (`run_20261221_162152_906e83`, `78.14 s`, watchdog 168 / 0) snapped inter-pass slope seams razor-sharp and revealed a dropped `Ctrl+Left` right after a coarse 50% `Arrow` step at `0.45 s` settle -> fixed in `7bb9b16` (`0.90+ s` coarse Arrow settle, `0.55 s` `Ctrl+Arrow`, `0.25 s` post-pass) |
| U3a | 2026-12-21 | 2026.12.21.4+u3 (`835a79f`) | **pass** | BRKRSPC-SEM2 (`PHNT_MODE=ui`): `1_topo3d` (`1×1`, `500 µm`, `960×600`, `4 frames`, `26.06 s`) + `2_dial135` (`setup.topo: [135, 0.9]`, `2.44 s`) in `run_20261221_160737_a0a6b3`: 2/2 ok, watchdog 71 / 0, clean `All`/High/`3840×2400` restore; `likeness_to_normal {"NorthSouth": 0.067, "EastWest": -0.097}`, `1_topo3d_3d.html` (`0.64 MB`). Pixel slope verification on saved PNGs: `BSD 0°` (`NorthSouth`) `corr(+dz/dv) = +0.5623`, `BSD 270°` (`EastWest`) `corr(-dz/du) = +0.5350`, `corr(EW, NS) = -0.0440` (orthogonal), saved `1_topo3d_height.png` high-pass correlation with `All` **`+0.5717`** (`crystals 123.7` vs `tape 97.5`, `+26.1` levels raised) — **live-verifies `relief.SIGN_NS = +1.0` & `SIGN_EW = -1.0` on real 4-segment hardware!** Preceding bring-up runs (`154347`, `155239`, `160231`) caught and fixed `_set_drawer(False)` `Esc+O` reopen (`7eac264`), Pure dial `0°=NS`/`270°=EW` + slope scale bar (`7b51b2d`), and `r_rim - 4 px` dial hit-circle inset + inward retry (`835a79f`) |
| U2e | 2026-12-21 | 2026.12.21.1+u2 (`74d17cd`) | **pass** | BRKRSPC-SEM2 (`PHNT_MODE=ui`): mid-move `STOP` (`run_20261221_142643_9bfec7`, `x_um: 2000, y_um: 1000`, `phnt stop` 1.5 s after confirm): stopped `0.03 s` after `STOP` during stage move (`state: stopped`), stage cleanly restored to home `[125.09, 60.794] µm`, watchdog 3 reads / 0 errors. Preceding unstopped run (`run_20261221_142447_2da760`) also verified the `2000, 1000 µm` coarse-zoom move in `7.92 s` (`error_um: 0.0`, watchdog 32 / 0) |
| U2d | 2026-12-21 | 2026.12.21.1+u2 (`74d17cd`) | **pass** | BRKRSPC-SEM2: `calibration: stage_repeatability` (`run_20261221_142324_2a1f26`, `distance_um: 500`, `repeats: 2`, `hfw_um: 500`, `960×600`, `4 frames`, `16.84 s`): returns `[-1.15, -1.33] µm` (`match 309.1`) and `[-1.48, -1.59] µm` (`match 477.1`), **`rms_um: 1.975 µm`**, **`max_um: 2.174 µm`**, watchdog 43 / 0. `validate` cleanly refused `montage.relief: "topography"` (requires NorthSouth/EastWest BSD segments) |
| U2c | 2026-12-21 | 2026.12.21.1+u2 (`74d17cd`) | **pass** | BRKRSPC-SEM2: `2×2` registered `montage` (`run_20261221_141609_417fe8`, `500 µm`, `960×600`, `4 frames`, `overlap 0.15`, `25.16 s`): `field_um [500.0, 312.5]`, `step_um [400.0, 250.0]` (0 mid-montage FW changes, 2.2–2.6 s/move), **4 / 4 pairs measured, 0 rejected, `residual_px: 0.179 px`** (`< 0.1 µm`), `tile_gains [0.994, 1.008]`, `1759×1100` mosaic + contact sheet + 3D relief HTML, clean `[0, 0]` restore, watchdog 66 / 0 |
| U2b | 2026-12-21 | 2026.12.21.1+u2 (`74d17cd`) | **pass** | BRKRSPC-SEM2: `1_move` (`125, -75 µm` fine-zoom, `error_um 2.13 µm`, `7.91 s`) + `2_pick` (`move.image` picking `[0.75, 0.25]` on `run_20261221_140639_67adf1/u2a_axes_p01`, `<FeiImage>` anchor promoted between requests, `error_um 0.07 µm`) + `3_verify` (`run_20261221_141850_a89476`): `<FeiImage>` center `(+125.09, +60.79) µm` vs target `(+125.00, +60.77) µm` (**90 nm X, 20 nm Y**), watchdog 48 / 0. Caught & fixed in `74d17cd` from first U2b try (`run_20261221_140919_c4effa`): `set_hfw` now sends `Esc` after `Enter` (so rejected/out-of-range values never linger uncommitted in `Edit[2]`), crosses `µm -> mm` via Databar `Mag.` fallback, and `plan_move_passes` runs sub-step moves in 1 same-direction pass |
| U2a | 2026-12-21 | 2026.12.21.1+u2 (`4b19486`) | **pass** | BRKRSPC-SEM2: first run (`run_20261221_135355_0cbb61`, auto NavCam→SEM + 3 points, 127 reads / 0 errors) revealed `Right` = `+250.00 µm` exact, `y_sign = +1`, and `Up` = `+156.25 µm = 0.50 × 500 × 0.625` matching the live 16:10 viewport (`3840×2400` vs 16:9 `3840×2160` earlier). Fixed in `4b19486` to derive `y_aspect` and `acquire_sizes` dynamically from the live viewport; re-check (`run_20261221_140639_67adf1`, `13.67 s`, 39 reads / 0 errors) measured ΔX = `+250.000 µm` (`0.00 µm` err), ΔY = `+156.2502 µm` (`0.2 nm` err), `ext = 500.0×312.5 µm`, clean `[0, 0]` restore |
| U1f | 2026-12-21 | 2026.12.20.5+u1 (`03e40a9`) | **pass** | BRKRSPC-SEM2 (`PHNT_MODE=ui`): `validate` refused `eds_point`, `montage`, `kv: 15`, `focus.mode: curve` with Pure capability errors; mid-acquire `STOP` (`run_20261221_113900_d8d0d3`, 3840×2160 High) aborted via `Cancel` in 0.5 s (`beam_on_s` 5.7 s of ~26 s, `state: stopped`, gallery TIFF count 121 -> 121, presets restored, watchdog 12 reads / 0 errors) |
| U1e | 2026-12-21 | 2026.12.20.5+u1 (`03e40a9`) | **pass** | BRKRSPC-SEM2: `particles` (`run_20261221_113255_d140d1`, 800 µm, 1920×1080, 4 frames) 200 particles (median 23.77 µm, area fraction 0.3774, CSV + outlines PNG, 4.19 s, watchdog 78 / 0); `series` (`run_20261221_113706_e3b40d`, 3 frames at 960×540, 8 s interval) drift 0.0274 µm (0.0905 µm/min, match 48.8), brightness −0.05 %, restored to High / 3840×2160 / 1240 µm, watchdog 41 / 0. Caught & fixed in `03e40a9`: `960×540` click missed during 0.65 s drawer open animation (`_set_drawer` now waits 0.9 s and verifies `toggle == "On"` before closing) |
| U1d | 2026-12-21 | 2026.12.20.5+u1 (`ec5d8ce`) | **pass** | BRKRSPC-SEM2: `select: Sem` from `LiveNavCam` (`run_20261221_111903_387085`, 31.4 s via `MoveToSemButton`); `focus: auto` (`run_20261221_113110_439091`, 4.66 s, WD 7.098 mm) |
| U1c | 2026-12-21 | 2026.12.20.5+u1 (`ec5d8ce`) | **pass** | BRKRSPC-SEM2: `u1c_topo` (`run_20261221_112620_ba108c`: 10 kV Point Topo, 500 µm, 1920×1080, 4 frames -> `extent_um [500.001, 281.25]`, auto-contrast ran, 5.25 s, full restore to All/High/3840×2160/1240 µm, watchdog 36 / 0); `2_5kv` (`run_20261221_113110_439091`: 5.3 kV Image All, 600 µm, 1920×1080, 4 frames -> `extent_um [600.0, 337.5]`, 5.23 s, full restore to 10 kV/Point/1240 µm, watchdog 82 / 0). Caught & fixed in `ec5d8ce`: poll until all changed presets (not just kV) read back on databar |
| U1a–U1b | 2026-12-21 | 2026.12.20.5+u1 (`a35a835`) | **pass** | BRKRSPC-SEM2, normal non-elevated PowerShell: `ui-bridge` in desktop session + `phnt` over SSH/second shell (`status`, `instrument status`, `instrument discover`, `profile import --who NF` reviewed). Caught & fixed live: NULL comtypes pointers (`cddc051`), `AcquireButton` in both NavCam and SEM (`27de4b0`), occluded left `LiveToolbar` `offscreen=True` + upfront busy heartbeat + UTF-8 BOM in CLI (`a35a835`) |
| V10 | 2026-12-09 | 2026.12.09.6 | **pass** | baking soda on j (run_20261209_152418_053632), charge reduction Low, 15 kV spot Point: 139 grains on 32 % of the field (the split outlines crystal by crystal), 10 of 10 spectra O, Na, C, all rastered (10 µm), 4 brought in by the stage and the stage back each time, none skipped; autofocus 6.20 mm |
| V9 | 2026-12-09 | 2026.12.09.5 | **pass** (a), (b) not passed | (a) run_20261209_144322_abbd2a: the stage under the SEM at (0, 0), 13.2 mm from the record: stopped before the move, the NavCam image kept, all put back; the next question named (0, 0); (b) run_20261209_144722_3d3400: the particle study ended on a raster outside the frame (fixed in 2026.12.09.6); the question still said 'parked' (fixed in 2026.12.09.6) |
| V8 | 2026-12-09 | 2026.12.09.4 | **pass** (refusal) | uncoated Kapton on h (run_20261209_135231_7dac96): the light-element calibration refused, the beam landing at 2.81 keV of 5, nothing kept. Also seen: dead time 0.0 at ~40 000 cps with 15 spectra read again (to look at) |
| V7 | 2026-12-09 | 2026.12.09.4 | not passed, then pass (a, b) | baking soda on j: (a) a move by an offset from phnt's record after a reload went 25 mm off into the empty socket 29 (run_20261209_132811_2f9fc0) and 100 'particles' were counted in its noise (both fixed in 2026.12.09.5); (b) by the NavCam image (run_20261209_133526_17c0f3): sharp crystals under charge reduction Low, autofocus 6.04 mm, 6 of 8 spectra Na, O, C; the grains touch (split from 2026.12.09.5), the raster ignored and 6 of 14 outside the frame (both fixed in 2026.12.09.5) |
| V6 | 2026-12-09 | 2026.12.09.4 | **pass** | run_20261209_132255_cff20c: a montage right after a kV change, its first tile black, right after one automatic contrast (the wait not needed), 3 of 4 pairs, 0.63 px; Ni L-l's model at the data's height |
| V5 | 2026-12-09 | 2026.12.09.3 | **pass** (a), (b) partly | (a) run_20261209_125440_ce8323: 3 of 4 pairs measured (the fourth weak), 0.68 px residual; the first try (run_20261209_125249_98f95d) took its tiles black: the first tile white after 5.3 -> 15 kV, black after the automatic contrast, the others taken with it (fixed in 2026.12.09.4); (b) Ni L-l fitted at two thirds of its height (0.22 of La from 2026.12.09.4); C ~25 wt % again with the vacuum settled: carbon on the face, not the reload |
| V4 | 2026-12-09 | 2026.12.09.2 | **pass** (b, c, d), (a) not passed, (e) not tried | run_20261209_122615_e4b733: (b) "100 µm" in the tiles' scale bars; (c) every label above its peak; (d) the question said WD 9.23 mm and the montage ran there; (a) 0 of 4 pairs again: the overlaps matched but lay ~14 µm off the stage (the image ~2 % smaller than the stage's move, turned ~0.7°), past the 10 µm cap (fixed in 2026.12.09.3); the NiP spectrum showed 25 wt % C (the vacuum still settling after the reload, 8.6 Pa) and Ni L-l unfitted (fixed in 2026.12.09.3) |
| V1 | 2026-12-09 | 2026.12.09.1 | **pass** (a-d), (e) not passed | (a) 46 sockets, rms 0.217 mm; (b) refused; (c) NiP 93.6 / 6.4 wt %, plotted, the labels low on sharp peaks; (d) maps and overlays, 4 low points inside a hole; one earlier grid failed at a point counted 4.40 s real for 1.0 s live (not cleared; counted again from 2026.12.09.2); (e) run_20261209_011038_60b7ac at WD 9.23 mm: snr 41-45, the mosaic seamless, but 0 of 4 pairs counted as measured (skimage measured exactly 0.0 px; fixed in 2026.12.09.2) and µ drawn as a box (fixed in 2026.12.09.2). Also seen: the question named 17.70 mm 'last in focus on this holder', a WD found at an earlier request's start (worded as such from 2026.12.09.2); setup.wd_mm with fixed_wd asked "WD None mm" (fixed in 2026.12.09.2). Spot Image gave about a twentieth of spot Point's X-ray rate on NiP at 15 kV (360 vs 7 400 cps) |
| V2 | 2026-12-08 | 2026.12.08.7 | **pass** | sample 6 and sample 5 under charge reduction Low: the switch took 2 min 16 s, the question and the spectra said so, high vacuum (Off) put back at the end |
| V3 | 2026-12-08 | 2026.12.08.5 | **pass** | noise-only images said; the beam settled 24 s before counting; a first repeat 7 % low said |
| S1 | 2026-12-08 | 2026.12.07.13 | pass (c) | featureless Kapton: the autofocus and a flat sweep both said so; a falling sweep set 15.43 mm (fixed in 2026.12.08.1) |
| S2 | 2026-12-08 | 2026.12.08.4 | **pass** (b), a film that charges | sample 5 (run_20261208_141420_e3384a; with copper tape run_20261208_144627_5475ae; at the tape's edge run_20261208_145809_23c651): all 13 spectra flagged (landing 2.1-2.9 keV of 5, the rate drifting up to 19 %), sample 6 beside it sound; the overlap warning named the fields charged an hour before (as designed). setup.charge_reduction was ignored in a plain study (fixed in 2026.12.08.6) |
| S2 | 2026-12-08 | 2026.12.08.4 | **pass** (a, b) | samples 3 and 4 (run_20261208_132458_e52545), 12 field spectra at spot Image: the fitted end 4.93-5.05 keV at 5 kV, none flagged; the first spectrum's first 10 s 6 % low (as S1 left a at 12:20: settling, from 2026.12.08.5); every image noise only at spot Image, and the focus curves flat on the film and at its edge (run_20261208_130009_427360, run_20261208_131716_27d0ac): said as noise from 2026.12.08.5; S3 purple a: 4 cps at 1.72 keV named Rb La (Si Ka from .5) |
| S2 | 2026-12-08 | 2026.12.08.3 | false flag (b), fixed in 2026.12.08.4 | the films reloaded, 5 kV spot Image: a pilot of 27 000 counts (run_20261208_121636_6fa50c) read the spectrum's end at 4.2 keV and was flagged; the 12 field spectra after it (150 000-200 000 counts each, run_20261208_121943_d02441) read 4.8-5.0 and were not. The threshold estimate falls with the counts on a light matrix: 2026.12.08.4 fits the continuum. The pilot's record then named the next request's overlapping field (as designed) |
| S2 | 2026-12-08 | 2026.12.08.1 | **pass** (b) | at spot Map the film charged parked and under a 20 µm raster (all flagged); a later request on that field named it (run_20261208_112955_eef201) and flagged 4.2 keV of 5 |
| S2 | 2026-12-08 | 2026.12.07.13 | not reached (b) | the S1 film at spot Point did not charge, parked or raster; the parked beam took O and N out of the film; redo at spot Map |
| S3 | 2026-12-08 | 2026.12.08.1 | refusal **pass** (b) | uncoated Kapton landing at 3.0 keV of 5: the calibration refused with the coating advice, nothing kept; the calibration itself waits for coated Kapton |
| S3 | 2026-12-08 | 2026.12.07.13 | not passed (b) | Kapton charged (landing 3.2 keV of 5); the calibration was kept (refused from 2026.12.08.1, file deleted); redo on coated Kapton |
| S4 | 2026-12-08 | 2026.12.07.13 | pass (c, status) | `beam_on_s` shown; the restore's time under the SEM not counted (fixed in 2026.12.08.1) |
| E4 | 2026-12-07 | 2026.12.07.12 | **pass** | (a)-(c) pass, (d) recorded: see E4 results (the bare holder); the question's distance from the NavCam's reading and image moves without mm: fixed in .13 |
| S1 | 2026-12-07 | 2026.12.07.12 | pass (a, b) | `eds.at_um` first under the NavCam, and named in the question; (c) not tried |
| S2 | 2026-12-07 | 2026.12.07.12 | pass (a) | raster on NiP: scale 0.1, the count rate within 1 % of a parked beam's; (b) not tried (no insulator) |
| S3 | 2026-12-07 | 2026.12.07.12 | pass (a, c) | composition in every spectrum; O Ka named V La at 5 kV (fixed in .13); no Cu on the holder: the films' Cu is copper phthalocyanine; (b) not tried (no Kapton) |
| S4 | 2026-12-07 | 2026.12.07.12 | **pass** (a, b) | 46 sockets, rms 0.20 mm; moves from the NavCam image land 0.14-0.6 mm from the holes (the nominal holder map the main part); `beam_on_s` not in study_status (fixed in .13) |
| T0 | 2026-11-23 | 2026.11.23.1 | pass | Python 3.12.2, PyPhenom 2.1.0 found by plain import (`C:\Program Files\Python312\DLLs`), mcp 2.3.0; installed from the GitHub zip; run as `python`. Venv not tried |
| T1 | 2026-11-23 | 2026.11.23.3 | not observed | no Standby during the watch: rerun with .5 |
| T2 | 2026-11-23 | 2026.11.23.1 | pass | live SEM, 15 kV, spot 5.1, WD 3.9 mm, HFW 620.75 µm; no read errors; `can_image`, `eds_ready` true. Found: vacuum not stable (target Off, 12.9 Pa) and SED NotAllowed without a warning; holder name `XL Manual Height` (fixed in .2) |
| T3 | 2026-11-23 | 2026.11.23.3 | not observed | watch of 180 s, 90 full reads every 2 s, 0.39 s mean / 0.92 s max, no read errors; the mode stayed `LiveSem` and EDS never read acquiring (nothing done in the UI, or missed between reads): rerun with .5 |
| T2 | 2026-11-23 | 2026.11.23.3 | pass | in the report: watch during a pump-down, 18.8 → 0.1 Pa in ~36 s, stable at ~50 s; SED `NotAllowed` → `Disabled` between 2.5 and 1.8 Pa; WD 3.3 mm, largest field 726.0 µm |
| T3 | 2026-11-23 | 2026.11.23.5 | pass | quick reads 0.17 s mean / 0.99 s max, full 0.40 s; two images (`AcquireSemImage` 53.6 s, then 0.5 s), an EDS spot spectrum (scan `Spot`, ~7 s): every read went on, except `Spectrometer.GetStatus`, refused while the UI's EDS held the detector (15 reads: `Access denied … is another application using it?`; a state from .6). A sample exchange: `Unloading` 33 s, `Loadpos` door open ~8 s, `SelectingNavCam` 3 s, `LiveNavCam`, `SelectingSem` > 40 s (0.65 Pa); the HFW range is refused outside NavCam/SEM (a state from .6). Largest field 1003.2 µm at WD 8.7 mm |
| T1 | 2026-11-23 | 2026.11.23.5 | pass | Standby set from Settings > Status at 5.5 s: instrument mode `Standby`, the operational mode still `LiveNavCam` for 20 s, then `Unavailable`; no read errors in Standby, `can_image` false. The reported pressure jumped to ~60 Pa and fell to 1.85 Pa by 92.6 s; `Operational` at 99.6 s after waking, `LiveNavCam` at 122 s, stable 0.1 Pa at 131 s. Quick reads 0.21 s mean, **6.0 s max** (during the transitions); full 0.55 s mean |
| T1 | 2026-11-23 | 2026.11.23.5 | not observed | no Standby in this watch (a sample exchange instead) |
| H7 | 2026-12-01 | 2026.12.01.10 | first try | the sample under the SEM: the live NavCam image refused with "the sample is not under the NavCam (LiveSem): select the NavCam in the Phenom UI, or ask for the overview" (as designed); the overview failed in phnt's preview: its pixels come as records of 3 bytes (fixed in .13). The studies ran in name order, not as written (the app's call arrived sorted): name order is now the rule |
| H7 | 2026-12-01 | 2026.12.01.17+ | **pass** | sample under the NavCam (LiveNavCam), one request `1_overview` + `2_navcam` (912 x 912): the Yes from the chat, both saved (TIFF, PNG, JSON) and shown, natural colours (the structured RGB pixels converted right), 1.0 s and 1.4 s; the empty XL holder, positions 1-36 and a-q readable. exclusive access taken and released; watchdog 5 reads, 0 errors |
| H8 | 2026-12-01 | 2026.12.01.17+ | **pass** | SEM view, the empty XL holder: a 2048 x 2048 image of 64 frames, the Yes from the chat, then the Claude app quit on the Mac while it ran (SSH connection gone). Reopened ~1 min later: `jobs` shows it `done`; image saved and shown (56.1 s, 87 watchdog reads, 0 errors), exclusive access released, the lock free. The runner outlives the chat. Timing: 0.21 µs/px holds (56.1 s = 64 x 2048² x 0.21 µs; 16 frames: 14.2 s); the estimate gave 86 s and 22 s, about 1.5x: worth tightening when timings are calibrated |
| H6 | 2026-12-01 | 2026.12.01.10 | pass | a request with 10 kV; No in the Mac panel: `not_confirmed` in ~3 s, no exclusive access, kV untouched, no watchdog started. A first try was answered Yes by mistake (it ran, 10 kV, and put 15 kV back): the panel's buttons were easy to mix up; from .12 No is first, apart from Yes, in its own colour |
| H5 | 2026-12-01 | 2026.12.01.9 | pass (differently) | two 2048×2048×16 images (14.2 s, 14.4 s; the Yes in the panel): selecting the NavCam in the Phenom UI during the image is not possible: while phnt holds exclusive access the UI shows a panel "the Phenom is locked by your process" and no button acts; both images finished; the watchdog (23 reads each, no errors) saw no mode change. So nobody can switch the sample away under a phnt image; the mode check stays as a second guard. Q3 corrected: exclusive access locks the operator's UI; phnt's STOP (chat, panel, phnt stop) is the way to interrupt |
| H4 | 2026-12-01 | 2026.12.01.6 | pass | a 2048×2048, 16-frame image (14.3 s; the Yes in the Mac panel): the Phenom UI shows phnt's exclusive-access message (corrected with H5: the UI is locked, see H5; Q3); the watchdog's own connection read 23 times without errors while phnt held the access; the Mac panel kept updating. The default dwell is ~0.21 µs per pixel (the estimate assumed 0.32) |
| H3 | 2026-12-01 | 2026.12.01.6 | pass (chat) | a 2048×2048, 16-frame image (~20 s); the Yes from the Mac panel; the acquisition began 14:14:43; STOP from the chat (cancel) a few seconds in; `stopped` at 14:14:49, about a second or two after the STOP, long before the image would have ended: AbortAcquisition ends a running SemAcquireImage, and other threads run while PyPhenom acquires (the watchdog read 10 times, no errors). Exclusive access released. STOP from the panel and `phnt stop`: to do |
| H2 | 2026-12-01 | 2026.12.01.6 | pass | on the XL (PyPhenom's simulator starts Off, and phnt never switches an instrument on: not usable for H2): an image at 10 kV, spot "Image": set and read back 10.0 kV and 3.3; put back to 15.0 kV and 5.1 at the end; ~40 s from the Yes to done, nearly all the two kV changes (the image 0.79 s); watchdog 15 reads, no errors; the image noisier (less current) and a little soft (focus not redone after the kV change). Q2: SetSemHighTension takes the sign GetSemHighTension reports (negative) |
| H1 | 2026-12-01 | 2026.12.01.6 | pass | from the Mac's Claude app: a 1024×1024, 2-frame image at the current spot (620.75 µm field, 15 kV, spot 5.1, WD 5.67 mm); the runner detached from the SSH session; the Yes given in the Mac panel; acquisition 0.66 s, the request 5 s from the Yes; TIFF, PNG and JSON written; exclusive access taken and released; watchdog reads without errors. PyPhenom's Image gives its pixels to numpy (Q25: yes). The first try was white: the sample was out of focus (the image was taken like that), refocused in the Phenom UI. The Mac's app first ran an old pip copy of phnt (2026.12.01.1) in C:\\Program Files\\Python312: its entry now runs the installer's Python |
| H0b | 2026-12-01 | 2026.12.01.6 | pass | `phnt panel --ssh` on the Mac shows the SEM's state, fed by the PC over SSH |
| H0b | 2026-12-01 | 2026.12.01.6 (Mac) | first try | the window opened and connected over SSH; the PC still had .5 (no `panel-feed`): the error was shown; install .6 on the PC |
| H0 | 2026-12-01 | 2026.12.01.6 | pass | the panel on the PC shows the SEM's state as the Phenom UI does and follows its changes |
| I1–I3 | 2026-12-01 | 2026.12.01.4+ | pass | the installer on the XL's PC: installed with its private Python 3.12.10, which loads PyPhenom 2.1.0 from `C:\Program Files\Python312\DLLs` (found by folder, from the file alone); `connect.txt` with the PC's name and the user; the Mac's app on the installer's Python (I2); update over it and uninstall (I3). The finish page's texts overlapped (fixed in .5) |
| T6 | 2026-12-01 | 2026.12.01.1 | pass | the Claude app on the Mac over SSH: `instrument` (XL in Standby: `can_image` false, `eds_ready` false, one warning, no read errors) and `validate_studies` (a 32×18 `eds_grid` at 0.5 s: ok, 6.8 min, a warning that the WD is checked at run time). The first try used `nx`/`ny`: the error named the allowed keys (`grid`, `area`). The app had first loaded the entry with the placeholder host ("hostname contains invalid characters"): quit and reopen after editing |
| T6 | 2026-12-01 | 2026.11.23.7 | SSH pass | from the Mac: `instrument status` over SSH works (PyPhenom and its license found; XL in Standby, no read errors). `py -3.12` pointed to a missing per-user Python: use the full path. The app: to do |
| T4 | 2026-11-23 | 2026.11.23.7 | pass | proposal reviewed and imported by NF (limits as proposed); `profile show` reports `reviewed` true |
| T4 | 2026-11-23 | 2026.11.23.2 | discover pass | rerun with .2: no warnings, no changes in the proposal, vacuum stable 0.1 Pa, SED Disabled. Import after reviewing the limits |
| T4 | 2026-11-23 | 2026.11.23.1 | partial | discover ok, properties identical to the probe; the proposal narrowed `ranges.hfw_um` to 755 µm (the max at WD 3.9 mm): fixed in .2; discover again with .2 before importing |
| T5 | 2026-11-23 | 2026.11.23.3 | pass | the simulator connects; it reports holder `XL1 Motorized Height`, 42 Pa, 5.3 kV, `can_image` false; it refuses the spectrometer (`Missing license: Spectroscopy`) and the features (`500 resolve: No such host is known`) |
| T6 | | | | |
| J0 | 2026-12-01 | 2026.12.01.19 | **pass** | grooved metal with holes, HFW 700 µm: (500, 0) µm then (0, 0): both read back with the same (3.4, 3.3) µm offset (the start was left by the UI; a backlash-corrected approach lands there), the hole shifted by ~0.73 field (~510 µm); stage back at the start (with that 4.7 µm). Stage +x moves the view right. Note: an image without points is taken where the stage is (the first try's second image would have repeated the moved spot; given (0, 0) instead) |
| J1 | 2026-12-01 | 2026.12.01.19 | **pass** | (0,0), (200,0), (200,200) µm at HFW 300 µm: all read back exactly (start left by a corrected move); fields join as expected; **stage +y moves the view up in the image** (the image's y runs down) |
| J2 | 2026-12-01 | 2026.12.01.19 | **pass** | defocused in the UI (WD 9.977 mm): autofocus 8.2 s to WD 10.152 mm, the image sharp; WD put back to 9.977 |
| J3 | 2026-12-01 | 2026.12.01.19 | **pass** | focus curve ±0.4 mm, 21 steps, HFW 50 µm: 6.1 s (0.29 s a step), peak ~20 % above a flat baseline, ~0.15 mm wide, refined to WD 10.163 mm (0.011 mm from the autofocus); the image sharp |
| J4 | 2026-12-01 | 2026.12.01.19 | **partial** | points ±9 mm (18 mm moves, ~1 s each) and STOP from the chat, twice: STOP took effect at the next check (the log: watchdog STOP 20:33:25, stopped 20:33:25; the extra points were the chat's own delay), the stage back at the start. Whether `Stop()` halts a move mid-way: not seen (moves too fast to tell by eye; the log then had no line for it). Also: the stopped points study had no results (fixed in .20: points kept; `stopped_during` and `stop_calls` recorded) |
| J5 | 2026-12-01 | 2026.12.01.19 | **fail (fixed in .20)** | from LiveNavCam: the question named the switch, the sample went under the SEM and back under the NavCam (~80 s in all), but the image was white (taken before contrast/brightness were set for the SEM). .20: the Phenom's auto contrast/brightness after the switch, values put back at the end |
| J6 | 2026-12-01 | 2026.12.01.19 | **fail (fixed in .20)** | SED Disabled: switched on, an image taken, switched off at the end, but the SED image nearly black (the BSD's contrast). The question did not name the SED. .20: auto contrast/brightness when the SED comes on or the detector changes; the question names the SED |
| J7 | 2026-12-01 | 2026.12.01.19 | **pass** | (0,0), (1000,0) x 2, (0,0), HFW 100 µm: the three images at the start identical to the eye (well under 1 µm: 0.1 µm a pixel); read-back the same (1.7, -1.9) µm each time (the UI-left start, as J0). Q5 answered: BacklashOnly repeats sub-µm |
| J5 | 2026-12-01 | 2026.12.01.20 | **fail (fixed in .21)** | the question named the switch and the automatic contrast; the switch both ways worked and contrast/brightness were put back, but the image was pure noise (the automatic contrast found no signal: contrast 131, normally 2.66). The Phenom UI showed "SetSEMViewingMode: Access denied, system in use by phnt": with exclusive access held, the UI could not start the live scan after the switch. .21: exclusive access let go during a switch, taken again once a test frame shows the sample |
| J5 | 2026-12-01 | 2026.12.01.21 | **fail (fixed in .22)** | exclusive access let go for the switch (no "Access denied" this time), but the image still noise; results.json: beam Unblanked, the signal check found no detail in 60 s, and the image's WD 3 mm (the NavCam view's reading; the sample in focus at ~10 mm). .22: after the switch, the WD remembered for the holder or found by a focus search |
| J5 | 2026-12-01 | 2026.12.01.22 | **fail (fixed in .23)** | the switch worked; the study failed after 38 s: "SetSEMHFW: 0.000711612 out of range (Max 0.000664973)": the focus search set fields chosen at one WD at another (the largest field grows with the WD: 755 µm at 3.9 mm, 877 at 6.3, 1098 at 10.5). .23: every field kept inside the current range |
| J5 | 2026-12-01 | 2026.12.01.23 | **fail (fixed in .24)** | the question named the focus search; switch fine, no field error; the image still noise (contrast 131): the search could not have found focus in noise either. In NavCam mode the SEM's device mode reads Blank: a switch through PyPhenom leaves it Blank, and the UI's SetSEMViewingMode (refused in .20) is what starts the scan. .24: phnt sets the viewing mode to Imaging itself after the switch and waits for the SEM to report Imaging |
| J5 | 2026-12-01 | 2026.12.01.24 | **pass** | NavCam position moved onto the holder's metal by Nicola (the earlier runs were at the empty centre hole "i": noise whatever the settings). The SEM was Imaging after the switch (.24's start not needed); the WD read 3.0 mm after the switch (10.104 in the UI): the focus search found 10.075 mm (peak/median 3.8, 66 frames, 22.7 s), signal at once (corr 0.93); the image sharp, automatic contrast 2.41; everything put back, the sample under the NavCam again. Found: under the NavCam the stage reads a fixed (0.007, -0.014) mm (the same spot: (-0.107, 7.661) mm under the SEM): fixed in .25; the image at 22.7 Pa (pumping down after the switch): .25 waits for the vacuum |
| J6 | 2026-12-01 | 2026.12.01.24 | **fail (fixed in .25)** | high vacuum (0.10 Pa), SED Disabled: the question named the SED; switched on and off; the BSD image fine; the SED image black, its automatic contrast 2.29 (the BSD's): the automatic contrast works on the live view's detector, still the BSD. .25: the live view put on the SED first, and back at the end |
| J6 | 2026-12-01 | 2026.12.01.25 | **pass** | high vacuum, SED Disabled, on the holder's metal: the BSD image as before; for the SED study the live view put on the SED, the automatic contrast 4.45 (the SED's own; the BSD's ~2.4), the SED image a proper secondary-electron image (groove edges bright on one side, relief on particles and a flake); at the end the SED switching off, the view back on All, contrast and brightness as found |
| J4 | 2026-12-01 | 2026.12.01.25 | **pass (STOP at the end of a move)** | 12 points ±9 mm from (-0.11, 7.66) mm, STOP from the chat after point 1: stopped at point 3 of 12, the three points kept in the results (`points_done` 3 of 12, their files), the stage home. No `stopped_during` for the third time in three runs: the STOP is acted on when a move ends, most likely because PyPhenom's MoveTo holds Python's lock while the stage travels (the watchdog cannot run meanwhile). So `Stop()` is never reached mid-move from phnt; a STOP waits for the move to end, under ~1.3 s for 18 mm. The same target read back the same each time ((8995.13, -4.25) µm) |
| J5 | 2026-12-01 | 2026.12.01.25 | **pass (from memory, with moves)** | from the NavCam: the question named the remembered WD (10.18 mm); the start taken under the SEM ((-0.112, 7.657) mm, not the NavCam's fixed reading); (300, 0) and (0, 0) µm images both sharp, the start image the same field as J5's and J6's (the flake bottom right), the moved one shifted 300 µm; at the end the stage home under the SEM, then the sample under the NavCam, the WD, contrast and field as found. 127 s for the first study (switch, vacuum, checks), 1.5 s for the second |
| K0 | 2026-12-02 | 2026.12.01.26 | **partial (fixed in 2026.12.02.1)** | from the NavCam on the holder's metal: switch, remembered WD, 9 tiles (corrected moves, read-back errors 0.8-6.5 µm), the mosaic 2811 x 2805 px, everything put back; 137 s (about 80 s the switch). 11 of 12 overlaps measured, but the residual 14.6 px (one false match: brushed metal, grooves along the side-by-side seams) and bands at the seams (the BSD's shading). 2026.12.02.1: false matches rejected, shading flattened when the overlaps confirm it |
| K1 | 2026-12-02 | 2026.12.02.1 | **pass** | 5 x 4 tiles over 2 x 1.5 mm from the NavCam (the Yes in the panel): 20 tiles, read-back errors 1.8-5.9 µm, autofocus at tiles 1, 5, 9, 13, 17 (WD 10.155 mm, 10.104 at the last; 4-9 s), the mosaic 2289 x 1840 px at 0.977 µm/px, 31 of 31 overlaps measured, none rejected, residual 1.47 px, flat field kept; no visible seams (the dark grooves at the lower middle are in the tiles themselves: tile 3,2's right edge shows them starting); everything put back. 190 s in the study (229 s with the switches) against an estimate of 44 s: the time per move raised in 2026.12.02.2, and each tile's time now split in the results |
| K2 | 2026-12-02 | 2026.12.02.1 | **partial (fixed in 2026.12.02.4)** | from the NavCam on the holder's metal, the Yes in the panel: 10 images 15 s apart (each 0.5 s; t 0.5-135.6 s), exclusive access let go during the waits, everything put back; 262 s in the study (the switch, the remembered WD 10.10 mm). The images soft (no focus block: the WD from memory, good to ~0.1 mm, not enough at 50 µm) and the drift wrong: 7.3 µm reported (3.25 µm/min) with matches 6.5-8.6, while images 1 and 10 look the same. Brightness +5 %. 2026.12.02.4: autofocus once after a switch for a field under 200 µm; drift on binned, low-passed frames. To repeat with .4 |
| K2 | 2026-12-02 | 2026.12.02.5 | **pass** | again, near the same place (Nicola focused there in the SEM, WD 10.316 mm: no switch, so no autofocus by phnt, as meant), Yes in the chat: 10 images 15 s apart (0.51-0.60 s each), the drift steady and one way: 0.19, -0.41 µm over 135 s (0.20 µm/min), as images 1 and 10 show (the features ~9 px up, ~4 px left at 0.049 µm/px); brightness +3.6 %; HFW put back. `spread_um` 49.9 µm on image 3: a wraparound in the measure (fixed in the next version); `match` 7.2 throughout: not informative on such frames |
| K3 | 2026-12-02 | 2026.12.02.5 | **pass** | no TEM grid: a vernier-type scale with ticks both ways (Nicola: 'each bar is 5 µm apart'). Pitch 5 at HFW 50 µm: refused (x ticks 133.0 px = 6.49 µm, y ticks too few: 2 of 4). The Phenom UI's own TIFFs (its pixel size) gave 6.51 / 6.45 µm: phnt and the UI agree; the '5' on the scale is a vernier label. Pitch 6.5 at HFW 180 µm: lines 23 / 11, pixel 0.175939 against 0.175781 reported (-0.09 %); stage moved 50 µm (read back; 45 asked) in x and y, the image saw 50.37 and 50.36 µm: scale 1.007, so the stage independently puts the ticks at ~6.55 µm and the Phenom's magnification within ~1 %; stage axes at -9.98° / -9.68° to the image = the UI's scan rotation (TIFF: -0.1768 rad = -10.1°). Pitch 13 (doubled): refused, 'lines midway between them: the grid's pitch looks like 6.5 µm'. Next version: the question gives a move under 1 mm in µm (it said 0.04 mm for 45 µm); a refusal names the spacing found |
| K4 | 2026-12-02 | 2026.12.02.5 | **pass** | HFW 180 µm on an area without a repeating pattern (Nicola moved there after the question; the runner starts from where the stage is when it starts), Yes in the chat: 5 moves of 1000 µm and back (backlash-corrected), image matches 48-53. Returns seen in the image: (-0.70, 0.03), (-0.60, -0.49), (-0.47, -0.31), (-0.60, -0.12), (-0.59, -0.13) µm: max 0.78, rms 0.66 µm; mostly one steady offset (~0.6 µm in x) with ~0.1-0.2 µm scatter. The stage's own read-back said (-1.25, -0.25) µm every time (0.25 µm steps). 12.6 s for the 10 moves (~1.2 s per mm move). Restored |
| K5 | 2026-12-02 | 2026.12.02.5 | **fail (fixed in 2026.12.02.6-.7)** | rough agglomerates (~10-400 µm) on carbon, bright scan bands across the background. HFW 400 µm, min 2 µm: 109 'particles', mostly bright crumbs on the big ones (median 3 µm), the big ones split along their shaded sides or dropped at the edge (23). HFW 850 µm (the widest at this WD), min 10 µm: 32 kept, 32 at the edge; the lit parts outlined, the shaded sides and the band rows wrong. Otsu's threshold (83) falls between a particle's lit and shaded sides, and the bands are as bright as the shaded sides. 2026.12.02.6, as an option from .7: `particles.threshold: "low"` (each row's background taken out, the threshold halfway between the background and Otsu's) and small holes filled: on K5's wide image the particles inside the field outlined whole (touching ones together) |
| K5 | 2026-12-02 | 2026.12.02.5 | **pass (clusters)** | tungsten powder on carbon (faceted crystals 1-15 µm, in clusters), HFW 200 µm, 2048 px, min 1 µm, Yes in the chat: 67 kept, 22 at the edge, 124 under 1 µm; median 2.35 µm, d90 19.5, max 37.7 µm (clusters); the outlines on the clusters. Touching crystals come out as one cluster (no splitting of touching particles yet). 2026.12.02.6's halfway threshold merged them into chains on the preview; 2026.12.02.7: Otsu by default again (62 on the preview, the clusters outlined whole), the halfway one as `threshold: "low"` |
| L0 | 2026-12-02 | 2026.12.02.7 | **partial (fixed in 2026.12.02.8)** | tungsten powder on carbon, HFW 200 µm, 15 kV, spot 5.1 (Map), WD 6.8 mm, Yes in the chat: an image, then a field spectrum, 4.02 s live, 71,167 counts (17.7 k per live second), dead time 12.6 %; W M (5240 net cps), W La and Lb, C, O labelled; the axis offset the strong lines show -17.2 eV; the scan mode put back (`restored.scan`). Wrong: a small peak at 1.38 keV named Se L and one at 9.96 keV Ge K: W M-zeta and W L-beta2, missing from phnt's table. 2026.12.02.8 adds the heavier elements' weaker lines |
| L0 | 2026-12-02 | 2026.12.02.11 | **partial (fixed in 2026.12.02.12)** | the same field again: 4.00 s live, 77,088 counts, dead time 13.0 %; every peak named right (W Ma, Mz, Mg, La, Lb, Lb2; C Ka, O Ka; no Ge); the axis offset seen -15.2 eV; restored. The elements still listed Se (78.6 net cps) from the fit's residual at W M-zeta (stronger than the table's weight). .12: a residual on a known element's line is not another element |
| L2 | 2026-12-02 | 2026.12.02.11 | **fail** | the same field: 4 spots on the image (a large W crystal, another, the fine W grains at y = 0.379 (L3: outside the 16:9 live view), bare carbon), 2 x 2 s each; the spots' marks where asked; the scan mode put back. But the spectra alike: W M 5,355 / 7,014 / 7,497 / 5,458 net cps and C 2,326 / 1,442 / 1,703 / 2,097, carbon included; totals 17.9-23.0 k cps, like the field (17.7 k): the beam was not parked, or not long enough; the lower spots (more W in the image below) more W, as if the field had been shifted. Repeats steady (spread at or under the counting noise). A weak peak near 2.35 keV at spot 3 named Pb M (could be S Ka): doubtful. 2026.12.02.13 reads the parking back and waits 0.5 s: to repeat |
| L2 | 2026-12-02 | 2026.12.02.13 | **fail (diagnostics in 2026.12.02.14)** | the same 4 spots; the first try ended 'answered No (None)' after the Yes in the chat (an unreadable answer file counted as No: fixed in .14); the second ran: `beam` read back Spot at each centre, frame 1024 x 1024, within 0.53-0.56 s, the SEM mode Imaging; the spectra as before (W M 5,361 / 7,100 / 7,573 / 5,568, C 2,479 / 1,517 / 1,756 / 2,038 net cps). Next: the live view's structure while parked (.14) |
| L2 | 2026-12-02 | 2026.12.02.14 | **fail, cause narrowed** | the Phenom UI's own spot on bare carbon: C 78.6 %, O 21.4 %, no W (17.7 k cps): the UI parks the beam. phnt, a new field, spots on carbon (0.105, -0.178), a W crystal (0.301, 0.145), carbon (0.428, -0.207), 2 s each: W M 6,814 / 5,400 / 5,695, C 2,558 / 2,741 / 2,089 net cps: the field's mix everywhere; the scan mode read Spot (0.55 s), the live image copy all zeros. phnt set the spots in the image's frame (1024 x 1024), the UI in the live view's: 2026.12.02.15 uses the live frame |
| L2 | 2026-12-02 | 2026.12.02.15 | **hang (fixed in 2026.12.02.16)** | 1_live (spots in the live view's frame) then 2_image: the runner hung at 1_live's first spot (carbon) from 13:34:59 in `SemGetLiveImageCopy(1)`, waiting for a live frame: the beam parked (in the live frame), so none came. STOP did not reach it (a PyPhenom call holds Python). The process ended by hand; the Phenom kept its exclusive access (scan mode Spot at the spot), which neither `ReleaseExclusiveAccess` nor `GetExclusiveAccess` with the same message from a new connection could free: PC rebooted; then 'analysis mode' (the beam still parked, 'SEM busy' to every change) until the Phenom software was restarted (user manual). .16: the check removed, the beam unparked after each spot. To repeat: the spots' spectra in the live frame |
| L2 | 2026-12-02 | 2026.12.02.16 | **fail** | a new field (spot size set to 5.1 by phnt, 3.3 put back): 1_live (spots in the live view's 1440 x 810 frame) and 2_image (1024 x 1024), the same 3 spots (carbon, a W cluster, carbon), 2 s: C 5,035 / 5,771 / 4,452 and 3,943 / 5,481 / 5,535, W M 4,643 / 3,994 / 4,950 and 4,730 / 4,282 / 4,829 net cps: the field's mix everywhere, the cluster least W; `beam` Spot, `supported` true, unparked after each (Imaging). A 10 s spot on carbon the same (C 5,142, W M 4,925). The UI's live view showed the lock banner and a still image, no spot marker. .17: `eds.method` to compare the counting calls |
| L2 | 2026-12-02 | 2026.12.02.17 | **fail, cause found (fixed in 2026.12.02.18)** | the three counting methods on two spots (carbon, a W cluster), 2 s: phenom C 5,151 / 5,037, W M 4,863 / 4,112; sync C 5,056 / 5,778, W M 4,942 / 4,375; detector C 5,022 / 5,503, W M 4,725 / 4,295 net cps: the field's mix with every method. Then the scan read while the Phenom UI's own spot counted on carbon (27 k counts, C and O only): Spot, **scale 0.0**, 128 x 128, 1 frame, detector All, centre (0.004, 0.119); phnt's: Spot, scale 1.0, 1440 x 810, 16 frames. The scale is the scan's extent: phnt's beam still scanned the field. .18 parks as the UI does |
| L2 | 2026-12-02 | 2026.12.02.18 | **pass on carbon; W spot low** | a new field (W clusters on carbon, WD 6.73 mm, spot 5.1), 4 s live each: spot 1 on bare carbon (-0.005, -0.006): **C 14,474, O 1,456 net cps, no W** (73,549 counts in 3.40 s live): the beam parked (Spot, scale 0, 128 x 128, 1 frame read back; frame_px 1440 x 810); spot 2 in a W cluster (-0.339, -0.051): W M 78, W L 14, C 43, O 15, Al 13 net cps, only 2,068 counts in 4 s (the cluster's own crystals likely shadow the detector at that point; Al could be the stub). The scan put back each time (Imaging, 1440 x 810, scale 1, 16 frames). Dead time read 0.0 on both: .19 reports `real_s` to check. Next: a spot on a large W crystal's top face |
| L2 | 2026-12-02 | 2026.12.02.20 | **pass** | the same field, 4 s live: spot 1 on a large W crystal (0.211, 0.243): W M 32,915, W L 3,346, O 1,168, C 387 net cps; 350,262 counts, 4.06 s live, 5.60 s real (dead time 27.5 %); spot 2 in the W cluster (-0.339, -0.051) again weak: W M 114, C 39, Al 17, O 16 net cps (2,308 counts: shadowed by its own crystals); spot 3 on carbon: C 15,764, O 1,019, no W. The beam parked each time (Spot, scale 0) and the scan put back. Misnamed on the crystal: S (112 cps; W M2-N4, 2.28 keV) and Sb (135 cps; the pile-up of W Ma + Mb at 28 % dead time): fixed in 2026.12.02.21. Open: spots 2 and 3 read real time = live time (3.402 s for carbon, twice, at 22 k cps; 4 s asked) |
| L1 | 2026-12-02 | 2026.12.02.21 | **partial** | W on carbon, 15 kV, 3 x 10 s over the field, twice: offset 16.72 / 16.68 eV, gain 0.999759 / 0.999848 (0.9 eV apart at 10 keV), ~19,500 cps (repeats within counting noise), dead time 7 %; kept at 15.0 kV. But only W La and O Ka used (W Ma crowded by Mb, C Ka under 0.5 keV shown: +3 eV), so rms 0.0 means nothing, and `line_table` empty (PyPhenom's line names): both fixed in 2026.12.02.22 |
| L1 | 2026-12-02 | 2026.12.02.22 | **fail (rms)** | the same: 5 lines used (W La, Lb, Lb2, Lg1, O Ka; W Ma and Mb crowd each other; C Ka shown, +4 eV): offset 15.71 eV, gain 1.000347, rms 5.67 eV; W Lb2 off by 11.6 eV (on W Lb's tail), W La by -5.0 (La2 not in the table). `line_table` filled: PyPhenom against phnt, W La -3, Lb -5, Ll -3, Lb2 -1, Lg1 -1, Ma +4, Mb +1.3, Mz +3, Mg +7, C Ka +3, O Ka -1 eV (over the 2 eV asked: to decide which table phnt keeps). 2026.12.02.23: La2 and the 2 FWHM rule for weaker lines |
| L6 | 2026-12-02 | 2026.12.02.22 | **unclear** | 6 spots, 5 s live; STOP sent a few seconds after the third began (16:17:12): stopped after the fourth (16:17:34), the four kept, the scan and settings put back; no `stopped_during` (STOP took effect between spectra, or late). The field had moved since L2: spot 1 (carbon before) W, C, O and **Se** (65 cps), spot 2 (the W crystal before) C, O, **Sr** (94 cps), spot 3 C, W, O. Spots 2-4 read real = live (4.20, 4.40, 5.00 s of 5 asked). 2026.12.02.23: STOP files on their own thread, `stop` recorded; spectra read again until their time is in; Sr and Se fixed. To repeat |
| L7 | 2026-12-02 | 2026.12.02.22 | **pass, with notes** | the Phenom UI's Live EDS counting; L0 asked (the question came first), refused in 0 s on the Yes ('Access denied trying to open Spectrometer device - is another application using it?'), nothing changed. Afterwards the XL was in 'analysis mode': the UI's own spot parked (Spot, scale 0, near the centre), the detector idle, no exclusive access held by anyone; the Phenom software restarted. Cause not known (phnt's request opened nothing but the detector's status, as `instrument` does). 2026.12.02.23 checks the detector before the question; the second half (L0 after the UI's spectrum) to do |
| L1 | 2026-12-02 | 2026.12.02.23 | **pass** (but the line table) | after another user (the Phenom software restarted, 15 kV set again), W on carbon at 893 µm: W La (with La2: 8391.8 eV), Lb, Lg1 and O Ka used, W Lb2 left out (on Lb's tail), rms 3.13 eV; offset 16.52 eV, gain 0.999559; ~19,500 cps steady within counting noise, dead time 6.9 %. `line_table` as in .22 (-5 to +7 eV): to decide |
| L6 | 2026-12-02 | 2026.12.02.23 | **pass** | 6 spots, 5 s; STOP sent during the fourth (the third, 22 s long, missed): the fourth finished, the request stopped, four kept, everything put back (the `stop` record in results.json; not shown by study_status until .24). Spot 3 (carbon, 13.9 k C cps) ended at 4.202 s live of 5, real = live, `short` after 110 reads (22 s: .24 gives up after ~1 s). Spot 1 (W rich): Rb (238 cps) on W M's shoulder: .24. Weak W no longer named Sr (Sr only an alternative) |
| L7 | 2026-12-02 | 2026.12.02.23 | **pass** | the Phenom UI's Live EDS counting: refused in 0.2 s before any question ('the EDS detector is in use by another application ...'), no exclusive access taken; the UI stopped normally this time (no analysis mode). Then a field spectrum: W, C, O; 4.10 s live, 4.40 s real, dead time 6.9 %; everything put back |
| L4 | 2026-12-02 | 2026.12.02.23 | **mechanics pass; maps to repeat on a flat sample** | W powder at HFW 100 µm, 12 x 7 points, 0.5 s live: 84 points in 127 s (1.5 s a point: parking; .24 settles 0.1 s after the first point), each parked (scale 0), the field width put back (893 µm). Maps match the image where the X-rays reach the detector (W at the large crystals at the middle row's left, a crystal to the right of centre, the cluster at the bottom); many points on crystals and the carbon below the cluster have few counts: the powder's own crystals shadow the detector (the bright W points lie to the upper right: the detector's side?). Sum: W, C, O, and an 'unidentified 14.0 keV' near the beam energy (.24 ignores the last 1.5 keV) |
| L5 | 2026-12-02 | 2026.12.02.23 | **fail (slow)** | W powder at 300 µm, 2048 px, particles over 5 µm, 2 s on the 10 largest: the particle analysis ran for over 10 minutes with phnt holding exclusive access (the scan Imaging, the detector idle: safe); STOP cannot interrupt a computation, and ending the process would have left the exclusive access held: left to finish. The labelling was the cause (a pass per pixel-step on the winding background): .24 labels in one pass. To repeat |
| L5 | 2026-12-02 | 2026.12.02.24 | **pass, two improvements** | W powder at 300 µm, 2048 px, particles over 5 µm, 2 s on the 10 largest: the analysis 3.67 s (.23: 22 minutes); 34 particles (median 14.9 µm, d10 9.0, d90 37.3, largest 50.2 µm; 27 at the edge and 23 small dropped), area fraction 0.157; everything put back. Spectra on 6: 4 of the 10 largest lay outside the 16:9 live frame (skipped, counted toward max_spots); W, O, C on four (W M 912 to 32,144 cps), C and O only on one (its centroid on the carbon between the crystals of an elongated cluster), few counts on one (shadowed). 2026.12.02.25: spots at the point deepest inside each particle, max_spots filled from those inside the frame. To repeat |
| L5 | 2026-12-02 | 2026.12.02.25 | **pass** | the same field and study: analysis 3.67 s, 34 particles (median 14.9 µm); 10 spectra from the 19 largest (9 outside the 16:9 live frame skipped, not counted), every one at the point deepest inside its particle: W in all 10 (W M 1,922 to 27,250 cps; W, C, O on 6, W, O, C on 4); the cluster that gave C and O only at its centroid on .24 (centroid 790, 822 px) now W M 4,127, W L 2,419 cps at its inside point (749, 767 px); everything put back |
| M0 | 2026-12-03 | 2026.12.02.26 | **pass** | empty ½" stubs (12.7 mm) in 1, 6, 31, 36, h, j, each centred by eye: fit pitch 15.3692 mm, rotation 0.108°, offset (0.172, −0.159) mm, residuals 0.12–0.35 mm (6: 0.35, the rest ≤ 0.22); 68 sockets excluded for ½" stubs. Repeatability after reloading not yet checked |
| M1 | 2026-12-03 | 2026.12.02.26 | **pass (basic)** | NavCam overview of the loaded holder: the four occupied sockets named from the image and the map (8, 11, 26, 29); `navcam_offset` not needed so far |
| M2 | 2026-12-03 | 2026.12.02.26 | **pass** | four stubs with their own settings (26: 10 kV, charge reduction Low; 29: 5.3 kV, Low, sensitive): one Yes, then every request ran with no question |
| M3 | 2026-12-03 | 2026.12.02.26 | **moves pass, focus fails on paper** | arrivals within a few µm, charge reduction set and waited for; WD per stub (26: 6.39 mm against 4.28 on the others). Stub 29's overview pure noise after arriving (5.3 kV, Low, 2 frames); an autofocus at 300 µm with 16 frames found it (WD 6.10). Fixed in 2026.12.03.1: the check image and a second try |
| M4 | 2026-12-03 | 2026.12.02.26 | **pass, one fix** | contact sheets on all four stubs, regions chosen from them, scale bars right; the sharpness score ranked stub 29's noise above crisp tiles (fixed in 2026.12.03.1: noise-aware, with snr) |
| M6 | 2026-12-03 | 2026.12.02.26 | **pass** | end_survey: kV 15, spot 5.1, WD 17.9 mm and charge reduction Off put back; the stage stayed (the survey began under the NavCam) |
| M8 | 2026-12-03 | 2026.12.03.4 | **before .5** | the penny (stub 8, ¾" socket, d = 19.05 mm): an 8 mm map (144 tiles), the date found and mapped 5 x 5 at 850 µm; an 8 x 8 at 350 µm missed it (a position read in pixels off a copy of the mosaic smaller than its pixel size said: 3.3 µm per shown px, not 1.66); corrected, a 10 x 10 at 350 µm, 1024 px, 16 frames: "2012 D" whole, 180/180 overlaps, residual 1.1 px, 8.4 min; its single image 3006 px (1.03 µm/px) against tiles at 0.34; tile-sized brightness patches. Led to 2026.12.03.5 |
| M8 | 2026-12-03 | 2026.12.03.5 | **pass except topography** | penny: 6 x 6 at 350 µm: `_full.tiff` 5424 x 5415 px (1.1 s), 60/60 overlaps, residual 0.97 px, gains 0.90-1.19, no tile patches; geometry with get_image; a 7 µm dot picked off the reduced copy, 8 µm from the centre of a 100 µm image there; the "0" centred by a pick. Topography (4 x 4): the XL took the difference images (no license needed), but the heights followed no feature: EastWest black (the normal image's contrast), NorthSouth = the normal image. Single segments: **C and D ~1/200 of A and B** (auto contrast 0.61, 0.55, 136, 102); the Phenom software's BSD Topo = BSD Full (0.985). EastWest with its own contrast: a clean relief, particles raised with SIGN_EW. To Thermo service. 2026.12.03.6: passes, check, one-direction heights |
| M8 | 2026-12-03 | 2026.12.03.6 | **topography: passes pass, cut-off fails** | 3 x 3 at 350 µm on the "0" (moved to by a pick; the question said 2.04 mm, right): EastWest mosaic a seamless relief of the raised digit (contrast 1.60 set once); NorthSouth 0.899 like the normal image, under 0.9, so kept in the heights (smudged by composition); heights from EastWest alone: a clean raised ring. Images saved from the Phenom software (topo, full, sed, mix): its BSD Topo = BSD Full 0.998 registered. Cut-off 0.7 in 2026.12.03.7 |
| J7 | 2026-12-03 | 2026.12.03.8 | **mix pass, first SED image white** | a new sample, 100 µm, software on Mix (BSD + SED): Mix read back segments 0.125, SED 0.5; `sed_fraction: 0` segments 0.25, no SED, SED not switched on for it, the same as All; the stored mix put back; the question gave each split. The first Mix image after the SED came on white (auto contrast brightness 0.23), twice; the next ~10 s later right (0.31). 2026.12.03.9: the SED settles 5 s; saturated or black images taken again after auto contrast |
| J7 | 2026-12-03 | 2026.12.03.9 | **pass (settle); autofocus fail** | a sample at (−8.6, −3.9) mm: the first Mix image after the SED came on right at once (brightness 0.31, no retake); on an empty field (45.4, 48.8) the white first image was retaken (100 % to 0.5 % saturated). The autofocus before it went 11.97 → 3.3 mm (blurred), and the field 1.18 mm was not put back (WD restored after it). Both in 2026.12.03.10 |
| M7 | 2026-12-03 | 2026.12.02.26 | **first run** | 4 stubs in 19 min (estimate 12.3; 2026.12.03.1's estimate for the same plan 22.4). 8 Si chip: comb pure Si, region A Si + N; a one-line Si calibration replaced a five-line one (fixed). 11 W powder: 41 particles, median 16.8 µm, all W. 26 rock salt: EDS ~690 cps in low vacuum, `auto` found 2 particles (`dim` added). 29 paper: noise until refocused. Report written from the results |
| M7 | 2026-12-03 | 2026.12.03.1 | **second run: partial** | 3 stubs (11, 26, 29), 9 min. Pass: the W calibration (4 lines, rms 2.86 eV) replaced the one-line Si fit; `eds.at_um` (+500, −500 µm) within 4.7 µm; the frames warning on a 2-frame image of the paper; the arrival warning on the paper; the end put back stage, kV, spot, WD, charge reduction. Fail: the paper black at 5.3 kV (contrast set for 10 kV; auto contrast + autofocus → sharp, WD 6.38) and its WD of 19.1 mm kept; salt: arrival WD 1.1 mm off passed the check (sharpness 0.17), touching crystals merged (2 measured), particle spectra without the low-vacuum warning; snr 1.2e11 on W. Fixed in 2026.12.03.2 |
| M3 | 2026-12-03 | 2026.12.03.2 | **paper pass, salt fail** | 29 paper after 26 at 10 kV: auto contrast on arriving, autofocus at 800 µm → WD 6.90 mm, sharpness 0.81 at once, 100 µm image readable (slightly soft: focus a region image itself). 26 salt from WD 17.9 mm: the search skipped (correlation 0.86 on a blurred image), autofocus stopped at 3.3 mm at 800, 300 and 100 µm, image blurred, passed at sharpness 0.20; its particle spectrum O C Na with the low-vacuum warning. Fixed in 2026.12.03.3 |
| M3 | 2026-12-03 | 2026.12.03.3 | **salt fail (search), check pass** | 26 salt from WD 17.9 mm: the WD search ran (first arrival) but chose 2.7 mm (peak/median 1.56), the autofocus 3.3-3.8 mm at 800/300/100 µm; the check warned (sharpness ≤ 0.28) and kept no WD; a second arrival searched again: 3.1 mm. A 4 mm curve-focus sweep at 850 µm: score rising toward short WD, the focus a local peak at 6.63 mm. Fixed in 2026.12.03.4 (`trend_peak`) |
| M3 | 2026-12-03 | 2026.12.03.4 | **pass** | the salt-then-paper survey from WD 17.9 mm, no help. 26 salt (10 kV, Low): auto contrast; the search's best was the right place (6.5 mm) but 1.14 over the trend, under 1.2: WD left at 17.9 mm with a warning; the Phenom's autofocus at 800 µm then 6.60 mm, check sharpness 0.54 at once; 3 crystals (124-313 µm), spectra with Na (29-71 cps) and the low-vacuum warning. 29 paper (10 -> 5.3 kV): auto contrast; the search's sweep rose at both ends (highest at 2 and 20 mm) and its peak at 6.5 mm stood 1.26 over the trend (the raw maximum would have been an end): 6.63 mm; autofocus 6.93 mm, sharpness 0.73. The end put everything back. Open: the search's 1.2 bar missed the salt's real peak (1.14); 100 µm paper images at 5.3 kV in low vacuum stay soft |
