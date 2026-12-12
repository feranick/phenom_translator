"""2026.12.12.3: the MCP answers of run_studies and study_status cut every list longer than 30 items to evenly spaced
ones (labt 2026.12.12.5's compact; phnt's own cut only tile_files and a focus curve) and say which, from what length,
and where the full data is; api.study_status (the command line at the PC) answers in full."""

from helpers import run_done

from phenom_translator import api, mcp_server

IMG = {"acquire": {"size_px": [128, 128], "frames": 1, "hfw_um": 100}, "focus": {"mode": "none"}}


def test_a_long_list_is_cut_and_said_to_be(monkeypatch):
    res = {"ok": True, "request": "run_x", "folder": "C:\\\\phnt_runs\\\\run_x",
           "results": {"1_g": {"points": [{"i": i} for i in range(100)], "kv": [15.0, 15.0]}}}
    monkeypatch.setattr(api, "study_status", lambda *a, **k: res)
    out = mcp_server.study_status("run_x")
    pts = out["results"]["1_g"]["points"]
    assert len(pts) == 30 and pts[0] == {"i": 0} and pts[-1] == {"i": 99}
    assert out["results"]["1_g"]["kv"] == [15.0, 15.0]                           # short lists stay whole
    assert out["compacted"] == {"results.1_g.points": {"shown": 30, "of": 100}}
    note = out["compacted_note"]
    assert "never take them as every value" in note and "anything not in compacted is whole" in note
    assert "results.json in C:\\\\phnt_runs\\\\run_x" in note
    assert "phnt request status" in note
    assert len(res["results"]["1_g"]["points"]) == 100                           # the API's answer untouched


def test_nothing_is_said_when_nothing_is_cut(monkeypatch):
    monkeypatch.setattr(api, "study_status", lambda *a, **k: {"ok": True, "results": {"a": {"x": [1, 2, 3]}}})
    out = mcp_server.study_status("r")
    assert "compacted" not in out and "compacted_note" not in out


def test_a_real_series_of_40_frames(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    res, f, r = run_done({"1_s": {"kind": "series", **IMG, "series": {"count": 40, "interval_s": 0}}})
    assert res["state"] == "done", res
    full = api.study_status(f.name)
    long_ = {k: len(v) for k, v in full["results"]["1_s"].items() if isinstance(v, list) and len(v) > 30}
    assert long_, full["results"]["1_s"].keys()                                   # the series has a list of 40
    out = mcp_server.study_status(f.name)
    for k, n in long_.items():
        assert len(out["results"]["1_s"][k]) == 30 and out["compacted"][f"results.1_s.{k}"] == {"shown": 30, "of": n}


def test_the_instructions_say_a_cut_list_is_not_every_value():
    assert "never take it as every value" in " ".join(mcp_server.INSTRUCTIONS.split())


def test_eds_spectra_stay_whole(monkeypatch):
    # 2026.12.12.4: an eds_point's 35 spots (and particles' eds.spectra) are 35 analyses: none is cut
    spec = [{"spot": i + 1, "at": [0.01 * i, 0.0], "elements": ["C", "O"], "net_cps": {"C K": 3000.0 + i}}
            for i in range(35)]
    res = {"ok": True, "folder": "F", "results": {
        "5_e": {"kind": "eds_point", "spectra": spec},
        "4_p": {"kind": "particles", "eds": {"spectra": spec[:33]}},
        "2_s": {"kind": "series", "images": [{"index": i, "files": {"png": f"2_s_{i:03d}.png"}} for i in range(40)]}}}
    monkeypatch.setattr(api, "study_status", lambda *a, **k: res)
    out = mcp_server.study_status("r")
    assert out["results"]["5_e"]["spectra"] == spec and len(out["results"]["4_p"]["eds"]["spectra"]) == 33
    assert len(out["results"]["2_s"]["images"]) == 30
    assert set(out["compacted"]) == {"results.2_s.images"}


def test_a_real_eds_point_of_35_spots_comes_back_whole(monkeypatch):
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    res, f, r = run_done({"1_e": {"kind": "eds_point", **IMG,
                                  "eds": {"live_s": 0.1, "spots": [[0.01 * i, 0] for i in range(35)]}}}, timeout=300)
    assert res["state"] == "done", res
    out = mcp_server.study_status(f.name)
    assert len(out["results"]["1_e"]["spectra"]) == 35 and "compacted" not in out
