"""fei_tiff.py — read Phenom Pure TIFF files and their FeiImage XML metadata (tag 34683).

Images acquired through the Phenom User Interface (`AcquireButton`) are saved as LZW-compressed 8-bit grayscale
TIFFs with the Phenom databar burned into the bottom rows (e.g. 3840 x 2295 = 3840 x 2160 image + 135 px databar)
and rich XML metadata in TIFF tag 34683 (`<FeiImage>`), including:
  - pixelWidth / pixelHeight (nm)
  - samplePosition x, y (m) and beamShift x, y (m)
  - workingDistance (mm), highVoltage (kV, signed negative), spotSize & spotPresetName
  - dwellTime (ns), integrations, detector, appliedContrast, appliedBrightness, samplePressureEstimate
  - databarHeight and cropHint (left, top, right, bottom)
  - instrument uniqueID, edition, softwareVersion, applicationID, sampleHolder type & id

For analysis, previews and SNR checks, `read_fei_tiff(..., crop=True)` strips the databar rows using `cropHint`
(or `databarHeight`), while `UiAdapter.save()` copies the original Phenom TIFF untouched so full metadata stays on
disk. Verified against Ni-post-flash26.tiff and Ni-post-flash27.tiff from BRKRSPC-SEM2 (2026-12-21).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

FEI_TAG = 34683

_DETECTOR_MAP = {
    "bsd-all": "All",
    "all": "All",
    "bsd full": "All",
    "bsd-topo": "Topo",
    "topo": "Topo",
    "bsd topo": "Topo",
    "bsd 45°": "Topo",
    "bsd 0°": "NorthSouth",
    "northsouth": "NorthSouth",
    "bsd-northsouth": "NorthSouth",
    "bsd-ns": "NorthSouth",
    "bsd 270°": "EastWest",
    "eastwest": "EastWest",
    "bsd-eastwest": "EastWest",
    "bsd-ew": "EastWest",
    "sed": "Sed",
    "mix": "Mix",
}
_BSD_ANGLE_RE = re.compile(r"bsd\s*(-?\d+(?:\.\d+)?)\s*(?:\u00b0|deg)?\b", re.I)

_LEN_SCALE = {"m": 1.0, "mm": 1e-3, "um": 1e-6, "µm": 1e-6, "μm": 1e-6, "nm": 1e-9}
_TIME_SCALE = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ns": 1e-9}
_VOLT_SCALE = {"v": 1.0, "kv": 1e3}
_CURR_SCALE = {"a": 1.0, "ma": 1e-3, "ua": 1e-6, "µa": 1e-6, "μa": 1e-6, "na": 1e-9}


def _float(el: ET.Element | None) -> float | None:
    if el is None or el.text is None:
        return None
    try:
        return float(el.text.strip())
    except ValueError:
        return None


def _int(el: ET.Element | None) -> int | None:
    v = _float(el)
    return int(round(v)) if v is not None else None


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    s = el.text.strip()
    return s or None


def _unit_val(el: ET.Element | None, table: dict[str, float], default_unit: str) -> float | None:
    v = _float(el)
    if v is None:
        return None
    u = ((el.attrib.get("unit") if el is not None else None) or default_unit).strip().lower()
    return v * table.get(u, table[default_unit])


def _xy(parent: ET.Element | None) -> list[float] | None:
    if parent is None:
        return None
    x, y = _float(parent.find("x")), _float(parent.find("y"))
    return [x, y] if x is not None and y is not None else None


def normalise_detector(raw: str | None) -> str | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in _DETECTOR_MAP:
        return _DETECTOR_MAP[low]
    m_ang = _BSD_ANGLE_RE.search(raw)
    if m_ang:
        ang = float(m_ang.group(1)) % 360.0
        if min(ang, 360.0 - ang) <= 5.0:
            return "NorthSouth"
        if abs(ang - 270.0) <= 5.0:
            return "EastWest"
        return "Topo"
    if "topo" in low or "45" in low:
        return "Topo"
    if "bsd" in low or "all" in low:
        return "All"
    if "sed" in low:
        return "Sed"
    return raw.strip()


def parse_fei_xml(xml_text: str) -> dict:
    """Parse Phenom `<FeiImage>` XML into phnt's standard metadata dict (SI units in keys: pixel_m, stage_m, wd_m)."""
    if not xml_text:
        return {}
    s = xml_text.strip()
    i = s.find("<FeiImage")
    if i > 0:
        s = s[i:]
    j = s.rfind("</FeiImage>")
    if j != -1:
        s = s[: j + len("</FeiImage>")]
    try:
        root = ET.fromstring(s)
    except ET.ParseError:
        return {}

    meta: dict = {}
    dh = _int(root.find("databarHeight"))
    if dh is not None:
        meta["databar_height"] = dh
    lbl = _text(root.find("databarLabel"))
    if lbl is not None:
        meta["databar_label"] = lbl

    ch = root.find("cropHint")
    if ch is not None:
        box = [_int(ch.find(k)) for k in ("left", "top", "right", "bottom")]
        if all(v is not None for v in box):
            meta["crop_hint"] = box

    px = _unit_val(root.find("pixelWidth"), _LEN_SCALE, "nm")
    py = _unit_val(root.find("pixelHeight"), _LEN_SCALE, "nm")
    if px is not None:
        meta["pixel_m"] = [px, py if py is not None else px]

    pos = _xy(root.find("samplePosition"))
    if pos is not None:
        meta["stage_m"] = pos

    wd = _unit_val(root.find("workingDistance"), _LEN_SCALE, "mm")
    if wd is not None:
        meta["wd_m"] = wd

    integ = _int(root.find("integrations"))
    if integ is not None:
        meta["frames"] = integ

    for tag, key in (("appliedContrast", "contrast"), ("appliedBrightness", "brightness"),
                     ("samplePressureEstimate", "pressure_pa")):
        v = _float(root.find(tag))
        if v is not None:
            meta[key] = v

    ts = _text(root.find("time"))
    if ts is not None:
        meta["time"] = ts

    scan = root.find("./acquisition/scan")
    if scan is not None:
        dwell = _unit_val(scan.find("dwellTime"), _TIME_SCALE, "ns")
        if dwell is not None:
            meta["dwell_s"] = dwell
        sp = _float(scan.find("spotSize"))
        if sp is not None:
            meta["spot"] = sp
        sp_name = _text(scan.find("spotPresetName"))
        if sp_name is not None:
            meta["spot_preset"] = sp_name
        hv_v = _unit_val(scan.find("highVoltage"), _VOLT_SCALE, "kv")
        if hv_v is not None:
            meta["high_tension_v"] = hv_v
            meta["kv"] = round(abs(hv_v) / 1000.0, 4)
        em_a = _unit_val(scan.find("emissionCurrent"), _CURR_SCALE, "ua")
        if em_a is not None:
            meta["emission_a"] = em_a
        det_raw = _text(scan.find("detector"))
        if det_raw is not None:
            meta["detector_raw"] = det_raw
            meta["detector"] = normalise_detector(det_raw)
        bs = _xy(scan.find("beamShift"))
        if bs is not None:
            meta["beam_shift_m"] = bs
        sc = _xy(scan.find("scanCenter"))
        if sc is not None:
            meta["scan_center"] = sc
        ss = _float(scan.find("scanScale"))
        if ss is not None:
            meta["scan_scale"] = ss
        rot = _float(scan.find("rotation"))
        if rot is not None:
            meta["rotation_rad"] = rot

    inst = root.find("instrument")
    if inst is not None:
        for tag, key in (("uniqueID", "instrument_id"), ("edition", "edition"),
                         ("softwareVersion", "software_version")):
            v = _text(inst.find(tag))
            if v is not None:
                meta[key] = v
        sh = inst.find("sampleHolder")
        if sh is not None:
            ht = _int(sh.find("type"))
            hid = _text(sh.find("id"))
            if ht is not None:
                meta["holder_type"] = ht
            if hid is not None:
                meta["holder_id"] = hid

    app = _text(root.find("applicationID"))
    if app is not None:
        meta["application_id"] = app
    ppi = _text(root.find("./PPI/version"))
    if ppi is not None:
        meta["ppi_version"] = ppi

    return meta


