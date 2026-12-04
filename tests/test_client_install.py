"""2026.12.03.16: the client installs itself into the person's chat apps (`phnt-client install | uninstall |
status`, in mcpb/server/index.js), and the one-line installer for macOS and Linux (installer/install-phnt-client.sh).
Run with node on the source (the single executable is the same script; CI builds and runs it on each OS)."""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "mcpb" / "server" / "index.js"

CODEX = """# mine
model = "o3"

[mcp_servers.other]
command = "x"

[mcp_servers.phnt-sem]
command = "an old one"
[mcp_servers.phnt-sem.env]
A = "1"

[profiles.p]
k = 1
"""


def run(home, *args):
    p = subprocess.run([NODE, str(INDEX), *args, "--home", str(home), "--json"], capture_output=True, text=True,
                       timeout=60)
    return p.returncode, json.loads(p.stdout)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".codex").mkdir(parents=True)
    (h / ".codex" / "config.toml").write_text(CODEX)
    (h / ".gemini").mkdir()
    (h / ".gemini" / "settings.json").write_text(json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "y"}}}))
    b = h / ".lmstudio" / "apps" / "bionic" / ".internal"
    b.mkdir(parents=True)
    (b / "ng-mcp.json").write_text(json.dumps({"servers": [{"id": "1", "name": "x", "enabled": True,
                                                            "connection": {"type": "stdio", "command": "z"}}]}))
    (h / ".claude.json").write_text(json.dumps({"numStartups": 3, "projects": {"/a": {}}}))
    (h / ".cursor").mkdir()
    return h


def test_install_adds_one_entry_per_app_and_keeps_everything_else(home):
    rc, r = run(home, "install")
    assert rc == 0 and r["ok"], r
    names = {a["app"] for a in r["apps"]}
    assert names == {"codex", "gemini", "bionic", "lmstudio", "claude-code", "cursor"}       # not Claude desktop
    cmd = r["command"]
    assert cmd["copied"] and cmd["args"] == [str(home / ".phnt-client" / "bin" / "phnt-client.js")]
    assert Path(cmd["args"][0]).read_bytes() == INDEX.read_bytes()
    toml = (home / ".codex" / "config.toml").read_text()
    assert "an old one" not in toml and "[mcp_servers.phnt-sem.env]" not in toml                # replaced, sub-table too
    assert toml.count("[mcp_servers.phnt-sem]") == 1 and "tool_timeout_sec = 120" in toml
    assert '[mcp_servers.other]\ncommand = "x"' in toml and "[profiles.p]\nk = 1" in toml and "# mine" in toml
    g = json.loads((home / ".gemini" / "settings.json").read_text())
    assert g["theme"] == "dark" and g["mcpServers"]["other"] == {"command": "y"}
    assert g["mcpServers"]["phnt-sem"] == {"command": cmd["command"], "args": cmd["args"]}
    b = json.loads((home / ".lmstudio/apps/bionic/.internal/ng-mcp.json").read_text())["servers"]
    ours = [x for x in b if x["name"] == "phnt-sem"]
    assert len(b) == 2 and len(ours) == 1 and ours[0]["enabled"] and ours[0]["connection"]["type"] == "stdio"
    c = json.loads((home / ".claude.json").read_text())
    assert c["numStartups"] == 3 and c["mcpServers"]["phnt-sem"]["type"] == "stdio"
    assert json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"]["phnt-sem"]
    # the file as it was before phnt, kept once
    assert (home / ".codex" / "config.toml.phnt-backup").read_text() == CODEX
    # again: nothing changes, the backup stays the original
    rc, r2 = run(home, "install")
    assert rc == 0 and all(not a["changed"] for a in r2["apps"]), r2
    assert (home / ".codex" / "config.toml.phnt-backup").read_text() == CODEX
    rc, st = run(home, "status")
    s = {a["app"]: a for a in st["apps"]}
    assert s["codex"]["entry"]["args"] == cmd["args"] and s["codex"]["entry_runs"] is True
    assert s["claude"]["present"] is False


