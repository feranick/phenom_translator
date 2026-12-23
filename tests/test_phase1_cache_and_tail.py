"""Phase 1 audit tests: stat-keyed JSON/profile caching, bounded JSONL tailing, panel deduplication (the policy's
cache and the admin page's reads are labt's from 2026.12.09.13: tested in labt)."""
from __future__ import annotations

import json
from pathlib import Path

from phenom_translator import config, panel, profile, store


def test_store_stat_cache_hits_and_isolates_mutations(tmp_path, monkeypatch):
    store.clear_cache()
    p = tmp_path / "sample.json"
    store.write_json(p, {"a": 1, "nested": {"x": [1, 2]}})

    reads = 0
    orig_read_text = Path.read_text

    def spy_read_text(self, *args, **kwargs):
        nonlocal reads
        if self == p:
            reads += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)

    d1 = store.read_json(p)
    assert d1 == {"a": 1, "nested": {"x": [1, 2]}}
    assert reads == 1

    # Mutating the returned dict must not corrupt the cached copy
    d1["nested"]["x"].append(99)
    d2 = store.read_json(p)
    assert d2 == {"a": 1, "nested": {"x": [1, 2]}}
    assert reads == 1  # served from cache

    # Atomic write invalidates cache and refreshes on next read
    store.write_json(p, {"a": 2, "nested": {"x": [3]}})
    d3 = store.read_json(p)
    assert d3 == {"a": 2, "nested": {"x": [3]}}
    assert reads == 2

    # Deleting the file clears the cache and returns {}
    p.unlink()
    assert store.read_json(p) == {}


def test_profile_load_cache_and_invalidation(tmp_path, monkeypatch):
    store.clear_cache()
    profile.clear_cache()
    p = config.profile_path()
    prof = profile.load()
    prof["limits"]["kv_max"] = 12.0
    profile.save(prof)

    merges = 0
    orig_merge = profile._merge

    def spy_merge(base, over):
        nonlocal merges
        merges += 1
        return orig_merge(base, over)

    monkeypatch.setattr(profile, "_merge", spy_merge)

    p1 = profile.load()
    assert p1["limits"]["kv_max"] == 12.0
    first_merges = merges
    assert first_merges > 0

    # Mutating returned profile does not affect subsequent cached reads
    p1["limits"]["kv_max"] = 99.0
    p2 = profile.load()
    assert p2["limits"]["kv_max"] == 12.0
    assert merges == first_merges

    # Saving invalidates the cache
    p2["limits"]["kv_max"] = 11.0
    profile.save(p2)
    p3 = profile.load()
    assert p3["limits"]["kv_max"] == 11.0
    assert merges == 2 * first_merges


def test_tail_lines_and_tail_jsonl_boundaries(tmp_path):
    # Missing / empty / n <= 0
    missing = tmp_path / "nope.jsonl"
    assert store.tail_lines(missing, 5) == []
    assert store.tail_jsonl(missing, 5) == []

    p = tmp_path / "log.jsonl"
    p.write_bytes(b"")
    assert store.tail_lines(p, 5) == []
    assert store.tail_lines(p, 0) == []

    # UTF-8 BOM + multi-byte UTF-8 characters straddling tiny chunk boundaries + blank & malformed lines
    entries = [
        {"i": k, "msg": f"step {k}: 10 µm @ 45° — résumé"} for k in range(25)
    ]
    raw_lines = [json.dumps(entries[0])]
    for e in entries[1:10]:
        raw_lines.append(json.dumps(e))
    raw_lines.append("")
    raw_lines.append("   ")
    raw_lines.append("{not valid json")
    raw_lines.append("[1, 2, 3]")  # valid JSON but not a dict -> skipped by tail_jsonl
    for e in entries[10:]:
        raw_lines.append(json.dumps(e))
    p.write_bytes(b"\xef\xbb\xbf" + ("\n".join(raw_lines) + "\n").encode("utf-8"))

    # Small chunk_size forces multi-byte UTF-8 characters to straddle chunk boundaries
    for chunk in (7, 13, 64, 16384):
        got = store.tail_jsonl(p, 5, chunk_size=chunk)
        assert [g["i"] for g in got] == [20, 21, 22, 23, 24]
        assert got[-1]["msg"] == "step 24: 10 µm @ 45° — résumé"

    # Full file read with BOM stripped on first line
    all_objs = store.tail_jsonl(p, 100, chunk_size=11)
    assert [g["i"] for g in all_objs] == list(range(25))


