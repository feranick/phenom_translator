"""ui_map.py — Phenom User Interface 1.10.6-rel (Qt 5 Quick) UIA control map and pure-Python state parser.

No Windows or COM imports live here: every function operates on plain dicts representing UIA nodes so the entire
state machine, databar parser, preset resolver, and button matcher are unit-tested on macOS/Linux directly against
real UIA snapshots captured on BRKRSPC-SEM2 (2026-12-20 and 2026-12-21; see planning.md).

Empirical findings encoded here (BRKRSPC-SEM2, PhenomUserInterface 1.10.6-rel):
  - Four unambiguous states:
      LiveSem            AcquireButton + SemFocusButton + Databar
      Busy               TimedProgressIndicator ("Acquiring image"), PhenomBusyIndicator ("Performing Auto Focus"),
                         or "Moving to SEM" / "Moving to NavCam" / "Preparing for imaging"
      LiveNavCam         MoveToSemButton / NavCamFocusButton + Databar
      StandbyOrUnloaded  EjectButton + SettingsButton only, no Databar (Start, Standby, and Loadpos share the
                         exact same 52-element UIA tree; phnt reports can_image=False and never clicks EjectButton)
  - Stable Qt AutomationIds inside Pane.OperationalSettings:
      highTensionButton(-5300) / (-10000)                  5 kV (5.3 kV actual) / 10 kV
      spotSizeButton(Image) / (Point)                      Image (3.3) / Point (4.3)
      detectorModeButton(All) / (Topo)                     BSD Full / BSD Topo (45 deg)
      averagingButton(Live|Medium|High|Best)               Acquisition averaging (1 / 4 / 16 / 32 integrations)
      acquireSizeButton(960x540 .. 7680x4320)              Acquisition scan size (uses '×' U+00D7 in AutomationId)
  - Databar Edit pairs (value Edit followed immediately by unit Edit, ancestry ending in Pane.Databar):
      Mag ('830', ' ×'), FW ('844', ' µm' or ' mm'), WD ('7.129', ' mm'), sample label ('Ni-post-flash', '')
  - Class names carry `_QMLTYPE_<n>` (or `_QMLTYPE_<n>_QML_<m>`) suffixes that may change across Qt builds:
    always match on `strip_qml(class_name)`.
"""
from __future__ import annotations

import re

# ---- Pure 1.10.6-rel preset tables ----------------------------------------------------------------------------------
KV_PRESETS = (
    (5.3, "highTensionButton(-5300)", "5 kV"),
    (10.0, "highTensionButton(-10000)", "10 kV"),
)

SPOT_PRESETS = (
    ("Image", 3.3, "spotSizeButton(Image)"),
    ("Point", 4.3, "spotSizeButton(Point)"),
)

DETECTOR_PRESETS = {
    "All": "detectorModeButton(All)",
    "Topo": "detectorModeButton(Topo)",
}

ACQUIRE_AVERAGING = (
    ("Live", 1, "averagingButton(Live)"),
    ("Medium", 4, "averagingButton(Medium)"),
    ("High", 16, "averagingButton(High)"),
    ("Best", 32, "averagingButton(Best)"),
)

ACQUIRE_SIZES = (
    (960, 540),
    (1920, 1080),
    (3840, 2160),
    (7680, 4320),
)

_QML_SUFFIX = re.compile(r"_QMLTYPE_\d+(?:_QML_\d+)?$")
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_SIZE_ID_RE = re.compile(r"^acquireSizeButton\((\d+)[xX\u00d7](\d+)\)$")
_HT_ID_RE = re.compile(r"^highTensionButton\((-?\d+(?:\.\d+)?)\)$")
_TIME_EST_RE = re.compile(r"Time\s+estimate\s*:\s*(\d+):(\d{2})", re.I)


def strip_qml(class_name: str | None) -> str:
    if not class_name:
        return ""
    return _QML_SUFFIX.sub("", str(class_name).strip())