def test_uninstall_removes_only_ours(home):
    run(home, "install")
    rc, r = run(home, "uninstall", "--apps", "codex,gemini,bionic,claude-code,cursor,lmstudio")
    assert rc == 0 and all(a["changed"] for a in r["apps"]), r
    toml = (home / ".codex" / "config.toml").read_text()
    assert "phnt-sem" not in toml and "[mcp_servers.other]" in toml and "[profiles.p]" in toml
    g = json.loads((home / ".gemini" / "settings.json").read_text())
    assert "phnt-sem" not in g["mcpServers"] and g["mcpServers"]["other"]
    b = json.loads((home / ".lmstudio/apps/bionic/.internal/ng-mcp.json").read_text())["servers"]
    assert [x["name"] for x in b] == ["x"]
    rc, r = run(home, "uninstall")
    assert all(not a["changed"] for a in r["apps"])


def test_a_file_that_does_not_parse_is_left_alone(home):
    (home / ".cursor" / "mcp.json").write_text("{bad")
    rc, r = run(home, "install")
    a = {x["app"]: x for x in r["apps"]}
    assert rc == 1 and not r["ok"] and not a["cursor"]["ok"] and "not plain JSON" in a["cursor"]["error"]
    assert a["gemini"]["ok"] and a["gemini"]["changed"]                                     # the others are done
    assert (home / ".cursor" / "mcp.json").read_text() == "{bad"
    assert not (home / ".cursor" / "mcp.json.phnt-backup").exists()


def test_claude_desktop_only_when_asked_and_unknown_apps_named(home, tmp_path):
    d = home / "AppData" / "Roaming" / "Claude"            # --home: Windows' %APPDATA% under it
    d2 = home / "Library" / "Application Support" / "Claude"
    d3 = home / ".config" / "Claude"
    for x in (d, d2, d3):
        x.mkdir(parents=True)
    rc, r = run(home, "install")
    assert "claude" not in {a["app"] for a in r["apps"]}
    rc, r = run(home, "install", "--apps", "claude")
    assert rc == 0 and r["apps"][0]["changed"], r
    assert any((x / "claude_desktop_config.json").exists() for x in (d, d2, d3))
    rc, r = run(home, "install", "--apps", "nope")
    assert rc == 2 and not r["ok"] and "unknown app nope" in r["error"]


def test_no_app_found(tmp_path):
    rc, r = run(tmp_path / "empty", "install")
    assert rc == 0 and r["apps"] == [] and "no chat app found" in r["note"] and "phnt-client.mcpb" in r["note"]


@pytest.mark.skipif(not (shutil.which("sh") and shutil.which("curl") and shutil.which("gzip")),
                    reason="needs sh, curl and gzip")
