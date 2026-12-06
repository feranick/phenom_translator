# `phenom_translator` Audit & Optimization Summary (2026-12-05)

**Scope:** Releases `2026.12.05.12` through `2026.12.05.16` (commits `a0a96c0`..`799aed3`, baseline `2026.12.05.11` / `75af1bb`).  
**Constraints:** Strictly behavior-preserving and backward-compatible; zero new external dependencies (`numpy` + Python stdlib only); full offline `pytest` suite passing at every release.

Across five phases, 24 files were touched (`+3,526 / -2,575` lines, including 16 new unit/regression tests across 3 new test files) covering hot-path I/O caching, bounded log tailing, spectral/EDS batch fitting, image/montage/relief/overlay vectorization, static hygiene, and modularizing `runner.py`.

---

## Release & Commit Map

| Phase | Version / Tag | Commit | Focus | New Tests |
|---|---|---|---|---|
| Phase 1 | `2026.12.05.12` | `a0a96c0` | Stat-keyed caching, panel deduplication, bounded JSONL tailing | `tests/test_phase1_cache_and_tail.py` (6) |
| Phase 2 | `2026.12.05.13` | `5c32fac` | EDS & spectral hot paths (`fit_batch`, SNIP slicing, cached lines, 2-stage locate) | `tests/test_phase2_eds_perf.py` (4) |
| Phase 3 | `2026.12.05.14` | `4c2779a`* | Image, montage, relief, overlay & render hot paths | `tests/test_phase3_image_perf.py` (6) |
| Phase 4 | `2026.12.05.15` | `4c2779a`* | Static hygiene, unused/redundant imports, leaf deduplication | *(verified via existing + AST checks)* |
| Phase 5 | `2026.12.05.16` | `799aed3` | Modularized `runner.py` into 5 focused modules with full re-exports | *(verified via full runner suites)* |

*\*Phases 3 and 4 were committed together as `2026.12.05.15` (`4c2779a`), with both changelog entries recorded in `CHANGELOG.md`.*

---

## Phase 1 (`2026.12.05.12`) — Caching, Panel Deduplication & Bounded Tailing

### Problem
Operator and admin panels poll every 1 s (`panel.view()`, `adminpanel.Local.state()`), repeatedly re-reading unchanged JSON files (`profile.json`, `policy.json`, `request.json`, `state.json`, learned calibration/focus JSONs), scanning the entire `policy_log.jsonl` into memory only to keep the last 100 entries, and invoking `rows()` / `facility.read_usage()` twice per refresh.

### Changes
- **`phenom_translator/store.py`**
  - Added a thread-safe stat-keyed JSON cache keyed by `(resolved_path, st_ino, st_mtime_ns, st_size)` in `read_json()` (with `copy.deepcopy` on read and store so callers cannot mutate cached objects; bounded eviction; invalidated on `write_json()`; explicit `clear_cache()` helper).
  - Added bounded backward-seek `tail_lines(path, n)` and `tail_jsonl(path, n)` (chunked seek from EOF, multi-byte UTF-8 boundary and BOM safe) so reading the last $N$ records of a growing `.jsonl` log is $O(N)$ instead of $O(\text{file size})$.
- **`phenom_translator/profile.py`**
  - Added a stat-keyed cache to `load()` (deep-copy isolated, invalidated on `save()`, with `clear_cache()`), avoiding repeated recursive `_merge()` passes on every poll/validation.
- **`phenom_translator/facility.py`**
  - Added stat-keyed caching for raw policy JSON (`_read_policy_cached`) and validated policies (`load_policy`), plus `clear_policy_cache()`.
  - Updated `read_usage()` to stream lines rather than calling `read_text().splitlines()` and to skip non-matching account `.jsonl` files when filtering by `user`.
- **`phenom_translator/panel.py`**
  - `view()` now computes `rows(s)` once and passes `_rows=r` into `groups()`.
  - `context()` attaches `request_meta` so `groups()` does not re-read `request.json`.
- **`phenom_translator/adminpanel.py`**
  - `Local.state()` calls `facility.read_usage()` once and filters in memory for the displayed slice instead of reading usage twice.
  - Replaced full-file `policy_log.jsonl` load with `store.tail_jsonl(facility.policy_log_path(), 100)`.

---

## Phase 2 (`2026.12.05.13`) — EDS & Spectral Hot Paths