def _decode_tag(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).rstrip(b"\x00").decode("utf-8", errors="replace")
    if hasattr(val, "tobytes"):
        return val.tobytes().rstrip(b"\x00").decode("utf-8", errors="replace")
    return str(val)


def extract_fei_xml(path: str | Path) -> str | None:
    """Read tag 34683 (`FeiImage` XML) from a TIFF file without decompressing pixels, or None if absent."""
    try:
        from PIL import Image
        with Image.open(str(path)) as im:
            raw = getattr(im, "tag_v2", None)
            if raw is not None and FEI_TAG in raw:
                txt = _decode_tag(raw.get(FEI_TAG))
                if txt and "<FeiImage" in txt:
                    return txt
    except Exception:  # noqa: BLE001 - fall back to tifffile (e.g. multi-page TIFF)
        pass
    import tifffile

    with tifffile.TiffFile(str(path)) as tf:
        for page in tf.pages:
            tag = page.tags.get(FEI_TAG)
            if tag is not None:
                txt = _decode_tag(tag.value)
                if txt and "<FeiImage" in txt:
                    return txt
    return None


def read_fei_meta(path: str | Path) -> dict:
    """Read and parse only tag 34683 (`FeiImage` XML) without decompressing image pixels."""
    xml = extract_fei_xml(path)
    return parse_fei_xml(xml) if xml else {}


