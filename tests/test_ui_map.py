"""Tests for ui_map.py: Phenom Pure UI 1.10.6-rel state classifier, databar & preset parsers."""
from __future__ import annotations

import pytest

from phenom_translator import ui_map


def _sem_live_nodes(*, detector_text="BSD Full", det_on="All", kv_text="10\u202fkV", kv_on="-10000",
                    drawer_open=False, fw_val="844", fw_unit=" µm", wd_val="7.129") -> list[dict]:
    off = not drawer_open
    op_anc = "Window.AppWindow#appWindow/Pane.OperationalSettings"
    db_anc = "Window.AppWindow#appWindow/Pane.Databar"
    tb_anc = "Window.AppWindow#appWindow/Pane.LiveToolbar"
    return [
        {"type": "Button", "class": "SemEjectButton_QMLTYPE_190", "enabled": True, "offscreen": False, "ancestry": tb_anc, "rect": [0, 0, 50, 50]},
        {"type": "Button", "class": "SettingsButton_QMLTYPE_197", "enabled": True, "offscreen": False, "ancestry": tb_anc, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class": "AcquireButton_QMLTYPE_200", "enabled": True, "offscreen": False, "ancestry": tb_anc, "rect": [0, 696, 50, 50]},
        {"type": "Button", "class": "SemContrastBrightnessButton_QMLTYPE_201", "enabled": True, "offscreen": False, "ancestry": tb_anc, "rect": [0, 1333, 50, 50]},
        {"type": "Button", "class": "SemFocusButton_QMLTYPE_202", "enabled": True, "offscreen": False, "ancestry": tb_anc, "rect": [0, 1391, 50, 50]},
        # Databar Texts (with Qt narrow non-breaking spaces U+202F as observed on BRKRSPC-SEM2)
        {"type": "Text", "name": "30\u202fμm", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "Mag.", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "FW", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "HV", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": kv_text, "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "Int.", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "Point", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "Det.", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": detector_text, "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "WD", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "Vac.", "offscreen": False, "ancestry": db_anc},
        {"type": "Text", "name": "1.1\u202fPa", "offscreen": False, "ancestry": db_anc},
        # Databar Edit pairs
        {"type": "Edit", "class": "TextField_QMLTYPE_209_QML_375", "value": "830", "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField", "value": " ×", "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField_QMLTYPE_209_QML_375", "value": fw_val, "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField", "value": fw_unit, "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField_QMLTYPE_209_QML_375", "value": wd_val, "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField", "value": " mm", "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField_QMLTYPE_209_QML_375", "value": "Ni-post-flash", "offscreen": False, "ancestry": db_anc},
        {"type": "Edit", "class": "TextField", "value": "", "offscreen": False, "ancestry": db_anc},
        # OperationalSettings presets
        {"type": "CheckBox", "id": "highTensionButton(-5300)", "toggle": "On" if kv_on == "-5300" else "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "highTensionButton(-10000)", "toggle": "On" if kv_on == "-10000" else "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "spotSizeButton(Image)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "spotSizeButton(Point)", "toggle": "On", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "detectorModeButton(All)", "toggle": "On" if det_on == "All" else "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "detectorModeButton(Topo)", "toggle": "On" if det_on == "Topo" else "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "averagingButton(Live)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "averagingButton(Medium)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "averagingButton(High)", "toggle": "On", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "averagingButton(Best)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "acquireSizeButton(960×540)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "acquireSizeButton(1920×1080)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "acquireSizeButton(3840×2160)", "toggle": "On", "offscreen": off, "ancestry": op_anc},
        {"type": "CheckBox", "id": "acquireSizeButton(7680×4320)", "toggle": "Off", "offscreen": off, "ancestry": op_anc},
        {"type": "Text", "name": "Time estimate: 0:26", "offscreen": off, "ancestry": op_anc},
        # 5 sliders
        {"type": "Slider", "class": "AdvancedSlider_QMLTYPE_311_QML_315", "range": {"value": 0.067}},
        {"type": "Slider", "class": "PrecisionSlider_QMLTYPE_305_QML_319", "range": {"value": 0.104}},
        {"type": "Slider", "class": "PrecisionSlider_QMLTYPE_305_QML_321", "range": {"value": 0.602}},
        {"type": "Slider", "class": "PrecisionSlider_QMLTYPE_305_QML_323", "range": {"value": 0.401}},
        {"type": "Slider", "class": "PrecisionSlider_QMLTYPE_305_QML_325", "range": {"value": 0.5}},
    ]


def test_strip_qml_and_resolvers():
    assert ui_map.strip_qml("AcquireButton_QMLTYPE_200") == "AcquireButton"
    assert ui_map.strip_qml("TextField_QMLTYPE_209_QML_375") == "TextField"
    assert ui_map.resolve_kv_preset(5.0) == (5.3, "highTensionButton(-5300)")
    assert ui_map.resolve_kv_preset(10.0) == (10.0, "highTensionButton(-10000)")
    assert ui_map.resolve_spot_preset("Image") == ("Image", 3.3, "spotSizeButton(Image)")
    assert ui_map.resolve_spot_preset(4.3) == ("Point", 4.3, "spotSizeButton(Point)")
    assert ui_map.resolve_detector_preset("Topo") == ("Topo", "detectorModeButton(Topo)")
    assert ui_map.resolve_averaging_preset(16) == ("High", 16, "averagingButton(High)")
    assert ui_map.resolve_acquire_size([1920, 1080]) == ((1920, 1080), "acquireSizeButton(1920×1080)")


def test_parse_sem_live_snapshot():
    snap = ui_map.parse_snapshot(_sem_live_nodes())
    assert snap["instrument_mode"] == "Operational"
    assert snap["operational_mode"] == "LiveSem"
    assert snap["busy"] is None
    assert snap["kv"] == pytest.approx(10.0)
    assert snap["spot"] == pytest.approx(4.3)
    assert snap["spot_preset"] == "Point"
    assert snap["detector"] == "All"
    assert snap["hfw_m"] == pytest.approx(844e-6)
    assert snap["mag"] == pytest.approx(830.0)
    assert snap["wd_m"] == pytest.approx(7.129e-3)
    assert snap["pressure_pa"] == pytest.approx(1.1)
    assert snap["label"] == "Ni-post-flash"
    assert snap["averaging"] == "High"
    assert snap["averaging_frames"] == 16
    assert snap["acquire_size_px"] == [3840, 2160]
    assert snap["time_estimate_s"] == 26
    assert snap["drawer_open"] is False
    assert snap["sliders"]["contrast"] == pytest.approx(0.602)
    assert snap["sliders"]["brightness"] == pytest.approx(0.401)


def test_parse_topo_and_5kv_and_mm_fw():
    nodes = _sem_live_nodes(detector_text="BSD 45°", det_on="Topo", kv_text="5\u202fkV", kv_on="-5300",
                            drawer_open=True, fw_val="1.24", fw_unit=" mm")
    snap = ui_map.parse_snapshot(nodes)
    assert snap["detector"] == "Topo"
    assert snap["kv"] == pytest.approx(5.3)
    assert snap["hfw_m"] == pytest.approx(1.24e-3)
    assert snap["drawer_open"] is True


def test_classify_acquiring_autofocus_navcam_and_standby():
    # Acquiring
    acq_nodes = [
        {"type": "Pane", "class": "TimedProgressIndicator_QMLTYPE_90", "offscreen": False},
        {"type": "Text", "name": "Acquiring image", "offscreen": False},
        {"type": "Text", "name": "0:18", "offscreen": False},
        {"type": "Button", "name": "Cancel", "class": "Button_QMLTYPE_80", "offscreen": False, "rect": [1306, 839, 74, 48]},
    ]
    st_acq = ui_map.classify_state(acq_nodes)
    assert st_acq["operational_mode"] == "AcquireSemImage"
    assert st_acq["busy"] == "acquiring"
    assert st_acq["countdown"] == "0:18"
    assert st_acq["has_cancel"] is True

    # Autofocus
    af_nodes = _sem_live_nodes() + [
        {"type": "Pane", "class": "PhenomBusyIndicator_QMLTYPE_88", "offscreen": False},
        {"type": "Text", "name": "Performing Auto Focus", "offscreen": False},
        {"type": "Button", "name": "Cancel", "class": "Button_QMLTYPE_80", "offscreen": False, "rect": [1306, 839, 74, 48]},
    ]
    st_af = ui_map.classify_state(af_nodes)
    assert st_af["busy"] == "autofocus"
    assert st_af["has_cancel"] is True

    # NavCam (AcquireButton is visible in both NavCam and SEM — must still classify as LiveNavCam)
    nav_nodes = [
        {"type": "Button", "class": "AcquireButton_QMLTYPE_200", "offscreen": False},
        {"type": "Button", "class": "MoveToSemButton_QMLTYPE_191", "offscreen": False},
        {"type": "Button", "class": "NavCamFocusButton_QMLTYPE_192", "offscreen": False},
    ]
    st_nav = ui_map.classify_state(nav_nodes)
    assert st_nav["instrument_mode"] == "Operational"
    assert st_nav["operational_mode"] == "LiveNavCam"

    # LiveSem when another window occludes the left LiveToolbar (buttons report offscreen=True)
    occ_nodes = [dict(n, offscreen=True) if n.get("type") == "Button" else n for n in _sem_live_nodes()]
    st_occ = ui_map.classify_state(occ_nodes)
    assert st_occ["instrument_mode"] == "Operational"
    assert st_occ["operational_mode"] == "LiveSem"

    # Standby / Loadpos / Start (identical 52-node tree: EjectButton + SettingsButton, no Databar)
    stby_nodes = [
        {"type": "Button", "class": "EjectButton_QMLTYPE_195", "enabled": True, "offscreen": False},
        {"type": "Button", "class": "SettingsButton_QMLTYPE_197", "enabled": True, "offscreen": False},
        {"type": "Button", "id": "detectorModeButton(Sed)", "name": "SED", "offscreen": True},
        {"type": "Button", "id": "detectorModeButton(Mix)", "name": "Mix (BSD + SED)", "offscreen": True},
    ]
    st_stby = ui_map.classify_state(stby_nodes)
    assert st_stby["instrument_mode"] == "StandbyOrUnloaded"
    assert st_stby["operational_mode"] == "Unavailable"


def test_resolve_acquire_size_live_choices():
    # Live UI choices override defaults (e.g. 16:10 3840x2400 seen on Standby/RDP screen)
    sz, aid = ui_map.resolve_acquire_size([3840, 2160], choices=[[960, 600], [1920, 1200], [3840, 2400]])
    assert sz == (3840, 2400)
    assert aid == "acquireSizeButton(3840×2400)"
    assert ui_map.viewport_y_aspect({"acquire_size_px": [3840, 2400]}) == pytest.approx(0.625)
    assert ui_map.viewport_y_aspect({"acquire_size_px": [3840, 2160]}) == pytest.approx(0.5625)
    assert ui_map.viewport_y_aspect({"presets": {"acquire_size_choices": [[960, 600]]}}) == pytest.approx(0.625)
    assert ui_map.viewport_y_aspect({}) == pytest.approx(ui_map.DEFAULT_Y_ASPECT)


def test_stage_u2_key_step_planner():
    # Single-press deltas (Arrow = 50%, Ctrl+Arrow = 10%, Y scaled by y_aspect)
    assert ui_map.step_delta_m("right", False, 500e-6) == pytest.approx((250e-6, 0.0))
    assert ui_map.step_delta_m("left", True, 500e-6) == pytest.approx((-50e-6, 0.0))
    assert ui_map.step_delta_m("up", False, 500e-6, y_aspect=0.5625, y_sign=1) == pytest.approx((0.0, 140.625e-6))
    assert ui_map.step_delta_m("up", True, 500e-6, y_aspect=0.5625, y_sign=-1) == pytest.approx((0.0, -28.125e-6))

    # Same-direction decomposition (no direction reversals)
    steps, moved = ui_map.plan_axis_steps(400.0, 250.0, pos_key="right", neg_key="left")
    assert steps == [("right", False), ("right", True), ("right", True), ("right", True)]
    assert moved == pytest.approx(400.0)

    # Exact montage step at 500 um FW (80% FW = 400 um, 80% FH = 225 um): 1 pass, zero FW changes
    passes = ui_map.plan_move_passes(400.0, -225.0, 500.0, y_aspect=0.5625, y_sign=1)
    assert len(passes) == 1
    assert passes[0]["hfw_um"] is None
    assert passes[0]["expected_um"] == pytest.approx([400.0, -225.0])
    assert len(passes[0]["steps"]) == 8  # 1x50%+3x10% right, 1x50%+3x10% down

    # Arbitrary intermediate offset (125 um at 500 um FW): triggers fine-zoom pass, residual < 3 um
    passes_fine = ui_map.plan_move_passes(125.0, 0.0, 500.0)
    assert len(passes_fine) == 2
    assert passes_fine[0]["hfw_um"] is None
    assert passes_fine[1]["hfw_um"] is not None and passes_fine[1]["hfw_um"] < 500.0
    total_x = sum(p["expected_um"][0] for p in passes_fine)
    assert abs(total_x - 125.0) < 3.0

    # Long move at high magnification (2000 um at 100 um FW): zooms out instead of 40 presses
    passes_long = ui_map.plan_move_passes(2000.0, 0.0, 100.0)
    assert passes_long[0]["hfw_um"] is not None and passes_long[0]["hfw_um"] > 400.0
    assert sum(len(p["steps"]) for p in passes_long) <= 12
    assert abs(sum(p["expected_um"][0] for p in passes_long) - 2000.0) < 10.0

    # Small move at wide field (125, -75 um at 2498 um FW, 16:10): zooms directly in 1 same-direction pass (no overshoot)
    passes_small = ui_map.plan_move_passes(125.0, -75.0, 2498.0, y_aspect=0.625, y_sign=1)
    assert len(passes_small) == 1
    assert passes_small[0]["hfw_um"] is not None and passes_small[0]["hfw_um"] < 500.0
    assert all(d in ("right", "down") for d, _ in passes_small[0]["steps"])
    assert abs(passes_small[0]["expected_um"][0] - 125.0) < 5.0
    assert abs(passes_small[0]["expected_um"][1] - (-75.0)) < 5.0


def test_win_set_hfw_crosses_um_to_mm_via_mag():
    """Verify WinPureBackend.set_hfw hops via Mag. when crossing µm -> mm and polishes in mm."""
    from phenom_translator import ui_win

    bk = object.__new__(ui_win.WinPureBackend)
    cur = {"hfw_m": 500e-6, "fw_unit": "µm", "mag": 1400.0}
    commits: list[tuple[str, str]] = []

    def fake_read():
        return dict(cur)

    def fake_commit(field: str, val_str: str):
        commits.append((field, val_str))
        if field == "mag":
            # Simulate Phenom UI switching FW into mm when Mag drops from 1400 -> 280
            cur["mag"] = float(val_str)
            cur["hfw_m"] = round(0.700 / cur["mag"], 6)
            cur["fw_unit"] = "mm"
        elif field == "fw":
            if cur["fw_unit"] == "mm":
                cur["hfw_m"] = float(val_str) * 1e-3
            else:
                cur["hfw_m"] = float(val_str) * 1e-6
            cur["mag"] = round(0.700 / cur["hfw_m"], 1)
        return dict(cur)

    bk.read_state = fake_read
    bk._commit_databar_edit = fake_commit

    # Crossing up 500 um -> 2498 um: goes straight to Mag. ('280') -> lands at 2.500 mm (within 0.1%)
    st = bk.set_hfw(2498e-6)
    assert commits == [("mag", "280")]
    assert st["fw_unit"] == "mm"
    assert st["hfw_m"] == pytest.approx(2500e-6, rel=0.01)

    # Crossing back down 2.500 mm -> 416 um: single FW commit in mm ('0.416')
    commits.clear()
    st2 = bk.set_hfw(416e-6)
    assert commits == [("fw", "0.416")]
    assert st2["hfw_m"] == pytest.approx(416e-6, rel=0.01)


def test_win_click_screen_lowers_own_topmost_and_refuses_foreign_cover(monkeypatch):
    """click_screen lowers own topmost session window if covering target, and refuses foreign covering windows."""
    import ctypes
    import os
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win, "_ensure_thread_dpi_aware", lambda: None)
    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    class FakeUser32:
        def __init__(self, pids):
            self.pids = list(pids)
            self.pos = (10, 20)
            self.swp_calls = []
            self.send_inputs = 0
            self.focused = []

        def GetCursorPos(self, pt_ref):
            pt = pt_ref._obj
            pt.x, pt.y = self.pos
            return 1

        def SetCursorPos(self, x, y):
            self.pos = (x, y)
            return 1

        def WindowFromPoint(self, pt):
            return 777

        def GetWindowThreadProcessId(self, hwnd, pid_ref):
            pid_ref._obj.value = self.pids.pop(0) if len(self.pids) > 1 else self.pids[0]
            return 1

        def GetAncestor(self, hwnd, flag):
            return 888

        def GetWindowLongW(self, hwnd, idx):
            return ui_win.WS_EX_TOPMOST

        def SetWindowPos(self, hwnd, after, x, y, w, h, flags):
            self.swp_calls.append((hwnd.value, after.value))
            return 1

        def BringWindowToTop(self, hwnd):
            self.focused.append(hwnd)
            return 1

        def SendInput(self, n, ptr, sz):
            self.send_inputs += n
            return n

        def GetWindowTextLengthW(self, hwnd):
            return len("Other App")

        def GetWindowTextW(self, hwnd, buf, n):
            buf.value = "Other App"
            return len("Other App")

    # Case 1: covered first by our own topmost phnt session window -> lowered -> hits Phenom -> restored topmost
    win = object.__new__(ui_win.Win32Input)
    u32 = FakeUser32([os.getpid(), 15708])
    win.user32 = u32
    win.focus_window = lambda hwnd: u32.focused.append(hwnd) or True
    info = win.click_screen(1200, 300, expected_pid=15708, target_hwnd=999)
    assert info["hit_target"] is True
    assert u32.send_inputs == 3
    # HWND_NOTOPMOST (-2) before click, HWND_TOPMOST (-1) restored in finally
    assert len(u32.swp_calls) == 2
    assert ctypes.c_long(u32.swp_calls[0][1]).value == -2
    assert ctypes.c_long(u32.swp_calls[1][1]).value == -1
    assert u32.pos == (10, 20)  # cursor restored

    # Case 2: covered by a foreign window -> raises clearly WITHOUT sending mouse clicks
    win2 = object.__new__(ui_win.Win32Input)
    u32_bad = FakeUser32([42424])
    win2.user32 = u32_bad
    win2.focus_window = lambda hwnd: True
    with pytest.raises(RuntimeError, match="Other App"):
        win2.click_screen(1200, 300, expected_pid=15708, target_hwnd=999)
    assert u32_bad.send_inputs == 0
    assert u32_bad.pos == (10, 20)


