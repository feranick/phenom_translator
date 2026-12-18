"""phnt 2026.12.18.2: the installed guides send every relative link that is not a shipped guide to the repository at
the release's tag (as labt 2026.12.18.3's template): README's examples/studies.json pointed at docs\\examples, which
the setup does not have (the examples are installed beside docs\\, not in it)."""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
TAG = "https://github.com/feranick/phenom_translator/blob/2026.12.18.2/"


def _b():
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "installer" / "build_installer.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    return b


def test_links_to_repository_files_go_to_the_release_s_tag():
    b = _b()
    body = ('<a href="examples/studies.json">s</a> <a href="docs/discovery/README.md">d</a> '
            '<a href="planning.md#x">p</a> <a href="docs/discovery/scripts/load_unload_probe.py">q</a> '
            '<a href="docs/">f</a> <a href="./examples/../examples/studies.json#k">n</a>')
    out = b.doc_links_to_repo(body, "2026.12.18.2")
    for path in ("examples/studies.json", "docs/discovery/README.md", "planning.md#x",
                 "docs/discovery/scripts/load_unload_probe.py", "examples/studies.json#k"):
        assert f'href="{TAG}{path}"' in out, path
    assert 'href="https://github.com/feranick/phenom_translator/tree/2026.12.18.2/docs"' in out


@pytest.mark.parametrize("href", ["USER_GUIDE.html#x", "INSTALL.html", "ADMIN_GUIDE.md", "#units",
                                  "https://example.org/a.json", "mailto:ferralis@mit.edu", "/abs/x.json",
                                  "../outside.json", "C:/x.json"])
def test_links_that_stay_as_they_are(href):
    body = f'<a href="{href}">x</a>'
    assert _b().doc_links_to_repo(body, "2026.12.18.2") == body


def test_the_shipped_guides_have_no_relative_link_left_to_a_missing_file():
    """Each guide as the setup renders it: a relative link left is a shipped guide's .html (or an anchor)."""
    markdown = pytest.importorskip("markdown")
    b = _b()
    shipped = {d[:-3] + ".html" for d in b.DOCS}
    seen = set()
    for name in b.DOCS:
        body = markdown.markdown((ROOT / name).read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
        body = re.sub(r'href="(' + "|".join(re.escape(d[:-3]) for d in b.DOCS) + r')\.md(#[^"]*)?"',
                      lambda m: f'href="{m.group(1)}.html{m.group(2) or ""}"', body)
        body = b.doc_links_to_repo(body, "2026.12.18.2")
        for h in re.findall(r'href="([^"]+)"', body):
            seen.add(h)
            if "://" not in h and not h.startswith(("#", "mailto:")):
                assert h.split("#")[0] in shipped, (name, h)
    assert f"{TAG}examples/studies.json" in seen
