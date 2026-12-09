"""Phase 1 audit tests: stat-keyed JSON/profile/policy caching, bounded JSONL tailing, and panel/admin deduplication."""
from __future__ import annotations

import json
from pathlib import Path

from lab_translator import adminpanel

from phenom_translator import config, facility, panel, profile, store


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


def test_facility_policy_cache_and_usage_streaming(tmp_path, monkeypatch):
    store.clear_cache()
    profile.clear_cache()
    facility.clear_policy_cache()

    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    out = facility.init()
    assert out["ok"]

    reads = 0
    orig_read_text = Path.read_text
    pol_p = facility.policy_path()

    def spy_read_text(self, *args, **kwargs):
        nonlocal reads
        if self == pol_p:
            reads += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)

    pol1, errs1 = facility.load_policy()
    assert not errs1 and pol1 is not None
    assert reads == 1

    # Repeated load_policy() and access() calls hit cache without re-reading disk
    pol1["admins"].append("MUTATED")
    pol2, errs2 = facility.load_policy()
    assert not errs2 and "MUTATED" not in pol2["admins"]
    assert facility.access()["mode"] == "admin"
    assert reads == 1

    # save_policy invalidates cache
    pol2["users"]["WIN\\alice"] = {"allowed": True, "kinds": ["image"]}
    facility.save_policy(pol2, "allow alice")
    pol3, errs3 = facility.load_policy()
    assert not errs3 and "WIN\\alice" in pol3["users"]
    assert reads == 2

    # Usage streaming and case-insensitive user filtering
    facility.record_usage({"type": "request", "user": "WIN\\Alice", "start": "2026-12-01 10:00:00", "kinds": ["image"]})
    facility.record_usage({"type": "request", "user": "WIN\\Bob", "start": "2026-12-02 10:00:00", "kinds": ["navcam"]})
    assert [r["user"] for r in facility.read_usage()] == ["WIN\\Bob", "WIN\\Alice"]
    assert [r["user"] for r in facility.read_usage(user="win\\alice")] == ["WIN\\Alice"]
    assert [r["user"] for r in facility.read_usage(since="2026-12-02")] == ["WIN\\Bob"]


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


def test_adminpanel_state_reads_usage_once_and_tails_policy_log(tmp_path, monkeypatch):
    store.clear_cache()
    profile.clear_cache()
    facility.clear_policy_cache()

    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "facility"))
    assert facility.init()["ok"]

    # Append 120 policy log entries; admin state should return newest 100, newest-first
    with open(facility.policy_log_path(), "a", encoding="utf-8") as fh:
        for k in range(120):
            fh.write(json.dumps({"time": f"2026-12-05T12:{k // 60:02d}:{k % 60:02d}", "by": "admin",
                                 "change": f"change {k}"}) + "\n")

    facility.record_usage({"type": "request", "user": "WIN\\u1", "start": "2026-12-01 09:00:00", "kinds": ["image"]})
    facility.record_usage({"type": "request", "user": "WIN\\u2", "start": "2026-12-05 09:00:00", "kinds": ["navcam"]})

    usage_calls = 0
    orig_read_usage = facility.FAC.read_usage                 # labt's admin page reads through the Facility

    def spy_read_usage(*args, **kwargs):
        nonlocal usage_calls
        usage_calls += 1
        return orig_read_usage(*args, **kwargs)

    monkeypatch.setattr(facility.FAC, "read_usage", spy_read_usage)

    st = adminpanel.Local(facility.FAC).state(since="2026-12-03")
    assert usage_calls == 1
    assert len(st["usage"]) == 1 and st["usage"][0]["user"] == "WIN\\u2"
    assert len(st["changes"]) == 100
    assert st["changes"][0]["change"] == "change 119"
    assert st["changes"][-1]["change"] == "change 20"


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


def test_one_failed_read_does_not_refuse_every_facility_user(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "fac"))
    (tmp_path / "fac").mkdir()
    facility.clear_policy_cache()
    pol = {"version": 1, "users": {}, "default": {"allowed": False}}
    pp = facility.policy_path()
    store.write_json(pp, pol)
    facility.clear_policy_cache()
    _fail_once(monkeypatch, pp)
    got, err = facility.load_policy()
    assert got is None and "cannot be read" in err[0]
    got2, err2 = facility.load_policy()
    assert "cannot be read" not in " ".join(err2)              # read again, not the cached failure