def test_topo_dial_geometry_and_databar_angles():
    """Verify SidePanel chevron, Topological imaging dial geometry, and BSD <angle>° parsing."""
    # Databar angle parsing
    for det_text, want_det, want_ang in [
        ("BSD Full", "All", None),
        ("BSD 0°", "NorthSouth", 0.0),
        ("BSD 270°", "EastWest", 270.0),
        ("BSD 90°", "Topo", 90.0),
        ("BSD 45°", "Topo", 45.0),
        ("BSD 135°", "Topo", 135.0),
    ]:
        nodes = [
            {"type": "Text", "name": "Det.", "ancestry": "Pane.Databar"},
            {"type": "Text", "name": det_text, "ancestry": "Pane.Databar"},
        ]
        db = ui_map.parse_databar(nodes)
        assert db["detector"] == want_det
        assert db.get("topo_angle_deg") == want_ang

    # Real BRKRSPC-SEM2 (1512x951) SidePanel closed vs open+expanded rects
    closed_nodes = [
        {"type": "Pane", "class": "SidePanel_QMLTYPE_435", "rect": [1442, 0, 400, 950], "offscreen": False},
        {"type": "Pane", "class": "ProbarPanel_QMLTYPE_446", "rect": [1442, 0, 70, 950], "offscreen": False},
    ]
    sp_c = ui_map.find_side_panel(closed_nodes)
    assert sp_c["side_open"] is False
    assert sp_c["toggle_xy"] == (1425, 475)
    assert ui_map.topo_dial_geometry(closed_nodes) is None

    open_nodes = [
        {"type": "Pane", "class": "SidePanel_QMLTYPE_435", "rect": [1042, 0, 400, 950], "offscreen": False},
        {"type": "Pane", "class": "ProbarPanel_QMLTYPE_446", "rect": [1442, 0, 70, 950], "offscreen": False},
        {"type": "Text", "name": "Topological imaging", "rect": [1072, 679, 160, 20], "offscreen": False},
        {"type": "Button", "class": "Button_QMLTYPE_11", "rect": [1410, 679, 32, 32], "offscreen": False},
    ]
    sp_o = ui_map.find_side_panel(open_nodes)
    assert sp_o["side_open"] is True
    assert sp_o["dial_expanded"] is True
    assert sp_o["toggle_xy"] == (1025, 475)
    assert sp_o["topo_expand_btn"] is not None

    geom = ui_map.topo_dial_geometry(open_nodes)
    assert geom is not None
    assert geom["cx"] == pytest.approx(1242.0, abs=1.0)
    assert geom["cy"] == pytest.approx(855.4, abs=1.0)
    assert geom["r_rim"] == pytest.approx(75.05, abs=1.0)
    # 0 deg -> right rim (NorthSouth), 90 deg -> top rim, 270 deg -> bottom rim (EastWest), inset 4 px inside 75 px hit circle
    assert ui_map.topo_dial_click_xy(geom, 0.0, 1.0) == (1313, 855)
    assert ui_map.topo_dial_click_xy(geom, 90.0, 1.0) == (1242, 784)
    assert ui_map.topo_dial_click_xy(geom, 270.0, 1.0) == (1242, 926)
    assert ui_map.topo_dial_click_xy(geom, 45.0, 0.0) == (1242, 855)


