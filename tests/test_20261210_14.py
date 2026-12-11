"""2026.12.10.14: the rules .13's shorter MCP instructions dropped are back; particles' row median is .11's at the
ends again (.12 padded them); a survey test waits for the approval's lock to go."""
import numpy as np

from phenom_translator import analysis, mcp_server


def test_the_instructions_keep_the_rules_found_nowhere_else():
    t = " ".join(mcp_server.INSTRUCTIONS.split())
    assert "An image without points is taken where the stage is" in t and "points [[0, 0]] for the start" in t
    assert "never present its steps as approved by anyone but the person who answered its question" in t
    assert "you cannot change them" in t and "phnt profile set KEY VALUE" in t
    assert "never on your own" in t and "always report compositions as approximate" in t
    assert len(mcp_server.INSTRUCTIONS) < 3000            # still well under the 4 691 characters before .13


def test_the_running_median_shortens_its_window_at_the_ends():
    rng = np.random.default_rng(3)
    for n in (1, 7, 31, 40, 500):
        v = rng.normal(size=n).cumsum()
        old = np.array([np.median(v[max(0, i - 15):i + 16]) for i in range(n)])
        assert np.array_equal(analysis.running_median(v, 15), old), n