def norm_space(s: str | None) -> str:
    if not s:
        return ""
    return re.sub(r"[\s\u00a0\u202f]+", " ", str(s)).strip()


def _node_id(n: dict) -> str:
    return str(n.get("id") or n.get("automation_id") or "")


def _node_class_base(n: dict) -> str:
    return strip_qml(n.get("class_base") or n.get("class") or "")


def _node_type(n: dict) -> str:
    return str(n.get("type") or "").replace("ControlType.", "")


def _node_toggle(n: dict) -> str | None:
    t = n.get("toggle")
    if t is None:
        return None
    low = str(t).strip().lower()
    if low == "on":
        return "On"
    if low == "off":
        return "Off"
    return str(t)


def _node_ancestry(n: dict) -> str:
    return str(n.get("ancestry") or "")


def _in_databar(n: dict) -> bool:
    if n.get("in_databar") is True:
        return True
    return "Databar" in _node_ancestry(n)


def _in_op_settings(n: dict) -> bool:
    return "OperationalSettings" in _node_ancestry(n)


# ---- Preset matching helpers ----------------------------------------------------------------------------------------
def resolve_kv_preset(kv_val: float) -> tuple[float, str]:
    """Nearest Pure high-tension preset `(nominal_kv, automation_id)`."""
    v = abs(float(kv_val))
    best = min(KV_PRESETS, key=lambda row: abs(row[0] - v))
    return best[0], best[1]


def resolve_spot_preset(spot_val: float | str) -> tuple[str, float, str]:
    """Pure spot preset `(name, numeric_value, automation_id)` from name or numeric value."""
    if isinstance(spot_val, str):
        low = spot_val.strip().lower()
        for name, num, aid in SPOT_PRESETS:
            if name.lower() == low:
                return name, num, aid
        try:
            spot_val = float(spot_val)
        except ValueError as e:
            raise ValueError(f"unsupported Pure spot preset {spot_val!r}: use Image or Point") from e
    v = float(spot_val)
    return min(SPOT_PRESETS, key=lambda row: abs(row[1] - v))


def resolve_detector_preset(detector: str) -> tuple[str, str]:
    """Pure BSD detector preset `(canonical_name, automation_id)`."""
    low = str(detector or "All").strip().lower()
    if low in ("all", "bsd", "bsd full", "bsd-all"):
        return "All", DETECTOR_PRESETS["All"]
    if low in ("topo", "bsd topo", "bsd-topo", "bsd 45°", "bsd 45"):
        return "Topo", DETECTOR_PRESETS["Topo"]
    raise ValueError(f"unsupported Pure detector {detector!r}: use All or Topo")


def resolve_averaging_preset(frames: int | str) -> tuple[str, int, str]:
    """Nearest Pure acquisition averaging preset `(name, integrations, automation_id)`."""
    if isinstance(frames, str):
        low = frames.strip().lower()
        for name, n, aid in ACQUIRE_AVERAGING:
            if name.lower() == low:
                return name, n, aid
        frames = int(float(frames))
    f = max(1, int(frames))
    return min(ACQUIRE_AVERAGING, key=lambda row: abs(row[1] - f))


def resolve_acquire_size(size_px) -> tuple[tuple[int, int], str]:
    """Nearest Pure acquisition scan size `((w, h), automation_id)`."""
    if isinstance(size_px, (list, tuple)) and len(size_px) == 2:
        w, h = int(size_px[0]), int(size_px[1])
    else:
        w = h = int(size_px)
    area = max(1, w * h)
    best = min(ACQUIRE_SIZES, key=lambda sz: (abs(sz[0] - w), abs(sz[0] * sz[1] - area)))
    return best, f"acquireSizeButton({best[0]}\u00d7{best[1]})"


def _parse_number(text: str | None) -> float | None:
    if not text:
        return None
    m = _NUM_RE.search(str(text))
    return float(m.group(0)) if m else None