def test_win_set_drawer_close_and_topo_remembered_angle(monkeypatch):
    """_set_drawer(False) closes with Esc alone (never Esc+O reopen); All->Topo accepts remembered BSD 0°/90°."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    class FakeWin:
        def __init__(self, state):
            self.state = state
            self.keys = []

        def focus_window(self, hwnd):
            return True

        def send_key(self, vk):
            self.keys.append(vk)
            if vk == ui_win.VK_ESCAPE and self.state["drawer_open"]:
                self.state["drawer_open"] = False
            elif vk == ui_win.VK_O:
                self.state["drawer_open"] = not self.state["drawer_open"]

        def click_screen(self, x, y, **kw):
            # Clicking detectorModeButton(Topo) turns on BSD Topo at its remembered angle (0 deg = EastWest)
            self.state["detector_text"] = "BSD 0°"
            self.state["topo_toggle"] = "On"
            return {"hit_target": True}

    state = {"drawer_open": True, "detector_text": "BSD Full", "topo_toggle": "Off"}
    bk = object.__new__(ui_win.WinPureBackend)
    bk.win = FakeWin(state)

    def fake_snapshot():
        nodes = [
            {"type": "Button", "class": "SemFocusButton_QMLTYPE_1", "offscreen": False, "rect": [0, 800, 40, 40]},
            {"type": "Text", "name": "Det.", "ancestry": "Pane.Databar"},
            {"type": "Text", "name": state["detector_text"], "ancestry": "Pane.Databar"},
            {"type": "CheckBox", "id": "detectorModeButton(All)",
             "toggle": "Off" if state["topo_toggle"] == "On" else "On",
             "offscreen": not state["drawer_open"], "rect": [400, 150, 100, 30]},
            {"type": "CheckBox", "id": "detectorModeButton(Topo)",
             "toggle": state["topo_toggle"],
             "offscreen": not state["drawer_open"], "rect": [520, 150, 100, 30]},
        ]
        return {"hwnd": 123, "pid": 456, "title": "Phenom"}, nodes, [None] * len(nodes)

    bk._snapshot = fake_snapshot
    bk.read_state = lambda: ui_map.parse_snapshot(fake_snapshot()[1])

    # 1. Closing an open drawer sends ONLY VK_ESCAPE (never VK_O, which would reopen it)
    st_closed = bk._set_drawer(False)
    assert st_closed["drawer_open"] is False
    assert bk.win.keys == [ui_win.VK_ESCAPE]

    # 2. Switching All -> Topo opens drawer, clicks Topo, closes drawer, and accepts remembered BSD 0° (NorthSouth)
    bk.win.keys.clear()
    st_topo = bk.set_presets(detector="Topo")
    assert st_topo["drawer_open"] is False
    assert st_topo["detector"] == "NorthSouth"
    assert st_topo["topo_angle_deg"] == 0.0


def test_win_set_hfw_recovers_from_min_mag_floor_and_mm_decimals():
    """Verify set_hfw recovers when want_mag falls below WD's min-Mag floor (never trapped at 105 µm) and on 2-dec mm."""
    from phenom_translator import ui_win

    bk = object.__new__(ui_win.WinPureBackend)
    # Physical Pure at WD 7.6 mm: K = mag * hfw_m = 0.2667 m, hardware min_mag = 214 (max FW ~1246 µm)
    K, min_mag = 0.2667, 214
    cur = {"hfw_m": 105e-6, "fw_unit": "µm", "mag": round(K / 105e-6, 1)}
    commits: list[tuple[str, str]] = []

    def fake_commit(field: str, val_str: str):
        commits.append((field, val_str))
        if field == "mag":
            m = float(val_str)
            if m >= min_mag:
                cur["mag"] = m
                cur["hfw_m"] = round(K / m, 6)
                cur["fw_unit"] = "mm" if cur["hfw_m"] >= 1.0e-3 else "µm"
        elif field == "fw":
            if cur["fw_unit"] == "mm":
                # Simulate Phenom UI mm field rejecting 3 decimals ("1.200") while accepting 2 decimals ("1.20")
                if "." in val_str and len(val_str.split(".")[1]) > 2:
                    return dict(cur)
                hfw = float(val_str) * 1e-3
                if K / hfw >= min_mag:
                    cur["hfw_m"] = hfw
                    cur["mag"] = round(K / hfw, 1)
            else:
                hfw = float(val_str) * 1e-6
                if hfw < 1.0e-3 and K / hfw >= min_mag:
                    cur["hfw_m"] = hfw
                    cur["mag"] = round(K / hfw, 1)
        return dict(cur)

    bk.read_state = lambda: dict(cur)
    bk._commit_databar_edit = fake_commit

    # Case 1: restoring 1262 µm from 105 µm when want_mag (211) is 3x below min_mag (214) -> lands near 1246 µm!
    st1 = bk.set_hfw(1262e-6)
    assert st1["hfw_m"] > 1200e-6 and st1["hfw_m"] == pytest.approx(1246e-6, rel=0.025)

    # Case 2: zooming out to 2500 µm from 105 µm when WD caps max FW at 1246 µm -> brackets to widest legal FW!
    cur.update({"hfw_m": 105e-6, "fw_unit": "µm", "mag": round(K / 105e-6, 1)})
    commits.clear()
    st2 = bk.set_hfw(2500e-6)
    assert st2["hfw_m"] > 1150e-6

    # Case 3: mm field rejecting 3-decimal "1.200" falls back cleanly to 2-decimal "1.20"
    cur.update({"hfw_m": 1246e-6, "fw_unit": "mm", "mag": 214.0})
    commits.clear()
    st3 = bk.set_hfw(1200e-6)
    assert ("fw", "1.200") in commits and ("fw", "1.20") in commits
    assert st3["hfw_m"] == pytest.approx(1200e-6, rel=0.01)