### Problem
On `eds_grid` and montage EDS grids (e.g., 16×16 = 256 points or 4 tiles × 12×12 = 576 points), `Run._fit_points()` called `eds.fit()` per point—rebuilding the Gaussian family basis matrix from scratch at every pixel, computing unused covariance inversions (`np.linalg.inv(A.T @ A)`), and reconstructing full-spectrum model arrays that were immediately discarded. Additionally, `lines_for()` rebuilt line dicts on every call, SNIP `background()` used `np.arange` fancy indexing inside its inner loop, and `_locate()` ran a 121-point 0.5 eV shift grid with invariant FWHM/weight terms inside the loop.

### Changes
- **`phenom_translator/eds.py`**
  - Cached `lines_for(el)` with `@lru_cache(maxsize=None)` (audited all 33 callers across the codebase and tests as strictly read-only).
  - Replaced `np.arange` + fancy-index assignments in `background()` SNIP loop with slice masking (`v[p:n - p] = np.where(mask, np.minimum(mid, avg), mid)`).
  - Extracted shared `_basis()` and `_nnls_active(..., need_cov=True)` helpers and eliminated duplicate `np.array(cols).T` construction in `fit()`.
  - Added `fit_batch(cube, total, elements, bg_sum, corr=None, e_min=200.0)` which builds the Gaussian family basis once per grid/montage and skips unused per-point covariance inversion and model reconstruction while preserving exact `round(float(val), 1)` net counts.
  - Hoisted constant `fwhm(x, mn) / 2.3548` and `ywt` out of the shift loop in `_locate()` and replaced the 121-point 0.5 eV scan with a 2-stage coarse-to-fine scan (`2.5` eV → `0.5` eV) plus parabolic refinement.
- **`phenom_translator/runner.py`**
  - Delegated `Run._fit_points()` to `eds.fit_batch()`.

### Measured Impact
- **256-point (16×16) EDS grid fit:** `107.7 ms` (per-point `fit`) → `25.3 ms` (`fit_batch`), **4.3× faster** with exact bit-for-bit net-count parity (`test_fit_batch_matches_per_point_fit_exactly`).

---

## Phase 3 (`2026.12.05.14`) — Image, Montage, Relief, Overlay & Render Hot Paths

### Problem
Several pure-NumPy image and montage routines had asymptotic or memory bottlenecks:
- `analysis.stitch()` ran an $O(P^2 N^3)$ leave-one-out loop calling `np.linalg.lstsq` twice per candidate pair per rejection round.
- `analysis.flatten()` stacked up to 64 full-resolution `float64` tiles (~512 MB for 1024² tiles) and computed a full-res median only to immediately downsample it to 64×64 for a cubic fit.
- `phase_corr`, `_corr_surface`, `drift_shift`, and `relief.integrate()` used full complex `fft2`/`ifft2` on real images (`drift_shift` also computed the cross-spectrum twice).
- `overlay.write()` and `overlay.write_montage()` called `compose()` / `compose_index()` 6 times per study (previewing, resampling, and mapping every element 6×).
- `relief.detrend()` formed a dense `(h*w, 3)` matrix and ran full SVD `lstsq` on every tile; `relief._resample()` ran two Python list comprehensions over `np.interp`.
- `render.png_bytes()` used a Python per-row `b"".join(...)` loop, `to_u8()`/`relief._unit()` ran two separate percentile passes, and `read_png()` concatenated `IDAT` chunks quadratically (`idat += body`).

### Changes
- **`phenom_translator/analysis.py`**
  - Switched `phase_corr()` and `_corr_surface()` to `rfft2`/`irfft2` and extracted `_cross_spectrum()` so `drift_shift()` computes the cross-spectrum once (2 `rfft2` + 2 `irfft2` instead of 4 complex `fft2` + 2 `ifft2`).
  - Replaced `stitch()`'s leave-one-out `lstsq` loop with the exact Sherman-Morrison leverage identity: given normal matrix $G = M^T M$ and $P = G^{-1} B$, the leave-one-out residual for measured pair $i$ is $r_{(-i)} = r_i / (1 - h_{ii})$ where $h_{ii} = G^{-1}_{a,a} + G^{-1}_{b,b} - 2 G^{-1}_{a,b}$. Reduces each rejection round from $O(P^2 N^3)$ to $O(N^3 + P)$ with `< 1e-9` parity against explicit `lstsq(skip=i)`.
  - Updated `flatten()` to shrink each tile to ~64×64 *before* stacking/median and evaluate the cubic polynomial via separable 1-D `U`/`V` broadcasting.
  - Kept `blend()` feathering `ramp` and tile casts in `float32` (matching `blend_to()`).
