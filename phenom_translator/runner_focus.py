"""runner_focus.py — device switching, stage moves, image shift, detector mix/SED/contrast, and focus methods for Run."""
from __future__ import annotations

import math
import time

import numpy as np

from . import store
import sys
from .runner_lock import NAVCAM_MODES, SEM_MODES, STAGE_MEMORY, Stop, sem_stage, topo_mix, trend_peak


def _runner_mod():
    return sys.modules[__package__ + ".runner"]


class _FocusMixin:
    """Device switching, stage positioning, detector setup, and focus methods mixed into runner.Run."""

    # ---- phase 2b: device, stage, focus, SED --------------------------------------------------------------------
    def need_device(self, device: str):
        """The sample under `device` ('Sem' or 'NavCam'): moved there if it is not (named in the operator's Yes)."""
        modes = SEM_MODES if device == "Sem" else NAVCAM_MODES
        if self.a.operational_mode() in modes:
            self.allowed_modes = modes
            return
        self.log(f"selecting the {device}")
        if device == "Sem" and self.home is None and getattr(self, "_start_from_record", None) is None:
            # the start phnt expects (its record of the stage under the SEM), also when no question was asked
            mem = sem_stage(self._holder_id())
            self._start_from_record = (mem["x_m"], mem["y_m"]) if mem else None
        self.allowed_modes = ()                   # the mode passes through Selecting... meanwhile
        self.changed.add("device")
        got = self.switch(device)
        if got not in modes:
            raise RuntimeError(f"selecting the {device} left the instrument in {got}")
        self.allowed_modes = modes
        self._view_changed = device == "Sem" or self._view_changed
        if device == "Sem" and self.home is None:
            st = self.a.stage()
            self.home = [st["x_m"], st["y_m"]]
            self.results["home_m"] = list(self.home)
            self.remember_stage(st["x_m"], st["y_m"], "the start, under the SEM")
            self._check_start(st["x_m"], st["y_m"])

    START_TOLERANCE_MM = 0.5

    def _check_start(self, x_m: float, y_m: float):
        """Under the SEM, the start against the one the question gave from phnt's record (under the NavCam the stage
        reads a fixed position). 2026-12-09 at the XL: after the holder was reloaded the record was 18 mm off; a move
        by an offset from it went into an empty socket, 25 mm from the stub the question named. Off by more than
        START_TOLERANCE_MM with a position given as an offset from the start (move x/y, points, eds.at_um), the
        request stops before anything moves; the record now holds the stage's real start, so the next question
        names it. Moves to a point of an image are absolute and unaffected."""
        said = getattr(self, "_start_from_record", None)
        if not said:
            return
        off_mm = math.hypot(x_m - said[0], y_m - said[1]) * 1e3
        if off_mm <= self.START_TOLERANCE_MM:
            return
        rel = [n for n, s in self.studies.items() if
               (s.get("kind") == "move" and not (s.get("move") or {}).get("image")
                and not (s.get("move") or {}).get("to_home")
                and ((s.get("move") or {}).get("x_um") or (s.get("move") or {}).get("y_um")))
               or s.get("points") or (s.get("eds") or {}).get("at_um")]
        self.results["start_check"] = {"said_mm": [round(said[0] * 1e3, 3), round(said[1] * 1e3, 3)],
                                       "found_mm": [round(x_m * 1e3, 3), round(y_m * 1e3, 3)],
                                       "off_mm": round(off_mm, 2)}
        if not rel:
            self.note(f"under the SEM the stage is at ({x_m * 1e3:.3f}, {y_m * 1e3:.3f}) mm, {off_mm:.1f} mm from the "
                      f"start the question gave (phnt's record; the holder reloaded or the stage moved in the Phenom "
                      f"UI since): the images are where the stage is")
            return
        raise Stop(
            f"under the SEM the stage is at ({x_m * 1e3:.3f}, {y_m * 1e3:.3f}) mm, {off_mm:.1f} mm from the start the "
            f"question gave ({said[0] * 1e3:.3f}, {said[1] * 1e3:.3f}) mm from phnt's record (the holder reloaded or "
            f"the stage moved in the Phenom UI since): {', '.join(rel)} {'gives' if len(rel) == 1 else 'give'} "
            "positions from the start, so nothing "
            "was moved; send the request again (its question names the real start now), or move to a point of a "
            "NavCam image (absolute)")

    SEM_ONLINE_S = 360.0      # W1 at the XL (2026-12-07): "SEM offline" ~30 s after a wake, the chamber pumping down
    SEM_RETRY_S = 10.0

    def select_when_online(self, device: str) -> str:
        """select_device; for the SEM, while the Phenom rejects it as offline (after a wake: the NavCam at once, the
        SEM once the chamber has pumped down), tried again every SEM_RETRY_S up to SEM_ONLINE_S, saying so; STOP
        works meanwhile. What the SEM and the vacuum read while waiting is kept (results.sem_online)."""
        t0, seen = time.monotonic(), []
        while True:
            self.state(message=f"moving the sample under the {'SEM' if device == 'Sem' else 'NavCam'}")
            try:
                got = self.a.select_device(device)
                if seen:
                    self.results["sem_online"] = {"waited_s": round(time.monotonic() - t0, 1), "seen": seen[-12:]}
                return got
            except Exception as e:  # noqa: BLE001
                if device != "Sem" or "SEM offline" not in str(e):
                    raise
                if time.monotonic() - t0 > self.SEM_ONLINE_S:
                    self.results["sem_online"] = {"waited_s": round(time.monotonic() - t0, 1), "seen": seen[-12:]}
                    raise RuntimeError(f"the SEM stayed offline for {self.SEM_ONLINE_S:.0f} s: {e}") from e
            try:
                q = self.a.quick()
                cr = q.get("charge_reduction") or {}
                seen.append({"t_s": round(time.monotonic() - t0, 1), "sem_mode": self.a.sem_mode(),
                             "pressure_pa": cr.get("pressure_pa"), "stable": cr.get("stable")})
            except Exception:  # noqa: BLE001
                pass
            if len(seen) <= 1:
                self.log("the SEM is offline (pumping down after the wake): trying again every "
                         f"{self.SEM_RETRY_S:g} s")
            self.state(message=f"waiting for the SEM to come online ({time.monotonic() - t0:.0f} s; the chamber pumping "
                               "down after the wake)")
            end = time.monotonic() + self.SEM_RETRY_S
            while time.monotonic() < end:
                r = self._stop_requested()
                if r:
                    raise Stop(r)
                self.check()
                time.sleep(0.5)

    def switch(self, device: str) -> str:
        """The sample under `device`, the way the Phenom UI does it. With exclusive access held, the UI cannot start
        the live SEM scan after the switch ("SetSEMViewingMode: Access denied, system in use by phnt", J5
        2026-12-01), and the SEM then shows no signal (a white image, or noise after the automatic contrast). So
        exclusive access is let go for the switch, and taken again once the instrument is under the device and,
        for the SEM, a test frame shows the sample (wait_signal). The watchdog still watches meanwhile."""
        held = self._exclusive
        if held:
            self.a.exclusive_release()
            self._exclusive = False
            self.log(f"exclusive access let go for the switch to the {device}")
        try:
            got = self.select_when_online(device)
            self.check()
            if device == "Sem":
                from . import profile as _prof_mod
                # J5 (.23, 2026-12-01): still no signal: a switch through PyPhenom leaves the SEM Blank (no scan);
                # the UI's SetSEMViewingMode turns the scan on. phnt does that itself
                self.results.setdefault("live_scan", []).append(self.a.start_live_scan())
                self.check()
                # J5 (.24): the image taken at 22.7 Pa, the chamber pumping down after the switch (0.1 Pa later)
                self.state(message="under the SEM: waiting for the vacuum to settle (up to 2 min)")
                self.results.setdefault("vacuum_wait", []).append(self.wait_vacuum())
                if _prof_mod.cap(self.prof, "direct_wd"):
                    # J5 (.21): the WD was still the NavCam view's 3 mm (the sample in focus at ~10 mm): a switch through
                    # PyPhenom does not set the WD as the UI does. So: the WD last seen in focus for this holder, or a
                    # focus search; then the signal check
                    self.state(message="under the SEM: setting the WD (the one last in focus, or a focus search)")
                    self.results.setdefault("sem_focus", []).append(self.sem_focus_after_switch())
                    self._wd_coarse = True      # good to ~0.1 mm: enough over 200 µm, not for a narrower field
                    self.state(message="under the SEM: waiting for the image signal (up to 1 min)")
                    self.results.setdefault("signal_wait", []).append(self.wait_signal())
        finally:
            if held:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True
                self.log("exclusive access taken again")
        return got

    # ---- the WD after a switch to the SEM -------------------------------------------------------------------------
    MEMORY = "sem_focus.json"

    def _holder_id(self) -> str:
        try:
            return str((self.a.holder() or {}).get("id") or "unknown")
        except Exception:  # noqa: BLE001
            return "unknown"

    def remember_stage(self, x_m: float, y_m: float, how: str):
        """The stage's position under the SEM on this holder (live\\sem_stage.json), for the question and the status
        while the sample is under the NavCam (runner_lock.sem_stage)."""
        try:
            mem = store.read(STAGE_MEMORY)
            mem[self._holder_id()] = {"x_m": float(x_m), "y_m": float(y_m), "how": how, "request": self.id,
                                      "time": time.time()}
            store.write_json(store.path(STAGE_MEMORY), mem)
        except Exception as e:  # noqa: BLE001 - a record only
            self.log(f"sem_stage memory: {e}")

    def remember_wd(self, wd_m: float, how: str):
        """The WD at which the sample on this holder was in focus under the SEM (PHNT_HOME/sem_focus.json)."""
        lo, hi = self.prof["ranges"]["wd_mm"]
        if not (lo <= wd_m * 1e3 <= hi):
            return
        mem = store.read(self.MEMORY)
        mem[self._holder_id()] = {"wd_m": wd_m, "how": how, "request": self.id, "time": time.time()}
        store.write_json(store.path(self.MEMORY), mem)

    def sem_focus_after_switch(self) -> dict:
        wd_now = self.a.wd()["wd_m"]
        mem = store.read(self.MEMORY).get(self._holder_id())
        if mem and mem.get("wd_m"):
            if abs(wd_now - mem["wd_m"]) > 0.1e-3:
                self.changed.add("wd_m")
                self.a.set_wd(mem["wd_m"])
            c = self._detail()
            if c is None or c > 0.3:
                return {"from": "memory", "wd_mm": round(mem["wd_m"] * 1e3, 4), "was_mm": round(wd_now * 1e3, 4),
                        "seen": mem.get("how"), "corr": c}
            out = self.focus_search(wd_now)   # another sample height on this holder: search after all
            out["memory_mm"] = round(mem["wd_m"] * 1e3, 4)
            return out
        return self.focus_search(wd_now)

    def hfw_safe(self, hfw_m: float) -> float:
        """A field width kept inside the range the Phenom gives now: the largest field shrinks as the WD grows (J5,
        .22: "SetSEMHFW ... 0.000711612 out of range, Max 0.000664973" after the focus search moved the WD)."""
        try:
            r = self.a.hfw().get("range_m")
        except Exception:  # noqa: BLE001
            r = None
        if r and not r[0] <= hfw_m <= r[1]:          # a field inside the range is set as it is (a restore exact)
            hfw_m = min(max(hfw_m, r[0] * 1.001), r[1] * 0.999)
        return self.a.set_hfw(hfw_m)

    def _detail(self, hfw_um: float = 500.0):
        """One small frame over a wide field: the correlation of neighbouring pixels, or None. It tells signal from
        noise, not focus: blur raises it (2026-12-03: 0.86 on salt crystals ~11 mm out of focus)."""
        hfw0 = self.a.hfw()["hfw_m"]
        self.changed.add("hfw_m")
        self.hfw_safe(hfw_um * 1e-6)
        try:
            img = self.a.acquire_sem({"size_px": [256, 256], "frames": 2}).get("array")
        finally:
            self.hfw_safe(hfw0)
        if img is None:
            return None
        a = np.asarray(img, dtype=float)
        a = a.mean(axis=-1) if a.ndim == 3 else a
        if a.std() < 1e-6:
            return None
        return float(np.corrcoef(a[:, :-1].ravel(), a[:, 1:].ravel())[0, 1])

    SEARCH_PEAK = 1.2      # the coarse sweep's best over its trend: under this, no clear focus (salt: 1.37; noise
                           # alone, 5 % per frame, reaches ~1.3 at most in simulation)

    def focus_search(self, wd_now: float) -> dict:
        """No WD known for this holder: three sweeps of small frames, each scored by its detail: the widest field
        at WD 2-20 mm in 0.5 mm steps (a wide field keeps detail over a deep focus), then a 500 µm field ±0.75 mm in
        0.1 mm steps, then 300 µm ±0.15 mm in 0.025 mm steps. The first two picked over their trend (`trend_peak`:
        the BSD's signal rises toward short WD). No clear peak in the first: the WD left as it was, with a warning.
        The field put back after."""
        t0 = time.monotonic()
        lo, hi = self.prof["ranges"]["wd_mm"]
        hfw0 = self.a.hfw()["hfw_m"]
        self.changed.update({"wd_m", "hfw_m"})

        def sweep(wds, hfw_m, px):
            out = []
            for wd in wds:
                self.check()
                self.a.set_wd(wd)
                self.hfw_safe(hfw_m)
                img = self.a.acquire_sem({"size_px": [px, px], "frames": 1}).get("array")
                if img is None:
                    raise RuntimeError("the focus search needs the images' pixels, which were not readable")
                a = np.asarray(img, dtype=float)
                out.append(_runner_mod().sharpness(a.mean(axis=-1) if a.ndim == 3 else a))
            return out

        def around(c, half, step):
            return [w for w in (c + d * 1e-3 for d in np.arange(-half, half + 1e-9, step)) if lo <= w * 1e3 <= hi]
        try:
            wide = (self.a.hfw().get("range_m") or [0, 877e-6])[1]
            coarse = [w * 1e-3 for w in np.arange(max(lo, 2.0), min(hi, 20.0) + 1e-9, 0.5)]
            sc = sweep(coarse, wide, 128)
            i, lift = trend_peak(coarse, sc)
            peak = float(np.exp(lift))          # the peak over the sweep's trend (1.4 on the salt, 2026-12-03)
            curve = [[round(w * 1e3, 2), round(v, 4)] for w, v in zip(coarse, sc)]
            if peak < self.SEARCH_PEAK:
                self.a.set_wd(wd_now)
                return {"from": "search", "warning": f"no clear focus between {coarse[0] * 1e3:.1f} and "
                        f"{coarse[-1] * 1e3:.1f} mm (peak over the trend {peak:.2f}): the WD left at "
                        f"{wd_now * 1e3:.2f} mm", "curve": curve, "seconds": round(time.monotonic() - t0, 1)}
            mid = around(coarse[i], 0.75, 0.1)
            sm = sweep(mid, 500e-6, 256)
            j, _ = trend_peak(mid, sm, deg=1) if len(mid) >= 7 else (int(np.argmax(sm)), 0.0)
            fine = around(mid[j], 0.15, 0.025)
            sf = sweep(fine, 300e-6, 256)
            got = self.a.set_wd(fine[int(np.argmax(sf))])
            self.remember_wd(got, "focus search after a switch")
            return {"from": "search", "wd_mm": round(got * 1e3, 4), "was_mm": round(wd_now * 1e3, 4),
                    "peak_over_trend": round(peak, 2), "curve": curve, "frames": len(coarse) + len(mid) + len(fine),
                    "seconds": round(time.monotonic() - t0, 1)}
        finally:
            self.hfw_safe(hfw0)

    def wait_vacuum(self, timeout_s: float = 120.0) -> dict:
        """Until the vacuum is stable again (charge reduction's target reached), up to timeout_s."""
        t0 = time.monotonic()
        cr = {}
        while time.monotonic() - t0 < timeout_s:
            self.check()
            try:
                cr = self.a.charge_reduction() or {}
            except Exception:  # noqa: BLE001
                return {"s": round(time.monotonic() - t0, 1), "note": "vacuum not readable"}
            if cr.get("stable"):
                return {"s": round(time.monotonic() - t0, 1), "pressure_pa": cr.get("pressure_pa")}
            time.sleep(1.0)
        return {"s": round(time.monotonic() - t0, 1), "pressure_pa": cr.get("pressure_pa"),
                "warning": f"the vacuum not stable {timeout_s:.0f} s after the switch"}

    def wait_signal(self, timeout_s: float = 60.0, hfw_um: float = 500.0) -> dict:
        """Small test frames, over a wide field (where a sample shows detail), until the image shows the sample:
        neighbouring pixels correlate in an image of something, not in noise. A saturated frame gets the automatic
        contrast once. The field is put back after. No detail within timeout_s: a warning, and the study goes on."""
        t0 = time.monotonic()
        hfw_info = self.a.hfw()
        hfw0 = hfw_info["hfw_m"]
        lo, hi = hfw_info.get("range_m") or (0, hfw_um * 1e-6)
        self.changed.add("hfw_m")
        self.hfw_safe(min(hi, max(lo, hfw_um * 1e-6)))
        try:
            return self._wait_signal(t0, timeout_s)
        finally:
            self.hfw_safe(hfw0)

    def _wait_signal(self, t0, timeout_s) -> dict:
        checks, corr, cb_done, beam = 0, None, False, None
        while True:
            self.check()
            try:
                beam = self.a.beam_blank()
            except Exception:  # noqa: BLE001
                pass
            img = self.a.acquire_sem({"size_px": [256, 256], "frames": 2}).get("array")
            checks += 1
            if img is None:
                return {"s": round(time.monotonic() - t0, 1), "checks": checks, "note": "pixels not readable: not checked"}
            a = np.asarray(img, dtype=float)
            if a.ndim == 3:
                a = a.mean(axis=-1)
            if a.std() < 1e-6:
                if not cb_done:
                    self.changed.add("cb")
                    self.a.auto_contrast()
                    cb_done = True
            else:
                x, y = a[:, :-1].ravel(), a[:, 1:].ravel()
                corr = float(np.corrcoef(x, y)[0, 1])
                if corr > 0.3:
                    return {"s": round(time.monotonic() - t0, 1), "checks": checks, "corr": round(corr, 3), "beam": beam}
            if time.monotonic() - t0 > timeout_s:
                return {"s": round(time.monotonic() - t0, 1), "checks": checks, "corr": corr, "beam": beam,
                        "warning": f"no detail in a 500 µm field {timeout_s:.0f} s after the sample went under the "
                                   "SEM: a featureless sample, or no signal (check the images)"}
            time.sleep(1.0)

    def _switch_stopped(self, device: str) -> str:
        """The switch back after a STOP: no test frames (check() would raise); exclusive access let go as above."""
        held = self._exclusive
        if held:
            self.a.exclusive_release()
            self._exclusive = False
        try:
            return self.a.select_device(device)
        finally:
            if held:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True

    def goto(self, x_um: float, y_um: float, mode: str = "backlash") -> dict:
        """The stage to an offset (µm) from home: checked against limits.max_move_mm and the stroke, backlash-corrected,
        read back, the last few µm by image shift (_fine). Returns {target_um, at_um, error_um, image_shift_um?}.
        The XL's stage lands on a 10 µm grid (O7, 2026-12-05: error_um up to 7.07 µm, half the grid's diagonal) and
        the Phenom UI places the rest by image shift (2026-12-05: the shift read (4.21, 2.51) µm, O8's offset)."""
        if self.home is None:
            raise RuntimeError("no start position yet (the sample is under the NavCam): moves are made under the SEM")
        lim = self.prof["limits"]["max_move_mm"] * 1000.0
        if self._move_limit_um is not None:          # inside a survey: the stub's disc, from its centre
            lim = self._move_limit_um
        if math.hypot(x_um, y_um) > lim + 1e-6:
            raise RuntimeError(f"({x_um}, {y_um}) µm is beyond {lim / 1000:.3f} mm from "
                               + (f"stub {self._stub}'s centre" if self._stub else
                                  "home (limits.max_move_mm)"))
        x, y = self.home[0] + x_um * 1e-6, self.home[1] + y_um * 1e-6
        if self.stroke:
            nav = (
                "navcam_x_m" in self.stroke
                and self.allowed_modes != SEM_MODES
                and self.a.operational_mode() in NAVCAM_MODES
            )
            xr = self.stroke["navcam_x_m" if nav else "x_m"]
            yr = self.stroke["navcam_y_m" if nav else "y_m"]
            if not (xr[0] <= x <= xr[1] and yr[0] <= y <= yr[1]):
                raise RuntimeError(f"({x * 1e3:.3f}, {y * 1e3:.3f}) mm is outside the stage's stroke")
        self.check()
        self.changed.add("stage")
        self._moving = True
        try:
            st = self.a.move_to(x, y, mode) if mode != "backlash" else self.a.move_to(x, y)
        except Exception:
            self.check()                          # stopped by the watchdog: a Stop, not a failure
            raise
        finally:
            self._moving = False
        self.check()
        shift = None
        if mode == "backlash":
            st, shift = self._fine(x, y, st)
        at = [(st["x_m"] - self.home[0]) * 1e6, (st["y_m"] - self.home[1]) * 1e6]
        return {"target_um": [x_um, y_um], "at_um": [round(at[0], 2), round(at[1], 2)],
                "error_um": round(math.hypot(at[0] - x_um, at[1] - y_um), 2),
                **({"image_shift_um": shift} if shift is not None else {})}

    IMAGE_SHIFT_MAX_UM = 10.0      # the most of a position made by image shift (the XL's grid: 7.07 at most)
    IMAGE_SHIFT_MIN_UM = 0.1

    def _fine(self, x_m: float, y_m: float, st: dict):
        """After a stage move to (x_m, y_m) that landed at st (the stage's grid): the rest by image shift, as the
        Phenom UI does, if within IMAGE_SHIFT_MAX_UM and the shift's range; kept only if the read-back comes closer
        (it includes the shift). Returns (the stage read now, the shift set in µm or a "not: ..." reason, or None
        when nothing was left). ranges.fine_by_image_shift false: the stage's grid alone."""
        if not self.prof["ranges"].get("fine_by_image_shift", True):
            return st, None
        rx, ry = x_m - st["x_m"], y_m - st["y_m"]
        off = math.hypot(rx, ry) * 1e6
        if off < self.IMAGE_SHIFT_MIN_UM:
            return st, None
        if off > self.IMAGE_SHIFT_MAX_UM:
            return st, f"not: {off:.1f} µm off, more than {self.IMAGE_SHIFT_MAX_UM:g} µm for an image shift"
        try:
            sh = self.a.image_shift()
            cur = sh["xy_m"]
            new = [cur[0] + rx, cur[1] + ry]
            lo, hi = sh.get("range_m") or [-5e-5, 5e-5]
            lo, hi = (lo if not isinstance(lo, list) else min(lo)), (hi if not isinstance(hi, list) else max(hi))
            if not all(lo <= v <= hi for v in new):
                return st, f"not: the shift ({new[0] * 1e6:.1f}, {new[1] * 1e6:.1f}) µm is outside its range"
            self.changed.add("stage")
            self.a.set_image_shift(*new)
            st2 = self.a.stage()
        except Exception as e:  # noqa: BLE001 - the stage's grid position stands
            self.check()
            return st, f"not: {type(e).__name__}: {e}"
        if math.hypot(x_m - st2["x_m"], y_m - st2["y_m"]) * 1e6 > off - 0.05:
            try:
                self.a.set_image_shift(*cur)            # no closer: as it was
            except Exception:  # noqa: BLE001
                pass
            return st, "not: the read-back did not come closer"
        return st2, [round(new[0] * 1e6, 2), round(new[1] * 1e6, 2)]

    MIX_SED = 0.5     # the Phenom software's Mix (BSD + SED) button: the four segments 0.125 each, the SED 0.5

    @staticmethod
    def sed_share(s: dict) -> float:
        st = s.get("setup") or {}
        if st.get("detector") != "Mix" or st.get("topo"):
            return 0.0                   # the topo dial: the BSD's segments only
        return float(st.get("sed_fraction", _runner_mod().Run.MIX_SED))

    def mix_for(self, s: dict) -> dict:
        """detector Mix: phnt sets the mix itself, the BSD's four segments equally and the SED its share
        (setup.sed_fraction, 0.5 as the Phenom software's Mix button), and puts the one found back at the end
        (2026-12-03: Mix took whatever the software's buttons had stored: after its BSD Topo, the four segments and
        no SED, the same as All, while phnt switched the SED on for it)."""
        topo = (s.get("setup") or {}).get("topo")
        if topo:
            want, f = topo_mix(*topo), 0.0
        else:
            f = self.sed_share(s)
            want = {"bsdA": (1 - f) / 4, "bsdB": (1 - f) / 4, "bsdC": (1 - f) / 4, "bsdD": (1 - f) / 4, "sed": f,
                    "stem": 0.0}
        self.check()
        got = self.a.set_mix_factors(want)
        self._mix_sed = f
        self.changed.add("mix")
        self._view_changed = True        # another signal: the contrast again
        return {k: round(v, 4) for k, v in got.items()}

    SED_SETTLE_S = 5.0      # after switching the SED on, before its contrast is set (J7: under ~10 s)
    EXPOSURE_BAD = 0.5      # an image this much saturated or black is taken again once, after auto contrast

    def _acquire_checked(self, acq: dict, s: dict, strict: bool = False,
                         first: tuple[dict, float] | None = None) -> tuple[dict, float, dict | None]:
        """An image, checked: mostly saturated or black (the contrast wrong for what the detector sees now), the
        Phenom's automatic contrast and the image once more, unless the study turned auto_contrast off. Still so:
        once more after the beam has settled from a kV or spot change (BEAM_SETTLE_S); then strict (a montage's
        first tile, whose contrast every tile keeps) stops the study, otherwise a warning. Returns (result,
        seconds, what was redone or None)."""
        from . import analysis
        res, dt = self._acquire(acq) if first is None else first
        ex = analysis.exposure(res.get("array")) if res.get("array") is not None else None
        if not ex or max(ex.values()) < self.EXPOSURE_BAD:
            return res, dt, None
        why = "saturated" if ex["saturated"] >= ex["black"] else "black"
        if (s.get("setup") or {}).get("auto_contrast") is False:
            self.note(self._exposure_warning(why, ex[why], retaken=False))
            return res, dt, None
        self.log(f"image {why} ({ex[why] * 100:.0f} %): auto contrast and again")
        cb = self.cb_for(acq.get("detector", "All"), {"setup": {"auto_contrast": True}})
        res2, dt2 = self._acquire(acq)
        ex2 = analysis.exposure(res2.get("array")) if res2.get("array") is not None else None
        redo = {"first": {why: ex[why]}, "auto_contrast": cb, "after": ex2}
        if ex2 and max(ex2.values()) >= self.EXPOSURE_BAD:
            # 2026-12-09 at the XL: the first tile of a montage right after 5.3 -> 15 kV and a spot change came back
            # white, the automatic contrast then made it black, and the three tiles after it were taken black with
            # that contrast. The beam was still settling: wait for it, and try the contrast once more
            settle = float(getattr(self, "BEAM_SETTLE_S", 30.0))
            changed_at = getattr(self, "_beam_changed_at", None)
            rem = (settle - (time.monotonic() - changed_at)) if changed_at is not None else 0.0
            wait = min(settle, max(3.0 if settle > 0 else 0.0, rem))
            self.log(f"image still {'saturated' if ex2['saturated'] >= ex2['black'] else 'black'}: "
                     f"{wait:.0f} s for the beam, auto contrast and again")
            end = time.monotonic() + wait
            while time.monotonic() < end:
                self.check()
                time.sleep(min(0.5, max(0.0, end - time.monotonic())))
            cb3 = self.cb_for(acq.get("detector", "All"), {"setup": {"auto_contrast": True}})
            res3, dt3 = self._acquire(acq)
            ex3 = analysis.exposure(res3.get("array")) if res3.get("array") is not None else None
            redo.update(waited_s=round(wait, 1), auto_contrast_again=cb3, after_wait=ex3)
            res2, dt2, ex2 = res3, dt2 + dt3, ex3
        if ex2 and max(ex2.values()) >= self.EXPOSURE_BAD:
            why2 = "saturated" if ex2["saturated"] >= ex2["black"] else "black"
            redo["still"] = why2
            if strict:
                raise RuntimeError(self._exposure_warning(why2, ex2[why2], retaken=True)
                                   + ": no montage taken (every tile would keep this contrast)")
            self.note(self._exposure_warning(why2, ex2[why2], retaken=True))
        return res2, round(dt + dt2, 2), redo

    @staticmethod
    def _exposure_warning(why: str, share: float, retaken: bool) -> str:
        """2026-12-07 at the XL: a 40 µm image of a carbon film on glass came back 100 % white after the automatic
        contrast, and the study said ok."""
        cause = ("a charging sample (an insulator, or a film not connected to the holder) or a detector flooded"
                 if why == "saturated" else "no signal (the beam off the sample, or the detector)")
        return (f"the image is {share * 100:.0f} % {why}" + (" even after the automatic contrast" if retaken else "")
                + f": it shows no detail; likely {cause}")

    def sed_for(self, detector: str):
        if detector not in ("Sed", "Mix"):
            return
        if detector == "Mix" and getattr(self, "_mix_sed", None) == 0.0:
            return                       # a Mix without the SED: it stays as it is
        st = (self.a.sed() or {}).get("state")
        if st == "Enabled":
            return
        if st == "NotAllowed":
            raise RuntimeError("the SED is not allowed now (it needs high vacuum: charge reduction Off, and the "
                               "vacuum stable): use a BSD detector, or wait")
        self.changed.add("sed")
        got = self.a.sed_enable()
        if got != "Enabled":
            raise RuntimeError(f"the SED did not enable ({got})")
        self._view_changed = True      # J6: the SED image with the BSD's contrast came out nearly black
        # J7 (2026-12-03): the automatic contrast right after the SED came on set the brightness too low (0.23
        # against 0.31 ~10 s later, twice): the first image white. Its signal settles first
        self.log(f"the SED is on: {self.SED_SETTLE_S:g} s for its signal to settle")
        self._wait_until(time.monotonic() + self.SED_SETTLE_S)

    def cb_for(self, detector: str, s: dict) -> dict | None:
        """The Phenom's automatic contrast and brightness when what the detector sees changed (the sample just
        went under the SEM, the SED came on, another detector than the last one), or when setup.auto_contrast asks;
        never when it is false. Put back as found at the end."""
        want = (s.get("setup") or {}).get("auto_contrast")
        if want is False:
            return None
        if not (want or self._view_changed or detector != self._cb_detector):
            return None
        self.check()
        self.changed.add("cb")
        # the automatic contrast works on the live view's detector: the view is put on the study's detector first
        # (J6, 2026-12-01: the SED image black, its contrast set for the BSD the view was on); put back at the end
        if detector and (detector != (self.found or {}).get("detector") or "view_detector" in self.changed):
            self.changed.add("view_detector")
            self.a.set_view_detector(detector)
        got = self.a.auto_contrast()
        self.check()
        self._cb_detector, self._view_changed = detector, False
        return {k: round(v, 4) for k, v in got.items()}

    def focus(self, f: dict, s: dict) -> dict:
        """The focus block: auto (the Phenom's), fine (FineOnly), fixed_wd, curve (phnt's WD sweep), none."""
        mode = f.get("mode", "auto")
        if mode == "none":
            return {"mode": "none"}
        self._wd_coarse = False
        self.changed.add("wd_m")
        t0 = time.monotonic()
        if mode == "fixed_wd":
            wd_mm = f.get("wd_mm", (s.get("setup") or {}).get("wd_mm"))
            if wd_mm is None:
                raise ValueError("focus.mode fixed_wd needs the WD: focus.wd_mm (or setup.wd_mm)")
            got = self.a.set_wd(float(wd_mm) / 1000.0)
            out = {"mode": mode}
        elif mode == "curve":
            got, out = self.focus_curve(f, s)
        else:
            from . import profile as _prof_mod
            det = (s.get("setup") or {}).get("detector", "All")
            wd0 = self.a.wd()["wd_m"]
            direct_wd = _prof_mod.cap(self.prof, "direct_wd")
            before = self._focus_check(det, "before") if direct_wd else None
            check_cb = None
            # a check image mostly white or black (the contrast set for something else) is judged after the
            # automatic contrast too (2026-12-04, the holder's trench: 89 % white, "still blurred" for a sharp focus)
            if before is not None and (before.get("contrast", 1.0) < self.FLAT_CONTRAST or before.get("clipped")):
                # M11 at the XL (2026-12-04): on carbon, with the contrast set for bright crystals, the check images
                # were black (sharpness 0 before and after): the autofocus could not be judged, nor fall back
                try:
                    self.changed.add("cb")
                    check_cb = {k: round(v, 4) for k, v in (self.a.auto_contrast() or {}).items()}
                    before = self._focus_check(det, "before")
                except Exception as e:  # noqa: BLE001 - judged as it is
                    self.log(f"auto contrast for the focus check: {type(e).__name__}: {e}")
            self.a.keep_awake()
            self._focusing = True
            try:
                got = self.a.autofocus("FineOnly" if mode == "fine" else "Auto")
            except Exception:
                self.check()
                raise
            finally:
                self._focusing = False
            self.check()
            out = {"mode": mode, **({"check_auto_contrast": check_cb} if check_cb else {})}
            # the Phenom's result checked against the WD it started from (2026-12-03: from 11.97 mm on a sample it
            # stopped at 3.3 mm, its usual false end, and the images were blurred)
            after = self._focus_check(det, "after") if direct_wd else None
            false_end = self.prof["ranges"].get("autofocus_false_end_mm")
            if false_end is None and getattr(self.a, "name", "") == "ui":
                false_end = 3.3
            at_false_end = bool(false_end) and abs(got * 1e3 - float(false_end)) < 0.05 and \
                abs(got - wd0) * 1e3 > self.FOCUS_JUMP_MM
            if at_false_end and not direct_wd:
                out["rejected"] = {"wd_mm": round(got * 1e3, 4), "from_wd_mm": round(wd0 * 1e3, 4)}
                out["false_end"] = True
                self._autofocus_false_end = dict(out["rejected"])
                msg = (
                    f"the Phenom's autofocus went to WD {got * 1e3:.2f} mm (from {wd0 * 1e3:.2f} mm), where it stops "
                    "when it fails on this instrument (ranges.autofocus_false_end_mm): direct WD recovery is "
                    f"unavailable in UI mode — refocus near {wd0 * 1e3:.2f} mm in the Phenom UI before imaging"
                )
                out["warning"] = msg
                self.results.setdefault("warnings", []).append(msg)
                self.log(msg)
            else:
                if not at_false_end:
                    self._autofocus_false_end = None
                if at_false_end and not (before and after):
                    before = before or {"sharpness": 0.0}
                    after = after or {"sharpness": 0.0}
                if before and after:
                    out["check"] = {"before": {"wd_mm": round(wd0 * 1e3, 4), "sharpness": before.get("sharpness")},
                                    "after": after.get("sharpness")}
                    blurred = (after.get("sharpness", 0) < self.ARRIVAL_MIN[1]
                               or after.get("snr", 0) < self.ARRIVAL_MIN[0])
                    far = abs(got - wd0) * 1e3 > self.FOCUS_JUMP_MM
                    flat = before.get("contrast", 1.0) < self.FLAT_CONTRAST or bool(before.get("clipped"))
                    no_detail = (before.get("sharpness", 0) < self.NO_DETAIL and after.get("sharpness", 0) < self.NO_DETAIL
                                 and not flat and not after.get("clipped"))
                    if no_detail:
                        out["featureless"] = True
                    if flat and not at_false_end:
                        out["warning"] = ("the autofocus could not be checked: the check images were flat (no signal) or "
                                          "mostly white or black even after the automatic contrast; the focus is the "
                                          "Phenom's, unjudged")
                    elif at_false_end or after.get("sharpness", 0) < self.FOCUS_WORSE * before.get("sharpness", 0) or (
                            blurred and far):
                        # M11 at the XL (2026-12-04, .10): on bare carbon from 7.5 mm the Phenom went to 3.3 mm again,
                        # 0.25 after against 0.03 before: "sharper", both blur. A far jump that ends blurred is not kept
                        self.a.set_wd(wd0)
                        out["rejected"] = {"wd_mm": round(got * 1e3, 4), "sharpness": after.get("sharpness")}
                        got_was, got = got, wd0
                        msg = (f"the Phenom's autofocus went to WD {out['rejected']['wd_mm']:.2f} mm, "
                               + (f"where it stops when it fails on this instrument (ranges.autofocus_false_end_mm; "
                                  f"sharpness {after.get('sharpness')} there)" if at_false_end else
                                  f"still blurred there (sharpness {after.get('sharpness')}, {abs(got_was - wd0) * 1e3:.1f} "
                                  f"mm from {wd0 * 1e3:.2f} mm)" if after.get("sharpness", 0) >= self.FOCUS_WORSE * before.get(
                                      "sharpness", 0) else
                                  f"less sharp (sharpness {after.get('sharpness')}) than at {wd0 * 1e3:.2f} mm "
                                  f"({before.get('sharpness')})") + ": the WD put back")
                        if f.get("fallback", "curve") == "curve":
                            # then phnt's own WD sweep around where it started (2026-12-04, an open item since .10)
                            got, cur = self.focus_curve(f, s)
                            out["fallback"] = {"mode": "curve", "wd_mm": round(got * 1e3, 4),
                                               **({"warning": cur["warning"]} if cur.get("warning") else {})}
                            msg += f"; phnt's WD sweep then focused at {got * 1e3:.2f} mm (focus.fallback curve)"
                        else:
                            msg += "; focus.mode curve or a smaller field"
                        if no_detail:
                            msg += "; " + self.featureless_hint(self._field_now_um())
                        self.results.setdefault("warnings", []).append(msg)
                        self.log(msg)
                    elif no_detail:
                        out["warning"] = (f"after the autofocus the image is still without detail (sharpness "
                                          f"{after.get('sharpness')}, before {before.get('sharpness')}): "
                                          + self.featureless_hint(self._field_now_um()))
                    elif blurred:
                        out["warning"] = (f"after the autofocus the image is still blurred or noisy (sharpness "
                                          f"{after.get('sharpness')}, snr {after.get('snr')})")
        lo, hi = self.prof["ranges"]["wd_mm"]
        if not lo <= got * 1000.0 <= hi:
            raise RuntimeError(f"the focus ended at WD {got * 1000:.3f} mm, outside {lo}-{hi} mm")
        out.update(wd_mm=round(got * 1000.0, 4), seconds=round(time.monotonic() - t0, 2))
        if out.get("warning") and getattr(self, "note", None):
            # 2026-12-07: a focus warning stayed inside the image's focus block, not in the study's warnings
            self.note(f"focus ({mode}): {out['warning']}")
        if out.get("warning") and "fallback" not in out:
            return out                 # not remembered as "last in focus" (M11: a false 3.3 mm was, 2026-12-04)
        try:
            self.remember_wd(got, f"focus {mode}")
        except Exception as e:  # noqa: BLE001
            self.log(f"sem_focus memory: {e}")
        return out

    FOCUS_WORSE = 0.8      # an autofocus whose check image is less sharp than this share of the one before: undone
    NO_DETAIL = 0.15       # check images under this sharpness both before and after: nothing to focus on there
    FLAT_CURVE = 0.08      # a focus curve whose best is under this share over its worst: no peak to find

    def featureless_hint(self, field_um=None) -> str:
        """The warning for a surface with nothing to focus on (Nicola, 2026-12-04: stub h, flat silicon with a few
        microstructures: the Phenom's autofocus went to 3.3 mm and phnt's sweeps were flat at 500 µm; on the holder's
        machined trench beside it both found 10.3 mm within 5 µm, from 3.3 mm out)."""
        fe = self.prof["ranges"].get("autofocus_false_end_mm")
        at = f" at {field_um:g} µm" if field_um else ""
        return (f"almost no detail to focus on{at}: the surface is flat or featureless here (or the signal too low); "
                "the Phenom's autofocus may fail on it" + (f" (on this instrument it then stops at {fe} mm)" if fe
                                                           else "")
                + ": focus at a smaller field on an edge or a feature, or give the WD (focus.mode fixed_wd)")

    def _spot_words(self) -> str:
        try:
            return f" at spot {float(self.a.spot()['value']):g}"
        except Exception:  # noqa: BLE001
            return ""

    def _field_now_um(self):
        try:
            return round(self.a.hfw()["hfw_m"] * 1e6, 1)
        except Exception:  # noqa: BLE001
            return None
    FOCUS_JUMP_MM = 1.0    # ... or that moved the WD further than this and still ends blurred (M11, 2026-12-04)

    def _focus_check(self, detector: str = "All", tag: str = "") -> dict | None:
        """A small image (512 px, 8 frames) at the field now, scored like a contact-sheet tile (snr, sharpness);
        None when its pixels are not readable. With tag, kept as focus_check_<n>_<tag>.png in the request folder (M11
        at the XL, 2026-12-04: a check scored 0.95 at the Phenom's false end, and its image was not there to see)."""
        from . import analysis, render
        try:
            img = self.a.acquire_sem({"size_px": [512, 512], "frames": 8, "detector": detector}).get("array")
        except Exception as e:  # noqa: BLE001 - a check that cannot be taken: the autofocus stands as it was
            self.log(f"focus check image: {type(e).__name__}: {e}")
            return None
        self.check()
        if img is None:
            return None
        m = analysis.tile_metrics(img)
        if tag:
            try:
                self._checks = getattr(self, "_checks", 0) + 1
                (self.folder / f"focus_check_{self._checks:02d}_{tag}.png").write_bytes(
                    render.png_bytes(render.to_u8(analysis.gray(img))))
            except Exception as e:  # noqa: BLE001 - a picture for people, never a failure
                self.log(f"focus check image not kept: {e}")
        return m

    TREND_PEAK_MIN = 0.18      # the smoothed lift (log) of a peak over a wide sweep's trend: salt 0.34, noise <= 0.11

    def focus_curve(self, f: dict, s: dict):
        """phnt's own focus: small fast images over a WD range around the current WD, each scored by its sharpness
        (gradient energy after a 3x3 smoothing, so that the noise does not count as detail); the WD of the best score,
        refined by a parabola through its neighbours."""
        wd0 = self.a.wd()["wd_m"]
        r, n = float(f.get("range_mm", 0.3)) * 1e-3, int(f.get("steps", 21))
        lo, hi = (v * 1e-3 for v in self.prof["ranges"]["wd_mm"])
        wds = [min(hi, max(lo, wd0 - r + 2 * r * i / (n - 1))) for i in range(n)]
        acq = {"size_px": [256, 256], "frames": 1, "detector": (s.get("setup") or {}).get("detector", "All")}
        scores, best_score, best_img = [], float("-inf"), None
        for wd in wds:
            self.check()
            self.a.set_wd(wd)
            img = self.a.acquire_sem(acq).get("array")
            if img is None:
                raise RuntimeError("the focus curve needs the images' pixels, which were not readable")
            a = np.asarray(img, dtype=float)
            if a.ndim == 3:
                a = a.mean(axis=-1)
            sc = _runner_mod().sharpness(a)
            scores.append(sc)
            if best_img is None or sc > best_score:
                best_score, best_img = sc, a
        i = int(np.argmax(scores))
        toward = None
        if r >= 1e-3 and n >= 9 and min(i, n - 1 - i) <= 1:
            # a wide sweep whose sharpest image is at (or next to) an end: the sharpest over the trend, if a peak
            # stands above it (2026-12-03: a 4 mm sweep on salt rose to its 1 mm end, the focus at 6.6 mm); else the
            # focus lies beyond that end (2026-12-08: Kapton at 9-16 mm fell all the way; the trend's pick, 15.4 mm,
            # was noise, the focus at 7.8 mm)
            it, lift = trend_peak([w for w in wds], scores, smooth=True)
            if lift >= self.TREND_PEAK_MIN:
                i = it
            else:
                toward = wds[0] if i <= 1 else wds[-1]
        if max(scores) <= 0.0:
            # 2026-12-07, S1 left place a: every image of the sweep scored 0 (no detail: white, black or no signal);
            # argmax took the first WD, the sweep's lower end, and left it there with the image out of focus
            got = self.a.set_wd(wd0)
            return got, {"mode": "curve", "curve": [[round(w * 1000, 4), round(v, 3)] for w, v in zip(wds, scores)],
                         "not_found": True,
                         "warning": (f"focus not found: no image of the sweep ({wds[0] * 1e3:.2f}-{wds[-1] * 1e3:.2f} "
                                     f"mm) had any detail (blank, white or black: no signal, or a charging sample); the "
                                     f"WD put back to {wd0 * 1e3:.2f} mm")}
        best = wds[i]
        if 0 < i < n - 1:
            y0, y1, y2 = scores[i - 1], scores[i], scores[i + 1]
            den = y0 - 2 * y1 + y2
            if den < 0:
                best = wds[i] + 0.5 * (y0 - y2) / den * (wds[1] - wds[0])
        got = self.a.set_wd(best)
        edge = i in (0, n - 1) or toward is not None
        out = {"mode": "curve", "curve": [[round(w * 1000, 4), round(v, 3)] for w, v in zip(wds, scores)]}
        lo_s, hi_s = min(scores), max(scores)
        if lo_s > 0 and hi_s / lo_s - 1 < self.FLAT_CURVE:
            # 2026-12-04, stub h at 100-500 µm: curves within 2-4 % end to end, no peak; the trench: 40 %
            out["featureless"] = True
            snr = None
            try:
                from . import analysis
                snr = round(float(analysis.tile_metrics(best_img).get("snr", 99.0)), 1)
            except Exception:  # noqa: BLE001 - the plain warning then
                pass
            if snr is not None and snr < self.NOISE_SNR:
                # 2026-12-08: flat curves on carbon films at spot Image, both on the film and at its edge: the images
                # were noise; at spot Point (7 Dec) the same films focused
                out["noise_only"] = snr
                out["warning"] = (f"the focus curve is flat ({100 * (hi_s / lo_s - 1):.0f} % from its worst to its "
                                  f"best) and its images are noise only (snr {snr:g}; pure noise ~4.6): the signal is "
                                  f"too low here{self._spot_words()}: a larger spot (more current) first; if the "
                                  "images then show the surface and the curve is still flat, focus on an edge or a "
                                  "feature, or give the WD (focus.mode fixed_wd)")
            else:
                out["warning"] = (f"the focus curve is flat ({100 * (hi_s / lo_s - 1):.0f} % from its worst to its "
                                  "best): " + self.featureless_hint(self._field_now_um()))
        elif edge:
            out["not_found"] = True
            end = toward if toward is not None else best
            out["warning"] = (f"focus not found: the images get sharper toward the end of the sweep at "
                              f"{end * 1e3:.2f} mm (range {wds[0] * 1e3:.2f}-{wds[-1] * 1e3:.2f} mm; the WD left at the "
                              f"sharpest, {best * 1e3:.2f} mm): the focus is likely beyond it: move or widen the sweep")
        return got, out

    # ---- the kinds ---------------------------------------------------------------------------------------------

    def run_focus(self, name: str, s: dict) -> dict:
        self.need_device("Sem")
        set_ = self.setup(s)
        if s.get("acquire"):
            self._field(s, set_)
        det = (s.get("setup") or {}).get("detector", "All")
        self.sed_for(det)
        cb = self.cb_for(det, s)
        if cb:
            set_["auto_contrast"] = cb
        f = s.get("focus") or {"mode": "auto"}
        out = self.focus(f, s)
        store.write_json(self.folder / f"{name}.json", {"study": name, "setup": set_, "focus": out})
        return {"ok": True, "kind": "focus", "setup": set_, "files": {"json": f"{name}.json"}, **out}