def test_win_set_hfw_rejects_poisoned_uncommitted_fw_edit_via_mag_invariant():
    """Verify set_hfw catches rejected out-of-range FW edits left sitting in the TextField when Mag. does not move."""
    from phenom_translator import ui_win

    bk = object.__new__(ui_win.WinPureBackend)
    # Exact BRKRSPC-SEM2 WD=7.593 mm state: FW=1.301 mm, Mag=205x (already at min_mag ceiling!)
    K, min_mag = 1.301e-3 * 205.0, 205
    cur = {"hfw_m": 1.301e-3, "fw_unit": "mm", "mag": 205.0}
    commits: list[tuple[str, str]] = []

    def poisoned_commit(field: str, val_str: str):
        commits.append((field, val_str))
        if field == "fw":
            hfw = float(val_str) * 1e-3
            if K / hfw >= min_mag - 0.5:
                cur["hfw_m"] = hfw
                cur["mag"] = round(K / hfw, 1)
            else:
                # Out-of-range FW stays sitting uncommitted in the TextField while Mag. stays unchanged!
                cur["hfw_m"] = hfw
        elif field == "mag":
            m = float(val_str)
            if m >= min_mag:
                cur["mag"] = m
                cur["hfw_m"] = round(K / m, 6)
            else:
                # Out-of-range Mag stays sitting uncommitted while FW stays unchanged!
                cur["mag"] = m
        return dict(cur)

    bk.read_state = lambda: dict(cur)
    bk._commit_databar_edit = poisoned_commit

    st = bk.set_hfw(2500e-6)
    # Must NEVER believe the poisoned 2.500 mm readback — returns true 1.301 mm and cleans up the TextField!
    assert st["hfw_m"] == pytest.approx(1.301e-3, rel=0.01)
    assert cur["hfw_m"] == pytest.approx(1.301e-3, rel=0.01)
    assert cur["mag"] == pytest.approx(205.0, rel=0.01)
    # Ceiling short-circuit stops promptly without running a 6-step bracket search
    assert len(commits) <= 12


def test_estimate_move_timeout_scales_with_distance():
    assert ui_map.estimate_move_timeout_s(400.0, 250.0, 500.0) == 120.0
    t_long = ui_map.estimate_move_timeout_s(14000.0, 14500.0, 1262.0, y_aspect=0.625)
    assert 140.0 < t_long < 300.0
    assert ui_map.estimate_move_timeout_s(18000.0, 18000.0, 100.0, y_aspect=0.625) == 600.0


def test_win_set_hfw_caches_wd_ceiling_and_silences_repeat_zoomouts():
    """2026-12-22 mosquito stress test: once a zoom-out hits Phenom UI's WD-dependent min-Mag floor,
    WinPureBackend caches (wd_m, max_hfw_m) so repeat zoom-outs at the same WD send 0 rejected edits (0 toasts),
    while a WD change invalidates the cache."""
    from phenom_translator import ui_win

    bk = object.__new__(ui_win.WinPureBackend)
    bk._wd_hfw_ceiling = None
    K = 1.309e-3 * 205.0
    cur = {"hfw_m": 1.309e-3, "fw_unit": "mm", "mag": 205.0, "wd_m": 7.739e-3}
    min_mag = {"v": 205}
    commits: list[tuple[str, str]] = []

    def sim_commit(field: str, val_str: str):
        commits.append((field, val_str))
        if field == "fw":
            hfw = float(val_str) * (1e-3 if cur["fw_unit"] == "mm" else 1e-6)
            if K / hfw >= min_mag["v"] - 0.5:
                cur["hfw_m"] = hfw
                cur["mag"] = round(K / hfw, 1)
                cur["fw_unit"] = "mm" if hfw >= 1e-3 else "µm"
        elif field == "mag":
            m = float(val_str)
            if m >= min_mag["v"]:
                cur["mag"] = m
                cur["hfw_m"] = round(K / m, 6)
                cur["fw_unit"] = "mm" if cur["hfw_m"] >= 1e-3 else "µm"
        return dict(cur)

    bk.read_state = lambda: dict(cur)
    bk._commit_databar_edit = sim_commit

    # First zoom-out discovers ceiling at WD 7.739 mm
    st1 = bk.set_hfw(2500e-6)
    assert st1["hfw_m"] == pytest.approx(1.309e-3, rel=0.01)
    assert bk._wd_hfw_ceiling == pytest.approx((7.739e-3, 1.309e-3, 205.0), rel=0.01)
    assert len(commits) > 0

    # Second zoom-out at the same WD must send ZERO Databar edits (zero Phenom out-of-range toasts!)
    commits.clear()
    st2 = bk.set_hfw(2500e-6)
    assert st2["hfw_m"] == pytest.approx(1.309e-3, rel=0.01)
    assert commits == []

    # Changing WD invalidates the cached ceiling so a wider FW at longer WD is reached cleanly
    cur["wd_m"] = 9.0e-3
    min_mag["v"] = 180
    st3 = bk.set_hfw(1480e-6)
    assert st3["hfw_m"] == pytest.approx(1480e-6, rel=0.03)
    assert len(commits) > 0


def test_topo_dial_geometry_anchored_to_header_on_fullscreen_1080p():
    """2026-12-22 polished shale fullscreen fix: on 1920x1080 (or collapsed Databar), SidePanel extends
    to y=1080 while the dial stays beneath 'Topological imaging' at fixed width-scaled offset/radius."""
    fs_nodes = [
        {"type": "Pane", "class": "SidePanel_QMLTYPE_435", "rect": [1450, 0, 400, 1080], "offscreen": False},
        {"type": "Pane", "class": "ProbarPanel_QMLTYPE_446", "rect": [1850, 0, 70, 1080], "offscreen": False},
        {"type": "Text", "name": "Topological imaging", "rect": [1480, 679, 160, 20], "offscreen": False},
        {"type": "Button", "class": "Button_QMLTYPE_11", "rect": [1818, 679, 32, 32], "offscreen": False},
    ]
    geom = ui_map.topo_dial_geometry(fs_nodes)
    assert geom is not None
    assert geom["cx"] == pytest.approx(1650.0, abs=1.0)
    assert geom["cy"] == pytest.approx(855.4, abs=1.0)
    assert geom["r_rim"] == pytest.approx(75.0, abs=1.0)
    # 270° must click at y=926, NOT stretched down to y=1046 in empty panel space
    assert ui_map.topo_dial_click_xy(geom, 270.0, 1.0) == (1650, 926)


