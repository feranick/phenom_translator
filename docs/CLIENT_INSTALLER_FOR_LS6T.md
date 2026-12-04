# The client installer: how phnt did it, for ls6t to do the same

phnt 2026.12.03.16, 3 December 2026. Written for ls6t (labspec_translator), whose client phnt's is adapted from:
the same `mcpb/server/index.js`, the same `client.py`, the same `build_mcpb.py`. Everything below is in phnt's
repository; file names are phnt's, and section 9 maps them to ls6t's.

## 1. What it solves

The Claude desktop app takes the `.mcpb` in one click. Every other chat app needed, until now:

1. Node.js installed (or Python, for the Python client);
2. `ls6t-client.js` downloaded and kept somewhere permanent;
3. the app's settings file found (TOML for Codex, JSON for the others, a list with UUIDs for LM Studio Bionic);
4. an entry typed by hand, with full paths, in the right syntax.

Each step is a place where a user stops and asks. The installer reduces it to **one file to run on Windows, or one
line to paste in Terminal on a Mac or Linux**, with nothing else to install.

## 2. Decisions (Nicola, 3 Dec)

| Question | Decision |
|---|---|
| Runtime | **One executable, no Node.js needed**: Node's single executable application (SEA) built from the same `index.js` |
| Windows | An **NSIS installer**, per-user (no administrator), that installs the executable and runs its `install` |
| macOS (and Linux) | A **one-line `curl ... \| sh`** script; no Apple Developer ID for now (no signed `.pkg`) |
| Scope | Each translator its own client (phnt did phnt only); this document is how ls6t does the same |

## 3. The design: the client installs itself

The installer logic is **in the client**, not in the installers:

```
phnt-client install [--apps codex,gemini,bionic,lmstudio,claude-code,cursor,claude | all] [--no-copy]
phnt-client uninstall [--apps ...]
phnt-client status
```

So it is written once (JavaScript, no packages), tested once on every OS, and the same in the executable and in the
plain `.js`. The Windows installer and the shell script only put the file in place and run `install`.

**`install`:**