def test_the_one_line_installer(tmp_path):
    """install-phnt-client.sh against a release folder (file://): downloads, checks the SHA-256, installs, runs
    install; a wrong checksum installs nothing."""
    import platform
    target = {("Linux", "x86_64"): "linux-x64", ("Darwin", "arm64"): "macos-arm64",
              ("Darwin", "x86_64"): "macos-x64"}.get((platform.system(), platform.machine()))
    if not target:
        pytest.skip("no build for this computer")
    rel = tmp_path / "rel"
    rel.mkdir()
    fake = f"#!/bin/sh\nexec {NODE} {INDEX} \"$@\"\n".encode()      # stands in for the executable
    (rel / f"phnt-client-{target}.gz").write_bytes(gzip.compress(fake))
    (rel / f"phnt-client-{target}.sha256").write_text(f"{hashlib.sha256(fake).hexdigest()}  phnt-client-{target}\n")
    h = tmp_path / "h"
    (h / ".gemini").mkdir(parents=True)
    env = dict(os.environ, HOME=str(h), PHNT_CLIENT_BASE=f"file://{rel}")
    p = subprocess.run(["sh", str(ROOT / "installer" / "install-phnt-client.sh")], env=env, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert (h / ".phnt-client" / "bin" / "phnt-client").read_bytes() == fake
    assert os.access(h / ".phnt-client" / "bin" / "phnt-client", os.X_OK)
    assert "phnt-sem" in json.loads((h / ".gemini" / "settings.json").read_text())["mcpServers"]
    assert "Gemini CLI: added" in p.stdout
    (rel / f"phnt-client-{target}.sha256").write_text("0" * 64 + "\n")
    p = subprocess.run(["sh", str(ROOT / "installer" / "install-phnt-client.sh")], env=env, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 1 and "does not match its checksum: NOT installed" in p.stdout


def test_the_mcp_server_still_answers_and_help(tmp_path):
    p = subprocess.run([NODE, str(INDEX), "--help"], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and "install [--apps" in p.stdout
    env = dict(os.environ, PHNT_CLIENT_DIR=str(tmp_path / "c"))
    p = subprocess.run([NODE, str(INDEX)], input='{"jsonrpc":"2.0","id":0,"method":"initialize","params":{}}\n',
                       capture_output=True, text=True, env=env, timeout=30)
    assert json.loads(p.stdout.splitlines()[0])["result"]["serverInfo"]["name"] == "phnt-client"


def test_a_second_instrument_gets_its_own_entry_and_state(home, tmp_path):
    # 2026.12.04.11: one entry per instrument (--name), each running the client with --instance NAME, its session and
    # pins in ~/.phnt-client/NAME; the first entry (phnt-sem) untouched
    rc, r1 = run(home, "install", "--no-copy")
    rc, r2 = run(home, "install", "--no-copy", "--name", "phnt-pure")
    assert rc == 0 and r2["entry"] == "phnt-pure" and r2["command"]["args"][-2:] == ["--instance", "phnt-pure"]
    g = json.loads((home / ".gemini" / "settings.json").read_text())["mcpServers"]
    assert g["phnt-sem"]["args"] == r1["command"]["args"] and g["phnt-pure"]["args"][-1] == "phnt-pure"
    toml = (home / ".codex" / "config.toml").read_text()
    assert toml.count("[mcp_servers.phnt-sem]") == 1 and toml.count("[mcp_servers.phnt-pure]") == 1
    b = json.loads((home / ".lmstudio" / "apps" / "bionic" / ".internal" / "ng-mcp.json").read_text())["servers"]
    assert {x["name"] for x in b} >= {"phnt-sem", "phnt-pure"}
    rc, s = run(home, "status", "--name", "phnt-pure")
    assert any(a["entry"] and a["entry"]["args"][-1] == "phnt-pure" for a in s["apps"])
    rc, u = run(home, "uninstall", "--name", "phnt-pure")
    toml = (home / ".codex" / "config.toml").read_text()
    assert "phnt-pure" not in toml and "[mcp_servers.phnt-sem]" in toml
    assert "phnt-sem" in json.loads((home / ".gemini" / "settings.json").read_text())["mcpServers"]
    rc, bad = run(home, "install", "--name", "phnt pure")
    assert rc == 2 and "1-32 letters" in bad["error"]
    # served with --instance: its own title and folder
    env = dict(os.environ, HOME=str(tmp_path / "h2"), USERPROFILE=str(tmp_path / "h2"))
    env.pop("PHNT_CLIENT_DIR", None)
    p = subprocess.run([NODE, str(INDEX), "--instance", "phnt-pure"],
                       input='{"jsonrpc":"2.0","id":0,"method":"initialize","params":{}}\n'
                             '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"check_connection",'
                             '"arguments":{"address":"127.0.0.1:1"}}}\n',
                       capture_output=True, text=True, env=env, timeout=30)
    first = json.loads(p.stdout.splitlines()[0])["result"]
    assert first["serverInfo"]["title"] == "phnt: phnt-pure" and "for one instrument" in first["instructions"]
    assert (tmp_path / "h2" / ".phnt-client" / "phnt-pure").is_dir()


def test_the_python_client_takes_an_instance_too(tmp_path, monkeypatch):
    import io
    from phenom_translator import client
    monkeypatch.delenv("PHNT_CLIENT_DIR", raising=False)
    monkeypatch.setattr(client.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(client, "INSTANCE", None)
    assert client.main(["--instance", "no good"]) == 2
    out = io.StringIO()
    monkeypatch.setattr(client, "INSTANCE", "phnt-pure")
    client.serve(io.StringIO('{"jsonrpc":"2.0","id":0,"method":"initialize","params":{}}\n'), out)
    info = json.loads(out.getvalue().splitlines()[0])["result"]
    assert info["serverInfo"]["title"] == "phnt: phnt-pure" and "for one instrument" in info["instructions"]
    assert client.data_dir() == tmp_path / ".phnt-client" / "phnt-pure"