def _unit_to_m(val: float, unit_text: str | None) -> float | None:
    u = norm_space(unit_text).lower()
    if "mm" in u:
        return val * 1e-3
    if "um" in u or "\u00b5m" in u or "\u03bcm" in u:
        return val * 1e-6
    if "nm" in u:
        return val * 1e-9
    return None


# ---- Node queries ---------------------------------------------------------------------------------------------------
def find_button(nodes: list[dict], class_prefix: str, *, visible_only: bool = False) -> dict | None:
    for n in nodes:
        if _node_type(n) != "Button":
            continue
        if visible_only and n.get("offscreen"):
            continue
        if _node_class_base(n) == class_prefix:
            return n
    return None


def find_cancel_button(nodes: list[dict]) -> dict | None:
    """Find a visible Cancel/Abort/Stop button (e.g. inside TimedProgressIndicator or PhenomBusyIndicator)."""
    for n in nodes:
        if _node_type(n) != "Button" or n.get("offscreen"):
            continue
        name = norm_space(n.get("name")).lower()
        cls = _node_class_base(n).lower()
        if name in ("cancel", "stop", "abort") or any(k in cls for k in ("cancel", "abort")):
            return n
    return None


def find_preset(nodes: list[dict], automation_id: str) -> dict | None:
    """Find an OperationalSettings preset control by exact AutomationId (accepts x or × for acquireSizeButton)."""
    want = automation_id
    alt = want.replace("\u00d7", "x") if "\u00d7" in want else want.replace("x", "\u00d7")
    for n in nodes:
        nid = _node_id(n)
        if nid == want or nid == alt:
            return n
    return None


def find_databar_edits(nodes: list[dict]) -> dict[str, dict]:
    """Identify the databar value Edit nodes: `mag`, `fw`, `wd`, `label` (with paired unit text).

    In Phenom UI 1.10.6-rel, Databar Edits come in (value, unit) pairs:
      [0] '830', [1] ' ×', [2] '844', [3] ' µm', [4] '7.129', [5] ' mm', [6] 'Ni-post-flash', [7] ''
    """
    edits = [n for n in nodes if _node_type(n) == "Edit" and (_in_databar(n) or not _node_ancestry(n))]
    if not edits:
        edits = [n for n in nodes if _node_type(n) == "Edit"]
    out: dict[str, dict] = {}
    i = 0
    while i < len(edits):
        cur = edits[i]
        nxt = edits[i + 1] if i + 1 < len(edits) else None
        val_s = norm_space(cur.get("value"))
        unit_s = norm_space(nxt.get("value")) if nxt is not None else ""
        if unit_s in ("\u00d7", "x", "X"):
            out["mag"] = {"node": cur, "index": i, "value": val_s, "unit": unit_s}
            i += 2
            continue
        if unit_s.lower() in ("um", "\u00b5m", "\u03bcm", "mm", "nm"):
            if "fw" not in out:
                out["fw"] = {"node": cur, "index": i, "value": val_s, "unit": unit_s}
            elif "wd" not in out and unit_s.lower() == "mm":
                out["wd"] = {"node": cur, "index": i, "value": val_s, "unit": unit_s}
            i += 2
            continue
        if "fw" in out and "wd" in out and "label" not in out and val_s:
            out["label"] = {"node": cur, "index": i, "value": val_s, "unit": ""}
            i += 2 if (nxt is not None and unit_s == "") else 1
            continue
        i += 1
    return out