1. Copies itself to `~/.phnt-client/bin/phnt-client` (`.exe` on Windows; `phnt-client.js` when run by node), unless
   it is already there or `--no-copy` (the Windows installer keeps it in `%LOCALAPPDATA%\Programs\phnt-client`).
   With the executable, the entry's command is the executable and `args` is empty; with node, the command is
   `process.execPath` (node's full path) and `args` is the script's.
2. Finds the apps: an app is present when its settings folder (or file) exists. Default: every app found **except
   Claude desktop** (it has the `.mcpb`; `--apps claude` adds a settings entry instead). When Claude desktop is
   chosen and a `.mcpb` of ours is in `Claude Extensions`, it warns that the tools would be listed twice.
3. Edits each settings file under these rules:
   - **read and checked first**: a file that is not plain JSON is left exactly as it is, with the reason (VS Code
     style JSON with comments would be one); the other apps are still done, and the exit code is 1;
   - **one backup, of the file as it was before the client first changed it**: `<file>.phnt-backup`, written once
     and never overwritten (a timestamped backup per run was tried first: install then uninstall in the same second
     replaced the user's original with the client's own version);
   - **only our entry** added, replaced or removed; everything else kept (for JSON, re-serialised with 2 spaces;
     for TOML, edited as text, see below);
   - **written whole or not at all**: a temporary file, then a rename; the file's mode kept;
   - **idempotent**: an entry that is already right is left alone ("already there"), and no backup is made.
4. Says, app by app, what it did, and "quit those apps completely and open them again". `--json` gives the same as
   JSON (for the tests).

**`uninstall`** removes the entries the same way. **`status`** lists each app: found or not, its entry, and whether
the program the entry runs still exists ("MISSING: install again").

**`--home DIR`** points everything at another home folder (with `%APPDATA%` taken as `DIR\AppData\Roaming`): the tests
use it. Documented only as a testing option.

## 4. The apps and their files

| App (`--apps`) | Settings file | Format of our entry |
|---|---|---|
| `codex`: ChatGPT desktop / Codex CLI / IDE | `~/.codex/config.toml` | `[mcp_servers.phnt-sem]` with `command`, `args`, `tool_timeout_sec = 120` |
| `gemini`: Gemini CLI | `~/.gemini/settings.json` | `mcpServers.phnt-sem = {command, args}` |
| `bionic`: LM Studio Bionic | `~/.lmstudio/apps/bionic/.internal/ng-mcp.json` | an item of `servers`: `{id: <new UUID>, name, enabled: true, connection: {type: "stdio", command, args}}`; found again by `name` |
| `lmstudio`: LM Studio | `~/.lmstudio/mcp.json` | `mcpServers.phnt-sem` |
| `claude-code`: Claude Code (user scope) | `~/.claude.json` | `mcpServers.phnt-sem = {type: "stdio", command, args, env: {}}` |
| `cursor`: Cursor | `~/.cursor/mcp.json` | `mcpServers.phnt-sem` |
| `claude`: Claude desktop, only when asked | macOS `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`, Linux `~/.config/Claude/`, file `claude_desktop_config.json` | `mcpServers.phnt-sem` |

Notes:

- **Codex's TOML without a TOML library**: our table `[mcp_servers.phnt-sem]` and its sub-tables
  (`[mcp_servers.phnt-sem.env]`) are removed as text, from their header to the next `[` header; the new block is
  appended at the end. Strings are written as `JSON.stringify` writes them, which is a valid TOML basic string,
  Windows backslashes included. Comments and every other table are kept as they were.
- **Bionic** must be closed: it may write its file again when it quits. A missing `ng-mcp.json` is refused with
  "start Bionic once, quit it, and install again" (its schema is not ours to invent).
- **`~/.claude.json`** holds much more than MCP servers (projects, counters): only `mcpServers` is touched.
- Not covered (by hand): VS Code (`mcp.json` with a `servers` key, its own place per OS and profile), and any app
  whose file has comments.

## 5. The single executable (no Node.js)

`installer/build_client_exe.py --target <windows-x64|macos-arm64|macos-x64|linux-x64> [--node PATH] [--setup MAKENSIS]`:

1. `build_mcpb.build()` makes `dist/phnt-client.js` (version and tool list filled in): the SEA's main script. It
   must be one CommonJS file with only Node's built-in modules (true of the client already).
2. `sea-config.json`: `{"main": "phnt-client.js", "output": "sea-prep.blob", "disableExperimentalSEAWarning": true,
   "useSnapshot": false, "useCodeCache": false}`; `node --experimental-sea-config sea-config.json` makes the blob.
   Without the code cache the blob does not depend on the CPU, so the Intel Mac build is made on an Apple Silicon
   runner: the blob by the runner's node, the binary the **official node of the same version** for x64
   (`nodejs.org/dist/<v>/node-<v>-darwin-x64.tar.gz`). The two must be one version.
3. A copy of the node binary gets the blob with **postject** (`npx --yes postject@1.0.0-alpha.6 <exe> NODE_SEA_BLOB
   sea-prep.blob --sentinel-fuse NODE_SEA_FUSE_fce680ab2cc467b6e072b8b5df1996b2`, plus `--macho-segment-name
   NODE_SEA` on macOS). On macOS the signature is removed before (`codesign --remove-signature`) and an ad-hoc one
   made after (`codesign --sign -`): an unsigned arm64 binary does not run.
4. `phnt-client-<target>.sha256`, and on macOS and Linux `phnt-client-<target>.gz` (gzip -9).

Sizes: the executable is node itself plus about 30 kB: about 117 MB on Linux, a little less on macOS and Windows.
Gzipped about 43 MB; the Windows installer (LZMA) about 29 MB.

**In the script**, three things matter under the SEA:

- `require('node:sea').isSea()` is true: treat it as "started as a program" (section 7);
- `process.execPath` is the executable itself: that is what `install` copies and what the entries run;
- `process.argv` is `[exe, exe, ...arguments]` (Node repeats the executable in place of the script), so
  `process.argv.slice(2)` is unchanged.

## 6. The installers

**Windows: `installer/phnt-client.nsi`** (`makensis -DVERSION=... -DEXE=... -DOUTFILE=... phnt-client.nsi`; use `-D`:
it works with makensis on every OS, `/D` only on Windows):

- `RequestExecutionLevel user`, `InstallDir $LOCALAPPDATA\Programs\phnt-client`, HKCU uninstall key;
- `taskkill /F /IM phnt-client.exe` first: a chat app running the old client holds the file;
- installs `phnt-client.exe`, then `nsExec::ExecToLog '"$INSTDIR\phnt-client.exe" install --no-copy'`: the
  client's own lines (app by app) appear in the installer's details;
- the uninstaller runs `phnt-client.exe uninstall` first, then removes the program; `~\.phnt-client` (token, pins)
  is kept: it is the user's;
- the welcome page says to quit the chat apps first; the finish page says to open them again and where to go next.

**macOS and Linux: `installer/install-phnt-client.sh`**, attached to every release:

```
curl -fsSL https://github.com/feranick/phenom_translator/releases/latest/download/install-phnt-client.sh | sh
```

- `uname -s`/`uname -m` give the target (`Darwin-arm64`, `Darwin-x86_64`, `Linux-x86_64`; anything else: the Python
  client);
- downloads `phnt-client-<target>.gz` and `.sha256` from the same release (`PHNT_CLIENT_BASE` overrides the URL: the
  tests use `file://`), gunzips, **compares the SHA-256** (`shasum -a 256` on macOS, `sha256sum` on Linux) and
  refuses a mismatch;
- puts it in `~/.phnt-client/bin/phnt-client`, `chmod 755`, removes `com.apple.quarantine` if present (curl sets
  none, which is why Gatekeeper does not block an unsigned binary fetched this way);
- runs `phnt-client install "$@"`: options go after `sh -s --`, e.g. `| sh -s -- --apps codex,gemini`.

## 7. Lessons that apply to ls6t too

- **The extension did not start under Claude desktop's built-in Node** (phnt .15, found the same evening as ls6t's
  own .15): Claude runs an extension as an Electron UtilityProcess through a wrapper, so `require.main === module` is
  false. ls6t's `startedAsProgram()` (realpath of `argv[1]`) is the fix; phnt adopted its realpath comparison. With
  the executable add `isSea()` to it.
