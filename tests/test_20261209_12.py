"""2026.12.09.12: ADOPTING_LABT.md step 10.3. phnt's own client, its Claude extension and its installers are gone;
labt-client pairs with labt's session serving phnt's tools (phnt's own tool list for labt-client: test_client_tools.py,
from 2026.12.10.1)."""
import json
from pathlib import Path

import pytest

from lab_translator import client as labt_client

from test_session import fac, sess  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[1]


def test_phnts_own_client_is_gone():
    for p in ("phenom_translator/client.py", "phenom_translator/client_tools.json", "mcpb", "installer/phnt-client.nsi",
              "installer/install-phnt-client.sh", "installer/build_mcpb.py", "installer/build_client_exe.py"):
        assert not (ROOT / p).exists(), p
    ci = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
    assert "phnt-client" not in ci and "setup-node" not in ci


@pytest.fixture
def lc(tmp_path, monkeypatch):
    monkeypatch.setenv("LABT_CLIENT_DIR", str(tmp_path / "labt-client"))
    monkeypatch.setattr(labt_client, "NAME", "phnt")                    # the Phenom's own entry
    return labt_client.Client()


def _text(res):
    return json.loads(res["content"][0]["text"])


def test_labt_client_pairs_with_the_phenoms_session_and_runs_its_tools(sess, lc):  # noqa: F811
    addr, code, fp = sess.line().split()
    wrong = ("0" if fp[0] != "0" else "1") + fp[1:]
    r = lc.pair(addr, code, wrong)
    assert not r["ok"] and "NOT sent" in r["error"] and sess.code_state()["live"]
    r = lc.pair(addr, code, fp)
    assert r["ok"] and r["tool"] == "phnt" and r["user"] == sess.user, r
    names = [t["name"] for t in lc.tools()]
    assert names[:2] == ["pair", "check_connection"] and "run_studies" in names and "holder_map" in names
    f = _text(lc.call("study_format", {}))
    assert "kinds" in json.dumps(f)
    j = _text(lc.call("jobs", {}))
    assert "requests" in j


def test_another_instruments_entry_refuses_the_phenom_before_sending_the_code(sess, lc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(labt_client, "NAME", "dsxt")
    addr, code, fp = sess.line().split()
    r = lc.pair(addr, code, fp)
    assert not r["ok"] and "NOT sent" in r["error"] and sess.code_state()["live"], r