# ---- Parsers --------------------------------------------------------------------------------------------------------
def parse_databar(nodes: list[dict]) -> dict:
    """Extract live databar measurements: mag, hfw_m, wd_m, kv, spot_preset, detector, pressure_pa, label."""
    out: dict = {}
    ed = find_databar_edits(nodes)
    if "mag" in ed:
        v = _parse_number(ed["mag"]["value"])
        if v is not None:
            out["mag"] = v
    if "fw" in ed:
        v = _parse_number(ed["fw"]["value"])
        if v is not None:
            hfw_m = _unit_to_m(v, ed["fw"]["unit"])
            if hfw_m is not None:
                out["hfw_m"] = hfw_m
            out["fw_unit"] = ed["fw"]["unit"]
    if "wd" in ed:
        v = _parse_number(ed["wd"]["value"])
        if v is not None:
            wd_m = _unit_to_m(v, ed["wd"]["unit"])
            if wd_m is not None:
                out["wd_m"] = wd_m
    if "label" in ed:
        out["label"] = ed["label"]["value"]

    # Parse Databar Text label -> value pairs (e.g. ['HV', '10 kV', 'Int.', 'Point', 'Det.', 'BSD Full', 'Vac.', '1.0 Pa'])
    texts = [norm_space(n.get("name")) for n in nodes
             if _node_type(n) == "Text" and norm_space(n.get("name")) and (_in_databar(n) or not _node_ancestry(n))]
    for idx, t in enumerate(texts[:-1]):
        nxt = texts[idx + 1]
        if t == "HV":
            v = _parse_number(nxt)
            if v is not None:
                out["kv_display"] = v
                # 5 kV display corresponds to the Pure's -5300 V (5.3 kV) high tension preset
                out["kv"] = 5.3 if abs(v - 5.0) < 0.4 else v
        elif t == "Int.":
            out["spot_preset"] = nxt
            for name, num, _ in SPOT_PRESETS:
                if name.lower() == nxt.lower():
                    out["spot"] = num
                    break
        elif t == "Det.":
            out["detector_text"] = nxt
            low = nxt.lower()
            if "full" in low or "all" in low:
                out["detector"] = "All"
            elif "topo" in low or "45" in low:
                out["detector"] = "Topo"
            elif "sed" in low:
                out["detector"] = "Sed"
            elif "mix" in low:
                out["detector"] = "Mix"
            else:
                out["detector"] = nxt
        elif t == "Vac.":
            v = _parse_number(nxt)
            if v is not None:
                out["pressure_pa"] = v
    return out


def parse_presets(nodes: list[dict]) -> dict:
    """Extract OperationalSettings preset states, drawer visibility, and acquisition time estimate."""
    out: dict = {
        "present": False,
        "drawer_open": False,
        "kv": None,
        "spot_preset": None,
        "spot": None,
        "detector": None,
        "averaging": None,
        "averaging_frames": None,
        "acquire_size_px": None,
        "time_estimate_s": None,
        "kv_choices": [],
        "spot_choices": [],
        "detector_choices": [],
        "averaging_choices": [],
        "acquire_size_choices": [],
    }
    for n in nodes:
        nid = _node_id(n)
        ntype = _node_type(n)
        tog = _node_toggle(n)
        off = bool(n.get("offscreen"))
        if nid.startswith(("highTensionButton(", "spotSizeButton(", "detectorModeButton(",
                           "averagingButton(", "acquireSizeButton(")):
            out["present"] = True
            if not off:
                out["drawer_open"] = True

        m_ht = _HT_ID_RE.match(nid)
        if m_ht:
            volts = abs(float(m_ht.group(1)))
            kv_v = round(volts / 1000.0, 3)
            out["kv_choices"].append(kv_v)
            if tog == "On":
                out["kv"] = kv_v
            continue
        if nid.startswith("spotSizeButton(") and nid.endswith(")"):
            name = nid[len("spotSizeButton("):-1]
            out["spot_choices"].append(name)
            if tog == "On":
                out["spot_preset"] = name
                for nm, num, _ in SPOT_PRESETS:
                    if nm.lower() == name.lower():
                        out["spot"] = num
            continue
        if nid.startswith("detectorModeButton(") and nid.endswith(")"):
            name = nid[len("detectorModeButton("):-1]
            if name in DETECTOR_PRESETS:
                out["detector_choices"].append(name)
                if tog == "On":
                    out["detector"] = name
            continue
        if nid.startswith("averagingButton(") and nid.endswith(")"):
            name = nid[len("averagingButton("):-1]
            out["averaging_choices"].append(name)
            if tog == "On":
                out["averaging"] = name
                for nm, fr, _ in ACQUIRE_AVERAGING:
                    if nm.lower() == name.lower():
                        out["averaging_frames"] = fr
            continue
        m_sz = _SIZE_ID_RE.match(nid)
        if m_sz:
            sz = [int(m_sz.group(1)), int(m_sz.group(2))]
            out["acquire_size_choices"].append(sz)
            if tog == "On":
                out["acquire_size_px"] = sz
            continue
        if ntype == "Text" and (_in_op_settings(n) or "time estimate" in norm_space(n.get("name")).lower()):
            m_t = _TIME_EST_RE.search(norm_space(n.get("name")))
            if m_t:
                out["time_estimate_s"] = int(m_t.group(1)) * 60 + int(m_t.group(2))
    return out


