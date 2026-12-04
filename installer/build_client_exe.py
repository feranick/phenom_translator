"""Builds the phnt client as one executable with no Node.js needed (2026.12.03.16): Node's single executable
application (SEA) made from dist/phnt-client.js (installer/build_mcpb.py). The same file is the MCP server for the
chat apps and its own installer (`phnt-client install`).

    python installer/build_client_exe.py --target macos-arm64 [--node PATH] [--out DIR]

  --target   windows-x64 | macos-arm64 | macos-x64 | linux-x64: the name of the file (phnt-client-<target>[.exe])
  --node     the Node binary to build into the file (default: the node running here). For another architecture of
             the same OS (macos-x64 on an Apple Silicon runner), the official node of the SAME version for that
             architecture: the preparation blob is made by the node running here, and the two must be one version.

--setup MAKENSIS (windows-x64): also dist/phnt-client-setup.exe, the installer (installer/phnt-client.nsi).
Mac and Linux: also phnt-client-<target>.gz, which installer/install-phnt-client.sh downloads.

Steps (Node's documentation, "Single executable applications"): the script and a sea-config.json, `node
--experimental-sea-config` makes the blob, a copy of the Node binary gets it with postject (the npm package, run with
npx), and on macOS the copy's signature is removed before and an ad-hoc one made after (codesign: an unsigned
arm64 binary does not run). Then dist/phnt-client-<target>.sha256, which the one-line installer checks.

No Apple Developer ID or Windows code signing yet: a downloaded file gets Gatekeeper's or SmartScreen's warning.
The Mac/Linux one-line installer fetches with curl, which sets no quarantine flag, so Gatekeeper is not involved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FUSE = "NODE_SEA_FUSE_fce680ab2cc467b6e072b8b5df1996b2"
POSTJECT = "postject@1.0.0-alpha.6"
TARGETS = ("windows-x64", "macos-arm64", "macos-x64", "linux-x64")


def run(cmd: list, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def npx() -> str:
    return shutil.which("npx.cmd") or shutil.which("npx") or "npx"


def build(target: str, node: str | None = None, out_dir: Path | None = None, postject: list | None = None) -> Path:
    if target not in TARGETS:
        raise SystemExit(f"--target: one of {', '.join(TARGETS)}")
    sys.path.insert(0, str(ROOT / "installer"))
    import build_mcpb as B
    out_dir = Path(out_dir or ROOT / "dist")
    B.build(out_dir)                                   # dist/phnt-client.js (and the .mcpb)
    work = out_dir / f"sea-{target}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    shutil.copy(out_dir / B.SCRIPT, work / "phnt-client.js")
    (work / "sea-config.json").write_text(json.dumps({
        "main": "phnt-client.js", "output": "sea-prep.blob", "disableExperimentalSEAWarning": True,
        "useSnapshot": False, "useCodeCache": False}), encoding="utf-8")
    here = shutil.which("node") or "node"
    run([here, "--experimental-sea-config", "sea-config.json"], cwd=work)
    exe = out_dir / (f"phnt-client-{target}" + (".exe" if target.startswith("windows") else ""))
    shutil.copy(node or here, exe)
    os.chmod(exe, 0o755)
    mac = target.startswith("macos")
    if mac:
        run(["codesign", "--remove-signature", exe])
    cmd = (postject or [npx(), "--yes", POSTJECT]) + [exe, "NODE_SEA_BLOB", work / "sea-prep.blob",
                                                      "--sentinel-fuse", FUSE]
    if mac:
        cmd += ["--macho-segment-name", "NODE_SEA"]
    run(cmd)
    if mac:
        run(["codesign", "--sign", "-", exe])
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    exe.with_name(exe.name.replace(".exe", "") + ".sha256").write_text(f"{digest}  {exe.name}\n", encoding="utf-8")
    if not target.startswith("windows"):            # what the one-line installer downloads: about a third the size
        import gzip
        with open(exe, "rb") as src, gzip.open(f"{exe}.gz", "wb", compresslevel=9) as dst:
            shutil.copyfileobj(src, dst)
    shutil.rmtree(work, ignore_errors=True)
    return exe


def setup(exe: Path, version: str, makensis: str = "makensis") -> Path:
    """dist/phnt-client-setup.exe: the Windows installer around the built executable (installer/phnt-client.nsi)."""
    out = exe.with_name("phnt-client-setup.exe")
    run([makensis, f"-DVERSION={version}", f"-DEXE={exe}", f"-DOUTFILE={out}", ROOT / "installer" / "phnt-client.nsi"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", required=True, choices=TARGETS)
    ap.add_argument("--node", help="the Node binary to build into the file (default: this one)")
    ap.add_argument("--out", help="folder (default: dist/)")
    ap.add_argument("--postject", help="a postject command already installed (default: npx postject)")
    ap.add_argument("--setup", metavar="MAKENSIS", help="windows-x64: also the installer, with this makensis")
    a = ap.parse_args(argv)
    exe = build(a.target, a.node, Path(a.out) if a.out else None, [a.postject] if a.postject else None)
    print(f"{exe}  ({exe.stat().st_size // (1024 * 1024)} MB)")
    if a.setup:
        import build_mcpb as B
        print(setup(exe, B.phnt_version(), a.setup))
    return 0


if __name__ == "__main__":
    sys.exit(main())
