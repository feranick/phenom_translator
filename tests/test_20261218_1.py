"""phnt 2026.12.18.1 on labt 2026.12.18.2: the session's firewall rule on every network, tied to phnt's own Python,
its earlier inbound rules (a block rule left by a Cancel) deleted first, as labt's tls.firewall_commands, which the
admin page's "For users" gives an administrator."""
from pathlib import Path

from lab_translator import tls

NSI = Path(__file__).parents[1] / "installer" / "phnt.nsi"
PROGS = [r"$INSTDIR\python\pythonw.exe", r"$INSTDIR\python\python.exe"]


def _section(nsi: str, start: str, end: str = "SectionEnd") -> str:
    i = nsi.index(start)
    return nsi[i:nsi.index(end, i)]


def test_the_setup_adds_what_the_admin_page_gives_an_administrator():
    nsi = NSI.read_text(encoding="utf-8")
    section = _section(nsi, "SecFirewall\n")
    found = [ln.split("'")[1] for ln in section.splitlines() if "nsExec::ExecToLog" in ln]
    cmds = tls.firewall_commands("phnt session", 8773, PROGS)
    assert found == [c.replace("8773", "${PORT}") for c in cmds]
    assert "!define PORT 8773" in nsi and "profile=domain,private" not in nsi


def test_the_admin_page_names_the_installation_s_two_interpreters(tmp_path):
    """labt finds them from the session's Python: <install>\\python beside <install>\\bin (phnt's layout)."""
    inst = tmp_path / "phnt"
    (inst / "bin").mkdir(parents=True)
    (inst / "python").mkdir()
    for n in ("pythonw.exe", "python.exe"):
        (inst / "python" / n).write_text("", encoding="utf-8")
    progs = tls.setup_programs(str(inst / "python" / "pythonw.exe"), nt=True)
    assert [Path(p).name for p in progs] == ["pythonw.exe", "python.exe"]
    nsi = NSI.read_text(encoding="utf-8")
    assert 'RMDir /r "$INSTDIR\\bin"' in nsi                       # the setup does install bin\ beside python\


def test_the_uninstaller_removes_the_rules_it_added():
    nsi = NSI.read_text(encoding="utf-8")
    un = nsi[nsi.index('Section "Uninstall"'):]
    un = un[:un.index("SectionEnd")]
    assert 'delete rule name="phnt session"' in un
    for p in PROGS:
        assert f'delete rule name=all dir=in program="{p}"' in un
