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