- **`phenom_translator/overlay.py`**
  - Extracted `_prepare_grid()` and `_prepare_index()` so `write()` and `write_montage()` compute the preview base, pixel-to-cell index, percentile ranges, and normalized element maps once across all generated PNGs (`overlay`, `overlay_dominant`, and per-element PNGs).
- **`phenom_translator/relief.py`**
  - Replaced dense SVD `detrend()` with exact closed-form least-squares plane projection on centered orthogonal grid coordinates $u, v$ (machine-precision `< 1e-11` parity).
  - Switched `integrate()` to `rfft2`/`irfft2`, explicitly zeroing the anti-Hermitian Nyquist derivative bins (`wx_num[0, -1] = 0.0`, `wy_num[H // 2, 0] = 0.0`) so `irfft2` matches `real(ifft2)` to `~1.8e-15`.
  - Vectorized `_resample()` with NumPy bilinear indexing (matching two-pass `np.interp` to `< 1e-12`).
  - Merged `_unit()` percentiles into a single `np.percentile(z, [0.5, 99.5])` call and aliased `_gray = analysis.gray`.
- **`phenom_translator/render.py`**
  - Vectorized `png_bytes()` row-filter prefixing via a single `np.empty((h, 1 + row_bytes), uint8)` buffer.
  - Merged `to_u8()` `nanpercentile` into one call and replaced `idat += body` in `read_png()` with `list.append` + `b"".join`.

### Measured Timings
- `relief.detrend(1024²)`: **2.7 ms**
- `relief._resample(512² → 1536²)`: **29.0 ms**
- `relief.integrate(512²)`: **17.3 ms**
- `analysis.flatten(16 × 512²)`: **9.1 ms**

---

## Phase 4 (`2026.12.05.15`) — Static Hygiene & Leaf Deduplication

### Changes
- **Unused top-level imports removed:** `os`, `Path` (`adminpanel.py`); `hmac` (`webpanel.py`).
- **All 12 redundant local imports removed:** 10 in `runner.py` (`numpy`, `profile`, `Path`), 1 in `panel.py` (`profile`), 1 in `sessions.py` (`profile`).
- **Deduplicated choice validation:** `overlay.again()` now calls `overlay._checked_choices()` instead of repeating the element/color/opacity validation block.
- **Unified `_num()` predicate:** `facility.py` and `survey.py` now import `_num` from `format.py` (`adapter._num` was intentionally kept separate because it coerces values to `float | None`).
- **Removed test-only dead code from production:** moved `analysis._label_slow()` out of `phenom_translator/analysis.py` into `tests/test_phase4.py`.
- **Panel cache hygiene (`panel.py`):** bounded `_EST` to `_EST_MAX = 256` entries (FIFO eviction) and replaced mutable default `cache={}` in `latest_image()` with module-level `_LATEST_IMAGE_CACHE`.

---

## Phase 5 (`2026.12.05.16`) — Modularizing `runner.py`

### Problem
`phenom_translator/runner.py` had grown to 3,330 lines (with `class Run` spanning 2,965 lines), mixing process locking, watchdog/confirmation orchestration, focus/stage control, montage/relief imaging, and EDS acquisition/calibration in one file.

### New Module Layout
`runner.py` was reduced to **1,070 lines (−68%)** by splitting cohesive domains into four internal modules while keeping **every prior `runner.*` and `runner.Run.*` symbol re-exported and intact**:

