"""runner_eds.py — EDS readiness, beam parking, spectrum counting, point/grid/energy/particle EDS methods for Run."""
from __future__ import annotations

import time

import numpy as np

from . import __version__, profile, store
from .runner_lock import _cal_better, _used


class _EdsMixin:
    """EDS acquisition, calibration, and mapping methods mixed into runner.Run."""

    # ---- phase 4: EDS ------------------------------------------------------------------------------------------
    CALIBRATION = "eds_calibration.json"     # the energy axis' correction per kV (an eds_energy calibration)
    LIGHT = "eds_light.json"                 # per kV: N and O detector efficiency vs C (a light_elements calibration)
    LIGHT_LANDING = 0.9                      # a light_elements spectrum's continuum must end within 10 % of the kV

    BUSY = "the EDS detector is in use by another application (the Phenom UI's EDS?): stop it there, then run again"

    EDS_OPEN_TRIES = 8       # 'Access denied' opening the detector: tried again this many times ...
    EDS_OPEN_WAIT_S = 0.5    # ... this far apart (another process's read holds it for a moment, 2026-12-07)

    def _eds_ready(self):
        for i in range(self.EDS_OPEN_TRIES):
            try:
                st = self.a.spectrometer() or {}
                break
            except Exception as e:  # noqa: BLE001 - PyPhenom's 'Access denied trying to open Spectrometer device'
                if not ("Access denied" in str(e) or "another application" in str(e) or "in use" in str(e)):
                    raise
                if i == self.EDS_OPEN_TRIES - 1:
                    raise RuntimeError(self.BUSY) from None
                self.log(f"EDS detector busy ({i + 1}/{self.EDS_OPEN_TRIES}): trying again")
                time.sleep(self.EDS_OPEN_WAIT_S)
        if st.get("acquiring"):
            raise RuntimeError("the EDS detector is counting for someone else (a spectrum started in the Phenom UI?)")
        try:
            self._eds_vacuum = (self.a.charge_reduction() or {}).get("target") or "Off"
        except Exception:  # noqa: BLE001 - only for a warning
            self._eds_vacuum = None
        t = st.get("temperature_k")
        if t is not None and t > 245.0:
            raise RuntimeError(f"the EDS detector is not cold yet ({t} K; it works at ~235 K)")

    EDS_SETTLE_S = 0.5      # after parking the beam, before counting (the Phenom UI waits ~0.5 s, 2026-11-23)
    # after a kV or spot change, before a spectrum counts (2026-12-08, the first spectrum of both film runs, 5.1 ->
    # spot 3.3: its first 10 s counted 5-8 % below the rest, which held within 1 %)
    BEAM_SETTLE_S = 30.0
    FIRST_LOW = 0.02        # a first repeat this share under the rest's mean (and 3 sigma of counting): said
    EDS_SETTLE_GRID_S = 0.1  # a grid's later points

    def _spot_frame(self, s: dict, acq: dict):
        """The scan frame the spots are set in. "live" (default since L2, 2026-12-02): the live view's own, as the
        Phenom UI's spots (which parked: C 79 %, O 21 % on carbon) while phnt's, set in the image's 1024 x 1024
        frame, read back Spot yet gave the field's spectrum. "image": the study's image size (2026.12.02.5-.14)."""
        if ((s.get("eds") or {}).get("spot_frame") or "live") == "image":
            return acq["size_px"]
        return None

    def _park(self, x: float, y: float, size_px, settle_s: float | None = None,
              frame_px=None, read_sem: bool = True) -> dict:
        """The beam parked at (x, y) for a spot spectrum, and what the Phenom reads back: the scan mode must read
        Spot (waited for up to 3 s), then EDS_SETTLE_S more. L2 at the XL (2026-12-02): spot spectra on a crystal
        and on bare carbon came out alike, as if the field were still scanned; the readback says what happened."""
        t0 = time.monotonic()
        frame = size_px or frame_px
        if not frame:                       # the live view's frame, as the spots were placed in it
            try:
                now = self.a.viewing_mode()
            except Exception:  # noqa: BLE001 - the profile's then
                now = {}
            frame = now.get("size_px") if now.get("scan_mode") == "Imaging" else None
            frame = frame or self.prof["ranges"].get("live_view_px") or [960, 540]
        seen = self.a.eds_spot([x, y], size_px)
        while seen.get("scan_mode") != "Spot" and time.monotonic() - t0 < 3.0:
            time.sleep(0.1)
            seen = self.a.viewing_mode()
        wt = self.EDS_SETTLE_S if settle_s is None else settle_s
        if wt > 0:
            time.sleep(wt)
        sem = None
        if read_sem:
            try:
                sem = self.a.sem_mode()
            except Exception:  # noqa: BLE001 - a readback for the record only
                sem = None
        beam = {"scan_mode": seen.get("scan_mode"), "center": [round(float(c), 4) for c in seen.get("center") or []],
                "size_px": seen.get("size_px"), "scale": seen.get("scale"), "frames": seen.get("frames"),
                "frame_px": list(frame), "supported": seen.get("supported"), "sem_mode": sem,
                "waited_s": round(time.monotonic() - t0, 2)}
        fw, fh = list(frame)[:2]
        if abs(y) > 0.5 * fh / fw + 1e-9 or abs(x) > 0.5 + 1e-9:
            raise RuntimeError(f"spot [{x}, {y}] is outside the scanned frame ({fw} x {fh}: |y| up to "
                               f"{0.5 * fh / fw:.3f} of the width); keep spots inside it, or eds.spot_frame: "
                               "\"image\"")
        if seen.get("scan_mode") != "Spot":
            raise RuntimeError(f"the beam is not parked: the scan mode reads {seen.get('scan_mode')} after "
                               f"{beam['waited_s']} s (asked: Spot at [{x}, {y}])")
        if (seen.get("scale") or 0.0) > 1e-6:
            # Spot with the scan's scale still scans the field (L2, 2026-12-02): the UI's spot has scale 0
            raise RuntimeError(f"the beam is not parked: Spot reads back with scale {seen.get('scale')} (a "
                               "parked beam has 0)")
        return beam

    def _beam_mode(self, s: dict) -> str:
        """eds.beam, or raster for a sample.insulating study, else spot (the parked beam)."""
        e = s.get("eds") or {}
        return e.get("beam") or ("raster" if (s.get("sample") or {}).get("insulating") else "spot")

    def _raster(self, x: float, y: float, side_um: float, hfw_um: float) -> dict:
        """A square of side_um scanned round (x, y) while the spectrum counts, instead of a parked beam: the charge
        spreads over the square (2026-12-07, an ungrounded carbon film on glass: parked, the rate fell 51 000 ->
        9 000 cps and the beam landed at ~1-3 kV; a 700 µm field scanned at the same 5 kV stayed sound)."""
        t0 = time.monotonic()
        scale = float(side_um) / float(hfw_um)
        frame = self.prof["ranges"].get("live_view_px") or [960, 540]
        fw, fh = list(frame)[:2]
        if abs(x) + scale / 2 > 0.5 + 1e-9 or abs(y) + scale / 2 > 0.5 * fh / fw + 1e-9:
            raise RuntimeError(f"the {side_um:g} µm raster round [{x}, {y}] runs outside the scanned frame ({fw} x "
                               f"{fh}, {hfw_um:g} µm wide): a spot further in, or a smaller eds.raster_um")
        seen = self.a.eds_raster([x, y], scale)
        if self.EDS_SETTLE_S > 0:
            time.sleep(self.EDS_SETTLE_S)
        if seen.get("scan_mode") != "Imaging" or abs((seen.get("scale") or 0.0) - scale) > 0.01 * scale + 1e-6:
            raise RuntimeError(f"the raster did not take: the scan reads {seen.get('scan_mode')} at scale "
                               f"{seen.get('scale')} (asked: Imaging at {scale:.4f})")
        return {"mode": "raster", "raster_um": round(float(side_um), 3), "scan_mode": seen.get("scan_mode"),
                "center": [round(float(c), 4) for c in seen.get("center") or []], "scale": seen.get("scale"),
                "size_px": seen.get("size_px"), "waited_s": round(time.monotonic() - t0, 2)}

    def _unpark(self, s: dict, acq: dict) -> dict:
        """The scan back to Imaging right after a spot spectrum, not only at the end: a runner that dies with the
        beam parked leaves the Phenom in 'analysis mode', its UI locked and every change refused ('SEM busy') until
        the Phenom software is restarted (L2, 2026-12-02)."""
        try:
            return {"scan_mode": self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq)).get("scan_mode")}
        except Exception as e:  # noqa: BLE001 - tried again by the finally and by restore
            return {"error": f"{type(e).__name__}: {e}"}

    def _eds_view(self):
        """The live view as found, kept once (put back at the end: the scan mode, its centre and size)."""
        if "view" not in self.found:
            self.found["view"] = self.a.viewing_mode()
        self.changed.add("scan")

    def eds_corr(self, kv: float):
        """The energy axis' correction kept for this kV (eds_energy calibration), or None."""
        c = store.read(self.CALIBRATION).get(f"{float(kv):.1f}")
        return {"offset_ev": c["offset_ev"], "gain": c["gain"]} if c else None

    def light_eff(self, kv: float) -> dict:
        """The detector-efficiency factors (vs C) a light_elements calibration kept for this kV: {el: factor}."""
        c = (store.read(self.LIGHT) or {}).get(f"{float(kv):.1f}") or {}
        return {el: float(d["factor"]) for el, d in c.items() if isinstance(d, dict) and d.get("factor")}

    def eds_count(self, live_s: float, repeats: int, method: str = "phenom") -> dict:
        """repeats spectra of live_s each (clear, start, wait, get), summed; each checked to be a fresh spectrum
        (its real time about the live time asked: a running total would be a multiple, Q21). STOP is acted on when
        the spectrum in progress ends (nothing stops one early, Q19)."""
        total, parts = None, []
        changed_at = getattr(self, "_beam_changed_at", None)
        wait = (self.BEAM_SETTLE_S - (time.monotonic() - changed_at)) if changed_at is not None else 0.0
        if wait > 0:
            self.state(message=f"the beam settling after the kV or spot change: {wait:.0f} s before counting")
            end = time.monotonic() + wait
            while time.monotonic() < end:
                self.check()
                time.sleep(min(0.5, max(0.0, end - time.monotonic())))
        for _ in range(int(repeats)):
            again = 0
            while True:
                self.check()
                now_a = time.monotonic()
                if now_a - getattr(self, "_awake_at", 0.0) >= 30.0:
                    self.a.keep_awake()
                    self._awake_at = now_a
                t0 = time.monotonic()
                self._counting = True
                try:
                    self.a.eds_start(float(live_s), method)
                    limit = time.monotonic() + 3.0 * float(live_s) + 15.0
                    while self.a.eds_acquiring():
                        if time.monotonic() > limit:
                            raise RuntimeError(f"the spectrum did not end within {3 * live_s + 15:.0f} s")
                        time.sleep(0.05)
                finally:
                    self._counting = False
                sp = self.a.eds_get()
                rechecks = 0
                if method == "phenom":
                    # the XL said 'not acquiring' before the end (L2, L6, 2026-12-02: 3.4 and 4.2 s live read of 4 and 5
                    # asked, their real time = their live time): read again until the live time asked is in
                    # ... and give up after ~1 s without progress: on the XL the short ones had ended (L6, .23: 110
                    # reads over 22 s, the live time still 4.202 s of 5)
                    still = 0
                    while sp["live_s"] < 0.97 * float(live_s) and time.monotonic() < limit and still < 5:
                        time.sleep(0.2)
                        rechecks += 1
                        before = sp["live_s"]
                        sp = self.a.eds_get()
                        still = still + 1 if sp["live_s"] <= before else 0
                sp.setdefault("meta", {})["method"] = method
                if sp["real_s"] <= 2.0 * float(live_s) + 1.0:
                    break
                if again:
                    raise RuntimeError(f"the spectrum's real time {sp['real_s']:.2f} s for {live_s} s live: it added to an "
                                       "earlier one (not cleared), twice; refused")
                # once: counted again (2026-12-09, the holder's grid: 4.40 s real for 1.0 s live at one point, the
                # next run clean): the Phenom had not cleared the last spectrum in time
                again = 1
                self.log(f"the spectrum's real time {sp['real_s']:.2f} s for {live_s} s live (not cleared): counted again")
            self.acq_s["eds"] = self.acq_s.get("eds", 0.0) + float(sp["real_s"])    # the usage's (2026.12.10.5)
            part = {"live_s": round(sp["live_s"], 3), "real_s": round(sp["real_s"], 3),
                    "counts": int(np.sum(sp["counts"])), "wall_s": round(time.monotonic() - t0, 2)}
            if again:
                part["counted_again"] = "the first count added to an uncleared spectrum"
            if rechecks:
                part["read_again"] = rechecks
            if sp["live_s"] < 0.97 * float(live_s):
                part["short"] = True             # still short at the time limit: kept, and said
            parts.append(part)
            if total is None:
                total = dict(sp, counts=np.asarray(sp["counts"], dtype=float).copy())
            else:
                if len(sp["counts"]) != len(total["counts"]) or abs(sp["ev_per_ch"] - total["ev_per_ch"]) > 1e-6:
                    raise RuntimeError("the spectra's energy axes differ between repeats")
                total["counts"] = total["counts"] + np.asarray(sp["counts"], dtype=float)
                total["live_s"] += sp["live_s"]
                total["real_s"] += sp["real_s"]
            self.check()
        total["repeats"] = len(parts)
        total["time_s"] = time.time()
        if len(parts) > 1:
            # stability: counts per live second between repeats, against counting statistics
            r = np.array([p["counts"] / p["live_s"] for p in parts])
            expect = float(np.sqrt(np.mean([p["counts"] for p in parts]))) / float(np.mean([p["live_s"] for p in parts]))
            total["stability"] = {"cps": [round(float(x), 1) for x in r], "spread_cps": round(float(r.std()), 1),
                                  "poisson_cps": round(expect, 1)}
            if len(r) >= 3:
                rest = float(r[1:].mean())
                if rest - r[0] > max(self.FIRST_LOW * rest, 3.0 * expect):
                    total["stability"]["first_low"] = round(1.0 - float(r[0]) / rest, 3)
                    self.note(f"the first {parts[0]['live_s']:g} s counted {100 * (1 - r[0] / rest):.0f} % below the "
                              "rest: the beam was still settling (its share of the summed spectrum is small; a "
                              "longer settle before counting, or one repeat more, leaves it out)")
        total["parts"] = parts
        return total

    def _eds_settings(self, s: dict) -> dict:
        e = s.get("eds") or {}
        return {"live_s": float(e.get("live_s", 2.0)), "repeats": int(e.get("repeats", 1)),
                "method": e.get("method") or "phenom",
                "elements": e.get("elements") or None}

    def _spectrum_out(self, tag: str, sp: dict, kv: float, e: dict, title: str, extra: dict | None = None,
                      analysis_res: dict | None = None) -> dict:
        """The spectrum analysed and written: .msa, a JSON of the analysis, a PNG and its plot page (labt's plotpage,
        2026.12.17.4: counts, background and fit, interactive; the chat shows it through get_file). Returns what the
        results show, the page as plot_file."""
        from lab_translator import plotpage
        from . import eds, render
        sp.setdefault("kv", kv)
        if analysis_res is not None:
            r = analysis_res
        else:
            corr = self.eds_corr(sp.get("kv") or kv)
            r = eds.analyse(sp, elements=e["elements"], corr=corr)
        eds.write_msa(self.folder / f"{tag}.msa", sp, title=title)
        render.png(self.folder / f"{tag}.png", eds.plot(sp, r, title=title))
        try:                       # a page that cannot be written never fails a counted spectrum (labt 2026.12.18.7)
            plotpage.write(self.folder / f"{tag}.html", title, "counts", "keV", eds.plot_series(sp, r),
                           meta=eds.plot_meta(sp, r, request=self.folder.name, file=f"{tag}.msa",
                                              time=time.strftime("%Y-%m-%d %H:%M:%S")),
                           tool=f"phnt {__version__}")
            page = f"{tag}.html"
        except (OSError, ValueError, TypeError) as ex:
            page, plot_error = None, f"the plot page was not written: {ex}"
            self.log(f"{tag}: {plot_error}")
        keep = {k: v for k, v in r.items() if not k.startswith("_")}
        store.write_json(self.folder / f"{tag}.json", {"spectrum": tag, **(extra or {}), **keep,
                                                       "stability": sp.get("stability"), "parts": sp.get("parts")})
        det = [f for f in r["families"] if f["detected"]]
        out = {"elements": sorted({f["element"] for f in det}, key=lambda el: -max(
                   f["net"] for f in det if f["element"] == el)),
               "net_cps": {f"{f['element']} {f['family']}": f["cps"] for f in det},
               "counts": r["counts"], "live_s": r["live_s"], "real_s": round(float(sp.get("real_s") or 0.0), 3),
               "dead_time": r["dead_time"],
               "unidentified_kev": [round(p["energy_ev"] / 1000, 3) for p in r["peaks"] if p.get("is") == "unidentified"],
               **({"unexplained": [{"kev": round(p["energy_ev"] / 1000, 3), **({"maybe": p["maybe"]} if p.get("maybe")
                                                                               else {})}
                                   for p in r["peaks"] if p.get("is") == "unexplained"]}
                  if any(p.get("is") == "unexplained" for p in r["peaks"]) else {}),
               **({"short": True} if any(p.get("short") for p in sp.get("parts") or []) else {}),
               **({"read_again": sum(p.get("read_again", 0) for p in sp.get("parts") or [])}
                  if any(p.get("read_again") for p in sp.get("parts") or []) else {}),
               **({"counted_again": sum(1 for p in sp.get("parts") or [] if p.get("counted_again"))}
                  if any(p.get("counted_again") for p in sp.get("parts") or []) else {}),
               **({"plot_file": page} if page else {"plot_error": plot_error}),
               "files": {"msa": f"{tag}.msa", "png": f"{tag}.png", "json": f"{tag}.json",
                         **({"plot": page} if page else {})}}
        amb = {c["element"]: c["alternatives"] for c in r["elements"] if c.get("alternatives")}
        if amb:
            out["could_also_be"] = amb
        if r.get("axis"):
            out["axis"] = r["axis"]
        out["method"] = (sp.get("meta") or {}).get("method", "phenom")
        cr = getattr(self, "_eds_vacuum", None)
        if cr and cr != "Off":
            # 2026-12-03, rock salt at 10 kV, charge reduction Low (9.7 Pa): ~690 cps in all, Cl missing on a crystal
            out["warning"] = (f"charge reduction {cr}: the gas scatters the beam (a skirt around the spot) and cuts the "
                              "count rate; elements around the spot can show and weak lines can be missed; the "
                              "chamber's air adds N and O of its own: compare with a reference measured under the "
                              "same vacuum")
        if sp.get("stability"):
            out["stability"] = sp["stability"]
        end = eds.continuum_end_kev(sp, float(kv))
        ch = eds.charging_signs(sp, float(kv), sp.get("stability"), end_kev=end)  # the beam's kV as set, not the spectrum's
        if end is not None:
            out["continuum_end_kev"] = end      # every spectrum: what a sound sample gives, for the threshold (E3)
        if ch:
            out["charging"] = {k: v for k, v in ch.items() if k != "warning"}
            out.setdefault("warnings", []).append(ch["warning"])
            self.note(f"{tag}: {ch['warning']}")
            self._remember_charged(tag)
        pu = eds.pileup(r["families"], r.get("cps"))
        if pu["sums"]:
            out["pileup"] = pu
            worst = max((x for x in pu["sums"] if x.get("share")), key=lambda x: x["share"], default=None)
            if worst and worst["share"] >= eds.PILEUP_SHARE_WARN:
                w = (f"pile-up: about {100 * worst['share']:.0f} % of {worst['on']} may be the {worst['sum']} sum peak "
                     f"({worst['est_cps']:g} cps at {worst['at_kev']:g} keV; resolving time {pu['tau_us']:g} µs, measured "
                     f"2026-12-07); a lower beam current cuts it in proportion: under 5 % at about "
                     f"{pu['total_cps_for_5pct']:,} cps in all")
                out.setdefault("warnings", []).append(w)
                self.note(f"{tag}: {w}")
        kv_sp = float(sp.get("kv") or kv)
        eff = self.light_eff(kv_sp)
        comp = eds.spectrum_composition(r["families"], kv_sp, pu, eff)
        if comp:
            cal = (store.read(self.LIGHT) or {}).get(f"{kv_sp:.1f}") or {}
            comp["note"] = ("approximate, standardless: normalised over the elements detected (H is not seen); "
                            "absorption in the sample corrected (PDH); a sum peak's expected rate taken off its line; "
                            + ("N and O detector efficiency from the light_elements calibration ("
                               + ", ".join(f"{el} {d['factor']:g}, {d.get('reference')} {d.get('when', '')[:10]}"
                                           for el, d in cal.items() if isinstance(d, dict)) + ")"
                               if eff else "detector efficiency from phnt's model (no light_elements calibration at "
                                           f"{kv_sp:g} kV)"))
            out["approx_composition"] = comp
        out["_result"] = r
        return out

    CHARGED = "charged_fields.json"
    CHARGED_KEEP_S = 8 * 3600.0     # a charged field is named for 8 h (2026-12-08: a reload moved the slides)      # per holder: fields whose spectra showed charging (newest last, 200 kept)

    def _field_here(self, hfw_um=None):
        st = self.a.stage()
        if hfw_um is None:
            try:
                hfw_um = self.a.hfw()["hfw_m"] * 1e6
            except Exception:  # noqa: BLE001
                hfw_um = None
        return st["x_m"], st["y_m"], hfw_um

    def _remember_charged(self, tag: str, hfw_um=None):
        """Where a spectrum charged (stage position under the SEM, the field's width): a later spectrum there is
        warned (planning, charging note (4): a charged area not measured again by mistake)."""
        try:
            x, y, w = self._field_here(hfw_um)
            mem = store.read(self.CHARGED)
            rows = list(mem.get(self._holder_id()) or [])
            rows.append({"x_m": x, "y_m": y, "hfw_um": w, "request": self.id, "spectrum": tag, "time": time.time()})
            mem[self._holder_id()] = rows[-200:]
            store.write_json(store.path(self.CHARGED), mem)
        except Exception as e:  # noqa: BLE001 - a record only
            self.log(f"charged_fields: {e}")

    def _charged_before(self, hfw_um=None):
        try:
            x, y, w = self._field_here(hfw_um)
        except Exception:  # noqa: BLE001
            return
        now = time.time()
        for r in reversed(store.read(self.CHARGED).get(self._holder_id()) or []):
            if now - float(r.get("time") or 0) > self.CHARGED_KEEP_S:
                continue        # phnt does not see a sample exchange between requests: old records are let go
            reach = ((w or 0.0) + (r.get("hfw_um") or 0.0)) / 2 * 1e-6
            if abs(r["x_m"] - x) <= reach and abs(r["y_m"] - y) <= reach and r.get("request") != self.id:
                self.note(f"this field overlaps one where a spectrum charged ({r['spectrum']}, request "
                          f"{r['request']}, {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['time']))}): trapped "
                          "charge can remain; a fresh area is safer (unless the sample was moved or exchanged since)")
                return

    def _spots_image(self, name: str, s: dict, set_: dict, acq: dict):
        """The image the spots are placed on (and shown on): one SEM image of the field."""
        res, dt, _ = self._acquire_checked(acq, s)
        files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt})
        return res, files

    def _mark(self, arr, spots, size_px, tag_fmt="{n}"):
        """An RGB copy of the image with each spot marked (a cross and its number)."""
        from . import render
        a = render.to_u8(render.preview(arr, 1024))
        if a.ndim == 2:
            a = np.stack([a] * 3, axis=-1)
        a = a.copy()
        h, w = a.shape[:2]
        with render.canvas(a) as c:
            for n, (x, y) in enumerate(spots, 1):
                cx, cy = (x + 0.5) * w, y * w + h / 2.0
                c.line(cx - 8, cy, cx + 8, cy, (255, 40, 40), 2)
                c.line(cx, cy - 8, cx, cy + 8, (255, 40, 40), 2)
                c.text(int(cx + 6), int(cy + 4), tag_fmt.format(n=n), (255, 220, 40), 2)
        return a

    def _eds_go(self, s: dict):
        """eds.at_um: the stage to that offset from home first (2026-12-03: spots elsewhere needed a move study)."""
        at = (s.get("eds") or {}).get("at_um")
        if not at:
            return None
        # under the SEM first: the start is taken there (2026-12-07: a request's first study, sent under the NavCam,
        # failed "no start position yet" because this move came before _prepare's switch)
        self.need_device("Sem")
        return self.goto(float(at[0]), float(at[1]))

    def run_eds_point(self, name: str, s: dict) -> dict:
        from . import render
        self._eds_ready()
        moved = self._eds_go(s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = self._eds_settings(s)
        spots = [[float(x), float(y)] for x, y in ((s.get("eds") or {}).get("spots") or [])]
        kv = self.a.high_tension()["kv"]
        res, files = self._spots_image(name, s, set_, acq)
        self._charged_before(set_.get("hfw_um"))
        self._eds_view()
        out_spots = []
        self._partial = {"name": name, "kind": "eds_point", "setup": set_, "points": out_spots,
                         "of": max(len(spots), 1), **({"move": moved} if moved else {})}
        try:
            if spots:
                mode = self._beam_mode(s)
                side = float((s.get("eds") or {}).get("raster_um", 10.0))
                hfw_um = set_.get("hfw_um") or self.a.hfw()["hfw_m"] * 1e6
                spot_frame = self._spot_frame(s, acq)
                frame_px = spot_frame
                if not frame_px and mode != "raster":
                    try:
                        now = self.a.viewing_mode()
                    except Exception:  # noqa: BLE001
                        now = {}
                    frame_px = now.get("size_px") if now.get("scan_mode") == "Imaging" else None
                    frame_px = frame_px or self.prof["ranges"].get("live_view_px") or [960, 540]
                for n, (x, y) in enumerate(spots, 1):
                    beam = (self._raster(x, y, side, hfw_um) if mode == "raster"
                            else self._park(x, y, spot_frame, frame_px=frame_px))
                    sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                    beam["after"] = self._unpark(s, acq)
                    tag = f"{name}_s{n:02d}"
                    o = self._spectrum_out(tag, sp, kv, e, f"{name} spot {n} [{x:+.3f}, {y:+.3f}] {kv:g} kV",
                                           {"spot": [x, y]})
                    o.pop("_result")
                    out_spots.append({"spot": n, "at": [x, y], **o, "beam": beam})
                    self.state(point=n, points=len(spots))
            else:
                self.a.eds_scan([0.0, 0.0], acq["size_px"])
                sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                o = self._spectrum_out(f"{name}_field", sp, kv, e, f"{name} field {kv:g} kV")
                o.pop("_result")
                out_spots.append({"spot": None, "at": "field", **o})
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001 - put back at the end in any case (restore)
                self.log(f"scan mode: {ex}")
        if res.get("array") is not None and spots:
            render.png(self.folder / f"{name}_spots.png", self._mark(res["array"], spots, acq["size_px"]))
            files["spots"] = f"{name}_spots.png"
        out = {"ok": True, "kind": "eds_point", "setup": set_, "kv": kv, "files": files, "spectra": out_spots}
        if moved:
            out["move"] = moved
        if focus:
            out["focus"] = focus
        return out

    def run_eds_grid(self, name: str, s: dict) -> dict:
        from . import eds, render
        self._eds_ready()
        self._eds_go(s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = self._eds_settings(s)
        g = s.get("eds_grid") or {}
        nx, ny = (int(v) for v in g.get("grid", [8, 8]))
        live = self._spot_frame(s, acq) is None
        frame = self._spot_frame(s, acq) or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        w, h = frame
        if live and not (s.get("acquire") or {}).get("size_px"):
            # the image in the live view's shape, at its usual width: the cells fill it (R1 at the XL, 2026-12-06:
            # a square 1024 x 1024 image with the spots kept to the live view's 16:9 frame left the top and
            # bottom fifths without points); heights in steps of 8 px
            iw = int(acq["size_px"][0])
            acq = dict(acq, size_px=[iw, max(64, 8 * int(round(iw * h / w / 8)))])
        aw, ah = g.get("area") or [1.0, h / w]
        ah = min(float(ah), h / w)                # the spots stay inside the scan frame (16:9 for the live one)
        xs = [(-aw / 2 + (i + 0.5) * aw / nx) for i in range(nx)]
        ys = [(-ah / 2 + (j + 0.5) * ah / ny) for j in range(ny)]
        kv = self.a.high_tension()["kv"]
        res, files = self._spots_image(name, s, set_, acq)
        self._eds_view()
        corr = self.eds_corr(kv)
        self._partial = {"name": name, "kind": "eds_grid", "setup": set_, "points": [], "of": nx * ny}
        found = set(e["elements"] or [])

        def each(done, i, j):
            self._partial["points"].append({"point": done, "at": [xs[i], ys[j]]})
            self.state(point=done, points=nx * ny)
        t_points = time.monotonic()
        cube, counts_map, total, first_beam, done = self._count_grid(s, acq, xs, ys, e, each)
        self._learn_point_time(time.monotonic() - t_points, done, e)
        # the field's topography for the 3D page (phase 7 step 3): the BSD's EastWest and NorthSouth images, after
        # the grid so that its spots are placed on the image taken before it
        topo = None
        if g.get("relief") == "topography" and res.get("array") is not None:
            try:
                topo = self._field_topography(name, acq, res["array"], files)
            except Exception as ex:  # noqa: BLE001 - the 3D page then takes its heights from the brightness
                topo = {"error": f"{type(ex).__name__}: {ex}"}
                self.log(f"topography: {topo['error']}")
        # the elements: from the sum of all points (or those given), then each point fitted with them
        r_sum = eds.analyse(dict(total, kv=total.get("kv") or kv), elements=e["elements"], corr=corr)
        names = sorted({fa["element"] for fa in r_sum["families"] if fa["detected"]} | found)
        maps = {el: np.zeros((ny, nx)) for el in names}
        for el, got in self._fit_points(cube, total, names, corr, r_sum["_bg"]).items():
            for (i, j), v in got.items():
                maps[el][j, i] = v
        tag = f"{name}_sum"
        o = self._spectrum_out(tag, dict(total, kv=total.get("kv") or kv), kv, e,
                               f"{name}: sum of {nx} x {ny} points, {kv:g} kV", analysis_res=r_sum)
        o.pop("_result")
        np.save(self.folder / f"{name}_maps.npy", np.stack([maps[el] for el in names]) if names else np.zeros((0, ny, nx)))
        render.png(self.folder / f"{name}_maps.png",
                   eds.map_panel({**{el: maps[el] for el in names}, "counts": counts_map},
                                 title=f"{name}: net counts per point, {nx} x {ny}, {e['live_s']:g} s live"))
        # for the 3D page's units (2026.12.07.6): the kV, the live time a point, each element's family
        quant = {"kv": kv, "live_s": e["live_s"],
                 "families": {el: eds.main_family(el, kv, r_sum["families"]) for el in names}}
        store.write_json(self.folder / f"{name}_maps.json", {
            "study": name, "elements": names, "grid": [nx, ny], "spots_x": xs, "spots_y": ys,
            "maps": {el: [[round(float(v), 1) for v in row] for row in maps[el]] for el in names},
            "counts": [[int(v) for v in row] for row in counts_map], **quant})
        ov = None
        if res.get("array") is not None:
            pts = [[x, y] for y in ys for x in xs]
            render.png(self.folder / f"{name}_grid.png", self._mark(res["array"], pts, acq["size_px"], tag_fmt=""))
            files["grid"] = f"{name}_grid.png"
            try:
                ov = self._overlays(name, res["array"], maps, xs, ys, aw, ah, set_, files, topo, quant)
            except Exception as ex:  # noqa: BLE001 - the maps stand without their picture
                self.log(f"overlay: {type(ex).__name__}: {ex}")
        files.update(maps_png=f"{name}_maps.png", maps_json=f"{name}_maps.json", maps_npy=f"{name}_maps.npy",
                     sum_msa=o["files"]["msa"], sum_png=o["files"]["png"], sum_plot=o["files"].get("plot"))
        from . import overlay as _ov
        cinfo, cwarn = _ov.low_counts(counts_map, maps)
        out = {"ok": True, "kind": "eds_grid", "setup": set_, "kv": kv, "grid": [nx, ny], "beam": first_beam,
               "counts_per_point": cinfo, **({"warnings": [cwarn]} if cwarn else {}),
               "area": [round(aw, 4), round(ah, 4)], "elements": names, "sum": {k: v for k, v in o.items()
                                                                                if k != "files"},
               "range_per_point": {el: [round(float(maps[el].min()), 1), round(float(maps[el].max()), 1)]
                                   for el in names}, "files": files}
        if ov:
            out["overlay"] = ov
        if topo:
            out["relief"] = {"source": "topography" if "z" in topo else "brightness",
                             **{k: v for k, v in topo.items() if k not in ("z", "files")}}
        if focus:
            out["focus"] = focus
        return out

    def _field_topography(self, name, acq, base, files) -> dict:
        """One field's heights from the BSD's EastWest and NorthSouth images (as a montage's, relief.from_slopes), each
        with the Phenom's automatic contrast first; a difference image that is the normal image over again (a segment
        pair with little signal: C and D on this XL) is left out, the heights then from one slope only."""
        from . import analysis, relief, render
        got, out = {}, {"likeness_to_normal": {}}
        for det in ("EastWest", "NorthSouth"):
            self.cb_for(det, {"setup": {"auto_contrast": True}})
            res, _ = self._acquire({**acq, "detector": det})
            tn = f"{name}_{det.lower()}"
            try:
                self.a.save(res, self.folder / f"{tn}.tiff")
            except Exception as e:  # noqa: BLE001 - kept in memory for the heights
                self.log(f"{tn}: TIFF not saved ({type(e).__name__}: {e})")
            if res.get("array") is not None:
                got[det] = relief.detrend(analysis.gray(res["array"]))
                render.png(self.folder / f"{tn}.png", render.to_u8(render.preview(got[det], 1024)))
                files[f"{det.lower()}_png"] = f"{tn}.png"
        normal = analysis.gray(base)
        use = {}
        for det, im in got.items():
            if normal.shape == im.shape:
                norm_cmp = normal
            elif (
                im.shape[0] > 0 and im.shape[1] > 0
                and normal.shape[0] % im.shape[0] == 0
                and normal.shape[1] % im.shape[1] == 0
                and (normal.shape[0] // im.shape[0]) == (normal.shape[1] // im.shape[1])
            ):
                norm_cmp = analysis.shrink(normal, normal.shape[0] // im.shape[0])
            else:
                norm_cmp = relief._fit(normal, max(im.shape))
            c = relief.likeness(im, norm_cmp)
            out["likeness_to_normal"][det] = round(c, 3)
            if c > relief.DEAD_PAIR_LIKENESS:
                out.setdefault("warnings", []).append(
                    f"{det} is the normal image over again (likeness {c:.2f}): one pair of the BSD's segments gives "
                    "little or no signal; left out of the heights")
            else:
                use[det] = im
        if not use:
            raise RuntimeError("neither difference image follows the slopes")
        out["z"] = relief.from_slopes(use.get("NorthSouth"), use.get("EastWest"), n=relief.SHADE_GRID)
        np.save(self.folder / f"{name}_heights.npy", out["z"])          # for phnt overlay (step 4)
        files["heights_npy"] = f"{name}_heights.npy"
        if len(use) == 1:
            out["one_direction"] = ("heights from the " + next(iter(use)) + " slope only: relief across it is seen, "
                                    "relief along it is smoothed")
        return out

    def _count_grid(self, s, acq, xs, ys, e, each=None, total=None):
        """A spot spectrum at each point of a grid on the field now (snake order: shorter beam jumps), the beam kept
        parked between consecutive spots and returned to scanning at the end (and on error/stop). Returns
        ({(i, j): counts}, (ny, nx) total counts, the running sum spectrum, the first point's beam readback, points
        done); each(done, i, j) after every point."""
        nx, ny = len(xs), len(ys)
        cube, counts_map, done, first_beam = {}, np.zeros((ny, nx)), 0, None
        spot_frame = self._spot_frame(s, acq)
        frame_px = spot_frame
        if not frame_px:
            try:
                now = self.a.viewing_mode()
            except Exception:  # noqa: BLE001 - the profile's then
                now = {}
            frame_px = now.get("size_px") if now.get("scan_mode") == "Imaging" else None
            frame_px = frame_px or self.prof["ranges"].get("live_view_px") or [960, 540]
        try:
            for j, y in enumerate(ys):
                order = range(nx) if j % 2 == 0 else range(nx - 1, -1, -1)
                for i in order:
                    # the settle only at the first point: the beam moves a few µm between points (L4 at the XL,
                    # 2026-12-02: 1.5 s a point at 0.5 s live, 0.6 s of it parking)
                    beam = self._park(xs[i], y, spot_frame,
                                      None if done == 0 else self.EDS_SETTLE_GRID_S,
                                      frame_px=frame_px, read_sem=(done == 0))
                    if done == 0:
                        first_beam = beam
                    sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                    cube[(i, j)] = np.asarray(sp["counts"], dtype=float)
                    counts_map[j, i] = float(cube[(i, j)].sum())
                    if total is None:
                        total = dict(sp, counts=cube[(i, j)].copy())
                    else:
                        total["counts"] += cube[(i, j)]
                        total["live_s"] += sp["live_s"]
                        total["real_s"] += sp["real_s"]
                    done += 1
                    if each:
                        each(done, i, j)
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], spot_frame)
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        return cube, counts_map, total, first_beam, done

    def _fit_points(self, cube: dict, total: dict, names, corr, bg_sum) -> dict:
        """Each point's net counts per element, fitted with the elements found in the sum, its background the sum's
        (bg_sum) scaled to the point's counts (a point's own has too few). {element: {key: net}}."""
        from . import eds
        return eds.fit_batch(cube, total, names, bg_sum, corr=corr)

    POINT_TIMES = "point_times.json"
    POINT_TIMES_KEEP = 5

    def _learn_point_time(self, seconds: float, points: int, e: dict) -> None:
        """An eds_grid's time per point beyond its spectrum's (plan.spectrum_s: the beam parked, the readback, the
        spectrum read), kept in live\\point_times.json (the last five grids, by any account) for the estimate: at the
        XL 1.1 s a point at 0.5 s live (O2/O3, 2026-12-04) against 0.7 s estimated from a saved profile's spot_move_s."""
        if points < 16 or seconds <= 0:
            return
        try:
            from . import plan
            spec = plan.spectrum_s(e, profile.load())          # the live time, its real time and overhead
            extra = round(max(seconds / points - spec, 0.0), 3)
            d = store.read(self.POINT_TIMES)
            keep = (list(d.get("eds_grid_extra_s") or []) + [extra])[-self.POINT_TIMES_KEEP:]
            store.write(self.POINT_TIMES, {"eds_grid_extra_s": keep, "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                                           "last": {"seconds": round(seconds, 1), "points": points,
                                                    "live_s": e["live_s"]}})
        except Exception as ex:  # noqa: BLE001 - the estimate is not worth a failed grid
            self.log(f"point times: {type(ex).__name__}: {ex}")

    def _overlays(self, name, arr, maps, xs, ys, aw, ah, set_, files, topo=None, quant=None) -> dict | None:
        """The element maps in colour over the grid's own image and the 3D page (phase 7, steps 1-3; overlay.write):
        <name>_overlay.png (the strongest elements blended), <name>_overlay_dominant.png, one <name>_overlay_<El>.png
        each, <name>_overlay.json, <name>_3d.html; cells as blocks, Okabe-Ito colours (Nicola's choices)."""
        from . import overlay
        return overlay.write(self.folder, name, f"{name} ({self.folder.name})", arr, maps, xs, ys, aw, ah,
                             set_.get("hfw_um"), files, topo, log=self.log, quant=quant)

    def run_eds_energy(self, name: str, s: dict) -> dict:
        """The energy axis from a sample of known elements: a spectrum over the field (or at eds.spots[0]), the
        main lines located, true = offset + gain x axis; kept per kV (eds_calibration.json) and used for phnt's peak
        positions and fits from then on. Also PyPhenom's line energies against phnt's table (L1)."""
        from . import eds
        self._eds_ready()
        self._eds_go(s)
        c = s.get("calibration") or {}
        els = list(c.get("elements") or [])
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = dict(self._eds_settings(s), elements=els)
        e["live_s"] = float((s.get("eds") or {}).get("live_s", 10.0))
        e["repeats"] = int((s.get("eds") or {}).get("repeats", 3))
        kv = self.a.high_tension()["kv"]
        self._eds_view()
        spots = (s.get("eds") or {}).get("spots") or []
        try:
            if spots:
                self._park(spots[0][0], spots[0][1], self._spot_frame(s, acq))
            else:
                self.a.eds_scan([0.0, 0.0], acq["size_px"])
            sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        sp["kv"] = sp.get("kv") or kv
        cal = eds.calibrate(sp, els)
        before = self.eds_corr(sp["kv"])
        o = self._spectrum_out(f"{name}_spectrum", sp, kv, e, f"{name}: {', '.join(els)} {kv:g} kV")
        o.pop("_result")
        table = []
        for el in els:
            for fam, d in eds.lines_for(el).items():
                for nm, le, w in d["lines"]:
                    if le > kv * 1000.0:
                        continue
                    pp = self.a.line_energy(el, nm)
                    if pp:                      # 0: PyPhenom has no energy for that line (Si Ka2, 2026-12-03)
                        table.append({"line": f"{el} {nm}", "phnt_ev": round(le, 1), "pyphenom_ev": round(pp, 1),
                                      "diff_ev": round(pp - le, 1)})
        out = {"ok": bool(cal.get("ok")), "kind": "calibration", "target": "eds_energy", "setup": set_, "kv": kv,
               "elements": els, "calibration": cal, "before": before, "spectrum": o, "line_table": table}
        prev = (store.read(self.CALIBRATION) or {}).get(f"{float(sp['kv']):.1f}") if cal.get("ok") else None
        if cal.get("ok") and prev and _cal_better(prev, cal):
            # a calibration on fewer lines does not replace a better one (2026-12-03: Si Ka alone, gain fixed at 1,
            # replaced a five-line W/O calibration at 15 kV)
            out["kept"] = None
            out["not_kept"] = (f"the {float(sp['kv']):.1f} kV calibration of {prev.get('when')} (request "
                               f"{prev.get('request')}) stays: {_used(prev)} lines, rms {prev.get('rms_ev')} eV, "
                               f"against {_used(cal)} line(s) here")
        elif cal.get("ok"):
            keep = store.read(self.CALIBRATION)
            keep[f"{float(sp['kv']):.1f}"] = {"offset_ev": cal["offset_ev"], "gain": cal["gain"],
                                              "rms_ev": cal["rms_ev"], "lines": cal["lines"], "request": self.id,
                                              "when": time.strftime("%Y-%m-%d %H:%M:%S")}
            store.write(self.CALIBRATION, keep)
            out["kept"] = f"{self.CALIBRATION} at {float(sp['kv']):.1f} kV"
        else:
            out["error"] = cal.get("error")
        store.write_json(self.folder / f"{name}.json", {"study": name, **out})
        out["files"] = {"json": f"{name}.json", **o["files"]}
        if focus:
            out["focus"] = focus
        return out

    def run_light_elements(self, name: str, s: dict) -> dict:
        """The detector's efficiency for N and O against C from a reference of known formula (Kapton C22H10N2O5,
        melamine C3H6N6): a spectrum over the field (scanned, as polymers charge under a parked beam), C, N, O
        fitted, the C + C sum peak's expected rate taken off O, then measured N/C and O/C over the model's (with the
        absorption in the reference, its H in the matrix). Kept per kV (eds_light.json) when the counts give each
        factor to 10 %; every approximate composition at that kV uses them from then on."""
        from . import eds
        self._eds_ready()
        self._eds_go(s)
        c = s.get("calibration") or {}
        ref = c.get("reference")
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        e = dict(self._eds_settings(s), elements=["C", "N", "O"])
        e["live_s"] = float((s.get("eds") or {}).get("live_s", 10.0))
        e["repeats"] = int((s.get("eds") or {}).get("repeats", 3))
        kv = self.a.high_tension()["kv"]
        self._eds_view()
        try:
            self.a.eds_scan([0.0, 0.0], acq["size_px"])
            sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], self._spot_frame(s, acq))
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
        sp["kv"] = sp.get("kv") or kv
        kvs = float(sp["kv"])
        o = self._spectrum_out(f"{name}_spectrum", sp, kv, e, f"{name}: {ref} {kv:g} kV")
        r = o.pop("_result")
        best = {fa["element"]: fa for fa in r["families"] if fa["detected"] and fa["family"] == "K"}
        net = {el: float(fa["cps"]) for el, fa in best.items()}
        for row in (o.get("pileup") or {}).get("sums", []):
            if row.get("on") in [f"{el} K" for el in net]:
                el = row["on"].split()[0]
                net[el] = max(net[el] - float(row["est_cps"]), 0.0)
        live = float(r.get("live_s") or 0.0) or None
        eff = eds.light_efficiency(net, kvs, ref, live_s=live)
        true = {el: v for el, v in eds.reference_wt(ref).items() if el in ("C", "N", "O")}
        tt = sum(true.values())
        fams = {el: "K" for el in net}
        model, _ = eds.approx_composition(net, fams, kvs)
        calib, _ = eds.approx_composition(net, fams, kvs, efficiency={el: d["factor"] for el, d in eff.items()})
        want = [el for el in ("N", "O") if true.get(el)]
        problems = []
        end = o.get("continuum_end_kev")
        if o.get("charging") or (end is not None and end < self.LIGHT_LANDING * kvs):
            # 2026-12-08: Kapton, its edge grounded with carbon tape, landed the beam at 3.2 keV of 5 (the 0.6 test
            # then passed it) and gave N 0.27, O 0.49; a bulk insulator charges wherever the beam is
            problems.append(f"the reference charged (the beam landed at ~{end} keV of {kvs:g}): a polymer charges "
                            "across its surface even with its edge grounded: coat it thinly (Au/Pd or Pt, ~5 nm; not "
                            "carbon) and ground the coat")
        for el in want:
            if el not in eff:
                problems.append(f"{el} K not detected")
            elif eff[el].get("rel_sigma") and eff[el]["rel_sigma"] > 0.10:
                problems.append(f"{el}/C known to {100 * eff[el]['rel_sigma']:.0f} % only (counts): count longer "
                                "(eds.live_s, eds.repeats)")
        out = {"ok": not problems, "kind": "calibration", "target": "light_elements", "reference":
               eds.LIGHT_REFERENCES[ref][0], "setup": set_, "kv": kv, "efficiency": eff,
               "reads_wt": {"true": {el: round(100 * v / tt, 2) for el, v in true.items()},
                            "model_efficiency": {el: round(v, 2) for el, v in model.items()},
                            "calibrated": {el: round(v, 2) for el, v in calib.items()}},
               "spectrum": o}
        if net.get("O") and not true.get("O"):
            out.setdefault("warnings", []).append(f"O K on {ref} ({net['O']:g} cps): oxidised or a contaminated "
                                                  "surface; its N factor may be off")
        if problems:
            out["error"] = "; ".join(problems)
            out["kept"] = None
        else:
            keep = store.read(self.LIGHT) or {}
            row = dict(keep.get(f"{kvs:.1f}") or {})
            when = time.strftime("%Y-%m-%d %H:%M:%S")
            for el in want:
                row[el] = {**eff[el], "reference": ref, "request": self.id, "when": when}
            keep[f"{kvs:.1f}"] = row
            store.write(self.LIGHT, keep)
            out["kept"] = f"{self.LIGHT} at {kvs:.1f} kV: " + ", ".join(f"{el} {eff[el]['factor']:g}" for el in want)
        store.write_json(self.folder / f"{name}.json", {"study": name, **out})
        out["files"] = {"json": f"{name}.json", **o["files"]}
        if focus:
            out["focus"] = focus
        return out

    STAGE_REACH_MIN_UM = 10.0     # a particle outside the scan frame is brought to its centre by the stage only if
                                  # this wide (its minor axis): the stage lands within a few µm (O7)

    def particles_eds(self, name: str, s: dict, parts: list, fw_um: float, acq: dict) -> dict:
        """A spectrum on each particle, at the point deepest inside it (`spot_dx_um`; the centroid if none), the
        largest first, until eds.max_spots spectra; the beam parked, or with eds.beam raster (an insulating sample's
        default) a square scanned round the point, no wider than half the particle (2026-12-09: baking soda, the
        raster asked for and the beam parked). A particle outside the live scan frame (16:9 in a square image) is
        brought to the frame's centre by the stage if at least STAGE_REACH_MIN_UM wide, the stage put back after
        (L5 at the XL, 2026-12-02: 4 of the 10 largest outside it; 2026-12-09: 6 of 14); smaller ones are skipped."""
        e = self._eds_settings(s)
        cap = int((s.get("eds") or {}).get("max_spots", 50))
        kv = self.a.high_tension()["kv"]
        self._eds_ready()            # here, not only before the question: a survey's arrival may set charge reduction
        warn_cr = None
        self._eds_view()
        done = []
        spot_frame = self._spot_frame(s, acq)
        frame = spot_frame or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        half_h = 0.5 * frame[1] / frame[0]
        mode = self._beam_mode(s)
        side0 = float((s.get("eds") or {}).get("raster_um", 10.0))
        st0 = self.a.stage()
        here_um = ([(st0["x_m"] - self.home[0]) * 1e6, (st0["y_m"] - self.home[1]) * 1e6]
                   if self.home is not None else None)
        moved, away = 0, False
        seen = []
        try:
            for n, q in enumerate(parts, 1):
                if len(done) >= cap:
                    break
                seen.append(q)
                x = q.get("spot_dx_um", q["dx_um"]) / fw_um
                y = q.get("spot_dy_um", q["dy_um"]) / fw_um
                via = None
                side = None
                hh, hw = half_h, 0.5
                if mode == "raster":
                    # the raster's own frame (the live view's, as _raster checks it) less half the square: V9 at the
                    # XL (2026-12-09): a particle at y -0.282 passed the 960 x 600 test, its square ran out of the
                    # 960 x 540 frame and ended the study
                    side = max(0.5, min(side0, 0.5 * float(q.get("minor_um") or side0)))
                    lv = self.prof["ranges"].get("live_view_px") or [960, 540]
                    hh = 0.5 * lv[1] / lv[0] - 0.5 * side / fw_um
                    hw = 0.5 - 0.5 * side / fw_um
                if abs(y) > hh or abs(x) > hw:
                    # outside the live scan frame (16:9): the beam cannot reach it from here
                    why = f"outside the scan frame (|y| {abs(y):.3f} > {hh:.3f})"
                    if here_um is None or float(q.get("minor_um") or 0.0) < self.STAGE_REACH_MIN_UM:
                        q["eds"] = {"skipped": why + (f": under {self.STAGE_REACH_MIN_UM:g} µm wide, too small to "
                                                      "reach by the stage" if here_um is not None else "")}
                        continue
                    via = self.goto(here_um[0] + x * fw_um, here_um[1] - y * fw_um)
                    moved += 1
                    away = True
                    x = y = 0.0
                elif away:
                    # return to the image's stage position only when switching back to an in-frame particle
                    self.goto(*here_um)
                    away = False
                try:
                    beam = (self._raster(x, y, side, fw_um) if mode == "raster"
                            else self._park(x, y, spot_frame, frame_px=frame))
                except RuntimeError as ex:
                    # one particle the beam cannot be put on is skipped, said; the others go on
                    q["eds"] = {"skipped": str(ex)}
                    self._unpark(s, acq)
                    continue
                if via:
                    beam["stage"] = {"to_um": via.get("at_um"), "error_um": via.get("error_um")}
                sp = self.eds_count(e["live_s"], e["repeats"], e["method"])
                self._unpark(s, acq)
                o = self._spectrum_out(f"{name}_p{n:03d}", sp, kv, e, f"{name} particle {n} {kv:g} kV",
                                       {"particle": n})
                o.pop("_result")
                if o.get("warning"):
                    warn_cr = o["warning"]
                q["eds"] = {"elements": o["elements"], "net_cps": o["net_cps"], "files": o["files"], "beam": beam,
                            "at": [round(x, 4), round(y, 4)],
                            "where": "deepest inside" if "spot_dx_um" in q else "centroid"}
                done.append(n)
                self.state(point=len(done), points=min(cap, len(parts)))
        finally:
            try:
                self.a.eds_scan([0.0, 0.0], spot_frame)
            except Exception as ex:  # noqa: BLE001
                self.log(f"scan mode: {ex}")
            if away:
                self.goto(*here_um)                # back where the image was taken (its particles' stage_mm)
        groups = {}
        for q in seen:
            if (q.get("eds") or {}).get("elements") is not None:
                key = "+".join(q["eds"]["elements"][:3]) or "none"
                groups[key] = groups.get(key, 0) + 1
        skipped = sum(1 for q in seen if (q.get("eds") or {}).get("skipped"))
        out = {"spectra": len(done), "of": len(parts), "outside_frame": skipped, "beam": mode,
               **({"by_stage": moved} if moved else {}),
               "by_main_elements": dict(sorted(groups.items(), key=lambda kv_: -kv_[1]))}
        if warn_cr:
            out["warning"] = warn_cr          # 2026-12-03: rock salt in low vacuum, ~100 cps, no Na or Cl
        return out

