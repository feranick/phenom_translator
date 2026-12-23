"""runner_imaging.py — SEM/NavCam imaging, move, montage, relief, series, calibration, and particle methods for Run."""
from __future__ import annotations

import math
import sys
import time

import numpy as np

from . import profile, store
from .runner_lock import montage_offset


def shift_limit_um(step_um: float) -> float:
    """How far a measured overlap may lie from the stage's read-back (µm): the stage's own error (a few µm) plus
    4 % of the step between tiles, for the image's scale and rotation against the stage. At the XL (2026-12-09, the
    empty holder, 700 µm fields, 560 µm steps) neighbours were 16 px closer than the stage said and 12 px aside
    (the image ~2 % smaller than the stage's move, turned ~0.7°): 14 µm off, and with a flat 10 µm every pair was
    set aside (0 of 4 measured)."""
    return 10.0 + 0.04 * abs(float(step_um))


def _runner_mod():
    return sys.modules[__package__ + ".runner"]


class _ImagingMixin:
    """Acquisition and imaging study methods mixed into runner.Run."""

    def _field(self, s: dict, set_: dict) -> dict:
        acq = dict(s.get("acquire") or {})
        acq.setdefault("size_px", [1024, 1024])
        acq.setdefault("frames", 2)
        if (s.get("setup") or {}).get("topo") and hasattr(self.a, "set_topo_dial"):
            acq["detector"] = None  # applied directly via Pure UI's Topological imaging dial
        else:
            acq["detector"] = (s.get("setup") or {}).get("detector", "All")
        hfw_um = acq.get("hfw_um") or (acq["pixel_um"] * acq["size_px"][0] if "pixel_um" in acq else None)
        if hfw_um:
            # beyond the range the Phenom gives now: the nearest it allows, said in the results (2026-12-07: 836 µm
            # asked, "out of range ... Max: 0.000817056": the map failed before any spectrum)
            try:
                r = self.a.hfw().get("range_m")
            except Exception:  # noqa: BLE001
                r = None
            if r and not r[0] * 1e6 <= hfw_um <= r[1] * 1e6:
                near = min(max(hfw_um, r[0] * 1e6 * 1.001), r[1] * 1e6 * 0.999)
                set_["hfw_limited"] = {"asked_um": hfw_um, "set_um": round(near, 3),
                                       "range_um": [round(r[0] * 1e6, 3), round(r[1] * 1e6, 3)]}
                self.log(f"field {hfw_um} µm outside the range now ({r[0] * 1e6:.1f}-{r[1] * 1e6:.1f} µm): "
                         f"{near:.1f} µm")
                hfw_um = near
            got = self.a.set_hfw(hfw_um * 1e-6)
            self.changed.add("hfw_m")
            if abs(got * 1e6 - hfw_um) > max(0.01 * hfw_um, 1.5):
                raise RuntimeError(f"HFW read back {got * 1e6:.2f} µm after setting {hfw_um} µm (the largest field "
                                   "depends on the WD)")
            set_["hfw_um"] = round(got * 1e6, 3)
        if hasattr(self.a, "set_acquire_presets"):
            from . import ui_map
            ui_sizes = (self.a.acquire_size_choices() if hasattr(self.a, "acquire_size_choices") else None) \
                or (self.prof.get("ui") or {}).get("acquire_sizes")
            acq["size_px"] = list(ui_map.resolve_acquire_size(acq["size_px"], choices=ui_sizes)[0])
            self.changed.add("acquire_presets")
            if acq["detector"] != (self.found or {}).get("detector"):
                self.changed.add("view_detector")
        return acq

    def _acquire(self, acq: dict):
        self.check()
        self.a.keep_awake()
        t0 = time.monotonic()
        try:
            res = self.a.acquire_sem(acq)
        except Exception:
            self.check()                   # an abort from the watchdog: a Stop, not a failure
            raise
        self.check()
        dt = round(time.monotonic() - t0, 2)
        self.acq_s["image"] = self.acq_s.get("image", 0.0) + dt     # the usage's acquisition time (2026.12.10.5)
        return res, dt

    def run_image(self, name: str, s: dict) -> dict:
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        pts = s.get("points") or []
        if not pts:
            focus = self.focus(f, s) if f else None
            res, dt, redo = self._acquire_checked(acq, s)
            geo = self._image_geometry(res, acq)
            files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt, "focus": focus,
                                           **({"geometry": geo} if geo else {}), **({"retaken": redo} if redo else {})})
            out = {"ok": True, "kind": "image", "files": files, "setup": set_, "seconds": dt, "meta": res.get("meta"),
                   **({"geometry": geo} if geo else {}), **({"retaken": redo} if redo else {})}
            if focus:
                out["focus"] = focus
            return out
        every = int((f or {}).get("every_n", 0))
        shots = []
        self._partial = {"name": name, "kind": "image", "setup": set_, "points": shots, "of": len(pts)}
        for i, (x, y) in enumerate(pts):
            pos = self.goto(float(x), float(y))
            focus = self.focus(f, s) if f and (i == 0 or (every and i % every == 0)) else None
            res, dt, redo = self._acquire_checked(acq, s)
            pn = f"{name}_p{i + 1:02d}"
            geo = self._image_geometry(res, acq)
            files = self._save(pn, res, {"setup": set_, "acquire": acq, "seconds": dt, "point": pos, "focus": focus,
                                         **({"geometry": geo} if geo else {})})
            shots.append({"point": i + 1, **pos, "files": files, "seconds": dt,
                          **({"focus": focus} if focus else {}), **({"retaken": redo} if redo else {})})
            self.state(point=i + 1, points=len(pts))
        return {"ok": True, "kind": "image", "points": shots, "setup": set_,
                "files": {"png": [p["files"].get("png") for p in shots if p["files"].get("png")]}}

    def run_navcam_offset(self, name: str, s: dict) -> dict:
        """The NavCam overview -> stage mapping (2026.12.04.1): sockets' centres picked on an overview, their stage
        positions from the holder map, an affine fit kept per holder type. Nothing on the instrument moves."""
        from . import images
        c = s.get("calibration") or {}
        t = str(self.prof["instrument"].get("holder_type"))
        sockets = (profile.holder(self.prof, t) or {}).get("sockets") or {}
        pairs = [(float(v[0]), float(v[1]), float(sockets[k]["x_mm"]), float(sockets[k]["y_mm"]))
                 for k, v in (c.get("sockets") or {}).items() if k in sockets]
        fit = images.fit_affine(pairs)
        rec = {**fit, "holder_type": t, "overview": c.get("overview"), "sockets": c.get("sockets"),
               "when": time.strftime("%Y-%m-%d %H:%M:%S"), "request": self.id}
        allm = store.read(images.MAP)
        allm[t] = rec
        store.write(images.MAP, allm)
        out = {"ok": True, "kind": "calibration", "target": "navcam_offset", "holder_type": t, **fit,
               "sockets_used": len(pairs)}
        out["note"] = ("accurate to ~0.05 mm at the holder's face and on the stubs' tops (M9, 2026-12-04); an edge "
                       "seen on the overview (a stub's rim, a chip's side) shows ~0.6 mm inside the real one: pick a "
                       "feature's centre, or aim a little outward")
        if fit["residual_mm"] > 0.5:
            out["warning"] = (f"a socket is {fit['residual_mm']} mm off the fit: check the points picked on the "
                              "overview (each socket's centre) and the holder map; a move from the overview may be "
                              "that far off")
        return out

    def run_navcam(self, name: str, s: dict) -> dict:
        nc = s.get("navcam") or {}
        t0 = time.monotonic()
        if nc.get("overview"):
            res = self.a.navcam_overview()
        else:
            self.need_device("NavCam")
            self.a.keep_awake()
            if hasattr(self.a, "set_label"):
                raw_lbl = (s.get("sample") or {}).get("name") or name
                if raw_lbl:
                    try:
                        got_lbl = self.a.set_label(str(raw_lbl))
                        if got_lbl:
                            self.changed.add("label")
                    except Exception as e:  # noqa: BLE001 - label is best-effort, never fail acquisition
                        self.log(f"label: {type(e).__name__}: {e}")
            res = self.a.acquire_navcam(nc.get("size_px") or [912, 912], int(nc.get("frames", 1)))
        self.check()
        dt = round(time.monotonic() - t0, 2)
        files = self._save(name, res, {"navcam": nc, "seconds": dt})
        out = {"ok": True, "kind": "navcam", "files": files, "seconds": dt, "meta": res.get("meta")}
        if not nc.get("overview") and res.get("array") is not None:
            # 2026.12.07.12: the holder's socket holes on it map it to the stage, so a point picked on it can be
            # gone to (move.image); its side file keeps the geometry (skip when this holder has no socket map, e.g. Pure Single Mount)
            from . import images
            if (profile.holder(self.prof) or {}).get("sockets"):
                try:
                    g = images.socket_geometry(res["array"], res.get("meta"), images._sockets(self.prof))
                    side = self.folder / f"{name}.json"
                    store.write_json(side, {**store.read_json(side), "geometry": g})
                    out["socket_fit"] = {k: g[k] for k in ("sockets_used", "rms_mm", "residual_mm")}
                    if g["residual_mm"] > 1.0:
                        out["warning"] = (f"a socket is {g['residual_mm']} mm off the fit: a move from this image may be "
                                          "that far off")
                except Exception as e:  # noqa: BLE001 - the image is the result; the mapping is extra
                    out["socket_fit_error"] = (f"{e}: points on this image cannot be gone to (move.image); the NavCam "
                                               "overview, once calibrated, or an SEM image can")
            elif isinstance(self.prof.get("ui"), dict):
                # Phenom Pure Single Mount (verified 2026-12-23 on BRKRSPC-SEM2: 2_nav.tiff stage_m=[0,0] +
                # pixel_m=13.27 um/px mapped directly to Lincoln's nose at (3.20, 1.73) mm within ~50 um): write
                # stage geometry from <FeiImage> pixel_m / hfw_m so move.image targets Pure NavCam images directly.
                meta = res.get("meta") or {}
                arr = res["array"]
                if getattr(arr, "ndim", 0) >= 2 and arr.shape[0] > 0 and arr.shape[1] > 0:
                    h, w = int(arr.shape[0]), int(arr.shape[1])
                    pm = meta.get("pixel_m")
                    fw_um = (float(pm[0]) * 1e6 * w) if (isinstance(pm, (list, tuple)) and pm and pm[0]) else (
                        float(meta["hfw_m"]) * 1e6 if meta.get("hfw_m") else None
                    )
                    if fw_um and fw_um > 0:
                        fh_um = (
                            float(pm[1]) * 1e6 * h
                            if (isinstance(pm, (list, tuple)) and len(pm) > 1 and pm[1])
                            else fw_um * h / w
                        )
                        st = meta.get("stage_m")
                        sx_mm = float(st[0]) * 1e3 if (isinstance(st, (list, tuple)) and len(st) >= 2) else 0.0
                        sy_mm = float(st[1]) * 1e3 if (isinstance(st, (list, tuple)) and len(st) >= 2) else 0.0
                        g = {
                            "top_left_mm": [round(sx_mm - fw_um / 2000.0, 5), round(sy_mm + fh_um / 2000.0, 5)],
                            "extent_um": [round(fw_um, 3), round(fh_um, 3)],
                        }
                        side = self.folder / f"{name}.json"
                        store.write_json(side, {**store.read_json(side), "geometry": g})
                        out["geometry"] = g
        return out

    def run_move(self, name: str, s: dict) -> dict:
        self.need_device("Sem")              # moves are made under the SEM (the NavCam's stage reading is not the
        m = s.get("move") or {}             # sample's position)
        x, y = (0.0, 0.0) if m.get("to_home") else (float(m.get("x_um", 0.0)), float(m.get("y_um", 0.0)))
        picked = None
        if m.get("image"):
            # a point picked on an image: its stage position from the image's geometry, as an offset from home
            from . import images
            req, img = str(m["image"]).split("/", 1)
            g = images.geometry(req, img)
            X, Y = images.point_mm(g, m["at"])
            x, y = round((X * 1e-3 - self.home[0]) * 1e6, 2), round((Y * 1e-3 - self.home[1]) * 1e6, 2)
            picked = {"image": m["image"], "at": list(m["at"]), "stage_mm": [round(X, 4), round(Y, 4)]}
        t0 = time.monotonic()
        mode = m.get("mode", "backlash")
        pos = self.goto(x, y, mode)
        out = {"ok": True, "kind": "move", **pos, "seconds": round(time.monotonic() - t0, 2),
               **({"mode": mode} if mode != "backlash" else {}),
               **({"from_image": picked} if picked else {})}
        if m.get("stay") and not m.get("to_home"):
            st = self.a.stage()
            self.home = [st["x_m"], st["y_m"]]
            self.results["home_m"] = list(self.home)
            out["new_home_mm"] = [round(v * 1e3, 4) for v in self.home]
        return out

    # ---- phase 3: montage, series, calibration, particles --------------------------------------------------------
    def _prepare(self, s: dict) -> tuple[dict, dict]:
        """Under the SEM, the setup, the field, the SED and the contrast as for an image; (setup read back, acquire)."""
        self.need_device("Sem")
        set_ = self.setup(s)
        acq = self._field(s, set_)
        if acq["detector"] == "Mix":
            set_["mix"] = self.mix_for(s)
        elif (s.get("setup") or {}).get("topo") and hasattr(self.a, "set_topo_dial"):
            ang, str_ = (s["setup"]["topo"][0], s["setup"]["topo"][1])
            set_["topo"] = self.a.set_topo_dial(float(ang), float(str_))
            self.changed.add("view_detector")
            self._view_changed = True
        self.sed_for(acq["detector"])
        cb = self.cb_for(acq["detector"], s)
        if cb:
            set_["auto_contrast"] = cb
        # K2 (2026-12-02): after a switch the WD (remembered, or searched over wide fields) is good to ~0.1 mm: a
        # field narrower than COARSE_WD_UM came out soft. A study with no focus block of its own gets the Phenom's
        # autofocus once there (the question says so)
        if "focus" not in s and getattr(self, "_wd_coarse", False) and \
                self.a.hfw()["hfw_m"] * 1e6 < self.COARSE_WD_UM:
            set_["focus"] = {"why": f"field under {self.COARSE_WD_UM:.0f} µm after the switch",
                             **self.focus({"mode": "auto"}, s)}
        return set_, acq

    COARSE_WD_UM = 200.0
    PREPARED = ("image", "montage", "series", "calibration", "particles", "eds_point", "eds_grid")

    def _image_geometry(self, res: dict, acq: dict) -> dict | None:
        """Where an image lies on the stage (images.py): its centre from the image's own stage reading (or the
        stage's), its field from the pixel size."""
        try:
            meta = res.get("meta") or {}
            st = meta.get("stage_m")
            if not st:
                s_ = self.a.stage()
                st = [s_["x_m"], s_["y_m"]]
            arr = res.get("array")
            if arr is not None and getattr(arr, "ndim", 0) >= 2:
                h, w = int(arr.shape[0]), int(arr.shape[1])
            else:
                w, h = acq["size_px"]
            pm = (meta.get("pixel_m") or [None])[0]
            fw = pm * 1e6 * w if pm else self._field_um(acq)[0]
            fh = fw * h / w
            return {"top_left_mm": [round(st[0] * 1e3 - fw / 2000.0, 5), round(st[1] * 1e3 + fh / 2000.0, 5)],
                    "extent_um": [round(fw, 3), round(fh, 3)]}
        except Exception:  # noqa: BLE001 - the image is the result; its geometry is a convenience
            return None

    def _field_um(self, acq: dict) -> tuple[float, float]:
        fw = self.a.hfw()["hfw_m"] * 1e6
        w, h = acq["size_px"]
        return fw, fw * h / w

    def _montage_check_bounds(self, name: str, nx: int, ny: int, tile_xy) -> None:
        # Abort before acquiring a defocused montage if an earlier focus study in this request hit autofocus_false_end_mm
        # on an instrument without direct_wd recovery (e.g. Phenom Pure UI hitting 3.3 mm, 2026-12-22 mosquito run).
        if not profile.cap(self.prof, "direct_wd") and getattr(self, "_autofocus_false_end", None):
            fe_info = self._autofocus_false_end
            wd_now_mm = float(self.a.wd()["wd_m"]) * 1e3
            if abs(wd_now_mm - float(fe_info["wd_mm"])) < 0.05:
                raise RuntimeError(
                    f"autofocus stopped at the false end ({fe_info['wd_mm']:.2f} mm, from "
                    f"{fe_info['from_wd_mm']:.2f} mm); refocus in the Phenom UI before running montage {name}"
                )
        if self.stroke and self.home is not None:
            xr, yr = self.stroke["x_m"], self.stroke["y_m"]
            for ci, cj in {(0, 0), (nx - 1, 0), (0, ny - 1), (nx - 1, ny - 1)}:
                ox, oy = tile_xy(ci, cj)
                tx, ty = self.home[0] + ox * 1e-6, self.home[1] + oy * 1e-6
                if not (xr[0] <= tx <= xr[1] and yr[0] <= ty <= yr[1]):
                    raise RuntimeError(
                        f"montage corner tile ({ci + 1}, {cj + 1}) at ({tx * 1e3:.3f}, {ty * 1e3:.3f}) mm is outside "
                        f"the stage's stroke ([{xr[0] * 1e3:.1f}, {xr[1] * 1e3:.1f}] x "
                        f"[{yr[0] * 1e3:.1f}, {yr[1] * 1e3:.1f}] mm): fewer tiles, a smaller field, or re-centre the sample"
                    )

    def _montage_contact_sheet(self, name: str, tiles: dict, raw_metrics: dict, at: dict,
                               nx: int, ny: int, out: dict) -> None:
        from . import analysis, render
        # the contact sheet: the tiles as laid out, numbered in reading order, each with its numbers, to choose
        # regions from in one look (phase 5); each tile's stage offset to go back to it
        choice, labels = [], {}
        for (i, j), t in sorted(tiles.items(), key=lambda kv_: (kv_[0][1], kv_[0][0])):
            n = j * nx + i + 1
            mt = raw_metrics.get((i, j)) or analysis.tile_metrics(t)
            labels[(i, j)] = (n, f"S{mt['sharpness']:.2f} N{mt['snr']:.0f} C{mt['contrast']:.2f} "
                                 f"F{mt['coverage'] * 100:.0f}%")
            choice.append({"n": n, "tile": [i, j], "offset_um": at[(i, j)], **mt})
        try:
            render.png(self.folder / f"{name}_sheet.png", render.contact_sheet(tiles, nx, ny, labels))
            out["sheet"] = {"png": f"{name}_sheet.png", "tiles": choice,
                            "legend": "S sharpness, noise discounted (0 noise or blur, ~0.3 some edges, ~1 dense "
                                      "crisp detail), N signal to noise (under ~10: mostly noise: more frames or "
                                      "focus), C contrast (0-1), F coverage (bright material, %); offset_um: the "
                                      "tile's centre from home (a survey: from the stub's centre)"}
            noisy = [c["n"] for c in choice if not c.get("clipped") and (c["snr"] < 10 or c["sharpness"] < 0.05)]
            if len(noisy) > len(choice) // 2:
                out.setdefault("warnings", []).append(
                    f"tiles {noisy} are mostly noise or blur (N under 10 or S under 0.05): focus at a smaller field "
                    "and more frames before choosing regions (2026-12-03, the paper at 5.3 kV)")
        except Exception as e:  # noqa: BLE001 - the mosaic is the result
            out.setdefault("warnings", []).append(f"no contact sheet: {type(e).__name__}: {e}")

    def _montage_post_outputs(self, name: str, m: dict, m8, used: dict, pos: dict, order, grid, eds_out, topo,
                              tiles: dict, tile_hw: tuple, nx: int, ny: int, fw: float, px: float, scale: int,
                              lo: float, hi: float, flat_inv, tile_gains_map, clip_range, full_wh: list,
                              geo: dict, relief_src: str, out: dict, files: dict) -> None:
        from . import analysis, render
        h, w = tile_hw
        # the mosaic at the tiles' own resolution, beside the one capped at 4096 px (2026-12-03: the 100-tile penny
        # mosaic was 9000 px across at full resolution, its single image 3006 px)
        if scale > 1 and m.get("full_res", True):
            if max(full_wh) <= _runner_mod().FULL_MAX_PX:
                try:
                    t1 = time.monotonic()
                    full = analysis.blend_to(used, pos, (h, w), lo, hi, m8.dtype.type,
                                             inv_map=flat_inv, gains=tile_gains_map, clip_range=clip_range)
                    render.tiff(self.folder / f"{name}_full.tiff", full)
                    files["full_tiff"] = f"{name}_full.tiff"
                    out["full_res"] = {"px": full_wh, "pixel_um": round(px, 5), "seconds": round(time.monotonic() - t1, 1)}
                    del full
                except MemoryError:
                    out.setdefault("warnings", []).append("no full-resolution mosaic: not enough memory (the tiles "
                                                          "are saved)")
            else:
                out.setdefault("warnings", []).append(
                    f"no full-resolution mosaic: {full_wh[0]} x {full_wh[1]} px is over {_runner_mod().FULL_MAX_PX} px (the tiles "
                    "are saved)")
        layers = None
        if eds_out:
            files.update(eds_out["files"])
        if eds_out and eds_out.get("_values"):
            try:
                from . import overlay
                idx = overlay.montage_index(m8.shape, pos, order, (h, w), scale, grid["xs"], grid["ys"],
                                            grid["aw"], grid["ah"])
                gx, gy = len(grid["xs"]), len(grid["ys"])
                m8_ov = render.to_u8(render.preview(m8, 2048))
                ov_sum, layers = overlay.write_montage(
                    self.folder, name, f"{name} ({self.folder.name})", m8_ov, eds_out["_values"], idx,
                    f"{nx} x {ny} tiles of {gx} x {gy} points", geo["extent_um"], files,
                    cell_um=fw * grid["aw"] / gx, quant=eds_out.get("_quant"))
                if ov_sum:
                    out["overlay"] = ov_sum
                overlay.write_counts(self.folder, name, f"{name} ({self.folder.name})", m8_ov, eds_out["_counts"], idx,
                                     f"{nx} x {ny} tiles of {gx} x {gy} points", geo["extent_um"], files)
            except Exception as e:  # noqa: BLE001 - the maps stand without their picture
                out.setdefault("warnings", []).append(f"no element overlay: {type(e).__name__}: {e}")
        if relief_src != "none":
            try:
                rel = self._relief(name, m8, topo, pos, (h, w), geo["extent_um"], relief_src, layers, tiles=tiles)
                files.update(rel.pop("files"))
                for wn in rel.get("warnings", []):
                    out.setdefault("warnings", []).append(f"relief: {wn}")
                out["relief"] = rel
            except Exception as e:  # noqa: BLE001 - the mosaic is the result
                out.setdefault("warnings", []).append(f"no 3D relief: {type(e).__name__}: {e}")

    def run_montage(self, name: str, s: dict) -> dict:
        from . import analysis, plan, render
        m = s.get("montage") or {}
        relief_src = m.get("relief", "brightness")
        if relief_src == "topography" and not (s.get("setup") or {}).get("detector"):
            if (self.a.viewing_mode().get("detector") or "") in ("Topo", "EastWest", "NorthSouth"):
                s = {**s, "setup": {**(s.get("setup") or {}), "detector": "All"}}
        set_, acq = self._prepare(s)
        nx, ny, _ = plan.montage_grid(s, self.prof, live_size_px=acq["size_px"])
        w, h = acq["size_px"]
        ui_y_aspect = (float(h) / float(w)) if (w and h) else None
        fw, fh = self._field_um(acq)
        if hasattr(self.a, "actual_image_aspect"):
            act_ar = self.a.actual_image_aspect()
            if act_ar and 0.1 < act_ar < (fh / fw) - 1e-3:
                self.log(f"montage using actual saved tile aspect {act_ar:.4f} (vs UI preset {fh / fw:.4f}) for row step")
                fh = fw * act_ar
        ov = float(m.get("overlap", 0.15))
        sx, sy = plan.montage_step(fw, fh, ov, self.prof, step_y_aspect=ui_y_aspect)   # whole multiples of the stage's grid (O7)
        y_top = (ny - 1) / 2.0 * sy

        def _tile_xy(ti: int, tj: int) -> tuple[float, float]:
            return montage_offset(ti, tj, nx, ny, sx, sy)[0], y_top - tj * sy

        px = fw / w
        f = s.get("focus") if "focus" in s else None
        every = int((f or {}).get("every_n", 0))
        order = [(i if j % 2 == 0 else nx - 1 - i, j) for j in range(ny) for i in range(nx)]       # snake
        self._montage_check_bounds(name, nx, ny, _tile_xy)
        topo = {"NorthSouth": {}, "EastWest": {}} if relief_src == "topography" else None
        grid = self._montage_grid_setup(s, acq, m, sx, sy, fw) if m.get("eds_grid") else None
        tiles, at, shots, raw_exposures, raw_metrics = {}, {}, [], {}, {}
        auto_off = (s.get("setup") or {}).get("auto_contrast") is False
        seen_good, clip_streak, re_contrast_failed = False, 0, False
        re_contrasted: list[dict] = []
        self._partial = {"name": name, "kind": "montage", "setup": set_, "points": shots, "of": nx * ny}
        spent = {"move": 0.0, "focus": 0.0, "image": 0.0, "save": 0.0, "eds": 0.0}  # where a tile's time goes
        for n, (i, j) in enumerate(order):                                  # (K1: the estimate 4x short)
            x, y = _tile_xy(i, j)
            t = [time.monotonic()]
            pos = self.goto(x, y)
            t.append(time.monotonic())
            focus = self.focus(f, s) if f and (n == 0 or (every and n % every == 0)) else None
            if focus and focus.get("false_end") and not profile.cap(self.prof, "direct_wd"):
                raise RuntimeError(
                    f"autofocus on tile {n + 1} stopped at the false end ({focus['rejected']['wd_mm']:.2f} mm, from "
                    f"{focus['rejected']['from_wd_mm']:.2f} mm); refocus in the Phenom UI before running montage {name}"
                )
            t.append(time.monotonic())
            # the first tile checked (the contrast then holds for the mosaic unless consecutive tiles clip)
            if n == 0:
                if not auto_off and nx >= 3 and ny >= 3:
                    res, dt = self._acquire(acq)
                    ex0 = analysis.exposure(res.get("array")) if res.get("array") is not None else None
                    if ex0 and ex0["black"] >= self.EXPOSURE_BAD and ex0["saturated"] < self.EXPOSURE_BAD:
                        # On circular/isolated samples (e.g. a coin), corner (0, 0) may sit off-sample on dark carbon
                        # while the centre (0, 0) is well-exposed; verify the centre before auto-contrasting so a dark
                        # corner never cranks contrast and saturates the sample (2026-12-21, Pure penny run).
                        self.goto(0.0, 0.0)
                        res_c, dt_c = self._acquire(acq)
                        ex_c = analysis.exposure(res_c.get("array")) if res_c.get("array") is not None else None
                        if not ex_c or max(ex_c.values()) < self.EXPOSURE_BAD:
                            self.log("first tile is dark while montage centre is well-exposed: keeping centre contrast")
                            redo = None
                            if grid:
                                self.goto(x, y)
                        else:
                            _, dt_fix, redo = self._acquire_checked(acq, s, strict=True, first=(res_c, dt_c))
                            self.goto(x, y)
                            res, dt_re = self._acquire(acq)
                            dt = round(dt + dt_re, 2)
                    else:
                        res, dt, redo = self._acquire_checked(acq, s, strict=True, first=(res, dt))
                else:
                    res, dt, redo = self._acquire_checked(acq, s, strict=True)
                if redo:
                    self._partial["retaken_first_tile"] = redo
                ex_t = analysis.exposure(res["array"]) if res.get("array") is not None else None
                if ex_t and max(ex_t.values()) >= self.EXPOSURE_BAD:
                    clip_streak += 1
                elif ex_t is not None:
                    seen_good = True
                    clip_streak = 0
            else:
                res, dt = self._acquire(acq)
                ex_t = analysis.exposure(res["array"]) if res.get("array") is not None else None
                if ex_t and max(ex_t.values()) >= self.EXPOSURE_BAD:
                    clip_streak += 1
                    if (
                        not auto_off
                        and seen_good
                        and clip_streak >= 2
                        and not re_contrast_failed
                        and len(re_contrasted) < max(3, ny)
                    ):
                        why = "saturated" if ex_t["saturated"] >= ex_t["black"] else "black"
                        self.log(
                            f"montage tile {n + 1} ({i + 1}, {j + 1}) {why} ({ex_t[why] * 100:.0f} % after "
                            f"{clip_streak} clipped tiles): running auto contrast and retaking tile"
                        )
                        cb = self.cb_for(acq.get("detector", "All"), {"setup": {"auto_contrast": True}})
                        res2, dt2 = self._acquire(acq)
                        ex2 = analysis.exposure(res2["array"]) if res2.get("array") is not None else None
                        rec_ev = {
                            "point": n + 1, "tile": [i, j], "before": ex_t,
                            "auto_contrast": cb, "after": ex2,
                        }
                        if ex2 and max(ex2.values()) >= self.EXPOSURE_BAD:
                            rec_ev["still"] = "saturated" if ex2["saturated"] >= ex2["black"] else "black"
                            re_contrast_failed = True
                        else:
                            clip_streak = 0
                            re_contrast_failed = False
                        re_contrasted.append(rec_ev)
                        res, dt, ex_t = res2, round(dt + dt2, 2), ex2
                elif ex_t is not None:
                    seen_good = True
                    clip_streak = 0
                    re_contrast_failed = False
            t.append(time.monotonic())
            tn = f"{name}_t{j + 1:02d}_{i + 1:02d}"
            mt = analysis.tile_metrics(res["array"]) if res.get("array") is not None else None
            files = self._save(tn, res, {"setup": set_, "acquire": acq, "seconds": dt, "tile": [i, j], "point": pos,
                                         "focus": focus}, metrics=mt)
            if res.get("array") is not None:
                if ex_t:
                    raw_exposures[(i, j)] = ex_t
                if mt is not None:
                    raw_metrics[(i, j)] = mt
                arr_t = np.asarray(res["array"])
                # Keep native 2D uint8/uint16 tiles in memory (8x/4x less RAM than float64 on large montages)
                tiles[(i, j)] = arr_t if (arr_t.ndim == 2 and arr_t.dtype in (np.uint8, np.uint16)) else analysis.gray(arr_t)
                if n == 0 and ny > 1 and not grid:
                    ah, aw = res["array"].shape[:2]
                    if aw > 0 and ah > 0 and (ah / aw) < (fh / fw) - 0.015:
                        fh_new = fw * (ah / aw)
                        _, sy_new = plan.montage_step(fw, fh_new, ov, self.prof, step_y_aspect=ui_y_aspect)
                        if sy_new < sy - 1e-3:
                            self.log(
                                f"tile 1 saved {aw}x{ah} (aspect {ah / aw:.4f} < {fh / fw:.4f}): tightening row step "
                                f"{sy:.1f} -> {sy_new:.1f} µm to preserve {ov:.0%} vertical overlap"
                            )
                            fh, sy = fh_new, sy_new
            t.append(time.monotonic())
            if grid:
                # the tile's own grid, the beam parked on its points while the tile is under it (phase 7 step 5)
                gx, gy = len(grid["xs"]), len(grid["ys"])

                def each(done, i_, j_, n_=n):
                    self.state(point=n_ + 1, points=nx * ny, tile_spectra=[done, gx * gy])
                cube, _, grid["total"], beam, done = self._count_grid(s, acq, grid["xs"], grid["ys"], grid["e"], each,
                                                                      grid["total"])
                grid["first_beam"] = grid["first_beam"] or beam
                grid["points"] += done
                for (i_, j_), c in cube.items():
                    grid["cube"][(n, i_, j_)] = c
            t.append(time.monotonic())
            secs = {k: round(t[q + 1] - t[q], 2) for q, k in enumerate(spent) if k != "eds" or grid}
            for k in secs:
                spent[k] += secs[k]
            at[(i, j)] = pos["at_um"]
            shots.append({"point": n + 1, "tile": [i, j], **pos, "files": files, "seconds": secs,
                          **({"focus": focus} if focus else {})})
            self.state(point=n + 1, points=nx * ny)
        if topo is not None:
            # the BSD's difference images in passes of their own after the normal tiles, each with its own contrast
            # set once (2026-12-03, 2026.12.03.5: taken between the tiles with the normal image's contrast, EastWest
            # came out black and the normal tiles' brightness wandered, gains 0.59-1.47)
            spent["image"] += self._topo_passes(
                name, acq, order, nx, ny, sx, sy, topo,
                tiles=tiles, exposures=raw_exposures, metrics=raw_metrics,
                auto_contrast_off=auto_off, tile_xy=_tile_xy,
            )
        eds_out = self._montage_maps(name, grid, order, nx, ny, spent["eds"]) if grid else None
        redo0 = self._partial.get("retaken_first_tile")
        out = {"ok": True, "kind": "montage", **({"retaken_first_tile": redo0} if redo0 else {}),
               **({"re_contrasted_tiles": re_contrasted} if re_contrasted else {}),
               "tiles": [nx, ny], "field_um": [round(fw, 3), round(fh, 3)],
               "step_um": [round(sx, 3), round(sy, 3)],
               "overlap_um": [round(fw - sx, 2), round(fh - sy, 2)], "pixel_um": round(px, 5), "setup": set_,
               "tile_files": [p["files"].get("tiff") for p in shots],
               "seconds_in": {k: round(v, 1) for k, v in spent.items() if k != "eds" or grid}}
        if re_contrasted:
            pts_rc = ", ".join(str(r["point"]) for r in re_contrasted)
            w_rc = (
                f"montage {name}: auto contrast was run mid-montage at tile(s) {pts_rc} of {nx * ny} "
                f"after consecutive clipped tiles (>= {self.EXPOSURE_BAD * 100:.0f} % black or saturated); "
                "brightness/contrast is not constant across the full mosaic"
            )
            out.setdefault("warnings", []).append(w_rc)
            self.results.setdefault("warnings", []).append(w_rc)
        clipped_tiles = [
            j * nx + i + 1
            for (i, j), ex_ in sorted(raw_exposures.items(), key=lambda kv_: (kv_[0][1], kv_[0][0]))
            if max(ex_.values()) >= 0.25
        ]
        if clipped_tiles:
            out["clipped_tiles"] = clipped_tiles
            worst_b = max((ex_["black"] for ex_ in raw_exposures.values()), default=0.0)
            worst_w = max((ex_["saturated"] for ex_ in raw_exposures.values()), default=0.0)
            kind_c = "saturated" if worst_w > worst_b else "black"
            worst_pct = max(worst_b, worst_w) * 100.0
            shown_ct = ", ".join(map(str, clipped_tiles[:10])) + ("..." if len(clipped_tiles) > 10 else "")
            w_cl = (
                f"montage {name}: {len(clipped_tiles)} of {nx * ny} tile(s) ({shown_ct}) "
                f"clipped >= 25 % {kind_c} (up to {worst_pct:.0f} %)"
                + (" while setup.auto_contrast was false" if auto_off else "")
            )
            out.setdefault("warnings", []).append(w_cl)
            self.results.setdefault("warnings", []).append(w_cl)
        if eds_out:
            out["eds"] = {k: v for k, v in eds_out.items() if not k.startswith("_")}
            for wn in eds_out.get("_warnings", []):
                out.setdefault("warnings", []).append(wn)
        if len(tiles) != nx * ny:
            out["warning"] = "some tiles' pixels were not readable: no mosaic (the tiles are saved)"
            return out
        # Use actual acquired tile shape (guards against Pure UI aspect-ratio differences like 3840x2400 vs 2160)
        ref = next(iter(tiles.values()))
        h, w = ref.shape[:2]
        px = fw / w
        # nominal positions (image px, rows down) from the stage positions read back
        nominal = {k: ((v[0] - at[(0, 0)][0]) / px, -(v[1] - at[(0, 0)][1]) / px) for k, v in at.items()}
        t0 = time.monotonic()
        # a measured overlap may differ from the stage's read-back by shift_limit_um(step) and an overlap is judged
        # false only beyond 3 µm (or 3 px) from what the others and the stage give
        st = analysis.stitch(tiles, nominal, (h, w), blend_max_px=_runner_mod().MOSAIC_MAX_PX,
                             max_shift_px=shift_limit_um(max(sx, sy)) / px, tolerance_px=max(3.0, 3.0 / px))
        mosaic = st.pop("mosaic")
        scale = st.pop("mosaic_scale")
        used, pos = st.pop("tiles"), st.pop("pos")
        flat_inv = st.pop("flat_inv", None)
        tile_gains_map = st.pop("tile_gains_map", None)
        clip_range = st.pop("clip_range", None)
        lo, hi = float(min(t.min() for t in tiles.values())), float(max(t.max() for t in tiles.values()))
        m8 = np.clip((mosaic - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8) if hi <= 255 else \
            np.clip((mosaic - lo) / max(hi - lo, 1e-9) * 65535, 0, 65535).astype(np.uint16)
        render.tiff(self.folder / f"{name}.tiff", m8)
        pv = render.preview(m8, 2048)
        render.png(self.folder / f"{name}.png", render.scale_bar(pv, px * scale * m8.shape[1] / pv.shape[1]))
        self._montage_contact_sheet(name, tiles, raw_metrics, at, nx, ny, out)
        files = {"tiff": f"{name}.tiff", "png": f"{name}.png", "json": f"{name}.json"}
        # where the mosaic lies on the stage: its top-left corner from tile (0, 0)'s centre (read back) and the fitted
        # positions; a point on any copy of it is gone to by its fractions (images.py)
        xs, ys = [p_[0] for p_ in pos.values()], [p_[1] for p_ in pos.values()]
        x0, y0 = math.floor(min(xs)), math.floor(min(ys))
        full_wh = [int(math.ceil(max(xs) - x0)) + w, int(math.ceil(max(ys) - y0)) + h]
        a0 = at[(0, 0)]
        tl_um = (a0[0] + (x0 - w / 2) * px, a0[1] - (y0 - h / 2) * px)
        geo = {"top_left_mm": [round(self.home[0] * 1e3 + tl_um[0] / 1000.0, 5),
                               round(self.home[1] * 1e3 + tl_um[1] / 1000.0, 5)],
               "extent_um": [round(full_wh[0] * px, 3), round(full_wh[1] * px, 3)]}
        out["geometry"] = geo
        self._montage_post_outputs(
            name, m, m8, used, pos, order, grid, eds_out, topo, tiles, (h, w), nx, ny, fw, px, scale,
            lo, hi, flat_inv, tile_gains_map, clip_range, full_wh, geo, relief_src, out, files,
        )
        self._montage_zip_tiles(name, shots, topo, out, files)
        side = {"study": name, "montage": {**out, **st, "mosaic_scale": scale, "mosaic_px": list(m8.shape[::-1]),
                                           "mosaic_pixel_um": round(px * scale, 5)}, "tiles": shots}
        store.write_json(self.folder / f"{name}.json", side)
        out.update(files=files,
                   mosaic_px=list(m8.shape[::-1]), mosaic_pixel_um=round(px * scale, 5),
                   stitch={"measured_pairs": st["measured_pairs"], "all_pairs": st["all_pairs"],
                           "rejected_pairs": st["rejected_pairs"], "residual_px": st["residual_px"],
                           "flat_field": st["flat_field"], "tile_gains": st.get("gains"),
                           "seconds": round(time.monotonic() - t0, 1)},
                   points=shots)
        return out

    def _montage_zip_tiles(self, name: str, shots: list, topo: dict | None, out: dict, files: dict) -> None:
        """Pack per-tile files (normal .tiff/.png/.json and EastWest/NorthSouth .tiff) into `<name>_tiles.zip`
        once stitching and 3D relief finish, removing the loose tile files while keeping all top-level outputs."""
        import os
        import zipfile

        seen: set[str] = set()
        candidates: list[str] = []
        for p in shots:
            for v in (p.get("files") or {}).values():
                if isinstance(v, str) and v not in seen:
                    seen.add(v)
                    candidates.append(v)
        for v in (topo or {}).get("_files") or ():
            if isinstance(v, str) and v not in seen:
                seen.add(v)
                candidates.append(v)
        paths = [self.folder / fn for fn in candidates if (self.folder / fn).is_file()]
        if not paths:
            return
        dst = self.folder / f"{name}_tiles.zip"
        tmp = self.folder / f"{name}_tiles.zip.tmp"
        raw_bytes = 0
        try:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                for p in paths:
                    raw_bytes += p.stat().st_size
                    zf.write(p, p.name)
            os.replace(tmp, dst)
            zip_bytes = dst.stat().st_size
            if zip_bytes <= 0:
                raise OSError("empty tiles archive")
        except Exception as e:  # noqa: BLE001 - keep loose tiles intact if archiving fails
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            self.log(f"{name}: tiles zip failed ({type(e).__name__}: {e}); keeping loose tiles")
            return
        for p in paths:
            try:
                p.unlink()
            except OSError:
                pass
        files["tiles_zip"] = dst.name
        out["tiles_archive"] = {
            "file": dst.name,
            "count": len(paths),
            "raw_mb": round(raw_bytes / 1e6, 2),
            "zip_mb": round(zip_bytes / 1e6, 2),
        }

    def _montage_grid_setup(self, s, acq, m, sx, sy, fw) -> dict:
        """A montage's grids (phase 7 step 5): each tile's grid covers its own share of the montage, one step of it
        (aw = step / width; the height likewise, at most the live view's frame, where the spots are set): the grids
        meet between tiles and no point is counted twice."""
        self._eds_ready()
        e = self._eds_settings(s)
        gx, gy = (int(v) for v in m["eds_grid"])
        frame = self._spot_frame(s, acq) or (self.a.viewing_mode().get("size_px") or acq["size_px"])
        aw = sx / fw
        want = sy / fw
        ah = min(want, frame[1] / frame[0])
        kv = self.a.high_tension()["kv"]
        self._eds_view()
        return {"e": e, "kv": kv, "corr": self.eds_corr(kv), "aw": aw, "ah": ah, "want_ah": want,
                "xs": [(-aw / 2 + (i + 0.5) * aw / gx) for i in range(gx)],
                "ys": [(-ah / 2 + (j + 0.5) * ah / gy) for j in range(gy)],
                "cube": {}, "total": None, "points": 0, "first_beam": None, "field_um": [fw]}

    def _montage_maps(self, name, grid, order, nx, ny, seconds) -> dict | None:
        """The montage's element maps: the elements from the sum of every tile's points (or those given), each point
        fitted with them; <name>_maps.npy (element, tile in snake order, row, column), <name>_maps.json, the sum's
        spectrum. Returns the results' eds block, with _values {element: (points,)} for the overlays."""
        from . import eds
        if not grid["cube"] or grid["total"] is None:
            return None
        e, kv, corr = grid["e"], grid["kv"], grid["corr"]
        gx, gy = len(grid["xs"]), len(grid["ys"])
        self._learn_point_time(seconds, grid["points"], e)
        total = dict(grid["total"], kv=grid["total"].get("kv") or kv)
        r_sum = eds.analyse(total, elements=e["elements"], corr=corr)
        names = sorted({fa["element"] for fa in r_sum["families"] if fa["detected"]} | set(e["elements"] or []))
        fitted = self._fit_points(grid["cube"], total, names, corr, r_sum["_bg"])
        n_pts = len(order) * gx * gy
        values = {el: np.zeros(n_pts) for el in names}
        counts = np.zeros(n_pts)
        for (n, i, j), c in grid["cube"].items():
            counts[n * gx * gy + j * gx + i] = float(c.sum())
        for el, got in fitted.items():
            for (n, i, j), v in got.items():
                values[el][n * gx * gy + j * gx + i] = v
        # for the 3D page's units (2026.12.07.6): the kV, the live time a point, each element's family
        quant = {"kv": kv, "live_s": e["live_s"],
                 "families": {el: eds.main_family(el, kv, r_sum["families"]) for el in names}}
        np.save(self.folder / f"{name}_maps.npy", np.stack([values[el].reshape(len(order), gy, gx) for el in names])
                if names else np.zeros((0, len(order), gy, gx)))
        store.write_json(self.folder / f"{name}_maps.json", {
            "study": name, "elements": names, "tiles": [nx, ny], "tile_order": [list(k) for k in order],
            "grid": [gx, gy], "spots_x": grid["xs"], "spots_y": grid["ys"],
            "area": [round(grid["aw"], 4), round(grid["ah"], 4)],
            "maps": {el: [round(float(v), 1) for v in values[el]] for el in names},
            "counts": [int(v) for v in counts], **quant})
        o = self._spectrum_out(f"{name}_sum", total, kv, e,
                               f"{name}: sum of {nx} x {ny} tiles x {gx} x {gy} points, {kv:g} kV",
                               analysis_res=r_sum)
        o.pop("_result")
        fw = grid["field_um"][0]
        out = {"elements": names, "grid": [gx, gy], "points": grid["points"], "live_s": e["live_s"],
               "area": [round(grid["aw"], 4), round(grid["ah"], 4)], "cell_um": round(fw * grid["aw"] / gx, 3),
               "seconds": round(seconds, 1), "beam": grid["first_beam"],
               "sum": {k: v for k, v in o.items() if k != "files"},
               "range_per_point": {el: [round(float(values[el].min()), 1), round(float(values[el].max()), 1)]
                                   for el in names},
               "files": {"maps_npy": f"{name}_maps.npy", "maps_json": f"{name}_maps.json",
                         "sum_msa": o["files"]["msa"], "sum_png": o["files"]["png"],
                         "sum_plot": o["files"].get("plot")},
               "_values": values, "_counts": counts, "_quant": quant}
        from . import overlay
        out["counts_per_point"], cwarn = overlay.low_counts(counts, values)
        out["_warnings"] = [cwarn] if cwarn else []
        if grid["ah"] < grid["want_ah"] - 1e-6:
            out["_warnings"] += [
                f"each tile's grid covers {grid['ah'] / grid['want_ah']:.0%} of the tile's share in height (the spots "
                "stay inside the live view's frame): a band between tile rows has no points; tiles of the live "
                "view's shape (acquire.size_px [1920, 1200]) would cover it all"]
        return out

    def _topo_contrast_anchor(self, order, nx, ny, sx, sy, tiles, exposures,
                              auto_contrast_off: bool, *, tile_xy=None, metrics=None) -> tuple[float, float] | None:
        """Where EastWest/NorthSouth auto-contrast should run for a multi-tile topography montage: None to keep the
        fast path on each pass's starting corner, or an (x_um, y_um) offset near the montage centre when
        setup.auto_contrast is false or either pass-start corner was dark/saturated/off-sample in the normal pass."""
        from . import analysis
        if len(order) <= 1:
            return None
        xy = tile_xy or (lambda ti, tj: montage_offset(ti, tj, nx, ny, sx, sy))

        def _tile_ok(key) -> bool:
            ex = (exposures or {}).get(key)
            if ex and max(ex.values()) >= self.EXPOSURE_BAD:
                return False
            mt = (metrics or {}).get(key)
            if mt is None:
                arr = (tiles or {}).get(key)
                if arr is None:
                    return True
                mt = analysis.tile_metrics(arr)
            return mt.get("snr", 0.0) >= self.NOISE_SNR and mt.get("contrast", 0.0) >= self.FLAT_CONTRAST

        starts = (order[-1], order[0])
        corner_poor = auto_contrast_off or any(not _tile_ok(k) for k in starts)
        if not corner_poor and nx >= 3 and ny >= 3 and tiles:
            ctr_key = min(order, key=lambda ij: math.hypot(*xy(ij[0], ij[1])))
            if ctr_key in tiles and float(np.mean(tiles[ctr_key])) > 1e-6:
                ctr_mean = float(np.mean(tiles[ctr_key]))
                if any(k in tiles and float(np.mean(tiles[k])) < 0.35 * ctr_mean for k in starts):
                    corner_poor = True
        if not corner_poor:
            return None
        by_center = sorted(order, key=lambda ij: math.hypot(*xy(ij[0], ij[1])))
        for ij in by_center:
            if tiles and ij in tiles and _tile_ok(ij):
                return xy(ij[0], ij[1])
        return (0.0, 0.0)

    def _topo_passes(self, name, acq, order, nx, ny, sx, sy, topo, *,
                     tiles=None, exposures=None, metrics=None, auto_contrast_off: bool = False,
                     tile_xy=None) -> float:
        """Each difference mode over all the tiles in alternating snake order (EastWest reversed from where Pass 1
        ended, NorthSouth forward from where EastWest ended): automatic contrast once per pass (on the first tile,
        or anchored near the montage centre when off-sample/dark or setup.auto_contrast is false), then held for
        every tile. Returns the seconds spent imaging."""
        from . import analysis
        xy = tile_xy or (lambda ti, tj: montage_offset(ti, tj, nx, ny, sx, sy))
        anchor = self._topo_contrast_anchor(
            order, nx, ny, sx, sy, tiles, exposures, auto_contrast_off, tile_xy=xy, metrics=metrics,
        )
        t_img, k = 0.0, 0
        pass_orders = (("EastWest", list(reversed(order))), ("NorthSouth", list(order)))
        for det, det_order in pass_orders:
            got = topo[det]
            if anchor is not None:
                self.goto(anchor[0], anchor[1])
                cb = self.cb_for(det, {"setup": {"auto_contrast": True}})
                if cb:
                    topo.setdefault("_contrast", {})[det] = cb
            for n, (i, j) in enumerate(det_order):
                x, y = xy(i, j)
                self.goto(x, y)
                if n == 0 and anchor is None:
                    cb = self.cb_for(det, {"setup": {"auto_contrast": True}})
                    if cb:
                        topo.setdefault("_contrast", {})[det] = cb
                res, dt = self._acquire({**acq, "detector": det})
                t_img += dt
                tn = f"{name}_t{j + 1:02d}_{i + 1:02d}_{det.lower()}"
                try:
                    self.a.save(res, self.folder / f"{tn}.tiff")
                    topo.setdefault("_files", []).append(f"{tn}.tiff")
                except Exception as e:  # noqa: BLE001 - kept in memory for the relief
                    self.log(f"{tn}: TIFF not saved ({type(e).__name__}: {e})")
                if res.get("array") is not None:
                    arr_d = np.asarray(res["array"])
                    # Keep native 2D uint8/uint16 (and pre-shrink 4K/8K topo tiles on capture so large 3D runs
                    # never hold full-res float64 copies of both slope passes before _relief downsamples to <=1024 px)
                    s_cap = topo.get("_shrink")
                    if s_cap is None:
                        s_cap = max(1, int(max(arr_d.shape[:2]) // 1536))
                        if s_cap > 1:
                            topo["_shrink"] = s_cap
                    if s_cap and s_cap > 1:
                        got[(i, j)] = analysis.shrink(arr_d, s_cap).astype(np.float32)
                    elif arr_d.ndim == 2 and arr_d.dtype in (np.uint8, np.uint16):
                        got[(i, j)] = arr_d
                    else:
                        got[(i, j)] = analysis.gray(arr_d).astype(np.float32)
                k += 1
                self.state(point=len(order) + k, points=3 * len(order))
        return t_img

    def _relief(self, name, m8, topo, pos, tile_hw, extent_um, source, layers=None, tiles=None) -> dict:
        """The montage's 3D relief: heights from its brightness, or from the BSD's NorthSouth and EastWest mosaics
        (placed where the tiles were stitched); <name>_relief.png (the mosaic lit by its heights, to look at) and
        <name>_3d.html (to turn in a browser; nothing loaded from the network)."""
        from . import analysis, relief, render
        t0 = time.monotonic()
        h, w = tile_hw
        files, extra = {}, {}
        if source == "topography":
            dets = [d for d in ("NorthSouth", "EastWest") if d in topo]
            if any(len(topo[d]) != len(pos) for d in dets):
                raise RuntimeError("the NorthSouth or EastWest images of some tiles were not readable")
            xs = [p_[0] for p_ in pos.values()]
            ys = [p_[1] for p_ in pos.values()]
            s_cap = int(topo.get("_shrink") or 1)
            f_raw = max(1, math.ceil(max(max(xs) - min(xs) + w, max(ys) - min(ys) + h) / 1024))
            f_rem = max(1, math.ceil(f_raw / s_cap))
            f_eff = s_cap * f_rem
            sp = {k: (v[0] / f_eff, v[1] / f_eff) for k, v in pos.items()}
            # Precompute shrunk normal tile gradients once per tile (shared across EastWest & NorthSouth alignment)
            norm_grads = {}
            if tiles:
                for k, tv in tiles.items():
                    norm_grads[k] = relief._normal_grads(analysis.shrink(tv, f_eff))
            mos = {}
            for det in dets:
                # each tile's own offset and tilt taken out (its contrast, and the detector's view across the
                # field), and aligned back to its matching normal tile so multi-pass stage scatter leaves no seams
                small = {}
                for k, v in topo[det].items():
                    sk = relief.detrend(analysis.shrink(v, f_rem))
                    if k in norm_grads:
                        sk, _ = relief.align_slope(sk, None, det, normal_grads=norm_grads[k])
                    small[k] = sk
                mos[det] = analysis.blend(small, sp, next(iter(small.values())).shape)
                pv_det = render.to_u8(render.preview(mos[det], 1536))
                render.png(self.folder / f"{name}_{det.lower()}.png",
                           render.scale_bar(pv_det, extent_um[0] / pv_det.shape[1]))
                files[f"{det.lower()}_png"] = f"{name}_{det.lower()}.png"
            # the BSD's own check: a difference image that is the normal image over again means a segment pair
            # gives (almost) no signal (2026-12-03, the XL: C and D ~1/200 of A and B, NorthSouth = A + B)
            normal = analysis.shrink(m8, max(1, round(m8.shape[0] / mos[dets[0]].shape[0])))
            use = {}
            for det in dets:
                c = relief.likeness(mos[det], normal)
                extra.setdefault("likeness_to_normal", {})[det] = round(c, 3)
                if c > relief.DEAD_PAIR_LIKENESS:
                    extra.setdefault("warnings", []).append(
                        f"{det} is the normal image over again (likeness {c:.2f}): one pair of the BSD's segments "
                        "gives little or no signal; it is left out of the heights. A detector matter for service "
                        "(check the single segments A-D)")
                else:
                    use[det] = mos[det]
            if not use:
                raise RuntimeError("neither difference image follows the slopes: " + "; ".join(extra["warnings"]))
            z = relief.from_slopes(use.get("NorthSouth"), use.get("EastWest"), n=relief.SHADE_GRID)
            if len(use) == 1:
                extra["one_direction"] = ("heights from the " + next(iter(use)) + " slope only: relief across it is "
                                          "seen, relief along it is smoothed")
        else:
            z = relief.from_brightness(m8, n=relief.SHADE_GRID)
        if source == "topography":
            ex_m = analysis.exposure(m8)
            if ex_m and max(ex_m.values()) >= 0.25:
                kind_m = "saturated" if ex_m["saturated"] >= ex_m["black"] else "black"
                extra.setdefault("warnings", []).append(
                    f"normal mosaic is {ex_m[kind_m] * 100:.0f} % {kind_m}: {name}_relief.png uses it as texture, "
                    f"while {name}_height.png and {name}_3d.html (Height or Clay view) show the unclipped topography slopes"
                )
        np.save(self.folder / f"{name}_heights.npy", z)                  # for phnt overlay (2026.12.05.5)
        files["heights_npy"] = f"{name}_heights.npy"
        render.png(self.folder / f"{name}_height.png", render.scale_bar(relief.height_image(z), extent_um[0] / z.shape[1]))
        tex_1536 = relief._texture_u8(m8, 1536)
        pv = relief.shaded(tex_1536, z, extent_um)
        render.png(self.folder / f"{name}_relief.png", render.scale_bar(pv, extent_um[0] / pv.shape[1]))
        note = None
        if layers:
            note = (("Colours: EDS per point (" + ", ".join(layers["names"]) + "), a grid on each tile: net counts, % "
                     "of each colour range, counts per second, or an approximate weight % (no matrix correction)."
                     if layers.get("points") else
                     "Colours: EDS net counts per point (" + ", ".join(layers["names"]) + "), a grid on each tile, no "
                     "quantification.")
                    + (" " + extra["one_direction"][0].upper() + extra["one_direction"][1:] + "."
                       if extra.get("one_direction") else ""))
        html = relief.page(tex_1536, z, extent_um, f"{name} ({self.folder.name})", source, note=note, layers=layers)
        (self.folder / f"{name}_3d.html").write_text(html, encoding="utf-8")
        files.update(relief_png=f"{name}_relief.png", height_png=f"{name}_height.png", html=f"{name}_3d.html")
        return {"source": source, "files": files, **extra,
                **({"contrast": topo["_contrast"]} if source == "topography" and topo.get("_contrast") else {}),
                "html_mb": round(len(html) / 1e6, 2), "seconds": round(time.monotonic() - t0, 1),
                "note": ("heights from the BSD's difference images, relative (not calibrated)"
                         if source == "topography" else
                         "heights from the brightness: a shaded-relief picture, not a measurement")}

    EXCLUSIVE_RELEASE_S = 10.0

    def _wait_until(self, t_end: float):
        """Waits (checking STOP) until t_end (time.monotonic); a long wait lets go of exclusive access so the UI is usable."""
        long = t_end - time.monotonic() > self.EXCLUSIVE_RELEASE_S and self._exclusive
        if long:
            self.a.exclusive_release()
            self._exclusive = False
        try:
            while time.monotonic() < t_end:
                self.check()
                time.sleep(min(0.25, max(0.0, t_end - time.monotonic())))
        finally:
            if long:
                self.a.exclusive_get(f"phnt: {self.id}")
                self._exclusive = True
        self.check()

    def run_series(self, name: str, s: dict) -> dict:
        from . import analysis
        set_, acq = self._prepare(s)
        sr = s.get("series") or {}
        count, interval = int(sr.get("count", 1)), float(sr.get("interval_s", 0.0))
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        fw, _ = self._field_um(acq)
        px = fw / acq["size_px"][0]
        shots, first = [], None
        self._partial = {"name": name, "kind": "series", "setup": set_, "points": shots, "of": count}
        t0 = time.monotonic()
        for k in range(count):
            if k and interval:
                self._wait_until(t0 + k * interval)
            if k == 0:                       # the first checked; the contrast then holds for the series
                res, dt, redo = self._acquire_checked(acq, s)
                if redo:
                    self._partial["retaken_first"] = redo
            else:
                res, dt = self._acquire(acq)
            sn = f"{name}_{k + 1:03d}"
            arr = res.get("array")
            rec = {"index": k + 1, "t_s": round(time.monotonic() - t0, 2), "seconds": dt}
            if arr is not None:
                g = analysis.gray(arr)
                rec["mean"] = round(float(g.mean()), 3)
                # an image mostly at its top or bottom value: nothing to match (2026-12-04, M10a on stub h: the
                # field charged under the live scan between the images, white from the 7th on, and the white images
                # matched each other: "0 µm drift")
                # the share at the image's own top or bottom value, integer images only (2026.12.22.8, as before
                # 2026.12.22.7: analysis.exposure judges against the full scale, so a 16-bit frame charged white
                # below 65535 passed as unclipped, and it returns None for a float image, which raised here)
                clip = float(max((g >= g.max()).mean(), (g <= g.min()).mean())) \
                    if np.issubdtype(np.asarray(arr).dtype, np.integer) and g.size else 0.0
                if clip > 0.25:
                    rec["clipped"] = round(clip, 3)
                elif first is None:
                    first = g
                    rec["drift_um"] = [0.0, 0.0]
                else:
                    # noisy, soft frames at high magnification: binned and low-passed (K2: phase_corr failed)
                    pc = analysis.drift_shift(first, g)
                    # the image content moved by (dx, dy) px: the sample drifted the other way in the view
                    rec["drift_um"] = [round(-pc["dx"] * px, 4), round(pc["dy"] * px, 4)]
                    rec["match"] = round(pc["strength"], 1)
                    rec["spread_um"] = round(pc["spread_px"] * px, 4)
            rec["files"] = self._save(sn, res, {"setup": set_, "acquire": acq, **rec})
            shots.append(rec)
            self.state(point=k + 1, points=count)
        out = {"ok": True, "kind": "series", **({"retaken_first": self._partial["retaken_first"]}
                                               if self._partial.get("retaken_first") else {}),
               "count": count, "interval_s": interval, "setup": set_, "images": shots,
               "files": {"png": [r["files"].get("png") for r in shots if r["files"].get("png")]}}
        if focus:
            out["focus"] = focus
        measured = [r for r in shots if "drift_um" in r]
        if len(measured) > 1:
            last = measured[-1]
            d = last["drift_um"]
            mins = max(last["t_s"] / 60.0, 1e-9)
            out["drift"] = {"total_um": [d[0], d[1]], "um": round(math.hypot(*d), 4),
                            "um_per_min": round(math.hypot(*d) / mins, 4),
                            **({"to_image": last["index"]} if last is not shots[-1] else {})}
        if len(shots) > 1 and shots[0].get("mean"):
            out["brightness_change"] = round(shots[-1]["mean"] / shots[0]["mean"] - 1, 4)
        clipped = [r["index"] for r in shots if r.get("clipped")]
        if clipped:
            out["clipped_images"] = clipped
            w = (f"series {name}: image(s) {', '.join(map(str, clipped))} of {len(shots)} mostly white or black "
                 f"(the mean {shots[0].get('mean')} -> {shots[-1].get('mean')}): nothing to measure there; a "
                 "brightening field charges under the live scan between the images: a wider field, a lower kV or "
                 "spot, or charge reduction")
            out["warnings"] = out.get("warnings", []) + [w]
            self.results.setdefault("warnings", []).append(w)
        return out

    def run_calibration(self, name: str, s: dict) -> dict:
        from . import analysis
        c = s.get("calibration") or {}
        t = c.get("target")
        if t == "eds_energy":
            return self.run_eds_energy(name, s)
        if t == "light_elements":
            return self.run_light_elements(name, s)
        if t == "navcam_offset":
            return self.run_navcam_offset(name, s)
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        fw, fh = self._field_um(acq)
        px = fw / acq["size_px"][0]

        def shot(tag, x, y):
            if profile.cap(self.prof, "stage_moves") or x != 0.0 or y != 0.0:
                pos = self.goto(x, y)
            else:
                st_ = self.a.stage()
                pos = {"at_um": [0.0, 0.0], "stage_mm": [round(st_["x_m"] * 1e3, 4), round(st_["y_m"] * 1e3, 4)]}
            res, dt = self._acquire(acq)
            files = self._save(f"{name}_{tag}", res, {"setup": set_, "acquire": acq, "point": pos})
            if res.get("array") is None:
                raise RuntimeError("the calibration needs the images' pixels, which were not readable")
            return analysis.gray(res["array"]), pos, files
        out = {"ok": True, "kind": "calibration", "target": t, "setup": set_, "pixel_um_reported": round(px, 6)}
        if focus:
            out["focus"] = focus
        if t == "grid":
            pitch = float(c["pitch_um"])
            g0, p0, f0 = shot("0", 0.0, 0.0)
            gp = analysis.grid_period(g0, pitch / px)
            if not gp["ok"]:
                # what the lines that were found say the pitch is (K3: a 6.5 µm scale given as 5 µm)
                seen = [p_ * px for p_, n_ in zip((gp["period_x_px"], gp["period_y_px"]), gp["lines_found"])
                        if p_ and n_ >= 3]
                looks = f"; the lines found are {', '.join(f'{v:.2f}' for v in seen)} µm apart" if seen else ""
                why = (f"lines midway between them: the grid's pitch looks like {pitch / 2:g} µm"
                       if gp.get("midway", 0) >= 0.5 else
                       f"lines {gp['lines']} of {gp['lines_found']}, periods {gp['period_x_px']}/{gp['period_y_px']} px, "
                       f"expected {pitch / px:.1f}{looks}")
                raise RuntimeError(f"no {pitch} µm grid found in the image ({why}): check the pitch, the field "
                                   "(several grid periods across) and the focus")
            meas = pitch / gp["period_px"]
            out.update(grid={"pitch_um": pitch, **gp},
                       pixel_um_measured=round(meas, 6), pixel_scale_error=round(px / meas - 1, 5),
                       files={"png": [f0.get("png")]})
            if profile.cap(self.prof, "stage_moves"):
                d = 0.25 * fw
                gx, px_, fx = shot("x", d, 0.0)
                gy, py_, fy = shot("y", 0.0, d)
                ax = analysis.phase_corr(g0, gx)
                ay = analysis.phase_corr(g0, gy)
                # what the image saw, in stage axes: the content moved (dx, dy) px, so the stage moved (-dx, +dy) px
                # (stage +y is up in the image); compared with the move the stage read back (its own error is not the
                # image's): scale and the angle between them
                def axis(pc, p):
                    seen = (-pc["dx"] * meas, pc["dy"] * meas)
                    mv = (p["at_um"][0] - p0["at_um"][0], p["at_um"][1] - p0["at_um"][1])
                    ang = math.degrees(math.atan2(mv[0] * seen[1] - mv[1] * seen[0], mv[0] * seen[0] + mv[1] * seen[1]))
                    return {"moved_um": round(math.hypot(*mv), 3), "seen_um": round(math.hypot(*seen), 3),
                            "scale": round(math.hypot(*seen) / max(math.hypot(*mv), 1e-9), 5), "angle_deg": round(ang, 3),
                            "match": round(pc["strength"], 1)}
                out.update(stage_x=axis(ax, px_), stage_y=axis(ay, py_),
                           files={"png": [f0.get("png"), fx.get("png"), fy.get("png")]})
            note = []
            if abs(out["pixel_scale_error"]) > 0.02:
                note.append(f"the reported pixel size is {out['pixel_scale_error'] * 100:+.1f} % off the grid's")
            if abs(gp["angle_deg"]) > 1.0:
                note.append(f"the grid is rotated {gp['angle_deg']:+.2f}° in the image")
            if note:
                out["notes"] = note
        elif t == "stage_repeatability":
            dist = float(c.get("distance_um", 1000.0))
            reps = int(c.get("repeats", 5))
            g0, p0, f0 = shot("home_00", 0.0, 0.0)
            back = []
            for r in range(reps):
                self.goto(dist, 0.0)
                gr, pr, fr = shot(f"home_{r + 1:02d}", 0.0, 0.0)
                pc = analysis.phase_corr(g0, gr)
                back.append({"repeat": r + 1, "offset_um": [round(-pc["dx"] * px, 4), round(pc["dy"] * px, 4)],
                             "read_back_um": pr["at_um"], "match": round(pc["strength"], 1)})
                self.state(point=r + 1, points=reps)
            errs = [math.hypot(*b["offset_um"]) for b in back]
            out.update(distance_um=dist, repeats=reps, returns=back,
                       max_um=round(max(errs), 4), rms_um=round(math.sqrt(sum(e * e for e in errs) / len(errs)), 4),
                       pixel_um=round(px, 5))
        else:
            raise RuntimeError(f"calibration target {t} is not run yet")
        try:
            cal = store.read("calibration.json")
            cal[t] = {**{k: v for k, v in out.items() if k not in ("files", "returns", "setup")},
                      "request": self.id, "time": time.time()}
            store.write_json(store.path("calibration.json"), cal)
        except Exception as e:  # noqa: BLE001
            self.log(f"calibration.json: {e}")
        return out

    def run_particles(self, name: str, s: dict) -> dict:
        from . import analysis, render
        set_, acq = self._prepare(s)
        f = s.get("focus") if "focus" in s else None
        focus = self.focus(f, s) if f else None
        p = s.get("particles") or {}
        res, dt, _ = self._acquire_checked(acq, s)
        mt = analysis.tile_metrics(res["array"]) if res.get("array") is not None else None
        files = self._save(name, res, {"setup": set_, "acquire": acq, "seconds": dt}, metrics=mt)
        if res.get("array") is None:
            raise RuntimeError("the particle analysis needs the image's pixels, which were not readable")
        snr = float((mt or {}).get("snr", 99.0))
        if snr < self.NOISE_SNR:
            # 2026-12-09 at the XL: the stage in an empty socket, an image of pure noise (snr 5.7), and 100
            # 'particles' counted in it with 8 spectra of nothing
            raise RuntimeError("no particles counted: " + self.noise_hint(round(snr, 1)) + "; or nothing under the "
                               "beam here (an empty socket, off the stub): the image is saved")
        meta = res.get("meta") or {}
        px = (meta.get("pixel_m") or [None])[0]
        px_um = px * 1e6 if px else self._field_um(acq)[0] / acq["size_px"][0]
        r = analysis.particles(res["array"], px_um, p.get("threshold", "auto"), float(p.get("min_diameter_um", 1.0)),
                               bool(p.get("exclude_edge", True)), int(p.get("max_particles", 200)),
                               split=bool(p.get("split", True)))
        lab = r.pop("labels")
        eds_summary = None
        if s.get("eds") is not None and r["particles"]:
            eds_summary = self.particles_eds(name, s, r["particles"], px_um * acq["size_px"][0], acq)
        st = self.a.stage()
        for q in r["particles"]:            # the stage position of each particle (image y down = stage -y)
            q["stage_mm"] = [round(st["x_m"] * 1e3 + q["dx_um"] / 1000, 5), round(st["y_m"] * 1e3 - q["dy_um"] / 1000, 5)]
            q["offset_um"] = [round((st["x_m"] - self.home[0]) * 1e6 + q["dx_um"], 3),
                              round((st["y_m"] - self.home[1]) * 1e6 - q["dy_um"], 3)] if self.home else None
        cols = ("n", "diameter_um", "major_um", "minor_um", "aspect", "angle_deg", "area_um2", "x_px", "y_px",
                "stage_x_mm", "stage_y_mm") + (("elements",) if eds_summary else ())
        lines = [",".join(cols)]
        for n, q in enumerate(r["particles"], 1):
            row = [n, q["diameter_um"], q["major_um"], q["minor_um"], q["aspect"], q["angle_deg"], q["area_um2"],
                   q["x_px"], q["y_px"], q["stage_mm"][0], q["stage_mm"][1]]
            if eds_summary:
                row.append(" ".join((q.get("eds") or {}).get("elements") or []))
            lines.append(",".join(str(v) for v in row))
        (self.folder / f"{name}_particles.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        over = analysis.outline(res["array"], lab, {q["label"] for q in r["particles"]})
        render.png(self.folder / f"{name}_outlines.png", render.preview(over, 1024))
        for q in r["particles"]:
            q.pop("label", None)
        store.write_json(self.folder / f"{name}_particles.json", {"study": name, "pixel_um": px_um, **r})
        out = {"ok": True, "kind": "particles", "setup": set_, "seconds": dt, "pixel_um": round(px_um, 5),
               "stats": r["stats"], "threshold": r["threshold"], "dropped": {"edge": r["edge_dropped"],
                                                                              "small": r["small_dropped"],
                                                                              "over_max": r["more_than_max"]},
               "largest": r["particles"][:10],
               "files": {**files, "csv": f"{name}_particles.csv", "outlines": f"{name}_outlines.png",
                         "particles": f"{name}_particles.json"}}
        if eds_summary:
            out["eds"] = eds_summary
        if focus:
            out["focus"] = focus
        return out