def crop_databar(arr: np.ndarray, meta: dict) -> np.ndarray:
    """Return the image area above the Phenom databar using `crop_hint` (preferred) or `databar_height`."""
    if arr.ndim < 2:
        return arr
    h, w = arr.shape[:2]
    hint = meta.get("crop_hint")
    if isinstance(hint, (list, tuple)) and len(hint) == 4:
        left, top, right, bottom = (int(v) for v in hint)
        if 0 <= left < right <= w and 0 <= top < bottom <= h:
            return arr[top:bottom, left:right].copy()
    dh = meta.get("databar_height")
    if isinstance(dh, int) and 0 < dh < h:
        return arr[: h - dh, :].copy()
    return arr


def read_fei_tiff(path: str | Path, *, crop: bool = True, meta: dict | None = None) -> dict:
    """Load a Phenom TIFF and its FeiImage XML into phnt's acquisition dict shape (`kind`, `array`, `meta`, `tiff_path`).

    Uses a single-open Pillow fast path (decodes Phenom Pure's LZW-compressed TIFFs and reads tag 34683 in one open
    without throwing an LZW `ValueError` in `tifffile` or opening the file twice), falling back to `tifffile` only
    when Pillow cannot decode the file or expose tag 34683.
    """
    import numpy as np

    p = Path(path)
    xml_text = None
    arr = None
    try:
        from PIL import Image
        with Image.open(str(p)) as im:
            if meta is None:
                raw = getattr(im, "tag_v2", None)
                if raw is not None and FEI_TAG in raw:
                    xml_text = _decode_tag(raw.get(FEI_TAG))
            arr = np.asarray(im)
    except Exception:  # noqa: BLE001
        arr = None
    if arr is None or (meta is None and not xml_text):
        import tifffile
        with tifffile.TiffFile(str(p)) as tf:
            page = tf.pages[0]
            if meta is None and not xml_text:
                tag = page.tags.get(FEI_TAG)
                if tag is not None:
                    xml_text = _decode_tag(tag.value)
            if arr is None:
                try:
                    arr = page.asarray()
                except ValueError:
                    from PIL import Image
                    with Image.open(str(p)) as im:
                        arr = np.asarray(im)
    parsed = dict(meta) if meta is not None else (parse_fei_xml(xml_text) if xml_text else {})
    full_shape = list(arr.shape)
    out_arr = crop_databar(arr, parsed) if crop else arr
    if parsed.get("pixel_m") and out_arr.ndim >= 2:
        parsed["hfw_m"] = parsed["pixel_m"][0] * out_arr.shape[1]
    return {
        "kind": "sem",
        "array": out_arr,
        "full_shape": full_shape,
        "meta": parsed,
        "tiff_path": str(p),
        "raw": None,
    }


