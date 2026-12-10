"""2026.12.10.11: the survey report's cache (2026.12.10.8) is used while nothing changes and rebuilt when a study is
recorded or the report's files are gone; links in the installed docs to files the installer does not ship go to
that version's copy on GitHub."""
import importlib.util
from pathlib import Path

import numpy as np
from PIL import Image

from phenom_translator import config, store, survey

ROOT = Path(__file__).resolve().parents[1]


def _request(rq, nm):
    f = config.out_dir() / rq
    f.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.full((32, 32), 128, np.uint8)).save(f / f"{nm}.png")
    store.write_json(f / "request.json", {"request": rq, "studies": {nm: {"kind": "image"}}})
    store.write_json(f / "results.json", {"studies": {nm: {"ok": True, "kind": "image", "files": {"png": f"{nm}.png"}}}})


def test_the_survey_report_is_cached_until_a_study_is_recorded(tmp_path, monkeypatch):
    _request("run_a", "1_img")
    rec = {"id": "survey_x", "folder": str(tmp_path / "survey_x"), "state": "running", "used_s": 30.0,
           "survey": {"stubs": {"A1": {"name": "steel"}}},
           "stubs": {"A1": {"studies": [{"request": "run_a", "study": "1_img", "ok": True}]}}}
    Path(rec["folder"]).mkdir()
    first = survey.write_report(rec)
    assert first["images"] == 1
    reads = []
    real = store.read_json
    monkeypatch.setattr(store, "read_json", lambda p, *a, **k: reads.append(p) or real(p, *a, **k))
    assert survey.write_report(rec) == first and not reads          # a poll with nothing new: the cached report
    _request("run_b", "1_img")
    rec["stubs"]["A1"]["studies"].append({"request": "run_b", "study": "1_img", "ok": True})
    assert survey.write_report(rec)["images"] == 2 and reads         # a study recorded: made again
    n = len(reads)
    (Path(rec["folder"]) / "report.html").unlink()
    again = survey.write_report(rec)                                 # its file gone: made again
    assert again["images"] == 2 and len(reads) > n and (Path(rec["folder"]) / "report.html").exists()


def test_installed_docs_link_unshipped_files_to_the_release_on_github():
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "installer" / "build_installer.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    assert "CHANGELOG.md" not in b.DOCS
    body = ('<a href="USER_GUIDE.html#x">u</a> <a href="CHANGELOG.md">c</a> <a href="TESTING.md#g4">t</a> '
            '<a href="https://example.org/a.md">e</a>')
    out = b.doc_links_to_repo(body, "2026.12.10.11")
    assert 'href="https://github.com/feranick/phenom_translator/blob/2026.12.10.11/CHANGELOG.md"' in out
    assert 'href="https://github.com/feranick/phenom_translator/blob/2026.12.10.11/TESTING.md#g4"' in out
    assert 'href="USER_GUIDE.html#x"' in out and 'href="https://example.org/a.md"' in out
