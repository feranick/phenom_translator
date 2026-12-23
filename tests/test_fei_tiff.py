"""Tests for fei_tiff.py: Phenom Pure FeiImage XML (tag 34683) parsing and databar cropping."""
from __future__ import annotations

import numpy as np
import pytest
import tifffile

from phenom_translator import fei_tiff

# Anonymized real FeiImage XML layout verified on BRKRSPC-SEM2 (Ni-post-flash26.tiff, 2026-12-21)
SAMPLE_PURE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<FeiImage xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <databarHeight>135</databarHeight>
  <databarFields>4091</databarFields>
  <databarLabel>Ni-post-flash</databarLabel>
  <displayWidth>0.699</displayWidth>
  <pixelWidth unit="nm">329.243</pixelWidth>
  <pixelHeight unit="nm">329.243</pixelHeight>
  <time>2026-12-20T21:26:28</time>
  <integrations>16</integrations>
  <cropHint>
    <left>0</left>
    <top>0</top>
    <right>3840</right>
    <bottom>2160</bottom>
  </cropHint>
  <samplePosition>
    <x>0.000830192</x>
    <y>0.000374246</y>
  </samplePosition>
  <appliedContrast>0.430178</appliedContrast>
  <appliedBrightness>0.396323</appliedBrightness>
  <samplePressureEstimate>1</samplePressureEstimate>
  <acquisition>
    <scan>
      <dwellTime unit="ns">200</dwellTime>
      <spotSize>4.3</spotSize>
      <spotPresetName>Point</spotPresetName>
      <rotation>0</rotation>
      <detector>bsd-all</detector>
      <beamShift>
        <x>1.91635e-07</x>
        <y>-7.54248e-07</y>
      </beamShift>
      <highVoltage unit="kV">-10</highVoltage>
      <emissionCurrent unit="uA">40.3</emissionCurrent>
      <scanCenter><x>0</x><y>0</y></scanCenter>
      <scanScale>1</scanScale>
    </scan>
  </acquisition>
  <workingDistance unit="mm">7.09153</workingDistance>
  <instrument>
    <type>Phenom</type>
    <softwareVersion>6.8.2.rel</softwareVersion>
    <uniqueID>MVE093710-60515-S</uniqueID>
    <edition>G6 Phenom Pure2019</edition>
    <sampleHolder><type>1</type><id>01cb282f1f000063</id></sampleHolder>
  </instrument>
  <applicationID>Phenom User Interface 1.10.6-rel</applicationID>
  <PPI><version>1.22.0_release</version></PPI>
