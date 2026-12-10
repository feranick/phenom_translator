"""2026.12.09.11: ADOPTING_LABT.md step 10 (first half). labt-client is the facility users' client; phnt's own still
pairs with labt's session (tests/test_mcpb.py) and ships for this one release; the guides point at labt-client; the
tool list labt-client shows for phnt (labt's client_tools/phnt.json) is made from phnt's MCP server."""
import json
from pathlib import Path

from lab_translator.sessions import MCPTools

from phenom_translator import facility, mcp_server

ROOT = Path(__file__).resolve().parents[1]


def labt_client_tools() -> list:
    """What labt's lab_translator/client_tools/phnt.json should hold (white paper step 4.5): the session's list,
    whose descriptions are the same on Python 3.12 and 3.13 (cleandoc)."""
    return facility.INSTRUMENT.tools.list()


def test_the_list_for_labt_client_is_the_sessions_without_pair():
    import inspect
    tools = labt_client_tools()
    raw = MCPTools(mcp_server.server, names=mcp_server.USER_TOOLS).list()
    assert [t["name"] for t in tools] == [t["name"] for t in raw]
    assert all(t["description"] == inspect.cleandoc(t["description"]) for t in tools)
    assert {t["name"] for t in tools} == set(mcp_server.USER_TOOLS) and "pair" not in {t["name"] for t in tools}
    json.dumps(tools)


def test_the_guides_point_at_labt_client():
    ug = (ROOT / "USER_GUIDE.md").read_text(encoding="utf-8")
    assert "labt-client" in ug and "labt-client-phnt.mcpb" in ug and "lab_translator/blob/main/USER_GUIDE.md" in ug
    assert "phnt-client-setup.exe" not in ug                   # no longer how users install
    ag = (ROOT / "ADMIN_GUIDE.md").read_text(encoding="utf-8")
    assert "labt-client" in ag and "removed in 2026.12.09.12" in ag
