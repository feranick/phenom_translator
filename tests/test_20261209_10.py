"""2026.12.09.10: ADOPTING_LABT.md steps 6.2, 8 and 9 (onto labt). The local browser panel on labt's web base
(http_util gone), lifecycle a facade on labt's Lifecycle("phnt"), and `admin init` again on a facility PC adopting
phnt's own certificate with its fingerprint."""
from pathlib import Path

from lab_translator import lifecycle as labt_lifecycle
from lab_translator import tls, web

from phenom_translator import facility, lifecycle, webpanel

ROOT = Path(__file__).resolve().parents[1]


def test_the_local_panel_is_served_by_labts_web_base():
    assert issubclass(webpanel._Handler, web.Handler) and webpanel._Handler.tool == "Phnt"   # X-Phnt, X-Phnt-Key
    assert not (ROOT / "phenom_translator" / "http_util.py").exists()


def test_lifecycle_is_labts_for_phnt():
    assert isinstance(lifecycle.LIFE, labt_lifecycle.Lifecycle) and lifecycle.LIFE.tool == "phnt"
    assert lifecycle.exit_file().name == lifecycle.NAME == "phnt-exit"      # the name the installer writes
    assert "phnt-exit" in (ROOT / "installer" / "phnt-end.ps1").read_text(encoding="utf-8")


def test_admin_init_again_adopts_the_facilitys_own_certificate(tmp_path, monkeypatch):
    """Step 9 on a facility PC from before labt: tls\\cert.pem / key.pem (phnt's self-made) become phnt-cert.pem /
    phnt-key.pem, the fingerprint the users' clients pinned unchanged."""
    monkeypatch.setenv("PHNT_FACILITY", str(tmp_path / "f"))
    facility.init()
    d = facility.FAC.tls_dir()
    (d / "phnt-cert.pem").rename(d / "cert.pem")
    (d / "phnt-key.pem").rename(d / "key.pem")
    fp = tls.fingerprint_of((d / "cert.pem").read_bytes())
    facility.init()
    assert sorted(p.name for p in d.iterdir()) == ["phnt-cert.pem", "phnt-key.pem"]
    assert tls.fingerprint_of((d / "phnt-cert.pem").read_bytes()) == fp
    assert facility.ensure_cert(d)["fingerprint"] == fp and not facility.ensure_cert(d)["own"]
