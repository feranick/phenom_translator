"""The Windows installer's pieces and `phnt connect` (the installer itself is built and tested on GitHub's Windows
runners: .github/workflows/installer.yml)."""
import importlib.util
import json
import re
import zipfile
from pathlib import Path

import pytest

from phenom_translator import __version__, cli, connect, winsetup

ROOT = Path(__file__).resolve().parents[1]
PY = r"C:\Users\operator\AppData\Local\Programs\phnt\python\python.exe"


def _build():
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "installer" / "build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_path_add_and_remove():
    new, ch = winsetup.path_add(r"C:\a;C:\b", r"C:\phnt\bin")
    assert ch and new.endswith(r";C:\phnt\bin")
    assert winsetup.path_add(new, "C:\\phnt\\bin\\") == (new, False)
    assert winsetup.path_remove(new, r"C:\phnt\bin") == (r"C:\a;C:\b", True)
    assert winsetup.path_remove(r"C:\a", r"C:\phnt\bin") == (r"C:\a", False)


def test_remote_entry_is_the_one_that_worked_on_the_xl():
    # as it worked on the XL on 2026-12-01: the app on the Mac, ssh -T -x, BatchMode; the path quoted for cmd.exe on the PC
    e = connect.remote_entry("operator", "sem-pc.example.edu", r"C:\Program Files\Python312\python.exe")
    assert e == {"command": "ssh", "args": ["-T", "-x", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30",
                                            "operator@sem-pc.example.edu",
                                            '"C:\\Program Files\\Python312\\python.exe" -m phenom_translator.mcp_server']}


def test_connect_text_has_a_check_and_entries_that_parse():
    info = connect.instructions("operator", "sem-pc.example.edu", PY)
    t = connect.text(info)
    assert info["check"] == f"ssh -x operator@sem-pc.example.edu '\"{PY}\" -m phenom_translator.cli instrument status'"
    assert info["check"] in t
    # the entry to paste inside "mcpServers": { ... } and the whole file both parse, and give the same entry
    snippet = re.search(r'\n\s*"phnt": \{.*?\n  \}\n', t, re.S).group(0)
    assert json.loads("{" + snippet + "}")["phnt"] == info["remote"]["mcpServers"]["phnt"]
    whole = re.search(r"\n(\{\n  \"mcpServers\".*?\n\})\n", t, re.S).group(1)
    assert json.loads(whole) == info["remote"]
    assert info["local"]["mcpServers"]["phnt"] == {"command": PY, "args": ["-m", "phenom_translator.mcp_server"]}