| Module | LOC | Responsibility |
|---|---|---|
| `runner.py` | 1,070 | Re-exports all `runner_lock` symbols; defines `Run(_FocusMixin, _ImagingMixin, _EdsMixin)` with core lifecycle (`__init__`, `state`, watchdog, `question`/`confirm`, surveys `approve_survey`/`end_survey`/`arrive`, `setup`/`restore`, `_save`, `precheck`, `settle`, `between_studies`, `run`) and `main()`. |
| `runner_lock.py` | 330 | Lock & liveness (`take_lock`, `release_lock`, `lock_holder`, `lock_path`, `pid_alive`, `interrupted`), STOP/confirmation helpers (`panel_dir`, `panel_alive`, `write_stop`, `confirm_policy`, `confirm_timeout_s`, `exclusive_wanted`), pure helpers (`study_offsets`, `study_order`, `topo_mix`, `sharpness`, `trend_peak`, `montage_offset`, `plan_hfw`, `_cal_better`, `_used`, `_uses_eds`), `Stop`, `Refused`. |
| `runner_focus.py` | 648 | `_FocusMixin`: device switching (`need_device`, `switch`, `_switch_stopped`), stage & image shift (`goto`, `_fine`), detector mix/SED/contrast (`sed_share`, `mix_for`, `sed_for`, `cb_for`, `_acquire_checked`), WD memory & focus (`remember_wd`, `sem_focus_after_switch`, `hfw_safe`, `_detail`, `focus_search`, `wait_vacuum`, `wait_signal`, `focus`, `_focus_check`, `focus_curve`, `run_focus`). |
| `runner_imaging.py` | 784 | `_ImagingMixin`: acquisition (`_field`, `_acquire`, `_prepare`, `_image_geometry`, `_field_um`, `_wait_until`) and studies (`run_image`, `run_navcam`, `run_navcam_offset`, `run_move`, `run_montage`, `_montage_grid_setup`, `_montage_maps`, `_topo_passes`, `_relief`, `run_series`, `run_calibration`, `run_particles`). |
| `runner_eds.py` | 605 | `_EdsMixin`: EDS readiness & beam parking (`_eds_ready`, `_spot_frame`, `_park`, `_unpark`, `_eds_view`, `eds_corr`, `eds_count`, `_eds_settings`, `_spectrum_out`, `_spots_image`, `_mark`, `_eds_go`), grid/point/calibration/particle EDS (`run_eds_point`, `run_eds_grid`, `_field_topography`, `_count_grid`, `_fit_points`, `_learn_point_time`, `_overlays`, `run_eds_energy`, `particles_eds`). |

---

## Developer Notes & Invariants to Preserve

1. **Stat-keyed caches (`store.py`, `profile.py`, `facility.py`):**
   - Cache keys include `(path, st_ino, st_mtime_ns, st_size)`, so out-of-process writes, atomic renames, and truncations invalidate automatically.
   - If a test overwrites a file within the same filesystem timestamp tick with identical byte length and inode, either use `store.write_json()` / `profile.save()` / `facility.save_policy()` (which invalidate explicitly) or call `clear_cache()` / `clear_policy_cache()`.
2. **Monkeypatching `runner` module attributes:**
   - Tests patch `runner.sharpness`, `runner.MOSAIC_MAX_PX`, `runner.Run.SED_SETTLE_S`, `runner.Run.EDS_SETTLE_S`, `runner.Run.SETTLE_S`, and methods on `runner.Run`.
   - `runner_focus.py` and `runner_imaging.py` intentionally resolve `sharpness`, `MOSAIC_MAX_PX`, `FULL_MAX_PX`, and `Run.MIX_SED` dynamically through `sys.modules[__package__ + ".runner"]` (`_runner_mod()`) rather than binding them at import time, so monkeypatches on `runner` continue to work. Keep this pattern if adding new configurable module-level constants.
3. **Real-FFT parity in `relief.integrate()`:**
   - Because `integrate()` mirrors slopes to an even `(2h, 2w)` grid, `rfft2`/`irfft2` requires zeroing the anti-Hermitian Nyquist derivative bins (`wx_num[0, -1] = 0.0`, `wy_num[H // 2, 0] = 0.0`) to match `np.real(ifft2(Z))` to machine precision. Do not remove those two lines.
4. **No new runtime dependencies:**
   - `pyproject.toml` core dependencies remain `["numpy>=1.22"]` only. All optimizations use pure NumPy and the Python standard library.

---

## Verification Summary

- **New targeted tests added (16 total):**
  - `tests/test_phase1_cache_and_tail.py` (6 tests: JSON/profile/policy caching & invalidation, `tail_lines`/`tail_jsonl` UTF-8 & BOM safety, streaming `read_usage`, panel & adminpanel deduplication).
  - `tests/test_phase2_eds_perf.py` (4 tests: `lines_for` LRU caching, exact `fit_batch` vs `fit` parity, SNIP background accuracy, 2-stage `_locate` shift recovery).
  - `tests/test_phase3_image_perf.py` (6 tests: `rfft2` `phase_corr`/`drift_shift` parity, Sherman-Morrison LOO vs explicit `lstsq(skip=i)`, `flatten` shading removal, `detrend`/`integrate`/`_resample` parity, PNG round-trip, single-pass `overlay.write` precomputation).
- **Full test suite:** `python -m pytest -q` passed in full on `phenom_translator` after every phase (`2026.12.05.12`, `2026.12.05.13`, `2026.12.05.15`, and `2026.12.05.16`).