def test_win_set_topo_dial_auto_expands_collapsed_section_and_caches_cy(monkeypatch):
    """On a tall 1080p screen where a collapsed 'Topological imaging' section still has (side_bot - hy) >= 160,
    set_topo_dial detects no angle change, auto-clicks the expand chevron, probes vertical candidates, and caches cy."""
    import math
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    bk = object.__new__(ui_win.WinPureBackend)
    bk._dial_cy_cache = None

    # Simulate a 1920x1080 fullscreen SidePanel where Topological imaging starts COLLAPSED and dial centers at cy=895
    dial_true = {"expanded": False, "cx": 1650.0, "cy": 895.0, "r": 75.0}
    cur = {
        "instrument_mode": "Operational",
        "operational_mode": "LiveSem",
        "drawer_open": False,
        "detector": "NorthSouth",
        "detector_text": "BSD 0°",
        "topo_angle_deg": 0.0,
        "side_panel_open": False,
    }
    clicks: list[tuple[int, int]] = []
    expand_clicks = {"n": 0}

    def snap():
        nodes = [
            {"type": "Pane", "class": "SidePanel_QMLTYPE_435",
             "rect": [1450 if cur["side_panel_open"] else 1850, 0, 400, 1080], "offscreen": False},
            {"type": "Pane", "class": "ProbarPanel_QMLTYPE_446", "rect": [1850, 0, 70, 1080], "offscreen": False},
            {"type": "Text", "name": "Topological imaging", "rect": [1480, 679, 160, 20], "offscreen": False},
            {"type": "Button", "class": "Button_QMLTYPE_11", "rect": [1818, 679, 32, 32], "offscreen": False},
        ]
        return {"hwnd": 1, "pid": 1}, nodes, [None] * len(nodes)

    class FakeWin:
        def focus_window(self, _h):
            pass

        def click_screen(self, x, y, **_kw):
            clicks.append((x, y))
            # SidePanel chevron (< / >)
            if abs(y - 540) < 20 and x in (1433, 1833):
                cur["side_panel_open"] = not cur["side_panel_open"]
                return {}
            # Topological imaging expand button at center (1834, 695)
            if abs(x - 1834) <= 20 and abs(y - 695) <= 20:
                expand_clicks["n"] += 1
                dial_true["expanded"] = not dial_true["expanded"]
                return {}
            # Circular dial hit test (only active when expanded!)
            if cur["side_panel_open"] and dial_true["expanded"]:
                dx = x - dial_true["cx"]
                dy = dial_true["cy"] - y
                if math.hypot(dx, dy) <= dial_true["r"]:
                    ang = round(math.degrees(math.atan2(dy, dx)) % 360.0, 1)
                    cur["topo_angle_deg"] = ang
                    cur["detector_text"] = f"BSD {ang:.0f}°"
                    cur["detector"] = "EastWest" if abs(((ang - 270 + 180) % 360) - 180) <= 10 else "NorthSouth"
            return {}

    bk.win = FakeWin()
    bk._snapshot = snap
    bk.read_state = lambda: dict(cur)

    # First call: must auto-expand the collapsed section, discover cy=895, reach 270°, and close SidePanel back
    st1 = bk.set_topo_dial(270.0, 1.0)
    assert st1["topo_angle_deg"] == pytest.approx(270.0, abs=8.0)
    assert expand_clicks["n"] == 1
    assert bk._dial_cy_cache is not None
    assert cur["side_panel_open"] is False

    # Second call (NorthSouth 0°): vertical probe discovers true cy=895.5, reaches within 1° of 0°, updates cache!
    clicks.clear()
    st2 = bk.set_topo_dial(0.0, 1.0)
    ang_err = ((st2["topo_angle_deg"] + 180.0) % 360.0) - 180.0
    assert abs(ang_err) <= 8.0
    assert expand_clicks["n"] == 1
    assert bk._dial_cy_cache[3] == pytest.approx(895.5, abs=2.0)

    # Third call (EastWest 270°): cached true cy=895.5 hits on Click #1 (open + 1 click + close = 3)!
    clicks.clear()
    st3 = bk.set_topo_dial(270.0, 1.0)
    assert st3["topo_angle_deg"] == pytest.approx(270.0, abs=8.0)
    assert expand_clicks["n"] == 1
    assert len(clicks) == 3


def test_win_set_presets_closes_side_panel_and_retries_ignored_kv_click(monkeypatch):
    """2026-12-22 shale NavCam->SEM fix: set_presets closes an open SidePanel before opening OperationalSettings,
    retries an initially ignored kV click mid-poll, and restores SidePanel afterward."""
    from phenom_translator import ui_win, ui_adapter

    assert "set_hfw" in ui_adapter._LONG_VERBS
    assert "auto_contrast" in ui_adapter._LONG_VERBS

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    clock = {"t": 0.0}
    monkeypatch.setattr(ui_win.time, "monotonic", lambda: clock["t"])

    bk = object.__new__(ui_win.WinPureBackend)
    cur = {
        "instrument_mode": "Operational",
        "operational_mode": "LiveSem",
        "drawer_open": False,
        "side_panel_open": True,
        "kv": 5.3,
        "spot_preset": "Point",
        "detector": "All",
        "averaging": "Live",
        "acquire_size_px": [960, 540],
        "busy": None,
    }
    events: list[str] = []
    kv_clicks = {"n": 0}

    def set_side(want):
        events.append(f"side:{want}")
        cur["side_panel_open"] = want
        return {"side_open": want}

    def set_drawer(want):
        events.append(f"drawer:{want}")
        cur["drawer_open"] = want
        return dict(cur)

    def snap():
        nodes = [
            {"type": "CheckBox", "id": "highTensionButton(-10000)", "name": "10 kV",
             "toggle": "On" if cur["kv"] == 10.0 else "Off", "rect": [100, 100, 50, 30], "offscreen": False},
        ]
        return {"hwnd": 1, "pid": 1}, nodes, [None]

    def click_node(_w, nd, **_kw):
        if nd.get("id") == "highTensionButton(-10000)":
            kv_clicks["n"] += 1
            events.append(f"click_10kv:{kv_clicks['n']}")
            # Initial 2 clicks ignored (post-load startup); mid-poll retry (click 3) takes effect!
            if kv_clicks["n"] >= 3:
                cur["kv"] = 10.0
        return {}

    def read_st():
        clock["t"] += 2.0
        return dict(cur)

    bk._set_side_panel = set_side
    bk._set_drawer = set_drawer
    bk._snapshot = snap
    bk._click_node = click_node
    bk.read_state = read_st

    st = bk.set_presets(kv=10.0)
    assert st["kv"] == 10.0
    assert kv_clicks["n"] == 3
    # Must close SidePanel BEFORE opening OperationalSettings, and restore SidePanel open at end
    assert events.index("side:False") < events.index("drawer:True")
    assert events[-1] == "side:True"


