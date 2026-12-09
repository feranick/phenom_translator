"""2026.12.03.17, the per-machine installer: the parts of winsetup and connect that run on any OS (the installer
itself is tested by CI on a Windows runner, elevated: .github/workflows/installer.yml)."""
from phenom_translator import connect, facility, winsetup


def test_admins_from_the_installer_box():
    assert winsetup.split_admins("WIN\\a; WIN\\b,WIN\\c\n") == ["WIN\\a", "WIN\\b", "WIN\\c"]
    assert winsetup.split_admins("") == [] and winsetup.split_admins(None) == []


def test_the_entry_uses_phnt_mcp_on_the_path_after_the_machine_install():
    py = r"C:\Program Files\phnt\python\python.exe"
    i = connect.instructions("operator", "sem-pc.example.edu", py, on_path=True)
    assert i["remote"]["mcpServers"]["phnt"]["args"][-1] == "phnt-mcp"
    assert i["remote_user_view"]["mcpServers"]["phnt-user"]["args"][-1] == "phnt-mcp --access user"
    assert i["check"] == "ssh -x operator@sem-pc.example.edu phnt instrument status"
    t = connect.text(i)
    assert '"phnt-mcp"' in t and '"phnt-mcp --access user"' in t
    old = connect.instructions("operator", "sem-pc.example.edu", r"C:\Users\operator\AppData\Local\Programs\phnt"
                               r"\python\python.exe", on_path=False)
    assert old["remote"]["mcpServers"]["phnt"]["args"][-1].endswith('python.exe" -m phenom_translator.mcp_server')


def test_facility_setup_adds_the_admins_once(tmp_path, monkeypatch):
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "f"))
    log = winsetup.Log(None)
    assert winsetup.facility_setup(["WIN\\second"], log)
    pol, _ = facility.load_policy()
    me = facility.current_user()
    assert [facility.norm(a) for a in pol["admins"]] == [facility.norm(me), facility.norm("WIN\\second")]
    assert winsetup.facility_setup(["win\\SECOND"], log)                 # again: nothing added twice
    pol, _ = facility.load_policy()
    assert len(pol["admins"]) == 2
    assert (tmp_path / "f" / "live").is_dir() and (tmp_path / "f" / "tls" / "phnt-cert.pem").exists()   # labt's name
    assert not log.warnings, log.warnings
