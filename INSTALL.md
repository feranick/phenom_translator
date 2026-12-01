# Installing phnt

phnt runs on the Windows PC connected to the Phenom XL, next to the Phenom software. The Claude app does not run on
that PC (Windows 10): it runs on another computer (a Mac) and starts phnt's MCP server on the instrument PC over
SSH ([From another computer, over SSH](#from-another-computer-over-ssh)).

## The installer (recommended)

`phnt-setup-<version>.exe` installs everything for your Windows account. It needs no administrator rights and no
network: it carries its own Python 3.12 with every package. It does **not** carry PyPhenom: that is the
instrument's own (licensed to it), installed by the Phenom software in `C:\Program Files\Python312\DLLs`, and phnt's
Python loads it from there.

1. **Get it** from the repository's *Releases* page (built for every version tag, see
   [Building the installer](#building-the-installer)) and copy it to the instrument PC.
2. **Log in with the Windows account** that the other computer will use over SSH. If a Claude app on another
   computer is using phnt, quit it (on a Mac: *Claude > Quit*): a running phnt cannot be replaced. The Phenom
   software can stay open.
3. **Run it.** It is not code-signed, so Windows SmartScreen may say *"Windows protected your PC"*: *More info > Run
   anyway*. Components:

   | Component | Default | What it does |
   |---|---|---|
   | phnt | always | The commands (`phnt`, `phnt-mcp`), the MCP server, a private Python, the guides, the examples |
   | Add phnt to PATH | on | `phnt` and `phnt-mcp` in any new PowerShell window |
   | Start menu shortcuts | on | *phnt PowerShell*, *phnt panel*, *phnt panel (browser)*, *Connect from another computer*, *phnt guides*, *Uninstall phnt* |
   | Start the browser panel when you log in | off | The operator panel opens in the browser at each log-in |
   | Start the operator panel when you log in | off | The same in its own window (tkinter) |

   It checks that everything loads, looks for PyPhenom and says where it found it (or where it looked), and
   precompiles the packages. Its last page opens `connect.txt`: how the Claude app on another computer reaches phnt
   here, with this installation's paths, this PC's name and your user name filled in (`phnt connect` prints the
   same).
4. **Check**: *Start > phnt > phnt PowerShell*, then `phnt status` (`pyphenom` found) and `phnt instrument status`.

| Where | What |
|---|---|
| `%LOCALAPPDATA%\Programs\phnt` | the program: `python\`, `bin\` (launchers), `docs\` (these guides, also as HTML), `examples\`, `install.log` |
| `%USERPROFILE%\phnt` | your data, kept by updates and by uninstalling: profile, discoveries, `connect.txt` |
| `%USERPROFILE%\phnt_runs` | the results |

**Updating:** run the new setup over the old one. It ends phnt's running processes itself first: a request that holds
the instrument gets STOP and up to 30 s to stop cleanly (settings put back), then the MCP servers the Claude app
started over SSH, panel feeds and panels end (`installer/phnt-end.ps1`; nothing else is touched). Afterwards quit
and reopen the Claude app and the panel, which lost their connection. The profile and the results stay, and the path
of phnt's Python does not change: nothing to change in the app's config.

**Uninstalling:** *Settings > Apps > Installed apps > phenom-translator (phnt) > Uninstall*, or *Start > phnt >
Uninstall phnt*. It removes the program and the PATH entry; your data stays. Remove the `phnt` entry from the Claude
app on the other computer yourself.

**Silent install** (for IT): `phnt-setup-<version>.exe /S`; `/WEBPANEL` also opens the browser panel at each
log-in; `/D=C:\path\phnt` (last on the line) changes the folder.

**PyPhenom not found:** the installer warns and finishes; `phnt status` shows where it looked. phnt looks for
`PyPhenom.pyd` with a plain import, then in `PHNT_PYPHENOM` if set, then in the DLLs folder of the usual Python 3.12
installs (`C:\Program Files\Python312\DLLs` first). If it is elsewhere, set the user environment variable
`PHNT_PYPHENOM` to its folder.

## From another computer, over SSH

The Claude app on the other computer runs `ssh` and, on the instrument PC, phnt's MCP server; the MCP messages go
over the SSH connection's stdin and stdout. No port to open but SSH's, no token: SSH keys are the authentication.

1. **On the instrument PC, the OpenSSH server** (PowerShell as administrator):
   ```powershell
   Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
   Start-Service sshd
   Set-Service sshd -StartupType Automatic
   ```
   (The capability adds the firewall rule for port 22.) Leave the SSH server's default shell as cmd.exe: the
   command in the app's entry is written for it.
2. **Your other computer's public key** (`~/.ssh/id_ed25519.pub`) goes in `C:\Users\<user>\.ssh\authorized_keys`.
   For a user in the Administrators group, Windows reads `C:\ProgramData\ssh\administrators_authorized_keys`
   instead, which must be readable only by Administrators and SYSTEM:
   ```powershell
   icacls C:\ProgramData\ssh\administrators_authorized_keys /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"
   ```
3. **The entry**: `connect.txt` (*Start > phnt > Connect from another computer*, or `phnt connect`) has the check
   command and the Claude app's entry, for this installation. From the other computer's terminal, the check:
   ```bash
   ssh -x <user>@<instrument-pc> '"C:\Users\<user>\AppData\Local\Programs\phnt\python\python.exe" -m phenom_translator.cli instrument status'
   ```
   must print the instrument's status (`"ok": true`): PyPhenom and its license work in an SSH session (seen on the
   XL's PC, 2026-12-01).
4. **In the Claude app** on the other computer: *Settings > Developer > Edit config*; inside `"mcpServers"`, the
   `phnt` entry from `connect.txt`, which looks like:
   ```json
   "phnt": {"command": "ssh", "args": ["-T", "-x", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30",
            "<user>@<instrument-pc>", "\"C:\\Users\\<user>\\AppData\\Local\\Programs\\phnt\\python\\python.exe\" -m phenom_translator.mcp_server"]}
   ```
   Quit the app completely (*Claude > Quit*) and open it again: *Settings > Developer* lists `phnt` as running (if
   it failed: `~/Library/Logs/Claude/mcp-server-phnt.log` on a Mac). The tools appear in chats started after that.

`-T`: no terminal; `-x`: no X11 forwarding (an SSH config may ask for it, and Windows refuses); `BatchMode=yes`: fail
at once rather than ask for a password the app cannot type; `ServerAliveInterval=30`: notice a dropped connection.
Windows 10's OpenSSH server has no post-quantum key exchange, and newer SSH clients print a warning about it: harmless.

Each chat that uses phnt starts its own server on the instrument PC; it ends when the chat's connection closes.

**Without the installer** (a Python 3.12 install with phnt installed into it, as before 2026.12.01.2): the same,
with that Python's path, e.g. `C:\Program Files\Python312\python.exe`. Not `py -3.12`: on the XL's PC the launcher
pointed to a per-user Python that was no longer there.

## The operator panel in a web browser

The same panel as a page in the browser, with no tkinter needed, on either computer:

- on the instrument PC: *Start > phnt > phnt panel (browser)*, or `phnt panel --web`; to have it open each time
  you log in, tick *Start the browser panel when you log in* in the installer (unticked by default; run the setup
  again to change it);
- on another computer, fed over SSH as below: `phnt panel --web --ssh <user>@<instrument-pc>`.

phnt starts a small web server on that computer only (127.0.0.1), opens the page, and keeps a window open (started
minimized from the Start menu and at log-in): closing it, or Ctrl+C, stops the panel; it shows the page's address,
to open it again after closing the browser tab. The address carries a random key, new each time: the page answers a request's
question and can stop it, so nothing without the key (another web page in the same browser) can call it, and only
under the names localhost and 127.0.0.1. `--port N` fixes the port; `--no-browser` prints the address only.

## The operator panel from another computer's browser (network)

The browser panel on the PC can also be opened from another computer's browser, with a one-time link from the
chat:

1. On the PC, once, as an administrator (PowerShell *Run as administrator*), allow the port in Windows' firewall
   (`phnt panel --web --network` prints this line with the right path):
   ```
   netsh advfirewall firewall add rule name="phnt panel (8773)" dir=in action=allow protocol=TCP localport=8773 program="C:\Users\<user>\AppData\Local\Programs\phnt\python\python.exe"
   ```
   Add `remoteip=` with your Mac's address or network to allow only those.
2. On the PC, start it: *Start > phnt > phnt panel (network)*, or `phnt panel --web --network`, or tick *Start the
   browser panel, also for other computers, when you log in* in the installer (`/NETPANEL` silently). It also opens
   the panel in the PC's own browser as before.
3. In the chat, ask Claude for panel access. Claude gives you a link with a one-time code
   (`https://<pc>:8773/?code=XXXXXXXX`: one use, 5 minutes) and the certificate's SHA-256 fingerprint. On the PC
   itself, `phnt panel-code` prints the same.
4. Open the link on the Mac. The first time, the browser warns that it does not know the certificate: open its
   details and accept it only if its SHA-256 fingerprint is the one from the chat. The panel opens (no login page);
   that browser stays connected until the panel restarts (or 12 h). A used or expired link says to ask for a new
   one.

It is HTTPS with a certificate phnt makes once for the PC's names (in `%USERPROFILE%\phnt\panel\tls`). To use a
certificate from a known authority instead (for an MIT host name, from MIT's IT), put it there as `cert.pem` (with
its chain) and `key.pem`: browsers then trust it without a warning; the fingerprint the chat gives is then that
certificate's. A Let's Encrypt certificate cannot come with the installer: Let's Encrypt must see the name proven
from the internet or in mit.edu's DNS, and renewed every 90 days.

## The operator panel on another computer

The panel (the SEM's state live, the request, STOP, Yes/No) runs on the instrument PC (*Start > phnt > phnt panel*),
seen over remote desktop, or as a window of its own on the other computer, fed by the PC over SSH (the same keys as
the Claude app). On a Mac:

1. A Python with tkinter: python.org's installer has it; with Homebrew, `brew install python-tk` (for
   `brew install python`). Check: `python3 -c "import tkinter; print(tkinter.TkVersion)"`.
2. phnt, from the repository (no PyPhenom needed there), either in a venv:
   ```bash
   cd ~/Software/phenom_translator          # or: git clone https://github.com/feranick/phenom_translator
   python3 -m venv .venv && . .venv/bin/activate
   pip install -e .
   ```
   or into your main Python, the one that has tkinter:
   ```bash
   cd ~/Software/phenom_translator
   python3 -m pip install -e .              # Homebrew's Python may want --user or --break-system-packages
   ```
   With `-e` the installed phnt is the repository itself: a `git pull` updates it. A plain `pip install .` copies
   it, and the next version needs `pip install .` again.
3. The panel, with the user and PC from `connect.txt`:
   ```bash
   phnt panel --ssh <user>@<instrument-pc>
   # or, when pip did not put phnt on the PATH:
   python3 -m phenom_translator.cli panel --ssh <user>@<instrument-pc>
   ```
   If it says it needs tkinter: `python3 -c "import tkinter; print(tkinter.TkVersion)"` fails too; with Homebrew,
   install the one for your Python's version (`python3 --version`), e.g. `brew install python-tk@3.13`.
   It runs `phnt panel-feed` on the PC with the installer's Python (`--python PATH` for another one), which reads
   the instrument there and sends what the window shows once a second; STOP and Yes/No go back over the same
   connection. If the connection drops, the window says so and connects again every 5 s. The PC needs phnt
   2026.12.01.6 or later (`panel-feed`); with an older one the window says to install the latest setup there.
   The panel only reads the instrument, sends STOP and answers a request's question: it can stay open.

## Building the installer

`installer/build_installer.py` stages python.org's embeddable Python 3.12 for 64-bit Windows, installs the package
and its dependencies into it as Windows wheels, adds the launchers and the guides, and runs NSIS on
`installer/phnt.nsi`. It runs on macOS, Windows or Linux, with network access:

```bash
brew install makensis                    # macOS  (Windows: winget install NSIS.NSIS;  Linux: apt install nsis)
python3 installer/build_installer.py     # -> dist/phnt-setup-<version>.exe and its .sha256
```

`--no-nsis` stages the files only (`build/installer/stage`); `--python 3.12.10` chooses the embeddable Python;
`--sign "signtool sign /a /fd sha256 {file}"` signs the result if you have a code-signing certificate.

On GitHub, `.github/workflows/installer.yml` does this for every version tag on a clean Windows machine: it builds
the setup, installs it silently, checks it on the fake XL (`PHNT_MODE=fake`: there is no PyPhenom there) and that the
MCP server starts as an app would (`phnt connect check`), uninstalls it, and attaches the setup to the tag's
release. *Actions > installer > Run workflow* builds one by hand. Modelled on ls6t's.

## From source (developers)

```
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[mcp,test]"
PHNT_MODE=fake phnt instrument status
pytest
```

On the instrument PC, a venv must be made from the Python PyPhenom is built for (3.12 for PyPhenom 2.1.0):
`"C:\Program Files\Python312\python.exe" -m venv .venv`; phnt finds `PyPhenom.pyd` in that Python's DLLs folder.
