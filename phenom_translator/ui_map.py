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

import math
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
    "NorthSouth": "topo_dial:0",
    "EastWest": "topo_dial:270",
}

# Measured live on Phenom Pure (BRKRSPC-SEM2, 2026-12-21, rotation=0):
#   BSD 0°   lights crystal tops    (+dz/dv -> NorthSouth, matches relief.SIGN_NS = +1.0)
#   BSD 45°  lights crystal top-left (classic NW relief lighting)
#   BSD 90°  lights crystal lefts   (+dz/du -> -EastWest)
#   BSD 270° lights crystal rights  (-dz/du -> EastWest,   matches relief.SIGN_EW = -1.0)
TOPO_DETECTOR_ANGLES = {
    "NorthSouth": 0.0,
    "EastWest": 270.0,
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

# Stage U2 keyboard-step move constants (Phenom UI 1.10.6-rel shortcuts: Arrow = 50% field, Ctrl+Arrow = 10% field)
# Phenom UI scales Up/Down steps with the live viewport height/width ratio (matching acquireSizeButton W×H:
# 0.5625 for 16:9 e.g. 3840×2160, 0.625 for 16:10 e.g. 3840×2400 — verified live on BRKRSPC-SEM2 2026-12-21).
DEFAULT_Y_ASPECT = 0.5625         # fallback when viewport acquire_size_px is unavailable
DEFAULT_Y_SIGN = 1                # +1: VK_UP moves stage +y (verified live on BRKRSPC-SEM2 2026-12-21)
DEFAULT_STEP_SETTLE_S = 0.45      # mechanical stage settle wait between arrow presses
DEFAULT_STAGE_ANGLE_DEG = 1.5     # measured stage-to-image x-axis angle on BRKRSPC-SEM2 (2026-12-20)

_QML_SUFFIX = re.compile(r"_QMLTYPE_\d+(?:_QML_\d+)?$")
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_SIZE_ID_RE = re.compile(r"^acquireSizeButton\((\d+)[xX\u00d7](\d+)\)$")
_HT_ID_RE = re.compile(r"^highTensionButton\((-?\d+(?:\.\d+)?)\)$")
_TIME_EST_RE = re.compile(r"Time\s+estimate\s*:\s*(\d+):(\d{2})", re.I)
_BSD_ANGLE_RE = re.compile(r"bsd\s*(-?\d+(?:\.\d+)?)\s*(?:\u00b0|deg)?\b", re.I)


SEM_TOOLBAR = ("SemFocusButton", "SemEjectButton", "SemMagnifyButton", "SemContrastBrightnessButton")
NAVCAM_TOOLBAR = ("MoveToSemButton", "NavCamFocusButton", "NavCamContrastBrightnessButton", "EjectButton")


def sem_toolbar(classes) -> bool:
    """The LiveToolbar's button classes (QML suffix stripped) are SEM live's: a SEM-only button there and none of
    NavCam's (Phenom UI 1.10.6, BRKRSPC-SEM2 watch 2026-12-20: SEM SemEject/Settings/Acquire/SemMagnify/
    SemContrastBrightness/SemFocus; NavCam Eject/MoveToSem/Settings/Acquire/NavCamContrastBrightness/NavCamFocus)."""
    cs = set(classes or ())
    return bool(cs & set(SEM_TOOLBAR)) and not (cs & set(NAVCAM_TOOLBAR))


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
    """Pure BSD detector preset `(canonical_name, automation_id_or_dial_spec)`."""
    low = str(detector or "All").strip().lower()
    if low in ("all", "bsd", "bsd full", "bsd-all"):
        return "All", DETECTOR_PRESETS["All"]
    if low in ("topo", "bsd topo", "bsd-topo", "bsd 45°", "bsd 45"):
        return "Topo", DETECTOR_PRESETS["Topo"]
    if low in ("eastwest", "east-west", "ew", "bsd 270°", "bsd 270"):
        return "EastWest", DETECTOR_PRESETS["EastWest"]
    if low in ("northsouth", "north-south", "ns", "bsd 0°", "bsd 0"):
        return "NorthSouth", DETECTOR_PRESETS["NorthSouth"]
    raise ValueError(f"unsupported Pure detector {detector!r}: use All, Topo, EastWest, or NorthSouth")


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


def resolve_acquire_size(size_px, choices=None) -> tuple[tuple[int, int], str]:
    """Nearest Pure acquisition scan size `((w, h), automation_id)` (prefers live `choices` when supplied)."""
    if isinstance(size_px, (list, tuple)) and len(size_px) == 2:
        w, h = int(size_px[0]), int(size_px[1])
    else:
        w = h = int(size_px)
    pool = [tuple(int(v) for v in sz) for sz in (choices or ()) if len(sz) == 2] or list(ACQUIRE_SIZES)
    area = max(1, w * h)
    best = min(pool, key=lambda sz: (abs(sz[0] - w), abs(sz[0] * sz[1] - area)))
    return best, f"acquireSizeButton({best[0]}\u00d7{best[1]})"


def viewport_y_aspect(state: dict | None, default: float = DEFAULT_Y_ASPECT) -> float:
    """Live viewport height/width ratio from Phenom UI's `acquire_size_px` or `acquire_size_choices`.

    Phenom User Interface scales BOTH its `acquireSizeButton(W×H)` presets (e.g. 3840×2160 on 16:9,
    3840×2400 on 16:10) and its Up/Down arrow stage steps (`0.50 * FW * H / W`) to the live viewport aspect.
    """
    st = state or {}
    sz = st.get("acquire_size_px")
    if not (isinstance(sz, (list, tuple)) and len(sz) == 2 and sz[0] and sz[1]):
        choices = (st.get("presets") or {}).get("acquire_size_choices") or []
        sz = choices[0] if choices and isinstance(choices[0], (list, tuple)) and len(choices[0]) == 2 else None
    if isinstance(sz, (list, tuple)) and len(sz) == 2 and float(sz[0]) > 0 and float(sz[1]) > 0:
        return float(sz[1]) / float(sz[0])
    return float(default)


# ---- Stage U2 keyboard-step move planner (Arrow = 50%, Ctrl+Arrow = 10%) --------------------------------------------
def step_delta_m(direction: str, ctrl: bool, hfw_m: float, *,
                 y_aspect: float = DEFAULT_Y_ASPECT, y_sign: int = DEFAULT_Y_SIGN) -> tuple[float, float]:
    """Stage `(dx_m, dy_m)` for a single Phenom UI arrow press (`Arrow` = 50%, `Ctrl+Arrow` = 10%)."""
    frac = 0.10 if ctrl else 0.50
    fw = float(hfw_m)
    ys = 1 if int(y_sign) >= 0 else -1
    if direction == "right":
        return (frac * fw, 0.0)
    if direction == "left":
        return (-frac * fw, 0.0)
    if direction == "up":
        return (0.0, ys * frac * fw * float(y_aspect))
    if direction == "down":
        return (0.0, -ys * frac * fw * float(y_aspect))
    raise ValueError(f"unknown arrow direction {direction!r}")


def plan_axis_steps(delta_um: float, step50_um: float, *,
                    pos_key: str, neg_key: str) -> tuple[list[tuple[str, bool]], float]:
    """Decompose a single-axis move `delta_um` into same-direction `Arrow` (50%) and `Ctrl+Arrow` (10%) presses.

    Keeping all presses in one direction avoids direction reversals and extra stage backlash.
    Returns `(steps, executed_um)` where each step is `(direction, use_ctrl)`.
    """
    if step50_um <= 0 or abs(delta_um) < 1e-9:
        return [], 0.0
    step10 = step50_um / 5.0
    k10 = int(round(abs(delta_um) / step10))
    if k10 <= 0:
        return [], 0.0
    n50, n10 = divmod(k10, 5)
    key = pos_key if delta_um >= 0 else neg_key
    sign = 1.0 if delta_um >= 0 else -1.0
    steps = [(key, False)] * n50 + [(key, True)] * n10
    return steps, sign * (k10 * step10)


def _plan_at_hfw(dx_um: float, dy_um: float, hfw_um: float, *,
                 y_aspect: float, y_sign: int) -> tuple[list[tuple[str, bool]], tuple[float, float]]:
    ys = 1 if int(y_sign) >= 0 else -1
    sx, ex = plan_axis_steps(dx_um, 0.50 * hfw_um, pos_key="right", neg_key="left")
    sy, ey = plan_axis_steps(dy_um, 0.50 * hfw_um * float(y_aspect),
                             pos_key="up" if ys > 0 else "down",
                             neg_key="down" if ys > 0 else "up")
    return sx + sy, (ex, ey)


def plan_move_passes(dx_um: float, dy_um: float, cur_hfw_um: float, *,
                     y_aspect: float = DEFAULT_Y_ASPECT, y_sign: int = DEFAULT_Y_SIGN,
                     hfw_range_um: tuple[float, float] = (3.0, 2500.0),
                     allow_hfw_zoom: bool = True, max_direct_steps: int = 12,
                     fine_tol_frac: float = 0.025, fine_tol_min_um: float = 5.0) -> list[dict]:
    """Plan 1 or 2 keyboard-step passes to move `(dx_um, dy_um)` from the current `cur_hfw_um`.

    Each pass is `{"hfw_um": float | None, "steps": [(dir, ctrl), ...], "expected_um": [ex, ey]}` where
    `hfw_um=None` keeps the live field width (zero `set_hfw` calls — exact for Pure montage steps!).
    """
    hfw_lo, hfw_hi = float(hfw_range_um[0]), float(hfw_range_um[1])
    cur = max(hfw_lo, float(cur_hfw_um))
    ya = max(0.1, float(y_aspect))

    direct_steps, (dex, dey) = _plan_at_hfw(dx_um, dy_um, cur, y_aspect=ya, y_sign=y_sign)
    # Long move at high magnification: temporarily zoom out to a wider field so we don't send dozens of arrows
    if allow_hfw_zoom and len(direct_steps) > max_direct_steps and cur < hfw_hi * 0.95:
        coarse_fw = max(abs(dx_um) / 2.5, abs(dy_um) / (2.5 * ya), cur)
        coarse_fw = min(hfw_hi, max(cur, coarse_fw))
        c_steps, (cex, cey) = _plan_at_hfw(dx_um, dy_um, coarse_fw, y_aspect=ya, y_sign=y_sign)
        passes = [{"hfw_um": round(coarse_fw, 2), "steps": c_steps, "expected_um": [cex, cey]}]
        rx, ry = dx_um - cex, dy_um - cey
        tol_x = max(fine_tol_min_um, fine_tol_frac * cur)
        tol_y = max(fine_tol_min_um, fine_tol_frac * cur * ya)
        if abs(rx) > tol_x or abs(ry) > tol_y:
            # Fine pass back at the original HFW (or narrower if still needed)
            f_fw = cur
            f_steps, (fex, fey) = _plan_at_hfw(rx, ry, f_fw, y_aspect=ya, y_sign=y_sign)
            if f_steps and len(f_steps) <= max_direct_steps:
                passes.append({"hfw_um": round(f_fw, 2), "steps": f_steps, "expected_um": [fex, fey]})
        return passes

    passes = [{"hfw_um": None, "steps": direct_steps, "expected_um": [dex, dey]}]
    rx, ry = dx_um - dex, dy_um - dey
    tol_x = min(20.0, max(fine_tol_min_um, fine_tol_frac * cur))
    tol_y = min(20.0, max(fine_tol_min_um, fine_tol_frac * cur * ya))
    # If the whole move is smaller than one Ctrl+Arrow step on both axes and outside tolerance, zoom directly to a
    # single fine pass instead of overshooting at cur_hfw and reversing direction (avoids extra backlash).
    if allow_hfw_zoom and abs(dx_um) < 0.10 * cur and abs(dy_um) < 0.10 * cur * ya and (abs(dx_um) > tol_x or abs(dy_um) > tol_y):
        fine_fw = max(abs(dx_um) / 0.30, abs(dy_um) / (0.30 * ya))
        fine_fw = min(cur * 0.65, max(hfw_lo, fine_fw))
        if fine_fw < cur * 0.85:
            f_steps, (fex, fey) = _plan_at_hfw(dx_um, dy_um, fine_fw, y_aspect=ya, y_sign=y_sign)
            if f_steps and len(f_steps) <= max_direct_steps:
                return [{"hfw_um": round(fine_fw, 2), "steps": f_steps, "expected_um": [fex, fey]}]
    # Optional fine pass only when residual exceeds tolerance (montage steps have rx=ry=0 -> zero FW changes!)
    if allow_hfw_zoom and (abs(rx) > tol_x or abs(ry) > tol_y):
        fine_fw = max(abs(rx) / 0.30, abs(ry) / (0.30 * ya))
        fine_fw = min(cur * 0.65, max(hfw_lo, fine_fw))
        if fine_fw < cur * 0.85:
            f_steps, (fex, fey) = _plan_at_hfw(rx, ry, fine_fw, y_aspect=ya, y_sign=y_sign)
            if f_steps and len(f_steps) <= max_direct_steps:
                rem_after = (rx - fex) ** 2 + (ry - fey) ** 2
                if rem_after < (rx ** 2 + ry ** 2) * 0.6:
                    passes.append({"hfw_um": round(fine_fw, 2), "steps": f_steps, "expected_um": [fex, fey]})
    return passes


def estimate_move_timeout_s(dx_um: float, dy_um: float, cur_hfw_um: float, *,
                            y_aspect: float = DEFAULT_Y_ASPECT,
                            settle_s: float = DEFAULT_STEP_SETTLE_S,
                            min_s: float = 120.0, max_s: float = 600.0) -> float:
    """Conservative bridge timeout (seconds) for a Pure keyboard-step move, assuming the live FW cannot zoom out
    wider (e.g. clamped by the current WD). Scales smoothly for full-stage pass transitions (~15–18 mm)."""
    fw = max(10.0, float(cur_hfw_um))
    ya = max(0.1, float(y_aspect))
    sx50 = 0.50 * fw
    sy50 = 0.50 * fw * ya
    est_steps = (abs(float(dx_um)) / sx50) + (abs(float(dy_um)) / sy50) + 12.0
    per_step_s = max(float(settle_s) * 1.8, 0.90) + min(0.8, max(sx50, sy50) / 2000.0) + 0.35
    return round(min(float(max_s), max(float(min_s), est_steps * per_step_s + 45.0)), 1)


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


WAKE_TOOLTIPS = ("start imaging", "move to navcam")


def is_wake_tooltip(tip: str | None) -> bool:
    """True when a visible top-left button tooltip in StandbyOrUnloaded confirms waking/loading to NavCam
    ('Start imaging' observed 2026-12-22 23:44 and 'Move to NavCam' observed 2026-12-23 00:42 on BRKRSPC-SEM2)."""
    if not tip:
        return False
    low = norm_space(tip).lower()
    return any(w in low for w in WAKE_TOOLTIPS)


def find_tooltip(nodes: list[dict]) -> str | None:
    """Return the normalized text of a visible Qt Quick ToolTip (e.g. 'Start imaging' on BRKRSPC-SEM2, 2026-12-22)."""
    for n in nodes:
        if _node_type(n) != "ToolTip" or n.get("offscreen"):
            continue
        txt = norm_space(n.get("name"))
        if txt:
            return txt
    return None


def find_named_button(nodes: list[dict], names: str | tuple[str, ...]) -> dict | None:
    """Find a visible Button whose normalized name matches one of `names` (case-insensitive) with a valid rect."""
    want = {names.lower()} if isinstance(names, str) else {str(x).lower() for x in names}
    for n in nodes:
        if _node_type(n) != "Button" or n.get("offscreen"):
            continue
        if norm_space(n.get("name")).lower() not in want:
            continue
        r = n.get("rect")
        if r and len(r) >= 4 and r[2] > 0 and r[3] > 0:
            return n
    return None


def find_named_text(nodes: list[dict], name: str) -> dict | None:
    """Find a visible Text node whose normalized name matches `name` (case-insensitive) with a valid rect."""
    want = name.lower()
    for n in nodes:
        if _node_type(n) != "Text" or n.get("offscreen"):
            continue
        if norm_space(n.get("name")).lower() != want:
            continue
        r = n.get("rect")
        if r and len(r) >= 4 and r[2] > 0 and r[3] > 0:
            return n
    return None


def find_navcam_menu_target(nodes: list[dict], eject_rect: list[int] | None = None) -> tuple[int, int, str] | None:
    """Locate the 'Move to NavCam' right-click popup opened from SemEjectButton (BRKRSPC-SEM2, 2026-12-22).

    Returns `(x, y, source)` where `source` is `'item'` (exact named MenuItem/Button/Text) or `'menu'` (a single-row
    visible Menu popup strictly to the right of `SemEjectButton`), or `None` so callers never click blindly.
    """
    for n in nodes:
        if n.get("offscreen"):
            continue
        if _node_type(n) not in ("MenuItem", "Button", "ListItem", "Text"):
            continue
        if norm_space(n.get("name")).lower() != "move to navcam":
            continue
        r = n.get("rect")
        if r and len(r) >= 4 and r[2] > 0 and r[3] > 0:
            return int(r[0] + r[2] // 2), int(r[1] + r[3] // 2), "item"

    if eject_rect and len(eject_rect) >= 4:
        ex, ey, ew, eh = (int(eject_rect[0]), int(eject_rect[1]), int(eject_rect[2]), int(eject_rect[3]))
        for n in nodes:
            if n.get("offscreen") or _node_type(n) != "Menu":
                continue
            r = n.get("rect")
            if not (r and len(r) >= 4 and r[2] > 0 and r[3] > 0):
                continue
            mx, my, mw, mh = int(r[0]), int(r[1]), int(r[2]), int(r[3])
            # Must sit strictly to the right of SemEjectButton and be a single-row popup aligned with it
            if mx >= ex + ew - 6 and abs(my - ey) <= max(eh, 40) and mw >= ew and mh <= int(round(eh * 2.0)):
                return int(mx + mw // 2), int(my + mh // 2), "menu"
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


_INVALID_LABEL_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def sanitize_label(raw: str | None, max_len: int = 48) -> str:
    """Clean a sample/study name for the Phenom UI Databar label & saved TIFF filename prefix."""
    s = _INVALID_LABEL_CHARS.sub(" ", str(raw or ""))
    s = re.sub(r"\s+", "_", s.strip()).strip("._-")
    return s[:max_len].rstrip("._-")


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
        if "fw" in out and "wd" in out and "label" not in out and unit_s == "":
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
            m_ang = _BSD_ANGLE_RE.search(nxt)
            if "full" in low or "all" in low:
                out["detector"] = "All"
            elif m_ang and ("\u00b0" in nxt or "deg" in low):
                ang = float(m_ang.group(1)) % 360.0
                out["topo_angle_deg"] = round(ang, 1)
                if min(ang, 360.0 - ang) <= 5.0:
                    out["detector"] = "NorthSouth"
                elif abs(ang - 270.0) <= 5.0:
                    out["detector"] = "EastWest"
                else:
                    out["detector"] = "Topo"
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


def find_side_panel(nodes: list[dict]) -> dict:
    """Locate Phenom UI's right-hand SidePanel, ProbarPanel, toggle chevron, and Topological imaging header.

    Measured on BRKRSPC-SEM2 (1512x951, 2026-12-21):
      - Closed: SidePanel rect=[1442, 0, 400, 950], ProbarPanel rect=[1442, 0, 70, 950], chevron '<' at (1425, 475)
      - Open:   SidePanel rect=[1042, 0, 400, 950], ProbarPanel rect=[1442, 0, 70, 950], chevron '>' at (1025, 475)
      - Topo expanded: Text 'Topological imaging' at y=679 (271 px above SidePanel bottom); collapsed: near bottom (<120 px)
    """
    side = next((n for n in nodes if _node_class_base(n) == "SidePanel" and n.get("rect")), None)
    probar = next((n for n in nodes if _node_class_base(n) == "ProbarPanel" and n.get("rect")), None)
    side_rect = list(side["rect"]) if side else None
    pro_rect = list(probar["rect"]) if probar else None
    side_open = False
    toggle_xy = None
    if side_rect and pro_rect:
        sx, sy, sw, sh = side_rect
        px, _, pw, _ = pro_rect
        side_open = sx < px - max(50, int(round(0.125 * sw)))
        chev_off = max(14, int(round(pw * 0.24)))
        toggle_xy = (int(sx - chev_off), int(sy + sh // 2))
    topo_hdr = next(
        (n for n in nodes if _node_type(n) == "Text" and norm_space(n.get("name")).lower() == "topological imaging" and n.get("rect")),
        None,
    )
    topo_btn = None
    topo_toggle_xy = None
    dial_expanded = False
    if topo_hdr and side_rect:
        hx, hy, hw, hh = topo_hdr["rect"]
        sx, sy, sw, sh = side_rect
        # Scale expansion threshold & button size by SidePanel width `sw` (400 px @ 100% DPI, 800 px @ 200% 4K DPI):
        # collapsed sits ~0.20*sw above side_bot (e.g. 160 px on 4K 200% DPI!), expanded sits ~0.68*sw above side_bot.
        dial_expanded = ((sy + sh) - hy) >= max(160.0, 0.40 * sw)
        topo_toggle_xy = (int(round(sx + sw - 0.06 * sw)), int(round(hy + hh / 2.0)))
        max_btn = max(60.0, 0.25 * sw)
        y_tol = max(20.0, 0.08 * sw)
        hdr_cy = hy + hh / 2.0
        # Expand/collapse chevron button sits on the same header row to the right of 'Topological imaging' inside SidePanel
        for n in nodes:
            if _node_type(n) != "Button" or not n.get("rect"):
                continue
            bx, by, bw, bh = n["rect"]
            btn_cy = by + bh / 2.0
            if (
                bx >= hx + hw - 0.02 * sw
                and bx + bw <= sx + sw + max(4.0, 0.02 * sw)
                and (abs(by - hy) <= y_tol or abs(btn_cy - hdr_cy) <= y_tol)
                and bw <= max_btn
                and bh <= max_btn
            ):
                topo_btn = n
                break
    return {
        "side_rect": side_rect,
        "probar_rect": pro_rect,
        "side_open": side_open,
        "toggle_xy": toggle_xy,
        "topo_header": topo_hdr,
        "topo_expand_btn": topo_btn,
        "topo_toggle_xy": topo_toggle_xy,
        "dial_expanded": dial_expanded,
    }


def topo_dial_geometry(nodes: list[dict]) -> dict | None:
    """Compute circular Topological imaging dial `(cx, cy, r_rim)` from live SidePanel + header UIA rects.

    Anchored to the `Topological imaging` header (`hy`) and SidePanel width (`sw`) rather than `side_bot`,
    and fully DPI-scaled via `sw` (400 px @ 100% DPI, 800 px @ 200% 4K DPI).
    """
    sp = find_side_panel(nodes)
    if not (sp["side_open"] and sp["dial_expanded"] and sp["side_rect"] and sp["topo_header"]):
        return None
    sx, sy, sw, sh = sp["side_rect"]
    _, hy, _, hh = sp["topo_header"]["rect"]
    side_bot = sy + sh
    hdr_pad = max(float(hh), 0.08 * sw)
    avail_h = side_bot - (hy + hdr_pad)
    if avail_h < max(120.0, 0.30 * sw) or sw < 120:
        return None
    # Calibrated directly against BRKRSPC-SEM2 screenshot + UIA dump (1512x951: sw=400, hy=679 -> cx=1242, cy=855.4, r=75.0)
    cx = sx + sw / 2.0
    r_rim = min(0.1875 * sw, max(0.05 * sw, 0.314 * avail_h))
    bot_pad = 0.045 * sw
    top_pad = 0.01 * sw
    cy = min(hy + 0.441 * sw, side_bot - r_rim - bot_pad)
    cy = max(hy + hdr_pad + r_rim + top_pad, cy)
    return {
        "cx": round(cx, 2),
        "cy": round(cy, 2),
        "r_rim": round(r_rim, 2),
        "avail_h": round(avail_h, 2),
        "hdr_pad": round(hdr_pad, 2),
        "hy": hy,
        "sw": sw,
        "side_bot": side_bot,
    }


def topo_dial_click_xy(geom: dict, angle_deg: float, strength: float = 1.0) -> tuple[int, int]:
    """Screen pixel `(x, y)` on the Topological imaging dial for `(angle_deg, strength 0..1)`.

    Dial coordinates (verified on Phenom UI 1.10.6-rel): 0 deg = right (+x, NorthSouth), 90 deg = top (-y),
    270 deg = bottom (+y, EastWest), 45 deg = upper-right (default BSD 45 deg), strength 0 = center, 1 = outer rim.
    Insets `r_rim` proportionally (~5.3%, >= 4 px) so clicks stay safely inside QML's circular hit target at any DPI.
    """
    k = min(1.0, max(0.0, float(strength)))
    r_rim = float(geom["r_rim"])
    inset = max(4.0, 0.053 * r_rim)
    r = k * max(1.0, r_rim - inset)
    rad = math.radians(float(angle_deg))
    tx = int(round(float(geom["cx"]) + r * math.cos(rad)))
    ty = int(round(float(geom["cy"]) - r * math.sin(rad)))
    return tx, ty


def parse_snapshot(nodes: list[dict]) -> dict:
    """Turn a full UIA node snapshot of PhenomUserInterface into a structured status dict."""
    state = classify_state(nodes)
    databar = parse_databar(nodes)
    presets = parse_presets(nodes)
    sliders = parse_sliders(nodes)
    sp = find_side_panel(nodes)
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
        "topo_angle_deg": databar.get("topo_angle_deg"),
        "side_panel_open": sp["side_open"],
        "hfw_m": databar.get("hfw_m"),
        "fw_unit": databar.get("fw_unit"),
        "mag": databar.get("mag"),
        "wd_m": databar.get("wd_m"),
        "pressure_pa": databar.get("pressure_pa"),
        "label": databar.get("label"),
        "averaging": presets.get("averaging"),
        "averaging_frames": presets.get("averaging_frames"),
        "acquire_size_px": presets.get("acquire_size_px"),
        "y_aspect": round(viewport_y_aspect({"acquire_size_px": presets.get("acquire_size_px"), "presets": presets}), 6),
        "time_estimate_s": presets.get("time_estimate_s"),
        "drawer_open": presets.get("drawer_open", False),
        "presets": presets,
        "sliders": sliders,
        "node_count": len(nodes),
    }
