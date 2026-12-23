"""phnt 2026.12.17.4 on labt 2026.12.17.5: an EDS spectrum's plot page (labt's plotpage: counts, background and fit in
keV, interactive), named in its result as plot_file; get_file gives the chat a request's own files; the view window
(`phnt view`) draws the newest spectrum of this account's requests."""
import json
import os

import numpy as np
import pytest

from lab_translator import plotpage
from lab_translator import viewer as V

from phenom_translator import api, cli, config, eds, fake, mcp_server, runner, store, viewer
from helpers import start_run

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


# ---- the plot page ---------------------------------------------------------------------------------------------------
def test_a_spectrum_s_plot_page_holds_its_counts_background_and_fit():
    res, f = _done({"pt": {**IMG, "kind": "eds_point", "eds": {"live_s": 2, "spots": [[-0.1, 0.05], [0.1, -0.05]]}}})
    spectra = res["studies"]["pt"]["spectra"]
    assert len(spectra) == 2
    for s in spectra:
        page = f / s["plot_file"]
        assert s["plot_file"] == s["files"]["plot"] and page.suffix == ".html" and page.parent == f
        assert plotpage.problems(page) == [], plotpage.problems(page)
        d = plotpage.data_of(page.read_text(encoding="utf-8"))
        assert d["x_label"] == "keV" and d["unit"] == "counts"
        assert [x["name"] for x in d["series"]] == ["counts", "background", "fit"]
        # the counts are the .msa's, channel for channel, to the beam energy and half a keV above
        sp = eds.read_msa(f / s["files"]["msa"])
        e = eds.energies(sp)
        keep = (e >= 0) & (e <= min(e[-1], 15000.0 + 500.0))
        c = d["series"][0]
        assert c["y"] == [int(v) for v in sp["counts"][keep]]
        assert c["x"][0] >= 0 and c["x"][-1] <= 15.5 and len(c["x"]) == int(keep.sum())
        assert all(len(x["x"]) == len(c["x"]) for x in d["series"])
        # what the page shows under the plot: the beam, the elements, the peaks named as on the picture
        m = d["meta"]
        assert m["beam"] == "15 kV" and m["file"] == s["files"]["msa"] and m["request"] == f.name
        assert all(el in m["elements"] for el in s["elements"]) and "keV" in m["peaks"]
        assert page.stat().st_size < 512 * 1024


def test_a_grid_s_sum_spectrum_has_its_page_too():
    res, f = _done({"gr": {**IMG, "kind": "eds_grid", "eds": {"live_s": 0.5}, "eds_grid": {"grid": [4, 4]}}})
    g = res["studies"]["gr"]
    assert g["sum"]["plot_file"] == g["files"]["sum_plot"]
    assert plotpage.problems(f / g["files"]["sum_plot"]) == []


def test_plot_series_follow_the_picture_s_range_and_leave_out_what_is_missing():
    sp = fake.eds_spectrum(fake.MATERIALS["grid"], 5.0, 1.0, seed=3)
    sp["kv"] = 5.0
    ser = eds.plot_series(sp)                              # no analysis: the counts alone
    assert [s["name"] for s in ser] == ["counts"] and ser[0]["x"][-1] <= 5.5
    r = eds.analyse(sp)
    ser = eds.plot_series(sp, r)
    assert [s["name"] for s in ser] == ["counts", "background", "fit"]
    assert all(isinstance(v, int) for v in ser[0]["y"])
    assert np.allclose(ser[1]["y"], np.asarray(r["_bg"])[(eds.energies(sp) >= 0)
                                                         & (eds.energies(sp) <= 5500)], atol=0.006)


# ---- get_file ----------------------------------------------------------------------------------------------------------
def test_get_file_gives_the_chat_the_page_exactly_as_written():
    res, f = _done({"fd": {**IMG, "kind": "eds_point", "eds": {"live_s": 2}}})
    pf = res["studies"]["fd"]["spectra"][0]["plot_file"]
    got = api.get_file(f.name, pf)
    assert got["ok"] and got["kind"] == "html" and got["path"] == pf
    assert got["text"] == (f / pf).read_text(encoding="utf-8") and plotpage.problems(got["text"]) == []
    assert api.get_file(f.name, "results.json")["kind"] == "json"