def test_panel_view_deduplicates_rows_and_request_json(tmp_path, monkeypatch):
    store.clear_cache()
    profile.clear_cache()

    req_dir = tmp_path / "runs" / "run_20261205_000001_abc123"
    req_dir.mkdir(parents=True)
    store.write_json(req_dir / "request.json", {"request": req_dir.name, "studies": {}, "survey": "sv_1"})
    store.write_json(req_dir / "state.json", {"request": req_dir.name, "state": "running", "study": "s1",
                                              "index": 1, "of": 1, "elapsed_s": 5.0})
    store.write_json(panel.runner.panel_dir() / "status.json",
                     {"request": req_dir.name, "folder": str(req_dir), "state": "running"})

    class DummyReader:
        full = {"instrument_mode": "Operational", "operational_mode": "LiveSem", "door": "Closed"}
        quick = None
        error = None
        when = "12:00:00"
        read_s = 0.05

    row_calls = 0
    orig_rows = panel.rows

    def spy_rows(s):
        nonlocal row_calls
        row_calls += 1
        return orig_rows(s)

    monkeypatch.setattr(panel, "rows", spy_rows)

    v = panel.view(DummyReader())
    assert row_calls == 1
    held = next(g for g in v["groups"] if g["title"] == "Instrument held by")
    assert ("Survey", "sv_1", panel.NONE) in held["rows"]


def _fail_once(monkeypatch, target):
    """Path.read_text fails once for target, as when Windows holds a file while it is replaced or an antivirus
    scan has it open; then reads as usual."""
    orig = Path.read_text
    left = {"n": 1}

    def flaky(self, *args, **kwargs):
        if Path(self) == Path(target) and left["n"]:
            left["n"] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used")
        return orig(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", flaky)


def test_one_failed_read_does_not_empty_a_learned_store(tmp_path, monkeypatch):
    # the bug found in ls6t (2026-12-05): a failed read's {} cached against the file's real size and date
    store.clear_cache()
    p = tmp_path / "xcal.json"
    store.write_json(p, {"zero_ev": 16.56})
    store.clear_cache()
    _fail_once(monkeypatch, p)
    assert store.read_json_checked(p) == ({}, False)
    assert store.read_json(p) == {"zero_ev": 16.56}            # the unchanged file, read again
    assert store.read_json_checked(tmp_path / "none.json") == ({}, True)


def test_one_failed_read_does_not_put_the_default_profile_in_use(monkeypatch):
    profile.clear_cache()
    p = profile.load()
    p["limits"]["kv_max"] = 12.5
    profile.save(p)
    assert profile.load()["limits"]["kv_max"] == 12.5          # cached
    # replaced (a new date), and the first read of it fails: the last good profile, not DEFAULT, and not kept
    p["instrument"]["name"] = "Phenom XL (renamed)"
    store.write_json(config.profile_path(), p)
    store.clear_cache()
    _fail_once(monkeypatch, config.profile_path())
    got, read = profile.load_checked()
    assert not read and got["limits"]["kv_max"] == 12.5 and got["instrument"]["name"] != "Phenom XL (renamed)"
    got, read = profile.load_checked()
    assert read and got["instrument"]["name"] == "Phenom XL (renamed)"
    # with nothing read well before (neither cache): DEFAULT for that one call, then the file
    profile.clear_cache()
    store.clear_cache()
    _fail_once(monkeypatch, config.profile_path())
    assert profile.load()["limits"]["kv_max"] == profile.DEFAULT["limits"]["kv_max"]
    assert profile.load()["limits"]["kv_max"] == 12.5


def test_store_cache_uses_lru_eviction_and_cleans_tmp_on_error(tmp_path, monkeypatch):
    """Wave 1B: store._CACHE evicts only the least-recently-used entry on overflow and cleans up .tmp on write failure."""
    from phenom_translator import survey

    store.clear_cache()
    files = []
    for i in range(store._CACHE_MAX + 2):
        p = tmp_path / f"f{i}.json"
        store.write_json(p, {"i": i})
        files.append(p)
    # Fill cache with 0 .. _CACHE_MAX-1, then touch 0 so 1 becomes LRU
    for i in range(store._CACHE_MAX):
        assert store.read_json(files[i])["i"] == i
    assert store.read_json(files[0])["i"] == 0
    # Adding one more entry evicts only files[1], NOT files[0] or the whole cache
    assert store.read_json(files[store._CACHE_MAX])["i"] == store._CACHE_MAX
    assert str(files[0]) in store._CACHE
    assert str(files[1]) not in store._CACHE
    assert len(store._CACHE) == store._CACHE_MAX

    # Failed atomic replace cleans up temporary file
    monkeypatch.setattr(store, "replace_retry", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("locked")))
    target = tmp_path / "fail.json"
    try:
        store.write_json(target, {"x": 1})
    except PermissionError:
        pass
    assert not list(tmp_path.glob("fail.json.*.tmp"))

    # Simulator isolation: survey.active_path() uses sim_survey.json in fake mode
    assert survey.active_path().name == "sim_survey.json"
