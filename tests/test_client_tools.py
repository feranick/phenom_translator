"""labt-client-phnt (ADOPTING_LABT.md section 10, labt .26): phnt releases the Phenom's own entry for facility
users' computers, built by labt's reusable workflow from client_tools/phnt.json. The file must be what a session
lists after pairing, and the workflow must use the labt that phnt pins."""
import re
import tomllib
from pathlib import Path

from lab_translator import build_client

from phenom_translator.facility import INSTRUMENT

ROOT = Path(__file__).resolve().parents[1]
MAKE = ("python -m lab_translator.build_client tools --instrument phenom_translator.facility:INSTRUMENT "
        "--out client_tools/phnt.json")


def test_the_clients_tool_list_is_up_to_date():
    assert not build_client.stale_tools(ROOT / "client_tools" / "phnt.json", INSTRUMENT), MAKE


def test_the_client_job_uses_the_labt_phnt_pins():
    """labt's client.yml@client-v1 (labt 2026.12.12.4) builds the labt pyproject.toml pins, through labt_install:
    moving the pin is pyproject.toml alone."""
    pin = next(d for d in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
               ["dependencies"] if d.startswith("lab_translator=="))
    assert pin.startswith("lab_translator==2026.")
    ci = (ROOT / ".github" / "workflows" / "installer.yml").read_text(encoding="utf-8")
    uses = re.findall(r"uses: feranick/lab_translator/\.github/workflows/client\.yml@(\S+)", ci)
    assert uses == ["client-v1"], uses
    job = ci[ci.index("  client:"):]
    assert "tool: phnt" in job and "labt_install: python installer/labt.py install" in job
    assert "contents: write" in job


def test_the_session_window_names_phnts_releases():
    assert INSTRUMENT.repo == "https://github.com/feranick/phenom_translator"