def test_cli_connect_prints_text_and_json(capsys):
    assert cli.main(["connect", "--user", "u", "--host", "h.example"]) == 0
    out = capsys.readouterr().out
    assert "u@h.example" in out and "Settings > Developer > Edit config" in out
    assert cli.main(["connect", "--json", "--user", "u", "--host", "h.example"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["remote"]["mcpServers"]["phnt"]["args"][-2] == "u@h.example"


def test_connect_check_starts_the_server_as_an_app_would(monkeypatch, tmp_path):
    pytest.importorskip("mcp")
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    r = connect.check(timeout_s=60)
    assert r["ok"], r
    assert r["tools"] == connect.TOOLS


def test_winsetup_check_and_connect_txt(tmp_path, capsys, monkeypatch):
    pytest.importorskip("mcp")
    log = winsetup.Log(None)
    assert winsetup.check(log)
    p = winsetup.write_connect(Path(PY), log)
    assert p.name == "connect.txt" and PY in p.read_text(encoding="utf-8")
    assert not winsetup.pyphenom(log) and "PyPhenom was not found" in log.warnings[0]   # not on this computer
    monkeypatch.setenv("PHNT_MODE", "ui")
    log_ui = winsetup.Log(None)
    assert winsetup.pyphenom(log_ui) and not log_ui.warnings


def test_build_script_matches_the_package_and_the_nsis_script():
    b = _build()
    assert b.version() == __version__
    for d in b.DOCS:
        assert (ROOT / d).exists(), d
    nsi = (ROOT / "installer" / "phnt.nsi").read_text(encoding="utf-8")
    for launcher in re.findall(r"\$INSTDIR\\bin\\([\w-]+\.(?:ps1|cmd))", nsi):
        assert (ROOT / "installer" / "bin" / launcher).exists(), launcher
    assert "phenom_translator.winsetup install" in nsi and "phenom_translator.winsetup uninstall" in nsi
    # phnt's own processes are ended before files are replaced, in the installer and the uninstaller (2026-12-01)
    # (and again while a folder cannot be moved aside: a phnt the Claude app started again, 2026-12-02)
    assert nsi.count("!insertmacro EndPhnt") == 3 and (ROOT / "installer" / "phnt-end.ps1").exists()
    # the previous files moved aside, not deleted in place (delete-pending files blocked the new ones: _bz2.pyd);
    # phnt-installing while the files are replaced, removed after and on failure or cancel
    assert all(f"!insertmacro MoveAside {d}" in nsi for d in ("python", "bin", "docs", "examples"))
    # the session on the common desktop (every account sees it), removed by the uninstaller (2026.12.15.1, as labt
    # 2026.12.15.4's template); both Tk and no-Tk builds make it, like the Start menu's
    desk = nsi[nsi.index('Section "Session on every account\'s desktop" SecDesktop'):]
    desk = desk[:desk.index("SectionEnd")]
    assert desk.count('CreateShortcut "$DESKTOP\\phnt session.lnk"') == 2 and "!ifdef HAS_TK" in desk
    assert 'Delete "$DESKTOP\\phnt session.lnk"' in nsi[nsi.index('Section "Uninstall"'):]
    for fn in ("Function .onInit", "Function un.onInit"):
        body = nsi[nsi.index(fn):]
        assert "SetShellVarContext all" in body[:body.index("FunctionEnd")], fn      # $DESKTOP: the common desktop
    assert nsi.index('FileOpen $0 "$INSTDIR\\phnt-installing" w') < nsi.index("!insertmacro EndPhnt\n  !insertmacro WaitUnlocked")
    assert 'File /r "${STAGEFILES}"\n  Call RemoveMarker' in nsi
    assert "Function .onInstFailed" in nsi and "!define MUI_CUSTOMFUNCTION_ABORT PhntAbort" in nsi
    ps1 = (ROOT / "installer" / "phnt-end.ps1").read_text(encoding="utf-8")
    assert "instrument.lock" in ps1 and "'installer'" in ps1 and "Stop-Process" in ps1
    # found through CIM, which reads the path of processes started over SSH (Get-Process could not: they were missed)
    assert "Win32_Process" in ps1 and "ExecutablePath" in ps1 and "Get-Process python" not in ps1
    assert "exit 2" in ps1 and "run-request" in ps1
    assert "Sleep 500" in nsi and "exit code $0" in nsi                    # a grace before the question; the log
    for cmd in (ROOT / "installer" / "bin").glob("*.cmd"):
        assert "%~dp0..\\python\\python.exe" in cmd.read_text() and "phenom_translator." in cmd.read_text()
    wf = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
    assert "phnt-setup-" in wf and "connect check" in wf and "PHNT_MODE" in wf


def test_stage_python_turns_on_site_packages(tmp_path):
    b = _build()
    z = tmp_path / "python-3.12.10-embed-amd64.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("python312._pth", "python312.zip\n.\n\n# Uncomment to run site.main() automatically\n#import site\n")
        zf.writestr("python.exe", "x")
    assert b.stage_python(z, tmp_path / "py") == "312"
    pth = (tmp_path / "py" / "python312._pth").read_text().splitlines()
    assert "import site" in pth and "#import site" not in pth
    assert (tmp_path / "py" / "Lib" / "site-packages").is_dir()
