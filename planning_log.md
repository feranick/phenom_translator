# phenom-translator: development log

What was done, found and decided, by date (oldest first). The current design is in [planning.md](planning.md); what
changed per version, in [CHANGELOG.md](CHANGELOG.md); the evidence, in [docs/discovery](docs/discovery/README.md).

## State log

- 2026-11-23: plan. ls6t read as the model (FUNCTIONALITY.md, planning.md, the MCP server, the changelog): a local
  translator on the instrument PC, run by the LLM app over stdio. LabSpec needed a VBS bridge because it has no Python
  API; PyPhenom is Python, so phnt has no bridge, only an adapter with fixed verbs. Name `phnt`.
- 2026-11-23: PyPhenom. Not on PyPI; already installed on the instrument PC: PyPhenom 2.1.0 as
  `C:\Program Files\Python312\DLLs\PyPhenom.pyd`, so phnt runs on Python 3.12 there (3.14 not possible with this
  build). `ppi.Phenom()` connects with the license installed on the PC; `ppi.Phenom('Simulator', '', '')` is the
  simulator. API dumped (`pyphenom_api.txt`, `pyphenom_modules.txt`) and the XL probed read-only
  (`phenom_probe.txt`): XL with the manual-height holder (type 100), stroke ±50 mm, kV reported negative
  (−4.8 … −20.5 kV), WD 1–60 mm, SED, charge reduction Off/Low/High, Amptek EDS at 234.7 K.
- 2026-11-23: licenses. `HasLicense` False for all nine PPI add-on features. On the simulator, imaging, autofocus and
  RoughFocus work; Spectrometer, AcquireSpectrum and Identify raise "Missing license: Spectroscopy".