</FeiImage>"""


def test_parse_real_pure_xml():
    m = fei_tiff.parse_fei_xml(SAMPLE_PURE_XML)
    assert m["databar_height"] == 135
    assert m["crop_hint"] == [0, 0, 3840, 2160]
    assert m["databar_label"] == "Ni-post-flash"
    assert m["pixel_m"] == pytest.approx([329.243e-9, 329.243e-9], rel=1e-6)
    assert m["stage_m"] == pytest.approx([0.000830192, 0.000374246], rel=1e-6)
    assert m["beam_shift_m"] == pytest.approx([1.91635e-7, -7.54248e-7], rel=1e-6)
    assert m["wd_m"] == pytest.approx(7.09153e-3, rel=1e-6)
    assert m["kv"] == pytest.approx(10.0)
    assert m["high_tension_v"] == pytest.approx(-10000.0)
    assert m["spot"] == pytest.approx(4.3)
    assert m["spot_preset"] == "Point"
    assert m["frames"] == 16
    assert m["dwell_s"] == pytest.approx(200e-9)
    assert m["detector"] == "All"
    assert m["detector_raw"] == "bsd-all"
    assert m["contrast"] == pytest.approx(0.430178)
    assert m["brightness"] == pytest.approx(0.396323)
    assert m["pressure_pa"] == pytest.approx(1.0)
    assert m["emission_a"] == pytest.approx(40.3e-6)
    assert m["instrument_id"] == "MVE093710-60515-S"
    assert m["edition"] == "G6 Phenom Pure2019"
    assert m["application_id"] == "Phenom User Interface 1.10.6-rel"
    assert m["holder_type"] == 1
    assert m["holder_id"] == "01cb282f1f000063"


def test_detector_normalisation():
    assert fei_tiff.normalise_detector("bsd-all") == "All"
    assert fei_tiff.normalise_detector("bsd-topo") == "Topo"
    assert fei_tiff.normalise_detector("BSD 45°") == "Topo"
    assert fei_tiff.normalise_detector("SED") == "Sed"


def test_read_fei_tiff_crops_databar_and_roundtrips(tmp_path):
    w, h, dh = 320, 180, 24
    img = np.full((h, w), 140, dtype=np.uint8)
    bar = np.full((dh, w), 10, dtype=np.uint8)
    full = np.vstack([img, bar])
    xml = fei_tiff.build_fei_xml({
        "width": w, "height": h, "databar_height": dh,
        "crop_hint": [0, 0, w, h],
        "pixel_m": [250e-9, 250e-9],
        "stage_m": [1.2e-4, -3.4e-4],
        "beam_shift_m": [2e-6, -1e-6],
        "kv": 5.3, "spot": 3.3, "spot_preset": "Image",
        "wd_m": 6.8e-3, "frames": 4, "detector": "Topo",
    })
    p = tmp_path / "sample01.tiff"
    tifffile.imwrite(str(p), full, extratags=[(fei_tiff.FEI_TAG, "s", 0, xml, True)])

    assert "<FeiImage>" in (fei_tiff.extract_fei_xml(p) or "")

    cropped = fei_tiff.read_fei_tiff(p, crop=True)
    assert cropped["array"].shape == (h, w)
    assert cropped["full_shape"] == [h + dh, w]
    assert int(cropped["array"].min()) == 140
    assert cropped["meta"]["kv"] == pytest.approx(5.3)
    assert cropped["meta"]["spot"] == pytest.approx(3.3)
    assert cropped["meta"]["detector"] == "Topo"
    assert cropped["meta"]["frames"] == 4
    assert cropped["meta"]["hfw_m"] == pytest.approx(w * 250e-9)

    uncropped = fei_tiff.read_fei_tiff(p, crop=False)
    assert uncropped["array"].shape == (h + dh, w)


def test_crop_databar_fallback_without_crop_hint():
    arr = np.zeros((200, 100), dtype=np.uint8)
    out = fei_tiff.crop_databar(arr, {"databar_height": 20})
    assert out.shape == (180, 100)


def test_read_lzw_compressed_fei_tiff_without_imagecodecs(tmp_path):
    """Phenom Pure writes LZW-compressed TIFFs (comp=5); Pillow fallback decodes them cleanly."""
    from PIL import Image

    w, h, dh = 160, 90, 12
    full = np.vstack([np.full((h, w), 175, dtype=np.uint8), np.full((dh, w), 5, dtype=np.uint8)])
    xml = fei_tiff.build_fei_xml({"width": w, "height": h, "databar_height": dh,
                                  "crop_hint": [0, 0, w, h], "kv": 10.0, "detector": "All"})
    p = tmp_path / "lzw_pure.tiff"
    Image.fromarray(full).save(str(p), compression="tiff_lzw", tiffinfo={fei_tiff.FEI_TAG: xml})

    out = fei_tiff.read_fei_tiff(p, crop=True)
    assert out["array"].shape == (h, w)
    assert out["full_shape"] == [h + dh, w]
    assert int(out["array"].mean()) == 175
    assert out["meta"]["kv"] == pytest.approx(10.0)


def test_detector_normalisation_angles_and_single_open_pillow_lzw(tmp_path, monkeypatch):
    """BSD 0°/270° and bsd-northsouth/eastwest normalize consistently, and LZW TIFFs decode in 1 Pillow open."""
    from PIL import Image

    assert fei_tiff.normalise_detector("BSD 0°") == "NorthSouth"
    assert fei_tiff.normalise_detector("BSD 270°") == "EastWest"
    assert fei_tiff.normalise_detector("bsd-northsouth") == "NorthSouth"
    assert fei_tiff.normalise_detector("bsd-eastwest") == "EastWest"
    assert fei_tiff.parse_fei_xml(fei_tiff.build_fei_xml({"detector": "EastWest"}))["detector"] == "EastWest"
    assert fei_tiff.parse_fei_xml(fei_tiff.build_fei_xml({"detector": "NorthSouth"}))["detector"] == "NorthSouth"

    w, h, dh = 96, 64, 8
    full = np.vstack([np.full((h, w), 160, dtype=np.uint8), np.full((dh, w), 5, dtype=np.uint8)])
    xml = fei_tiff.build_fei_xml({"width": w, "height": h, "databar_height": dh,
                                  "crop_hint": [0, 0, w, h], "kv": 5.3, "detector": "EastWest"})
    p = tmp_path / "lzw_fast.tiff"
    Image.fromarray(full).save(str(p), compression="tiff_lzw", tiffinfo={fei_tiff.FEI_TAG: xml})

    def _forbid_tifffile(*_a, **_kw):
        raise AssertionError("tifffile.TiffFile should not be called on standard LZW FeiImage TIFFs")

    monkeypatch.setattr(tifffile, "TiffFile", _forbid_tifffile)
    assert "<FeiImage>" in (fei_tiff.extract_fei_xml(p) or "")
    out = fei_tiff.read_fei_tiff(p, crop=True)
    assert out["array"].shape == (h, w)
    assert out["meta"]["detector"] == "EastWest"
    assert out["meta"]["kv"] == pytest.approx(5.3)