def test_win_select_sem_waits_for_databar_readiness(monkeypatch):
    """select_sem waits until LiveSem databar kv and hfw_m are populated after NavCam->SEM transition."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    bk = object.__new__(ui_win.WinPureBackend)
    bk._pos_m = [1e-3, 1e-3]
    bk._has_fei_anchor = True
    bk._fei_offset_m = None
    reads = {"n": 0}

    def read_st():
        reads["n"] += 1
        if reads["n"] == 1:
            return {"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": "moving", "kv": None, "hfw_m": None}
        if reads["n"] == 2:
            return {"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": None, "kv": None, "hfw_m": None}
        return {"instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": None, "kv": 10.0, "hfw_m": 1.18e-3}

    bk._snapshot = lambda: ({"hwnd": 1, "pid": 1}, [{"type": "Text", "name": "NavCam"}], [None])
    bk._find_toolbar_button = lambda _c: ({"hwnd": 1, "pid": 1}, {"rect": [10, 10, 20, 20], "offscreen": False}, [])
    bk._click_node = lambda *_a, **_kw: {}
    bk.read_state = read_st

    st = bk.select_sem(timeout_s=10.0)
    assert st["operational_mode"] == "LiveSem"
    assert st["kv"] == 10.0 and st["hfw_m"] == pytest.approx(1.18e-3)
    assert reads["n"] >= 3


def test_topo_dial_4k_200pct_dpi_collapsed_auto_expand_and_click(monkeypatch):
    """Exact BRKRSPC-SEM2 4K 200% DPI repro from run_20261222_154405_4fe13e:
    SidePanel=[2900, 0, 800, 2162], collapsed Topological imaging hdr=[2960, 2002, 308, 42] (side_bot - hy == 160 px!),
    expand chevron button is 64x64 at [3636, 2002, 64, 64]. Must detect collapsed, find 64x64 button, expand to hy=1620,
    and click 270° cleanly on the 150 px radius dial."""
    import math
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)
    bk = object.__new__(ui_win.WinPureBackend)
    bk._dial_cy_cache = None

    state = {
        "side_open": False,
        "expanded": False,
        "topo_angle_deg": 0.0,
        "detector": "NorthSouth",
        "detector_text": "BSD 0°",
    }
    dial_true = {"cx": 3300.0, "cy": 1973.0, "r": 150.0}

    def snap():
        hy = 1620 if state["expanded"] else 2002
        nodes = [
            {"type": "Pane", "class": "SidePanel_QMLTYPE_435",
             "rect": [2900 if state["side_open"] else 3700, 0, 800, 2162], "offscreen": False},
            {"type": "Pane", "class": "ProbarPanel_QMLTYPE_446", "rect": [3700, 0, 140, 2162], "offscreen": False},
            {"type": "Text", "name": "Topological imaging", "rect": [2960, hy, 308, 42], "offscreen": False},
            {"type": "Button", "class": "Button_QMLTYPE_11", "rect": [3636, hy, 64, 64], "offscreen": False},
        ]
        return {"hwnd": 1, "pid": 1}, nodes, [None] * len(nodes)

    # First verify find_side_panel directly on exact live collapsed 4K rects
    state["side_open"] = True
    sp_col = ui_map.find_side_panel(snap()[1])
    assert sp_col["side_open"] is True
    assert sp_col["dial_expanded"] is False  # 160 < 0.40 * 800 (320)!
    assert sp_col["topo_expand_btn"] is not None  # 64x64 button found!
    assert ui_map.topo_dial_geometry(snap()[1]) is None

    state["side_open"] = False

    class FakeWin:
        def focus_window(self, _h):
            pass

        def click_screen(self, x, y, **_kw):
            # SidePanel chevron (< / >)
            if abs(y - 1081) < 25 and x in (2866, 3666):
                state["side_open"] = not state["side_open"]
                return {}
            # 64x64 expand button at [3636, hy, 64, 64] -> center (3668, hy+32)
            hy = 1620 if state["expanded"] else 2002
            if 3636 <= x <= 3700 and hy <= y <= hy + 64:
                state["expanded"] = not state["expanded"]
                return {}
            if state["side_open"] and state["expanded"]:
                dx = x - dial_true["cx"]
                dy = dial_true["cy"] - y
                if math.hypot(dx, dy) <= dial_true["r"]:
                    ang = round(math.degrees(math.atan2(dy, dx)) % 360.0, 1)
                    state["topo_angle_deg"] = ang
                    state["detector_text"] = f"BSD {ang:.0f}°"
                    state["detector"] = "EastWest" if abs(((ang - 270 + 180) % 360) - 180) <= 10 else "NorthSouth"
            return {}

    bk.win = FakeWin()
    bk._snapshot = snap
    bk.read_state = lambda: {
        "instrument_mode": "Operational",
        "operational_mode": "LiveSem",
        "drawer_open": False,
        "detector": state["detector"],
        "detector_text": state["detector_text"],
        "topo_angle_deg": state["topo_angle_deg"],
        "side_panel_open": state["side_open"],
    }

    st = bk.set_topo_dial(270.0, 1.0)
    assert state["expanded"] is True
    assert st["topo_angle_deg"] == pytest.approx(270.0, abs=8.0)
    assert state["side_open"] is False


def test_win_auto_contrast_waits_for_sliders_to_settle(monkeypatch):
    """auto_contrast polls until Phenom UI is not busy and contrast/brightness sliders stop moving."""
    from phenom_translator import ui_win

    clock = {"t": 0.0}
    monkeypatch.setattr(ui_win.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ui_win.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))

    bk = object.__new__(ui_win.WinPureBackend)
    # Reproduce b_shale_lock: initial -> mid-adjustment (0.6394) -> settled (0.6858)
    seq = iter([
        {"busy": None, "sliders": {"contrast": 0.6000, "brightness": 0.4800}},
        {"busy": None, "sliders": {"contrast": 0.6394, "brightness": 0.2300}},
        {"busy": None, "sliders": {"contrast": 0.6858, "brightness": 0.1981}},
        {"busy": None, "sliders": {"contrast": 0.6858, "brightness": 0.1981}},
        {"busy": None, "sliders": {"contrast": 0.6858, "brightness": 0.1981}},
    ])
    last = {"v": None}

    def read_st():
        try:
            last["v"] = next(seq)
        except StopIteration:
            pass
        return dict(last["v"])

    bk._find_toolbar_button = lambda _c: ({"hwnd": 1, "pid": 1}, {"rect": [10, 10, 20, 20], "offscreen": False}, [])
    bk._click_node = lambda *_a, **_kw: {}
    bk.read_state = read_st

    st = bk.auto_contrast(timeout_s=6.0)
    assert st["sliders"]["contrast"] == pytest.approx(0.6858)
    assert st["sliders"]["brightness"] == pytest.approx(0.1981)
    assert clock["t"] < 4.0


def test_win_snapshot_caching_scandir_and_move_stage_dedup(tmp_path, monkeypatch):
    """Wave 1C: flat scandir _list_tiffs, trust_cached set_presets (0 snaps), and single-read move_stage."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    # 1. _list_tiffs scans gallery root flat via os.scandir (ignores subdirectories)
    (tmp_path / "a.tiff").write_bytes(b"1234")
    (tmp_path / "b.TIF").write_bytes(b"56")
    (tmp_path / "ignore.png").write_bytes(b"78")
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "sub.tiff").write_bytes(b"99")
    found = ui_win._list_tiffs(tmp_path)
    assert {k.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for k in found} == {"a.tiff", "b.TIF"}

    # 2. set_presets(trust_cached=True) takes 0 snapshots when _last_state already matches
    bk = object.__new__(ui_win.WinPureBackend)
    bk.gallery_dir = tmp_path
    bk._pos_m = [0.0, 0.0]
    bk._has_fei_anchor = False
    bk._last_beam_shift_m = None
    bk._last_fei_size_px = None
    bk._last_snap = None
    bk._acquire_btn_cache = None
    bk._last_state_at = ui_win.time.monotonic()        # a reading of this backend's, just now (2026.12.22.8)
    bk._last_state = {
        "instrument_mode": "Operational", "operational_mode": "LiveSem", "busy": None,
        "detector": "All", "averaging": "High", "acquire_size_px": [1920, 1080],
        "presets": {"acquire_size_choices": [[960, 540], [1920, 1080]]},
    }
    snaps = {"n": 0}
    bk._snapshot = lambda: (snaps.__setitem__("n", snaps["n"] + 1) or ({"hwnd": 1, "pid": 1, "title": "Phenom"}, [], []))
    st_hit = bk.set_presets(detector="All", size_px=[1920, 1080], averaging=16, trust_cached=True)
    assert snaps["n"] == 0 and st_hit["detector"] == "All"

    # 3. move_stage performs 1 read_state() (not 2) and throttles publish()
    reads = {"n": 0}
    pubs = []
    keys = []

    class FakeWin:
        def focus_window(self, _h):
            return True

        def send_key(self, vk, extended=False):
            keys.append((vk, False))
            return 2

        def send_ctrl_key(self, vk, extended=False):
            keys.append((vk, True))
            return 4

    bk.win = FakeWin()
    bk._window = lambda: {"hwnd": 1, "pid": 1, "title": "Phenom"}
    bk.read_state = lambda: (
        reads.__setitem__("n", reads["n"] + 1)
        or {"instrument_mode": "Operational", "operational_mode": "LiveSem", "hfw_m": 500e-6,
            "drawer_open": False, "acquire_size_px": [960, 540], "wd_m": 7.1e-3}
    )
    res = bk.move_stage(400e-6, -225e-6, y_aspect=0.5625, settle_s=0.0, publish=pubs.append)
    assert reads["n"] == 1
    assert res["steps_sent"] == 8
    assert len(pubs) == 2  # step 1 and final step (throttled instead of 8 writes)
    # 2026.12.22.8: Esc before the one reading and before the pass, so no Databar Edit takes the Arrows
    esc = [n for n, (vk, _) in enumerate(keys) if vk == ui_win.VK_ESCAPE]
    assert len(esc) == 2 and esc[0] == 0 and all(vk != ui_win.VK_ESCAPE for vk, _ in keys[esc[1] + 1:])


