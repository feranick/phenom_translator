"""2026.12.22.10: (1) the relief picture's and the 3D page's texture is stretched again for an 8-bit image (as before
2026.12.22.9), made once by the runner and passed back as is; (2) the AcquireButton's rectangle from the shallow
read only on SEM live's toolbar (LiveNavCam's has an enabled AcquireButton too)."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path

import numpy as np
from PIL import Image

from phenom_translator import overlay, relief, ui_map


def _image(h=600, w=800, lo=40, hi=200, seed=1):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    a = lo + (hi - lo) * (0.5 + 0.5 * np.sin(xx / 23.0) * np.cos(yy / 31.0))
    return np.clip(a + rng.normal(0, 3, a.shape), lo, hi).astype(np.uint8)


def test_an_8bit_texture_is_stretched_as_a_float_one():
    a = _image()
    t8 = np.asarray(relief._texture_u8(a, 1536))
    tf = np.asarray(relief._texture_u8(a.astype(float), 1536))
    assert np.array_equal(t8, tf)
    assert t8.min() == 0 and t8.max() == 255                    # the 40..200 image spans the 8 bits
    big = np.kron(a, np.ones((3, 3), np.uint8))                 # 1800 x 2400: block means, then the stretch
    tb = np.asarray(relief._texture_u8(big, 1536))
    assert max(tb.shape) <= 1536 and tb.min() == 0 and tb.max() == 255


def test_shaded_is_the_same_for_8bit_and_float_and_for_a_texture_made_once():
    a = _image()
    z = relief.from_brightness(a)
    s8 = relief.shaded(a, z, [200.0, 150.0])
    assert np.array_equal(s8, relief.shaded(a.astype(float), z, [200.0, 150.0]))
    tex = relief._texture_u8(a, 1536)
    assert relief._texture_u8(tex, 1536) is tex                 # made once, passed back as is (not stretched twice)
    assert np.array_equal(s8, relief.shaded(tex, z, [200.0, 150.0]))
    assert type(s8) is np.ndarray


def _page_texture(html: str) -> np.ndarray:
    m = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", html)
    return np.asarray(Image.open(io.BytesIO(base64.b64decode(m.group(1)))))


def test_the_3d_page_texture_is_stretched():
    a = _image()
    z = relief.from_brightness(a)
    t = _page_texture(relief.page(a, z, [200.0, 150.0], "t", "brightness"))
    assert t.min() == 0 and t.max() == 255
    t2 = _page_texture(relief.page(relief._texture_u8(a, 1536), z, [200.0, 150.0], "t", "brightness"))
    assert np.array_equal(t, t2)


def test_a_grids_3d_page_texture_is_stretched(tmp_path: Path):
    a = _image()
    rng = np.random.default_rng(2)
    maps = {"Fe": rng.poisson(30, (6, 8)).astype(float), "Ni": rng.poisson(10, (6, 8)).astype(float)}
    files = {}
    overlay.write(tmp_path, "g", "t", a, maps, list(np.linspace(-80, 80, 8)), list(np.linspace(-60, 60, 6)),
                  20.0, 20.0, hfw_um=200.0, files=files)
    t = _page_texture((tmp_path / "g_3d.html").read_text(encoding="utf-8"))
    assert t.min() == 0 and t.max() == 255


SEM_BAR = {"SemEjectButton", "SettingsButton", "AcquireButton", "SemMagnifyButton", "SemContrastBrightnessButton",
           "SemFocusButton"}
NAV_BAR = {"EjectButton", "MoveToSemButton", "SettingsButton", "AcquireButton", "NavCamContrastBrightnessButton",
           "NavCamFocusButton"}


def test_the_acquire_rectangle_only_on_sem_lives_toolbar():
    assert ui_map.sem_toolbar(SEM_BAR)
    assert not ui_map.sem_toolbar(NAV_BAR)                      # NavCam: an enabled AcquireButton, not SEM's
    assert not ui_map.sem_toolbar(SEM_BAR | {"MoveToSemButton"})  # mixed, mid-transition: not trusted
    assert not ui_map.sem_toolbar({"SettingsButton", "AcquireButton"})
    assert not ui_map.sem_toolbar(set())
    src = (Path(ui_map.__file__).parent / "ui_win.py").read_text(encoding="utf-8")
    assert "if acquire_rect is not None and not ui_map.sem_toolbar(toolbar_classes):" in src