- **Claude writes an extension's stderr to `~/Library/Logs/Claude/main.log`** (`[UtilityProcess stderr]`), not to
  `mcp-server-<name>.log`, which only shows the messages: what made the start problem visible.
- **One backup, never overwritten** (section 3): a per-run timestamped backup can replace the user's original.
- **Codex's TOML as text** is enough when only our own table is touched; never re-serialise the user's TOML.
- **Refuse a file that does not parse**, and say so; never "fix" it.
- **Windows: kill our own client before replacing it**; a chat app keeps it open.
- **The NSIS `-D` defines** work with makensis on Linux too, so the installer script can be compiled in a Linux test.

## 8. Tests and CI

`tests/test_client_install.py` (node on the source, with `--home` and `--json`):

- install into a home with Codex (TOML with comments, another server and an old phnt table with a sub-table),
  Gemini, Bionic, Claude Code, Cursor: one entry each, everything else kept, the old table replaced, the copied
  script equal to the source, the original kept once as `.phnt-backup`; a second install changes nothing;
- uninstall removes only ours, from every format; a second uninstall changes nothing;
- a file that does not parse is left as it is, without a backup, and the others are done (exit 1);
- Claude desktop only with `--apps claude`; an unknown app is named;
- no app found: a note pointing to the `.mcpb`;
- the one-line script against a `file://` release: a fake executable gzipped with its checksum installs and runs
  `install`; a wrong checksum installs nothing.

CI (`.github/workflows/installer.yml`):

- **Linux** (`client` job): the tests, then the `.mcpb`, the `.js` and `phnt-client-linux-x64`; the executable
  answers `initialize`; the one-line script against the built `.gz` installs into a temporary home; uninstall.
- **macOS** (`client-macos`, `macos-latest`): `macos-arm64`, then `macos-x64` with the official x64 node of the same
  version; `codesign --verify` both; the arm64 one answers `initialize`; the one-line script installs Codex's entry
  and leaves Claude desktop alone until `--apps claude`.
- **Windows** (in the PC installer's `windows` job, where NSIS is already set up): `phnt-client-windows-x64.exe` and
  `phnt-client-setup.exe`; the setup run silently (`/S`) adds the Gemini entry, the installed client answers
  `initialize`, the uninstaller (`/S _?=<dir>` to wait for it) removes the entry.
- Each job attaches its files to the tag's release; `.../releases/latest/download/<file>` always gives the latest.

## 9. For ls6t: what to rename

| phnt | ls6t |
|---|---|
| entry `phnt-sem` | `ls6t-raman` (what USER_GUIDE already uses) |
| `~/.phnt-client`, `PHNT_CLIENT_DIR`, `PHNT_CLIENT_BASE` | `~/.ls6t-client`, `LS6T_CLIENT_DIR`, `LS6T_CLIENT_BASE` |
| `phnt-client[-<target>]`, `phnt-client-setup.exe`, `install-phnt-client.sh` | `ls6t-client...`, `ls6t-client-setup.exe`, `install-ls6t-client.sh` |
| `.phnt-backup`, `.phnt-tmp` | `.ls6t-backup`, `.ls6t-tmp` |
| `feranick/phenom_translator` | `feranick/labspec_translator` |
| "Phenom PC", port 8773 | "Raman PC", port 8643 |

The `install`/`uninstall`/`status` code (about 300 lines in phnt's `mcpb/server/index.js`, from
"install / uninstall / status" to `sayInstall`) can be copied with those names changed; nothing else in it is
specific to phnt.
