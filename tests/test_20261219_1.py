"""phnt 2026.12.19.1 on labt 2026.12.18.8: a plot page that cannot be written never fails a counted spectrum (the
result says plot_error, as labt 2026.12.18.7's template); ./README.html and ./INSTALL.md stay local in the installed
guides (labt 2026.12.18.7's keep, on the path as normalised)."""
import importlib.util
from pathlib import Path

import pytest

from lab_translator import plotpage

from phenom_translator import fake, runner, store
from helpers import start_run

ROOT = Path(__file__).parents[1]
IMG = {"acquire": {"size_px": [512, 512], "frames": 1, "hfw_um": 100}}


@pytest.fixture(autouse=True)
def never(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    monkeypatch.setattr(runner.Run, "EDS_SETTLE_S", 0.02)
    fake.set_state(sed={"present": True, "state": "Disabled"}, hfw_m=100e-6)


def _done(studies):
    f, t, r = start_run(studies)
    t.join(120)
    return store.read_json(f / "results.json"), f


def test_a_page_that_cannot_be_written_keeps_the_spectrum(monkeypatch, capsys):
    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(plotpage, "write", broken)
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}},
                    "gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}})
    assert res["state"] == "done", res
    s = res["studies"]["pt"]["spectra"][0]
    assert s["plot_error"] == "the plot page was not written: disk full" and "plot_file" not in s
    assert "plot" not in s["files"] and s["elements"]
    for k in ("msa", "png", "json"):
        assert (f / s["files"][k]).exists()
    g = res["studies"]["gr"]
    assert "plot_error" in g["sum"] and g["files"].get("sum_plot") is None
    assert "pt_field: the plot page was not written: disk full" in capsys.readouterr().out   # runner.log


def test_a_shipped_guide_spelled_with_dot_slash_stays_local():
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "installer" / "build_installer.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    for href in ("./README.html#a", "./INSTALL.md", "./USER_GUIDE.html"):
        body = f'<a href="{href}">x</a>'
        assert b.doc_links_to_repo(body, "2026.12.19.1") == body
    out = b.doc_links_to_repo('<a href="./examples/studies.json">s</a>', "2026.12.19.1")
    assert "blob/2026.12.19.1/examples/studies.json" in out
