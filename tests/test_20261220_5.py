"""phnt 2026.12.20.5: Audit Tier 3 hygiene & EDS Accelerate BLAS warning cleanup."""
from __future__ import annotations

import ast
import warnings
from pathlib import Path

import numpy as np

from phenom_translator import eds, fake

ROOT = Path(__file__).resolve().parents[1]


def test_eds_basis_has_no_subnormals_and_fit_emits_no_runtime_warnings():
    sp = fake.eds_spectrum({"Mo": 0.6, "S": 0.4}, 15.0, 30, seed=3)
    e = eds.energies(sp)
    mn, kv = float(sp.get("mn_fwhm_ev") or 130.0), float(sp.get("kv") or 15.0)
    _, _, cols_T = eds._basis(e, float(sp["ev_per_ch"]), kv, mn, ["Mo", "S"], None, 200.0)
    assert cols_T is not None
    nonzero = cols_T[cols_T > 0]
    assert nonzero.size > 0 and float(nonzero.min()) > 1e-30
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        res = eds.analyse(sp)
    els = {f["element"] for f in res["families"] if f["detected"]}
    assert {"Mo", "S"} <= els


def test_ci_session_check_has_no_unused_time_import():
    src = (ROOT / "tools" / "ci_session_check.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ]
    assert "time" not in imported


def test_install_md_homebrew_tk_example_matches_python_312():
    text = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "python-tk@3.12" in text and "python-tk@3.13" not in text