def build_fei_xml(meta: dict) -> str:
    """Build a Phenom-compatible `<FeiImage>` XML string (used by FakeUiBackend and tests)."""
    px_m = (meta.get("pixel_m") or [200e-9, 200e-9])
    px_nm = float(px_m[0]) * 1e9
    py_nm = float(px_m[1] if len(px_m) > 1 else px_m[0]) * 1e9
    stage = meta.get("stage_m") or [0.0, 0.0]
    shift = meta.get("beam_shift_m") or [0.0, 0.0]
    wd_mm = float(meta.get("wd_m", 7.1e-3)) * 1e3
    kv_val = float(meta.get("kv", 10.0))
    spot_val = float(meta.get("spot", 4.3))
    spot_name = str(meta.get("spot_preset") or ("Image" if spot_val <= 3.6 else "Point"))
    dwell_ns = float(meta.get("dwell_s", 200e-9)) * 1e9
    frames = int(meta.get("frames", 4))
    det_key = meta.get("detector")
    det = str(meta.get("detector_raw") or {
        "Topo": "bsd-topo",
        "EastWest": "bsd-eastwest",
        "NorthSouth": "bsd-northsouth",
    }.get(det_key, "bsd-all"))
    dh = int(meta.get("databar_height", 0))
    hint = meta.get("crop_hint")
    w = int(hint[2]) if hint else int(meta.get("width", 960))
    h = int(hint[3]) if hint else int(meta.get("height", 540))
    pressure = float(meta.get("pressure_pa", 1.0))
    contrast = float(meta.get("contrast", 0.5))
    brightness = float(meta.get("brightness", 0.4))
    inst_id = str(meta.get("instrument_id") or "MVE093710-60515-S")
    edition = str(meta.get("edition") or "G6 Phenom Pure2019")
    app_id = str(meta.get("application_id") or "Phenom User Interface 1.10.6-rel")
    ts = str(meta.get("time") or "2026-12-21T10:00:00")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<FeiImage>\n"
        f"  <databarHeight>{dh}</databarHeight>\n"
        f"  <databarLabel>{meta.get('databar_label', 'sample')}</databarLabel>\n"
        f'  <pixelWidth unit="nm">{px_nm:.6g}</pixelWidth>\n'
        f'  <pixelHeight unit="nm">{py_nm:.6g}</pixelHeight>\n'
        f"  <time>{ts}</time>\n"
        f"  <integrations>{frames}</integrations>\n"
        f"  <cropHint><left>0</left><top>0</top><right>{w}</right><bottom>{h}</bottom></cropHint>\n"
        f"  <samplePosition><x>{float(stage[0]):.9g}</x><y>{float(stage[1]):.9g}</y></samplePosition>\n"
        f"  <appliedContrast>{contrast:.6f}</appliedContrast>\n"
        f"  <appliedBrightness>{brightness:.6f}</appliedBrightness>\n"
        f"  <samplePressureEstimate>{pressure:.4g}</samplePressureEstimate>\n"
        "  <acquisition><scan>\n"
        f'    <dwellTime unit="ns">{dwell_ns:.6g}</dwellTime>\n'
        f"    <spotSize>{spot_val:.4g}</spotSize>\n"
        f"    <spotPresetName>{spot_name}</spotPresetName>\n"
        f"    <rotation>{float(meta.get('rotation_rad', 0.0)):.6g}</rotation>\n"
        f"    <detector>{det}</detector>\n"
        f"    <beamShift><x>{float(shift[0]):.9g}</x><y>{float(shift[1]):.9g}</y></beamShift>\n"
        f'    <highVoltage unit="kV">{-abs(kv_val):.4g}</highVoltage>\n'
        '    <emissionCurrent unit="uA">40.3</emissionCurrent>\n'
        "    <scanCenter><x>0</x><y>0</y></scanCenter>\n"
        "    <scanScale>1</scanScale>\n"
        "  </scan></acquisition>\n"
        f'  <workingDistance unit="mm">{wd_mm:.6g}</workingDistance>\n'
        "  <instrument>\n"
        "    <type>Phenom</type>\n"
        "    <softwareVersion>6.8.2.rel</softwareVersion>\n"
        f"    <uniqueID>{inst_id}</uniqueID>\n"
        f"    <edition>{edition}</edition>\n"
        "    <sampleHolder><type>1</type><id>pure-single</id></sampleHolder>\n"
        "  </instrument>\n"
        f"  <applicationID>{app_id}</applicationID>\n"
        "</FeiImage>\n"
    )