def test_tooltip_and_navcam_menu_finders():
    # Visible Qt Quick ToolTip (BRKRSPC-SEM2 2026-12-22 23:44)
    assert ui_map.find_tooltip([
        {"type": "ToolTip", "name": "Old", "offscreen": True},
        {"type": "ToolTip", "name": "Start imaging", "offscreen": False},
    ]) == "Start imaging"
    assert ui_map.find_tooltip([{"type": "ToolTip", "name": "Start imaging", "offscreen": True}]) is None

    eject = [0, 0, 50, 50]
    # Priority 1: explicit 'Move to NavCam' item
    assert ui_map.find_navcam_menu_target([
        {"type": "MenuItem", "name": "Move to NavCam", "offscreen": False, "rect": [52, 0, 180, 50]},
    ], eject) == (142, 25, "item")
    # Priority 2: single-row visible Menu container strictly to the right of SemEjectButton
    assert ui_map.find_navcam_menu_target([
        {"type": "Menu", "class": "QQuickPopupItem", "name": "", "offscreen": False, "rect": [50, 0, 200, 52]},
    ], eject) == (150, 26, "menu")
    # Refuses offscreen, overlapping SemEjectButton, or multi-row menus
    assert ui_map.find_navcam_menu_target([
        {"type": "Menu", "class": "QQuickPopupItem", "offscreen": True, "rect": [50, 0, 200, 52]},
        {"type": "Menu", "class": "QQuickPopupItem", "offscreen": False, "rect": [10, 0, 200, 52]},
        {"type": "Menu", "class": "QQuickPopupItem", "offscreen": False, "rect": [50, 0, 200, 180]},
    ], eject) is None


def test_win_activate_verifies_start_imaging_tooltip_and_refuses_wrong_tooltip(monkeypatch):
    """WinPureBackend.activate clicks EjectButton ONLY in StandbyOrUnloaded after hovering 'Start imaging'."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    stby_nodes = [
        {"type": "Button", "class": "EjectButton_QMLTYPE_483", "class_base": "EjectButton", "offscreen": False, "rect": [0, 0, 50, 50]},
        {"type": "Button", "class": "SettingsButton_QMLTYPE_485", "class_base": "SettingsButton", "offscreen": False, "rect": [0, 58, 50, 50]},
    ]
    moving_nodes = [
        {"type": "Text", "name": "<h2>Moving to NavCam</h2><br><h3>0:02</h3>", "offscreen": False},
    ]
    nav_nodes = [
        {"type": "Button", "class": "MoveToSemButton_QMLTYPE_475", "class_base": "MoveToSemButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class": "NavCamFocusButton_QMLTYPE_470", "class_base": "NavCamFocusButton", "offscreen": False, "rect": [0, 1391, 50, 50]},
    ]

    def _make_bk(tooltip_name):
        bk = object.__new__(ui_win.WinPureBackend)
        bk._last_snap = None
        bk._last_state = None
        bk._last_state_at = 0.0
        bk._pos_m = [0.0, 0.0]
        bk._has_fei_anchor = False
        bk._last_fei_pos_m = None
        bk._last_beam_shift_m = None
        bk._last_fei_size_px = None
        bk.gallery_dir = "."
        bk._wd_hfw_ceiling = None

        clicks = []
        hovers = []
        state = {"phase": "stby", "hovered": False, "reads_after_click": 0}

        class FakeWin:
            def focus_window(self, _h):
                return True

            def send_key(self, _vk, extended=False):
                return 2

            def hover_screen(self, x, y, *, expected_pid=None, target_hwnd=None):
                hovers.append((x, y))
                state["hovered"] = True
                return {"prev": (500, 500), "lowered": None}

            def release_hover(self, _st):
                state["hovered"] = False

            def click_screen(self, x, y, *, expected_pid=None, target_hwnd=None, button="left", restore_cursor=True):
                clicks.append((x, y, button))
                state["phase"] = "waking"
                return {"x": x, "y": y, "button": button}

        class FakeUIA:
            def snapshot(self, _hwnd):
                if state["phase"] == "stby":
                    nodes = list(stby_nodes)
                    if state["hovered"] and tooltip_name:
                        nodes.append({"type": "ToolTip", "name": tooltip_name, "offscreen": False})
                    return nodes, [None] * len(nodes)
                state["reads_after_click"] += 1
                if state["reads_after_click"] == 1:
                    return list(moving_nodes), [None]
                return list(nav_nodes), [None, None]

        bk.win = FakeWin()
        bk._window = lambda: {"hwnd": 1, "pid": 42, "title": "Phenom User Interface"}
        bk._get_uia = lambda: FakeUIA()
        return bk, clicks, hovers

    # 1) Verified 'Start imaging' and 'Move to NavCam' tooltips -> click EjectButton at (25, 25) -> LiveNavCam
    for wake_tip in ("Start imaging", "Move to NavCam"):
        bk_ok, clicks_ok, hovers_ok = _make_bk(wake_tip)
        st = bk_ok.activate(timeout_s=10.0)
        assert hovers_ok == [(25, 25)]
        assert clicks_ok == [(25, 25, "left")]
        assert st["instrument_mode"] == "Operational" and st["operational_mode"] == "LiveNavCam"

    # 2) Wrong tooltip ('Eject') or missing tooltip -> refuses WITHOUT ever clicking EjectButton
    bk_bad, clicks_bad, _ = _make_bk("Eject sample")
    with pytest.raises(RuntimeError, match="Start imaging"):
        bk_bad.activate(timeout_s=5.0)
    assert clicks_bad == []


def test_win_select_navcam_right_clicks_semeject_and_refuses_blind_click(monkeypatch):
    """WinPureBackend.select_navcam right-clicks SemEjectButton, clicks 'Move to NavCam' popup, never left-clicks eject."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    sem_nodes = _sem_live_nodes()
    nav_nodes = [
        {"type": "Button", "class": "MoveToSemButton_QMLTYPE_475", "class_base": "MoveToSemButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class": "NavCamFocusButton_QMLTYPE_470", "class_base": "NavCamFocusButton", "offscreen": False, "rect": [0, 1391, 50, 50]},
    ]

    def _make_bk(menu_opens: bool):
        bk = object.__new__(ui_win.WinPureBackend)
        bk._last_snap = None
        bk._last_state = None
        bk._last_state_at = 0.0
        bk._pos_m = [0.0, 0.0]
        bk._has_fei_anchor = False
        bk._last_fei_pos_m = None
        bk._last_beam_shift_m = None
        bk._last_fei_size_px = None
        bk.gallery_dir = "."
        bk._wd_hfw_ceiling = None

        clicks = []
        keys = []
        state = {"menu": False, "nav": False}

        class FakeWin:
            def focus_window(self, _h):
                return True

            def send_key(self, vk, extended=False):
                keys.append(vk)
                return 2

            def click_screen(self, x, y, *, expected_pid=None, target_hwnd=None, button="left", restore_cursor=True):
                clicks.append((x, y, button))
                if button == "right" and menu_opens:
                    state["menu"] = True
                elif button == "left" and x > 50:
                    state["menu"] = False
                    state["nav"] = True
                return {"x": x, "y": y, "button": button, "prev_cursor": (400, 400)}

        class FakeUIA:
            def snapshot(self, _hwnd):
                if state["nav"]:
                    return list(nav_nodes), [None, None]
                nodes = list(sem_nodes)
                if state["menu"]:
                    nodes.append({"type": "Menu", "class": "QQuickPopupItem", "name": "", "offscreen": False, "rect": [50, 0, 200, 50]})
                return nodes, [None] * len(nodes)

        bk.win = FakeWin()
        bk._window = lambda: {"hwnd": 1, "pid": 42, "title": "Phenom User Interface"}
        bk._get_uia = lambda: FakeUIA()
        return bk, clicks, keys

    # 1) Right-clicks SemEjectButton (25, 25), then left-clicks popup menu strictly to its right (150, 25) -> LiveNavCam
    bk_ok, clicks_ok, _ = _make_bk(menu_opens=True)
    st = bk_ok.select_navcam(timeout_s=10.0)
    assert clicks_ok == [(25, 25, "right"), (150, 25, "left")]
    assert st["operational_mode"] == "LiveNavCam"

    # 2) If right-click fails to open the popup menu: sends Esc and raises without any blind left-click
    bk_fail, clicks_fail, keys_fail = _make_bk(menu_opens=False)
    with pytest.raises(RuntimeError, match="Move to NavCam"):
        bk_fail.select_navcam(timeout_s=5.0)
    assert clicks_fail == [(25, 25, "right")]
    assert ui_win.VK_ESCAPE in keys_fail