- 2026-11-23: **raw EDS works on the XL** without the license (25,743 counts in 1 s at 15 kV): EDS case 1 (spectra,
  phnt's own identification; no quantification, no maps). The simulator enforces the license, the XL does not.
- 2026-11-23: EDS round 1 (`eds_tests.py`, C–Ni sample): energy axis from each spectrum (map preset: 9.8616 eV/ch,
  offset −56.23 eV, 2048 ch); live and real time overshoot the request; dead time ~5 %; 1 s repeats within Poisson
  noise; `AcquireSpectrum` costs ~4 s on top of counting; spot mode works and restores; `ToWorld` (license-free) maps
  pixels to stage metres, row down = stage −Y; scan centre in fractions of the field, +x right, +y down; free:
  WriteMsaFile, LineEnergy, EstimateIcr, GetShift, GetFocusCriteria, ToWorld; licensed: Identify, Quantify,
  DuaneHuntLimit. Calibration from all spectra summed: gain right, axis ~12 eV low, ~130 eV at Mn Kα; the sample
  shows C, Ni, O, P (electroless Ni–P), traces of Al, Si, Cl.
- 2026-11-23: EDS round 2 (`eds_tests2.py`): nothing stops a spectrum early (`StopAcquireSpectrum` and
  `Spectrometer.Stop` block until it ends); `Spectrometer.GetSpectrum` reads empty after a stop; the spot preset
  changes what is reported but nothing measurable (dropped); spot moves 0.01–0.03 s, ~0.7 s per 0.5 s point;
  `ToWorld` ignores the scan centre; on 960×540 the scan centre's y is a fraction of the *width*, and beyond the
  field's edge the scan returns no signal; `EdsLiveMap` refused ("Missing license: EdsMap").
- 2026-11-23: EDS round 3 (`eds_tests3.py`): `StartAcquireSpectrum` adds to the previous spectrum (counts, live and
  real time all running totals), even after a synchronous acquisition; `Spectrometer.ClearSpectrum()` before each
  start gives fresh spectra at 1.26–1.28 s per 1 s spectrum. phnt's EDS path: clear, start, poll, get.
- 2026-11-23, 2026.11.23.1: **phase 1** written in the repo (github.com/feranick/phenom_translator): read-only
  adapter with the allowed/forbidden PyPhenom tables (checked by a test against the source), fake XL with the
  discovery's values, profile (defaults, proposal from discovery, import by a person), per-kind study schemas that
  validate and generate `study_format`, estimates from the measured timings, CLI and MCP server. 57 tests pass
  (Python 3.13, mcp 2.3, on the fake). Not yet run on the instrument PC: TESTING.md T0–T6.
- 2026-11-23, 2026.11.23.1 (continued): **create_new_translators.md read** and phase 1 checked against it (decisions in
  planning.md, "Following the template"): phnt stays outside llm-translators like p3dt and ls6t (instrument PC only,
  no runtime, SLURM or router) but keeps the contract. `validate` now returns `{name: result}` with a per-study time
  cap (`limits.study_minutes_max`) and a request-total warning, as ls6t; study names checked; `tool_status` with
  `translator`, `pyphenom` and `executor: local`; PyPhenom found by import, `PHNT_PYPHENOM`, the venv's base
  Python's DLLs, or the usual Windows installs; a PyPhenom stand-in (`tests/ppi_stub`) runs `PhenomAdapter`'s code in
  the tests; author address as the template; README in the template's order with "Assumptions about PyPhenom".
  `study_format` measured at 11.9 kB (template: 10–12 kB). 65 tests pass (Python 3.13 here).
- 2026-11-23, 2026.11.23.2: **first run on the XL** (Python 3.12.2 from the GitHub zip; TESTING T0, T2, T4):
  PyPhenom found by plain import; status with no read errors, kV positive, `can_image` and `eds_ready` true; discover
  with properties identical to the probe. Three fixes: the largest field depends on the WD (755 µm at 3.9 mm, 877 at
  6.3), so a discovery keeps the widest range and records the field per WD, and validation only warns; a vacuum that
  is not stable (12.9 Pa, target Off) and an SED `NotAllowed` are warned and in the summary; the holder's real name
  `XL Manual Height`. Still to do: T1 (Standby), T3 (status while the Phenom UI acquires), T4 import, T5, T6.
- 2026-11-23, 2026.11.23.3: discover rerun with .2 on the XL: clean (no warnings, no proposal changes; vacuum stable
  0.1 Pa, SED Disabled). `phnt report` added so a test session is one command and two files (Nicola chats from
  another computer): versions, the instrument now and its read time, profile and proposal, the PPI simulator, and a
  watch that lists every change and read error while the Phenom UI works (TESTING T1, T3, T5 in one run).
- 2026-11-23, 2026.11.23.4: the first `phnt report --watch 180` at the instrument looked stuck: silent for 180 s,
  and its notice on stderr shown by PowerShell ISE as a red NativeCommandError. The report now prints only to stdout,
  each change as it happens and a line every 30 s. Rule for phnt's CLI: nothing on stderr in normal use.
- 2026-11-23, 2026.11.23.5: the first watch report from the XL (with .3): clean reads (0.39 s each, no errors), a
  pump-down 18.8 → 0.1 Pa in ~36 s with the SED allowed below ~2 Pa, the PPI simulator connects (T5 pass); but each
  pressure step was a 'change', and no UI action was seen (T1, T3 not observed). The watch now uses quick reads every
  0.5 s with a full status every 30 s, logs changes of state only, keeps the pressure trace in the JSON. A third
  largest-field point (726 µm at WD 3.3 mm): the field by WD is interpolated, close to linear.
- 2026-11-23, 2026.11.23.6: second watch on the XL (with .5): images, a UI EDS spot spectrum and a sample exchange
  all seen (T3 pass). Two refusals are states, not faults: the UI's EDS holds the detector, and the HFW range is
  refused outside NavCam/SEM; both are reported as `unavailable`, and the summary has `eds` (idle, acquiring, busy
  elsewhere). The watch compares only quick reads, so the full status no longer repeats lines. 1003.2 µm at WD 8.7 mm.
- 2026-11-23, after .6: Q22 answered by Nicola: the UI's EDS spectrum during the watch finished normally, no message.
- 2026-11-23, 2026.11.23.7: Standby watch on the XL (with .5): T1 pass, no read errors in Standby; the operational
  mode lags the instrument mode by ~20 s; the chamber pumps down again before Operational; a quick read took 6 s in
  the transition (the watchdog must allow it). The SED is NotAllowed in NavCam at any vacuum: warned only under the
  SEM now. The largest field shown only in SEM. Phase 1 at the instrument: all of T0–T5 done; the profile import is
  left (T4), and T6 (the MCP server in the Claude app).
- 2026-11-23, after .7: profile imported by NF (T4 pass). Phase 1 left: T6 (the MCP server in the Claude app).
- 2026-12-01: the instrument PC runs Windows 10, where the Claude app does not run; Nicola works from his Mac over
  remote desktop. The Claude app on the Mac will start phnt's MCP server on the PC over SSH (key-based, stdio over the
  connection), as ls6t does; README section and TESTING T6 updated. Q23: the phase-2 operator panel with no desktop
  session under SSH.