def parse_sliders(nodes: list[dict]) -> dict:
    """Extract live slider values (focus, contrast, brightness, rotation) when exposed."""
    sliders = [n for n in nodes if _node_type(n) == "Slider" and isinstance(n.get("range"), dict)]
    vals = [s["range"].get("value") for s in sliders]
    out: dict = {"values": vals}
    # Measured on BRKRSPC-SEM2 (2026-12-21 W5c/W5d):
    #   [0] AdvancedSlider (coarse focus), [1] PrecisionSlider (fine focus),
    #   [2] PrecisionSlider (contrast), [3] PrecisionSlider (brightness), [4] PrecisionSlider (rotation)
    if len(vals) >= 4:
        out["contrast"] = vals[2]
        out["brightness"] = vals[3]
    return out


def classify_state(nodes: list[dict]) -> dict:
    """Classify PhenomUserInterface into one of the 4 verified states: LiveSem, Busy, LiveNavCam, StandbyOrUnloaded."""
    vis_texts = [norm_space(n.get("name")) for n in nodes
                 if _node_type(n) == "Text" and not n.get("offscreen") and norm_space(n.get("name"))]
    vis_classes = {_node_class_base(n) for n in nodes if not n.get("offscreen")}
    all_btn_classes = {_node_class_base(n) for n in nodes if _node_type(n) == "Button"}
    vis_btn_classes = {_node_class_base(n) for n in nodes if _node_type(n) == "Button" and not n.get("offscreen")}
    has_databar = any(_in_databar(n) and _node_type(n) == "Edit" for n in nodes)
    cancel_btn = find_cancel_button(nodes)
    joined_texts = " | ".join(vis_texts)

    # 1. Busy / transitioning overlays (highest priority)
    if "TimedProgressIndicator" in vis_classes or "Acquiring image" in joined_texts:
        cd = next((t for t in vis_texts if re.fullmatch(r"\d+:\d{2}", t)), None)
        return {
            "instrument_mode": "Operational",
            "operational_mode": "AcquireSemImage",
            "sem_mode": "Imaging",
            "busy": "acquiring",
            "countdown": cd,
            "has_cancel": cancel_btn is not None,
        }
    if "PhenomBusyIndicator" in vis_classes or "Performing Auto Focus" in joined_texts:
        return {
            "instrument_mode": "Operational",
            "operational_mode": "LiveSem",
            "sem_mode": "Imaging",
            "busy": "autofocus",
            "countdown": None,
            "has_cancel": cancel_btn is not None,
        }
    if "Moving to SEM" in joined_texts or "Preparing for imaging" in joined_texts:
        return {
            "instrument_mode": "Operational",
            "operational_mode": "SelectingSem",
            "sem_mode": "Blank",
            "busy": "moving_to_sem",
            "countdown": None,
            "has_cancel": cancel_btn is not None,
        }
    if "Moving to NavCam" in joined_texts:
        return {
            "instrument_mode": "Operational",
            "operational_mode": "SelectingNavCam",
            "sem_mode": "Blank",
            "busy": "moving_to_navcam",
            "countdown": None,
            "has_cancel": cancel_btn is not None,
        }

    # 2. NavCam live view (AcquireButton exists in BOTH NavCam and SEM; check NavCam/SEM-specific buttons!)
    # Check both visible and all button classes: if another window covers the left toolbar (x=0), Qt5 reports
    # IsOffscreen=True even though LiveToolbar belongs exclusively to the active NavCam or SEM view.
    nav_btns = {"MoveToSemButton", "NavCamFocusButton", "NavCamContrastBrightnessButton"}
    sem_btns = {"SemFocusButton", "SemContrastBrightnessButton", "SemMagnifyButton", "SemEjectButton"}
    if nav_btns & vis_btn_classes or (nav_btns & all_btn_classes and not (sem_btns & vis_btn_classes)):
        return {
            "instrument_mode": "Operational",
            "operational_mode": "LiveNavCam",
            "sem_mode": "Blank",
            "busy": None,
            "countdown": None,
            "has_cancel": False,
        }

    # 3. SEM live view (LiveToolbar buttons, or SEM-only Databar HV/Vac. labels when LiveToolbar is hidden/occluded)
    databar_labels = {norm_space(n.get("name")) for n in nodes if _node_type(n) == "Text" and _in_databar(n)}
    if (sem_btns & vis_btn_classes) or (sem_btns & all_btn_classes) or (has_databar and ({"HV", "Vac."} & databar_labels)):
        return {
            "instrument_mode": "Operational",
            "operational_mode": "LiveSem",
            "sem_mode": "Imaging",
            "busy": None,
            "countdown": None,
            "has_cancel": False,
        }

    # 4. Standby / Loadpos / Start (all share identical 52-node tree: EjectButton + SettingsButton, no Databar)
    if not has_databar and "EjectButton" in all_btn_classes and "SettingsButton" in all_btn_classes:
        return {
            "instrument_mode": "StandbyOrUnloaded",
            "operational_mode": "Unavailable",
            "sem_mode": "Off",
            "busy": None,
            "countdown": None,
            "has_cancel": False,
        }

    return {
        "instrument_mode": "Unknown",
        "operational_mode": "Unavailable",
        "sem_mode": "Unknown",
        "busy": None,
        "countdown": None,
        "has_cancel": cancel_btn is not None,
    }