def test_win_select_sem_and_navcam_mask_teardown_standby_flicker(monkeypatch):
    """Live regression (BRKRSPC-SEM2 2026-12-23 run_20261223_005734_68cab3 & run_20261223_005918_9db67d):
    Phenom UI briefly shows (EjectButton, SettingsButton) with no Databar while entering/exiting Moving to SEM
    and Moving to NavCam. select_sem/select_navcam must never publish StandbyOrUnloaded during that flicker."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    stby_flicker = [
        {"type": "Button", "class": "EjectButton_QMLTYPE_483", "class_base": "EjectButton", "offscreen": False, "rect": [0, 0, 50, 50]},
        {"type": "Button", "class": "SettingsButton_QMLTYPE_485", "class_base": "SettingsButton", "offscreen": False, "rect": [0, 58, 50, 50]},
    ]
    nav_nodes = [
        {"type": "Button", "class": "MoveToSemButton_QMLTYPE_475", "class_base": "MoveToSemButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "class": "NavCamFocusButton_QMLTYPE_470", "class_base": "NavCamFocusButton", "offscreen": False, "rect": [0, 1391, 50, 50]},
    ]
    sem_nodes = _sem_live_nodes()

    def _run_switch(kind: str):
        bk = object.__new__(ui_win.WinPureBackend)
        bk._last_snap = None
        bk._last_state = None
        bk._last_state_at = 0.0
        bk._pos_m = [0.0, 0.0]
        bk._has_fei_anchor = False
        bk._last_fei_pos_m = None
        bk._last_beam_shift_m = None
        bk._last_fei_size_px = None
        bk.gallery_dir = "."
        bk._wd_hfw_ceiling = None

        if kind == "sem":
            seq = [
                nav_nodes,        # initial snap
                nav_nodes,        # _find_toolbar_button(MoveToSemButton)
                stby_flicker,     # teardown flicker before 'Moving to SEM'
                [{"type": "Text", "name": "<h2>Moving to SEM</h2><br><h3>0:15</h3>", "offscreen": False}],
                stby_flicker,     # teardown flicker after 'Moving to SEM'
                sem_nodes,        # LiveSem reached
                sem_nodes,        # final read_state
            ]
        else:
            menu = list(sem_nodes) + [
                {"type": "Menu", "class": "QQuickPopupItem", "name": "", "offscreen": False, "rect": [50, 0, 200, 50]}
            ]
            seq = [
                sem_nodes,        # initial snap
                sem_nodes,        # _find_toolbar_button(SemEjectButton)
                menu,             # right-click popup open
                stby_flicker,     # teardown flicker before 'Moving to NavCam'
                [{"type": "Text", "name": "<h2>Moving to NavCam</h2><br><h3>0:17</h3>", "offscreen": False}],
                stby_flicker,     # teardown flicker after 'Moving to NavCam'
                nav_nodes,        # LiveNavCam reached
                nav_nodes,        # final read_state
            ]
        idx = {"i": 0}
        pubs = []

        class FakeWin:
            def focus_window(self, _h):
                return True

            def send_key(self, _vk, extended=False):
                return 2

            def click_screen(self, x, y, *, expected_pid=None, target_hwnd=None, button="left", restore_cursor=True):
                return {"x": x, "y": y, "button": button}

        class FakeUIA:
            def snapshot(self, _hwnd):
                nodes = seq[min(idx["i"], len(seq) - 1)]
                idx["i"] += 1
                return list(nodes), [None] * len(nodes)

        bk.win = FakeWin()
        bk._window = lambda: {"hwnd": 1, "pid": 42, "title": "Phenom User Interface"}
        bk._get_uia = lambda: FakeUIA()
        st = bk.select_sem(publish=pubs.append, timeout_s=10.0) if kind == "sem" else bk.select_navcam(publish=pubs.append, timeout_s=10.0)
        return st, pubs

    st_sem, pubs_sem = _run_switch("sem")
    assert st_sem["operational_mode"] == "LiveSem"
    assert pubs_sem and all(p["instrument_mode"] == "Operational" for p in pubs_sem)
    assert all(p["busy"] is not None for p in pubs_sem[:-1])

    st_nav, pubs_nav = _run_switch("nav")
    assert st_nav["operational_mode"] == "LiveNavCam"
    assert pubs_nav and all(p["instrument_mode"] == "Operational" for p in pubs_nav)
    assert all(p["busy"] is not None for p in pubs_nav[:-1])


def test_win_standby_opens_settings_clicks_standby_and_closes_dialog(monkeypatch):
    """WinPureBackend.standby clicks SettingsButton -> Standby (handles tab switch & optional confirm) -> StandbyOrUnloaded."""
    from phenom_translator import ui_win

    monkeypatch.setattr(ui_win.time, "sleep", lambda _s: None)

    sem_nodes = _sem_live_nodes()
    settings_other_tab = list(sem_nodes) + [
        {"type": "Button", "name": "Close", "offscreen": False, "rect": [1944, 1021, 64, 48]},
        {"type": "Text", "name": "Phenom", "offscreen": False, "rect": [590, 391, 55, 40]},
        {"type": "Text", "name": "Status", "offscreen": False, "rect": [737, 391, 63, 26]},
    ]
    settings_status = list(settings_other_tab) + [
        {"type": "Button", "name": "Standby", "offscreen": False, "rect": [769, 563, 82, 48]},
    ]
    stby_with_settings = [
        {"type": "Button", "class": "EjectButton_QMLTYPE_483", "class_base": "EjectButton", "offscreen": False, "rect": [0, 0, 50, 50]},
        {"type": "Button", "class": "SettingsButton_QMLTYPE_485", "class_base": "SettingsButton", "offscreen": False, "rect": [0, 58, 50, 50]},
        {"type": "Button", "name": "Close", "offscreen": False, "rect": [1944, 1021, 64, 48]},
    ]
    stby_clean = stby_with_settings[:2]

    bk = object.__new__(ui_win.WinPureBackend)
    bk._last_snap = None
    bk._last_state = None
    bk._last_state_at = 0.0
    bk._pos_m = [0.0, 0.0]
    bk._has_fei_anchor = False
    bk._last_fei_pos_m = None
    bk._last_beam_shift_m = None
    bk._last_fei_size_px = None
    bk.gallery_dir = "."
    bk._wd_hfw_ceiling = None

    clicks = []
    phase = {"step": "sem"}

    class FakeWin:
        def focus_window(self, _h):
            return True

        def send_key(self, _vk, extended=False):
            return 2

        def click_screen(self, x, y, *, expected_pid=None, target_hwnd=None, button="left", restore_cursor=True):
            clicks.append((x, y))
            if (x, y) == (25, 83):          # SettingsButton
                phase["step"] = "settings_other"
            elif (x, y) == (617, 411):      # Phenom tab
                phase["step"] = "settings_status"
            elif (x, y) == (810, 587):      # Standby button
                phase["step"] = "confirm"
            elif (x, y) == (1250, 720):     # Optional Yes confirm button
                phase["step"] = "stby_open"
            elif (x, y) == (1976, 1045):    # Close Settings button
                phase["step"] = "stby_clean"
            return {"x": x, "y": y}

    class FakeUIA:
        def snapshot(self, _hwnd):
            p = phase["step"]
            if p == "sem":
                nodes = sem_nodes
            elif p == "settings_other":
                nodes = settings_other_tab
            elif p == "settings_status":
                nodes = settings_status
            elif p == "confirm":
                nodes = list(settings_status) + [
                    {"type": "Button", "name": "Yes", "offscreen": False, "rect": [1200, 700, 100, 40]}
                ]
            elif p == "stby_open":
                nodes = stby_with_settings
            else:
                nodes = stby_clean
            return list(nodes), [None] * len(nodes)

    bk.win = FakeWin()
    bk._window = lambda: {"hwnd": 1, "pid": 42, "title": "Phenom User Interface"}
    bk._get_uia = lambda: FakeUIA()

    pubs = []
    st = bk.standby(publish=pubs.append, timeout_s=10.0)
    assert st["instrument_mode"] == "StandbyOrUnloaded"
    assert clicks == [(25, 83), (617, 411), (810, 587), (1250, 720), (1976, 1045)]


def test_sanitize_label_and_empty_databar_label():
    assert ui_map.sanitize_label("coffee bean / section: 1?") == "coffee_bean_section_1"
    assert ui_map.sanitize_label("  a" * 30) and len(ui_map.sanitize_label("a" * 80)) == 48
    assert ui_map.sanitize_label("///:::") == ""
    nodes = [
        {"type": "Edit", "value": "830", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": " ×", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": "844", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": " µm", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": "7.129", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": " mm", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": "", "ancestry": "Pane.Databar"},
        {"type": "Edit", "value": "", "ancestry": "Pane.Databar"},
    ]
    ed = ui_map.find_databar_edits(nodes)
    assert "label" in ed and ed["label"]["value"] == ""
