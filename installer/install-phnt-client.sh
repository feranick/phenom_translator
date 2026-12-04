#!/bin/sh
# The phnt client on macOS and Linux, in one line (2026.12.03.16):
#
#   curl -fsSL https://github.com/feranick/phenom_translator/releases/latest/download/install-phnt-client.sh | sh
#
# It downloads the client built for this computer (one executable: no Node.js or Python needed), checks it against
# its SHA-256 from the same release, puts it in ~/.phnt-client/bin and runs `phnt-client install`, which adds phnt
# to the chat apps it finds (ChatGPT desktop / Codex, Gemini CLI, LM Studio, LM Studio Bionic, Claude Code, Cursor)
# and says what it did. Options go after `sh -s --`, e.g. `... | sh -s -- --apps codex,gemini`. Run again to update.
# Claude desktop: phnt-client.mcpb instead. Remove: ~/.phnt-client/bin/phnt-client uninstall
#
# A file fetched with curl carries no quarantine flag, so macOS Gatekeeper does not block it (the client is not
# signed with an Apple Developer ID).
set -eu

REPO="https://github.com/feranick/phenom_translator"
BASE="${PHNT_CLIENT_BASE:-$REPO/releases/latest/download}"

say() { printf '%s\n' "phnt client: $*"; }

os=$(uname -s)
arch=$(uname -m)
case "$os-$arch" in
  Darwin-arm64) target=macos-arm64 ;;
  Darwin-x86_64) target=macos-x64 ;;
  Linux-x86_64) target=linux-x64 ;;
  *) say "no build for $os $arch: use the Python client (USER_GUIDE.md, 'By hand')"; exit 1 ;;
esac

home_dir="${HOME:?}"
bin="$home_dir/.phnt-client/bin"
mkdir -p "$bin"
chmod 700 "$home_dir/.phnt-client" 2>/dev/null || true

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT INT TERM

say "downloading the client for $target ..."
curl -fsSL "$BASE/phnt-client-$target.gz" -o "$tmp/phnt-client.gz"
curl -fsSL "$BASE/phnt-client-$target.sha256" -o "$tmp/sum"
gunzip "$tmp/phnt-client.gz"

want=$(cut -d ' ' -f 1 < "$tmp/sum")
if command -v shasum >/dev/null 2>&1; then
  got=$(shasum -a 256 "$tmp/phnt-client" | cut -d ' ' -f 1)
else
  got=$(sha256sum "$tmp/phnt-client" | cut -d ' ' -f 1)
fi
if [ "$want" != "$got" ]; then
  say "the download does not match its checksum: NOT installed (try again; if it repeats, tell the instrument's admin)"
  exit 1
fi

chmod 755 "$tmp/phnt-client"
mv -f "$tmp/phnt-client" "$bin/phnt-client"
if [ "$os" = Darwin ]; then
  xattr -d com.apple.quarantine "$bin/phnt-client" 2>/dev/null || true
fi

"$bin/phnt-client" install "$@"