def parse_snapshot(nodes: list[dict]) -> dict:
    """Turn a full UIA node snapshot of PhenomUserInterface into a structured status dict."""
    state = classify_state(nodes)
    databar = parse_databar(nodes)
    presets = parse_presets(nodes)
    sliders = parse_sliders(nodes)
    # Prefer live databar values when under SEM, falling back to OperationalSettings presets
    kv = databar.get("kv") if databar.get("kv") is not None else presets.get("kv")
    spot = databar.get("spot") if databar.get("spot") is not None else presets.get("spot")
    spot_preset = databar.get("spot_preset") or presets.get("spot_preset")
    detector = databar.get("detector") or presets.get("detector") or "All"
    return {
        **state,
        "kv": kv,
        "spot": spot,
        "spot_preset": spot_preset,
        "detector": detector,
        "detector_text": databar.get("detector_text"),
        "hfw_m": databar.get("hfw_m"),
        "mag": databar.get("mag"),
        "wd_m": databar.get("wd_m"),
        "pressure_pa": databar.get("pressure_pa"),
        "label": databar.get("label"),
        "averaging": presets.get("averaging"),
        "averaging_frames": presets.get("averaging_frames"),
        "acquire_size_px": presets.get("acquire_size_px"),
        "time_estimate_s": presets.get("time_estimate_s"),
        "drawer_open": presets.get("drawer_open", False),
        "presets": presets,
        "sliders": sliders,
        "node_count": len(nodes),
    }