def test_get_file_gives_a_request_s_own_files_only(tmp_path):
    res, f = _done({"fd": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    assert not api.get_file(f.name, "../../outside.json")["ok"]
    assert not api.get_file(f.name, str(tmp_path / "outside.json"))["ok"]
    assert "only .html, .csv, .json" in api.get_file(f.name, "fd_field.msa")["errors"][0]
    assert not api.get_file(f.name, "runner.log")["ok"]
    assert "not found" in api.get_file("run_20000101_000000_0000", "request.json")["errors"][0]
    assert "not found" in api.get_file(f"../{f.name}", "request.json")["errors"][0]
    assert "not found" in api.get_file("", "request.json")["errors"][0]


def test_on_a_facility_pc_get_file_gives_only_this_account_s_requests(tmp_path, monkeypatch):
    res, f = _done({"fd": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    req = store.read_json(f / "request.json")
    store.write_json(f / "request.json", {**req, "user": "someone_else"})
    monkeypatch.setattr(config, "facility_active", lambda: True)
    assert "another account's" in api.get_file(f.name, "request.json")["errors"][0]
    from phenom_translator import facility
    store.write_json(f / "request.json", {**req, "user": facility.current_user()})     # this account's own
    assert api.get_file(f.name, "request.json")["ok"]


def test_the_chat_is_told_to_show_the_page_as_it_is():
    for text in (mcp_server.INSTRUCTIONS, mcp_server.SESSION_INSTRUCTIONS):
        text = " ".join(text.split())
        assert "plot_file" in text and "get_file" in text and "exactly as returned" in text
    assert "Plot pages:" in mcp_server.INSTRUCTIONS
    doc = " ".join(mcp_server.get_file.__doc__.split()) if mcp_server.get_file.__doc__ else ""
    assert not doc or ("exactly as returned" in doc and "never change the page" in doc)
    assert "get_file" in mcp_server.USER_TOOLS
    from phenom_translator import connect
    assert "get_file" in connect.TOOLS
    tools = json.loads(open("client_tools/phnt.json", encoding="utf-8").read())
    names = [t["name"] for t in (tools["tools"] if isinstance(tools, dict) else tools)]
    assert "get_file" in names


# ---- the view window ----------------------------------------------------------------------------------------------------
def test_the_view_window_says_no_data_yet_without_a_spectrum():
    d = viewer.collect()
    assert V.problems(d) == [] and d["series"] == [] and V.heading(d)


def test_the_view_window_draws_the_newest_spectrum_s_page():
    res, f = _done({"a": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}},
                    "b": {**IMG, "kind": "eds_point", "eds": {"live_s": 1, "spots": [[0.05, 0.0]]}}})
    d = viewer.collect()
    assert V.problems(d) == [], V.problems(d)
    newest = res["studies"]["b"]["spectra"][-1]
    page = plotpage.data_of((f / newest["plot_file"]).read_text(encoding="utf-8"))
    assert d["title"] == page["title"] and d["x_label"] == "keV" and d["unit"] == "counts"
    assert d["series"] == page["series"] and d["file"].endswith(newest["plot_file"])
    assert d["points"] == len(page["series"][0]["x"]) and d["live"] is False


def test_the_view_window_falls_back_to_an_msa_without_a_page(tmp_path):
    res, f = _done({"a": {**IMG, "kind": "eds_point", "eds": {"live_s": 1}}})
    s = res["studies"]["a"]["spectra"][0]
    (f / s["plot_file"]).unlink()                                  # a request from before 2026.12.17.4
    d = viewer.collect()
    assert V.problems(d) == [] and [x["name"] for x in d["series"]] == ["counts"]
    assert d["file"].endswith(s["files"]["msa"]) and "no plot page" in d["note"]


def test_the_view_window_says_when_an_eds_request_is_counting():
    f = config.out_dir() / "run_20991231_235959_0000"
    f.mkdir(parents=True)
    store.write_json(f / "request.json", {"id": f.name, "studies": {"x": {"kind": "eds_point"}}})
    store.write_json(f / "state.json", {"request": f.name, "state": "running", "study": "x"})
    d = viewer.collect()
    assert V.problems(d) == [] and d["live"] is True and "counting" in d["note"]


def test_the_view_window_never_calls_the_instrument(monkeypatch):
    from phenom_translator import adapter

    def no(*a, **k):
        raise AssertionError("the view window called the instrument")
    monkeypatch.setattr(adapter, "make", no, raising=False)
    monkeypatch.setattr(api, "_runner", no)
    _ = viewer.collect()


def test_phnt_view_is_a_command():
    assert "phnt view [--check]" in cli.__doc__ and "def _view" in open(cli.__file__, encoding="utf-8").read()


@pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt", reason="no display")
def test_phnt_view_checks_and_opens():                             # pragma: no cover - needs a display
    import subprocess
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[1])

    def _run_cli(*argv: str) -> subprocess.CompletedProcess:
        code = (
            f"import sys; sys.path.insert(0, {root!r}); "
            f"from phenom_translator import cli; sys.exit(cli.main({list(argv)!r}))"
        )
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                              env=dict(os.environ))

    chk = _run_cli("view", "--check")
    assert chk.returncode == 0 and "can run" in chk.stdout, (chk.returncode, chk.stdout, chk.stderr)
    opn = _run_cli("view", "--close-after", "1")
    assert opn.returncode == 0, (opn.returncode, opn.stdout, opn.stderr)
    assert not (config.out_dir() / V.RECORD).exists()             # its record gone with it


def test_the_installer_puts_phnt_view_in_the_start_menu():
    """Beside the session, as the template's (labt 2026.12.17.2): pythonw, and only in a build with Tk (the window
    is Tk's)."""
    nsi = open("installer/phnt.nsi", encoding="utf-8").read()
    menu = nsi[nsi.index('Section "Start menu for every account" SecMenu'):]
    menu = menu[:menu.index("SectionEnd")]
    line = ('CreateShortcut "$SMPROGRAMS\\phnt\\phnt view.lnk" "$INSTDIR\\python\\pythonw.exe" '
            '"-m phenom_translator.cli view"')
    assert menu.count(line) == 1 and menu.index("!ifdef HAS_TK") < menu.index(line) < menu.index("!else")