- 2026-12-01: OpenSSH server on the XL's PC; `instrument status` over SSH from the Mac works (PyPhenom finds its
  license in an SSH session). `py -3.12` there points to a per-user Python that is gone: the full path to
  C:\Program Files\Python312\python.exe is used. In Standby: no vacuum warning, `eds_ready` false (needs a beam).
- 2026-12-01, 2026.12.01.2: the Windows installer, as ls6t's (embeddable Python 3.12.10 + wheels, NSIS, a setup
  step in Python, built and tested on GitHub for every tag), without app connections on the PC: `phnt connect`
  writes the Claude app's SSH entry for the other computer (connect.txt). PyPhenom loaded from its file alone so the
  PC's Python's DLLs folder does not shadow the private Python's modules. The Mac's app first failed with "hostname
  contains invalid characters": it had loaded the entry with the placeholder host before it was edited (quit and
  reopen the app after editing its config).
- 2026-12-01: T6 pass from the Mac's Claude app over SSH (status in Standby; a 32×18 EDS grid at 0.5 s validated, 6.8 min). **Phase 1 complete.**
- 2026-12-01, 2026.12.01.5: **phase 2a written**. Q23 decided by Nicola: the Yes and STOP in the chat by default,
  a panel on the PC optional; and 2a first (no sample movement), 2b (move, focus, NavCam <-> SEM) after testing. He
  asked for a tkinter UI showing the SEM's state: it is the panel (state live, the request, STOP, Yes/No); the
  embeddable Python has no tkinter, so the build copies it from the runner's Windows Python 3.12. New open
  questions Q24 (does AbortAcquisition end a running SemAcquireImage; the GIL) and Q25 (numpy from PyPhenom's
  Image). 108 tests on the fake XL; the Windows workflow also opens the panel and runs a fake request through the
  detached runner. The installer's finish page texts shortened (they overlapped on the PC).
- 2026-12-01, 2026.12.01.6: the panel also on the Mac, as Nicola asked: `phnt panel --ssh USER@PC`, fed by
  `phnt panel-feed` on the PC (JSON lines over one SSH connection; STOP and Yes/No back the same way).
- 2026-12-01: TESTING I1–I3 pass on the XL's PC: the installer's own Python 3.12.10 loads the instrument's PyPhenom 2.1.0 from its file in C:\Program Files\Python312\DLLs; the Mac's Claude app runs the installer's Python over SSH; update and uninstall as designed.
- 2026-12-01: **H1 pass, the first image phnt took on the XL** (from the Mac's Claude app, the Yes from the Mac panel; 0.66 s; settings put back). Q25 answered: numpy reads PyPhenom's Image. The Mac's config had still pointed to an old pip copy of phnt in the PC's Python 3.12: now the installer's.
- 2026-12-01, 2026.12.01.8: an answer in the panel started the run but the chat did not know (an MCP app learns only when it calls a tool): `study_status` waits (wait_s, up to 50 s) for the end or a new question; the instructions say to wait that way after showing the question.
- 2026-12-01: H2 pass on the XL (10 kV and spot 3.3 set, read back, put back to 15 kV and 5.1; ~40 s for the two kV changes). Q2 answered: the high tension is set negative. PyPhenom's simulator starts Off and cannot be used for it.
- 2026-12-01: H3 pass (STOP from the chat): a 20 s image stopped ~1–2 s after the STOP. Q24 answered: AbortAcquisition ends a running SemAcquireImage; threads run while PyPhenom acquires.
- 2026-12-01, 2026.12.01.9: H4 pass: the Phenom UI shows phnt's exclusive-access message and stays usable (Q3); reads from other connections go on. Default dwell measured 0.21 µs/px (2048x2048x16 in 14.3 s).
- 2026-12-01, 2026.12.01.10: updating stopped at "phnt is running" (the Mac's Claude app and panel over SSH, maybe an old server): the installer now ends phnt's own processes itself (a running request: STOP and 30 s first).
- 2026-12-01: H5: the NavCam cannot be selected during a phnt image: exclusive access locks the Phenom UI ("locked by your process", no button acts). Q3 corrected (H4 had recorded the UI as usable). phnt's STOP is the operator's way to interrupt; phase 3 will hold exclusive access per study or acquisition. Also: study_status's wait returned early when the runner cleared the question (to fix).
- 2026-12-01: H6 pass (No in the panel: not_confirmed, nothing touched). A first Yes by mistake: the panel's No and Yes buttons now apart, No first, coloured.
- 2026-12-01, 2026.12.01.13: H7 first try: colour images (NavCam overview) come as records of 3 bytes per pixel; phnt's preview failed on them and failed the study: converted to [h, w, 3], and a preview failure is a warning. The studies of a request arrived sorted by name: they now run in name order by rule (number them).
- 2026-12-01, 2026.12.01.14: the panel in a web browser, as Nicola asked (both on the PC and on the client over SSH): one local web server over the panel's two sources; a random key in the address and a localhost-only host check, since the page can answer and stop requests.
- 2026-12-01, 2026.12.01.14 (also): the browser panel at log-in on the PC, as an installer option (Nicola).
- 2026-12-01, 2026.12.01.15: the PC's browser panel from the Mac (Nicola): HTTPS on 8773 with phnt's own certificate (or a given one; Let's Encrypt not possible from the installer), entered with a one-time link from the chat (panel_access: code in the URL, swapped for a session; no login page, as Nicola asked).
- 2026-12-01, 2026.12.01.16: installer workflow failed (no certificate where expected): with a simulator the certificate went under PHNT_OUT/sim_panel; now always PHNT_HOME/panel/tls. Brainstormed a user mode for the facility (pairing code shown on the PC, typed in the chat; a local HTTPS bridge, since custom connectors connect from Anthropic's cloud); not started.
- 2026-12-01: phase 2c decided (Nicola): admin and user modes; option A (a local bridge in the Claude desktop app, users' own computers); users start at the microscope, runs may go on unsupervised; one Windows account per user; an admin page for limits and permissions. Design in planning.md; after H7 and H8.
- 2026-12-01: phase 2c install split (Nicola): the PC installer is the admin's tool, per machine, for every account (session, panels, admin page, bridge file); users install only the bridge (.mcpb, Windows and Mac) in the Claude desktop app; served by the PC at /bridge.
- 2026-12-01: the bridge .mcpb is provided as is from the GitHub release (fixed latest link); the user enters the PC's address at install; no copy on the PC.
- 2026-12-01: the .mcpb holds nothing specific and asks nothing at install; address, code and a fingerprint check are one line from the session window, typed in the chat at pairing.
- 2026-12-01: the pairing line also as a QR code in the session window (Nicola); the typed line stays the main way.
- 2026-12-01: from the ls6t developer's review of the brief, for phnt too: instrument data (profile, lock, panel folder, learned stores, certificate) shared in ProgramData, requests per user (else two accounts could drive the XL at once); the session window checks the XL is reachable from this account (Phenom UI left open in another one; is the PPI license per machine?); user-mode tool list; a run killed by log-off marked interrupted; 30 min grace, 4 h session.
- 2026-12-01, 2026.12.01.17: the setup could not end phnt's processes started over SSH (Get-Process cannot read their path from another logon session); phnt-end.ps1 rewritten on ls6t-end.ps1's model (CIM, STOP per request, waits), and a 15 s grace in the installer.
- 2026-12-01, 2026.12.01.18: .17 at the XL still stopped: the SSH server's processes run elevated (Nicola's account is an administrator; the setup as administrator worked). phnt's processes now end themselves on python\phnt-exit written by the setup (a request stops cleanly), and the setup offers a UAC step for older ones. Note for phase 2c: the per-machine installer runs elevated anyway.
- 2026-12-01: H7 passed (overview and live NavCam image, natural colours) and H8 passed (a 56 s image finished after the Claude app was quit mid-run). Phase 2a's TESTING rows H0-H8 are done; next: phase 2b (moves, focus), or 2c after the ls6t work comes back.
- 2026-12-01, 2026.12.01.19: phase 2b written (Nicola: proceed). Decisions taken without asking, as the plan had them: positions from the request's start, every move BacklashOnly, the stage back home at the end (stay moves the start), the device and the SED put back as found, the switch named in the Yes; focus curve is phnt's own (gradient energy after smoothing), not Application.RoughFocus (its output format unknown here); PyPhenom's Stop() used only while a move runs, to be confirmed at J4.
- 2026-12-01, 2026.12.01.20: phase 2b at the XL: J0-J3 and J7 pass (moves repeat sub-µm with BacklashOnly: Q5), J4 partial (Stop() mid-move not seen: moves take ~1 s), J5 and J6 failed on contrast (white after the switch to the SEM, black with the SED): fixed with the Phenom's auto contrast/brightness where the view changes, values put back. Next: J5 and J6 again with .20.
- 2026-12-01, 2026.12.01.21: J5 with .20 gave noise; Nicola's screenshot of the UI showed the cause: SetSEMViewingMode denied while phnt held exclusive access, so the live SEM scan never started after the switch. Exclusive access is now let go during a switch (the Phenom software does what it does in a switch) and taken again after; phnt waits for a test frame with detail. Note for Q3: exclusive access also blocks the UI's own follow-up actions after a switch.
- 2026-12-01, 2026.12.01.22: J5 with .21: the beam was on; the WD was the NavCam's 3 mm. A switch through PyPhenom does not set the WD as the UI does. phnt now remembers the in-focus WD per holder (as found under the SEM, and every focus) and otherwise searches (three passes, ~66 frames). Question for later: how does the UI choose the WD after a switch (holder height, last SEM WD)? If PyPhenom exposes it, use that instead.
- 2026-12-01, 2026.12.01.23: J5 with .22 failed on a field width outside the range at the search's WD; every field in the search and checks is now clamped to the current range; the fake XL's largest field follows the XL's WD line.
- 2026-12-01, 2026.12.01.24: J5 with .23: still noise. The SEM's device mode stays Blank after a switch through PyPhenom; the UI's SetSEMViewingMode starts the scan. phnt now sets the viewing mode to Imaging after the switch and records the SEM's mode before and after (`live_scan`), so the next run confirms or rules this out.
- 2026-12-01, 2026.12.01.25: J5 passed (on metal; the noise before was also the empty centre hole). The WD resets to 3 mm in a PyPhenom switch: the search found 10.075 mm in 23 s. Under the NavCam the stage reads a fixed position: the start is taken under the SEM. J6: the automatic contrast works on the live view's detector: the view goes to the SED first. The vacuum pumps down after a switch: phnt waits for it.
- 2026-12-01: J6 passed with .25 (the SED image right with the live view on the SED for the automatic contrast). Phase 2b at the XL: J0-J3, J5, J6, J7 pass; J4 partial (Stop() mid-move to be seen with .20's records). Left: J5 from memory (no search), J4 once more.
- 2026-12-01: J4 and J5 again with .25: both pass. Phase 2b done at the XL (J0-J7). A STOP during a move is acted on when the move ends (MoveTo blocks phnt's threads): accepted, as moves are short. Next: phase 3, or 2c after the ls6t work.
- 2026-12-01, 2026.12.01.26: phase 3 written (Nicola: go ahead). Choices made without asking: numpy-only analysis (no scipy in the installer); montages centred on the start; the mosaic capped at 4096 px (tiles kept full size); series let go of exclusive access during waits over 10 s; grid calibration from line positions (FFT peaks were 1-4 % off with few periods); the stage axes compared with the read-back moves; navcam_offset postponed (FindInOverview untested).
- 2026-12-02, 2026.12.02.1: K0 at the XL: the montage runs end to end; a false overlap match on brushed metal and the BSD's shading showed. Fixed: a 10 µm shift limit and outlier rejection in the fit; a guarded flat-field (cubic surface, kept only if the overlaps agree better).
- 2026-12-02, 2026.12.02.2: K1 passed (5 x 4 montage with autofocus every 4 tiles; residual 1.47 px). The panel's Yes waits 2 s and takes only a click (agreed after two mistaken Yes). The false-overlap rejection made leave-one-out, only where other overlaps can check, ties broken by the stage. Per-tile timings; the per-move time 5 s from K0/K1.
- 2026-12-02, 2026.12.02.3: 02.2's installer build failed: the tkinter panel crashed on its first refresh (the Yes delay's start time unset). Fixed; a window test under a virtual display.
- 2026-12-02, 2026.12.02.4: K2 ran but its drift was wrong (soft images at 50 µm after a switch; phase correlation lost in noise). One autofocus after a switch for fields under 200 µm; `drift_shift` (binned, sqrt-magnitude weighting, low-pass). K2 to repeat.
- 2026-12-02, 2026.12.02.5 (written while Nicola was away; not released until he has seen it): phase 4, EDS. Spectra by clear-start-poll-get (Q19, Q21), checked fresh; spot mode with the image's frame; the scan mode put back first at the end. phnt's own analysis in `eds.py`. The fake XL's sample has a composition per material (tape, Cu grid, Fe-oxide and Ni-P particles) and spectra from a simple physical model on an axis 12 eV low. TESTING L0-L7.
- 2026-12-02, 2026.12.02.6: at the XL in the morning: K2, K3 (a vernier scale: 6.5 µm ticks; the Phenom's magnification within ~1 % by the stage), K4 passed; K5 failed on rough agglomerates (fixed: row background, threshold halfway to Otsu's, holes filled).
- 2026-12-02, 2026.12.02.7: K5 on tungsten passed at the cluster level; the halfway threshold of .6 hurt bright particles: Otsu by default, `low` as an option.
- 2026-12-02, 2026.12.02.8: L0 on tungsten: the spectrum and the machinery right; W's weaker lines named Se and Ge: the table gains L-l, L-beta2, L-gamma1, M-zeta, M-gamma; the background lift from quiet channels only.
- 2026-12-02, 2026.12.02.9: the installer's 'Error opening file for writing: _bz2.pyd' (the Claude app restarting phnt over SSH mid-update; delete-pending files): folders moved aside, a phnt-installing marker that makes a phnt started meanwhile end at once.
- 2026-12-02, 2026.12.02.10-.11: .10 added the workflow's marker check (Nicola) with `__version__` still .9; .11 sets the version again.
- 2026-12-02, 2026.12.02.12: L0 again: the peaks right; Se still listed from W M-zeta's residual: residuals on known lines are not new elements.
- 2026-12-02, 2026.12.02.13: L2 failed: spot spectra alike on W and carbon (the beam not parked, or not yet). The parking read back and required, 0.5 s settle; each spot records the readback. The November spot tests had only checked the readback and the counts, not the composition.
- 2026-12-02, 2026.12.02.14: L2 again: the scan mode reads Spot, the spectra still the field's. The live view's structure as the test of a parked beam; a Yes read while the file was held no longer counts as No.
- 2026-12-02, 2026.12.02.15: the UI's spot parks (C 79 %, no W on carbon), phnt's does not; phnt's spots now in the live view's frame (16:9), with SemIsSupportedScan recorded.
- 2026-12-02, 2026.12.02.16: .15 hung in SemGetLiveImageCopy(1) with the beam parked in the live frame (so the live frame parks it). Two lessons: (1) a PyPhenom call holds Python for its whole length, so neither STOP nor a thread timeout can interrupt one that waits: phnt must never call one that can wait indefinitely; (2) a runner that dies while holding exclusive access leaves the Phenom locked until it restarts (no other connection can release it, even with the same message). The check removed.
- 2026-12-02, 2026.12.02.17: the frame was not it: spots in either frame give the field's mix. Next suspect, the counting call: `eds.method` phenom / sync / detector to compare on one carbon spot.
- 2026-12-02, 2026.12.02.18: not the counting call either (all three gave the mix). Read while the UI's own spot counted: Spot with scale 0.0, 128 x 128, 1 frame; phnt's kept the scan's scale 1.0, so the beam still scanned the field. Spots now set as the UI sets them, the scan put back as it was, a spot with a scale refused. Lesson: when the instrument's own UI does something right, read the full state it sets while it does it, before guessing at causes.
- 2026-12-02, 2026.12.02.19: .18 parks the beam: carbon spot C and O only. The W-cluster spot had few counts (shadowing likely). Bracket glyphs in the plot font; real_s in the results, as both spots read dead time 0.
- 2026-12-02, 2026.12.02.20: the .19 tag read .18: files edited just before the copy to the Mac went over in their older state. Now the checksums are compared on both sides after every copy, before the commit command.
- 2026-12-02, 2026.12.02.21: L2 passes (W crystal strong, cluster shadowed, carbon clean). W M2-N4 added; small peaks at a sum of two large ones taken as pile-up before elements, and kept out of the residual search (S and Sb on the crystal). Open: real time = live time on some spots.
- 2026-12-02, 2026.12.02.22: L1 repeatable (offset 16.7 eV twice) but on two lines only; the calibration now uses each family's resolved lines (W Lb, Lb2, Lg1), and LineEnergy is asked by PyPhenom's names (La1, not La).
- 2026-12-02, 2026.12.02.23: L1 rms 5.67 (W Lb2 on Lb's tail, La2 missing); L6 STOP took effect a spectrum late with no record of when; L7 refused only after asking, then the XL sat in analysis mode (cause unknown). Spectra on later spots were read before their end (real = live). Fixes for all; PyPhenom's line table differs by up to 7 eV: which to keep is open.
- 2026-12-02, 2026.12.02.24: with .23: L1, L6, L7 pass; L4 mechanics pass (maps need a flat sample: powder shadows the detector); L5 stuck for minutes in the particle labelling, which spread labels a pixel-step per pass: now a one-pass union-find over row runs. Lesson: an analysis step that can take minutes holds the microscope (exclusive access) and cannot be stopped; check the run time of each analysis step on the largest image a study allows.
- 2026-12-02, 2026.12.02.25: L5 on .24: analysis in 3.7 s; spectra at centroids missed an elongated cluster, and particles outside the live frame used up max_spots. Spots now at the deepest point inside each particle; max_spots from the particles inside the frame.
- 2026-12-02: phase 5 planned (planning.md): an automated survey of a loaded holder: one NavCam image at the start then the SEM only (Nicola: no going back and forth, the stubs' positions mapped), a holder map and navcam_offset, a plan approved once with its envelope, focus per stub, contact sheets, long-run checks and resume, the plan's summary for Claude's report.
- 2026-12-02: phase 5 decisions (Nicola): the holder's sockets coded in the holder map, Claude refers to the stubs by their codes (standard ~1 cm stubs; many sockets, not all usable at once); a time estimate per plan from the stubs and what is asked, no cap for now; settings (kV, spot, detector, charge reduction) may change per stub.
- 2026-12-02, 2026.12.02.26: phase 5a written: the holder map (sockets coded, recorded by a person), surveys approved once (each stub's settings, the kinds, a time estimate, no cap), requests inside them without a question but checked against the survey, arrival on each stub (home at its centre, charge reduction, focus kept per stub), survey_status, STOP ending it, end_survey putting back what was found; contact sheets with tile numbers; scale bars on previews. M0-M7 in TESTING.
- 2026-12-03: at the XL: OpenSSH 10.4 on the PC moved sshd to C:\Program Files\OpenSSH and left the old firewall rule disabled (SSH timed out): a new rule for port 22 on all profiles. M0 (six references, residuals ≤ 0.35 mm), M1-M4, M6 pass; M7's first run on four samples (Si chip, W powder, rock salt, paper) in 19 min against 12.3 estimated; a report doc written.
- 2026-12-03, 2026.12.03.1: from that run: the focus checked on arriving (a noise/sharpness score, a second autofocus at 100 µm), noise-aware tile scores (snr), few frames at low signal and EDS in low vacuum warned, a worse EDS calibration kept out, particles `dim`, `eds.at_um`, the estimate (start, an autofocus per image, charge reduction 2 min). Version 2026.12.03.1 (Nicola wrote .27 as 2026.11.03.1; today is 12-03).
- 2026-12-03, 2026.12.03.2: the second survey with .1 (W powder, rock salt, paper): the calibration rule, eds.at_um and the warnings work; the paper black after 10 -> 5.3 kV (contrast kept): contrast now set again on a kV or spot change and on arriving, black check images get auto contrast, a failed arrival's WD is not kept, the arrival focus starts at the overview field and keeps the sharpest, the contrast stays between a survey's requests, particle spectra get the low-vacuum warning. Touching crystals in the particle analysis left for later.
- 2026-12-03, 2026.12.03.3: third survey with .2: the paper now right on its own after a kV change; the salt blurred: the first arrival trusted WD 17.9 mm (a blurred image's neighbour correlation is high) and the Phenom's autofocus cannot get from there to ~6.5 mm. A stub's first arrival now always runs the WD search; the check's sharpness bars set from today's previews (0.45 stop, 0.35 pass).
- 2026-12-03, 2026.12.03.4: on salt in low vacuum the WD search's score rose toward short WD (more BSD signal), so its raw maximum was not the focus; the focus was a local peak (6.63 mm). The search now ranks the sweep's local maxima by their height over a fitted trend (log score, quadratic, refitted without the points above it); 1.2 needed.
- 2026-12-03: M3 passes with 2026.12.03.4 (salt and paper from WD 17.9 mm, no help). The search's 1.2 bar missed the salt's real but low peak (1.14); the autofocus and the check covered it. To revisit with more samples.
- 2026-12-03: the penny with .4: mosaics of the date "2012 D"; one 64-tile run missed because a position was read in pixels off the copy of the mosaic the chat sees (smaller than the file); the 100-tile mosaic's single image capped at 4096 px threw away two thirds of the tiles' resolution. Nicola: a 3D view of it (made by hand as a page), and phnt should make it.
- 2026-12-03, 2026.12.03.5: full-resolution mosaics (built in bands), tile gains matched on overlaps, image geometry with points picked as fractions (`move.image`, `at`; get_image says so), and a montage in 3D: heights from brightness, or from the BSD's NorthSouth and EastWest images integrated (signs to check on the XL); the 3D page needs no network. Lesson: positions on an image travel as fractions of the image, never pixels of a copy.
- 2026-12-03: M8 with .5: mosaics, gains, picks, brightness relief pass. Topography failed, and the single segments showed why: the XL's BSD segments C and D give ~1/200 of A and B (the software's BSD Topo = BSD Full too). Normal BSD images on this XL are A + B only. For Thermo service.
- 2026-12-03, 2026.12.03.6: difference images in passes of their own with their own contrast; a dead pair found by its likeness to the normal image and left out (one-direction heights); per-tile detrend; slope and height PNGs; EastWest sign confirmed on four raised particles; the question counts moves to picked points and no longer claims auto contrast when it is off. Lesson: when a derived image looks wrong, image the raw channels one by one before changing the maths.
- 2026-12-03, 2026.12.03.7: M8 with .6: the separate passes and the question's distance work; NorthSouth 0.899 slipped under the 0.9 cut-off: 0.7 now. The software's own BSD Topo equals BSD Full (0.998, from Nicola's saved images): C and D confirmed weak. phnt's Mix is the stored mix, not the software's (open). Lesson: set a cut-off from the instrument's own numbers, not the fake's.
- 2026-12-03, 2026.12.03.8: Mix made phnt's own: the mix set before a Mix image (BSD equal, SED share sed_fraction 0.5), read back, the stored one put back; the SED on only when its share is above 0. J7 in TESTING.
- 2026-12-03, 2026.12.03.9: J7: Mix works; the first image after the SED comes on was white (its contrast set too early, twice). The SED now settles 5 s; any image mostly saturated or black gets auto contrast and is taken once more (first tile only in a mosaic or series). Lesson: check every image's exposure as it is taken, not only on arriving.
- 2026-12-03, 2026.12.03.10: J7 passes with .9 (the SED settle). The Phenom's autofocus now checked before and after with a small image, a worse result undone; the WD put back before the field width.
- 2026-12-03, 2026.12.03.11: phase 2c started from ls6t's USER_MODE_FOR_PHNT.md (Nicola: adapt all of ls6t's user/admin work, in phases). Step 1 in: facility folder, modes, policy, admin page, usage, refusals in the policy's words, a shared HTTP base. Steps 2-5 (session, client, per-machine installer, U tests) next, with ls6t's field fixes from the start. Open decision for step 2: whether ending a session stops its measurement (ls6t: no).
- 2026-12-03, 2026.12.03.12: step 2, the session server (Nicola: "Keep it running": a session's end leaves its measurement running, as ls6t; the admin page can also stop it). `phnt session` (window, console), the line with code and fingerprint, a token, /mcp on the network panel's port, the user's tools, the longest session held by a running request, session usage lines. Found for step 4: ProgramData's default rights let a user's session replace only its own files.
- 2026-12-03, 2026.12.03.13: Nicola asked whether only session.json could be writable for users. Not alone: a user's runner writes the lock, the panel files, the survey and learned data too, and a per-file rule would not survive phnt's atomic replace. So one folder, live\, writable by Users; the rest read-only (narrower than ls6t's Modify on the whole folder). The session writes only live\session.json, deletes nothing; the admin's end request outside live\ so a user cannot end another's session; the lock held open during a run so no other account can remove it.
- 2026-12-03, 2026.12.03.14: step 3, the client, from ls6t's (client.py, index.js, build_mcpb.py, its tests and user guide adapted; ls6t's folder only read). One change on the way: the session words its refusals as sentences, so the client takes a pairing answer that is not JSON as the PC's reason (ls6t's would have said "unexpected answer"). A first build listed pair twice in the manifest: the shipped list holds the session's own pair, now filtered. Both forms run the same tests.
- 2026-12-03, 2026.12.03.15: U7's first part on Nicola's Mac (no Node there). The Python client as a config entry worked at once. The .mcpb: "Unable to connect to extension server"; Claude's log showed initialize sent and never answered. Four diagnostic builds: the script did run (its stderr is in main.log, not the extension's own log), stdin was a ReadStream and nothing arrived, a parentPort existed; the fourth logged require.main: the extension is loaded through a wrapper, so `if (require.main === module)` never started the loop. Fixed with argv[1]; a test loads it through a wrapper. Lessons: an extension must be tried in Claude desktop itself, not only under node; Claude puts an extension's stderr in main.log ("[UtilityProcess stderr]"). Also from the chat: no campus/VPN hint for this computer's own address.
