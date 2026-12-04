# Using the shared Phenom XL from your chat: the user's guide

This guide is for people who use the shared SEM (the Thermo Phenom XL) through phnt. You start a **session** at the
Phenom PC, connect your chat to it with a one-line code, and then ask for images and analyses in plain words from
your own computer. The admin's guide is [ADMIN_GUIDE.md](ADMIN_GUIDE.md).

**Before you start:** ask the instrument's admin to add your Windows account (as it appears on the Phenom PC, e.g.
`WIN\jdoe`) and tell you what you are allowed to run. Your limits (kV, kinds of study, EDS time, how long) come from
the admin; phnt refuses anything beyond them and says why.

---

## 1. One-time set-up on your own computer

You need a chat app that runs MCP tools and the **phnt client**, which connects your chat to a session at the Phenom
PC. Nothing else is needed: no Node.js, no Python.

| Your app | Install | |
|---|---|---|
| Claude desktop app | **phnt-client.mcpb**, the one-click extension | 1a |
| ChatGPT desktop / Codex, Gemini CLI, LM Studio, LM Studio Bionic, Claude Code, Cursor | **the phnt client installer**: on Windows a setup program, on a Mac or Linux one line in Terminal. It finds these apps and adds phnt to each | 1b |
| Anything else, or if you prefer | the client by hand | 1c |

Every form is the same client and keeps its data (the session's token, each PC's fingerprint) in the same folder,
`~/.phnt-client` (Windows: `C:\Users\you\.phnt-client`). In your apps it is called `phnt-sem`.

### 1a. Claude desktop app: the extension

1. Download **<https://github.com/feranick/phenom_translator/releases/latest/download/phnt-client.mcpb>**.
2. Open the file (double-click it), or drag it onto the Claude app's *Settings > Extensions* page, then *Install*.
   It asks for nothing: the PC's address and the code come later, through the chat.
3. It shows as **phnt: Phenom XL SEM**. Claude runs it with its own Node.js: nothing else to install.

To update: download the file again and open it. If you had added the Python client to `claude_desktop_config.json`
before, remove that entry so the tools are not listed twice.

### 1b. The other chat apps: the phnt client installer

**Quit your chat apps first** (LM Studio Bionic especially: it writes its settings when it quits).

- **Windows:** download **<https://github.com/feranick/phenom_translator/releases/latest/download/phnt-client-setup.exe>**
  and run it. It installs for your account only (no administrator rights) and shows, app by app, what it did. If
  Windows says it "protected your PC", choose *More info > Run anyway* (the installer is not signed).
- **Mac or Linux:** in Terminal, paste:

  ```
  curl -fsSL https://github.com/feranick/phenom_translator/releases/latest/download/install-phnt-client.sh | sh
  ```

  It downloads the client for your computer (Apple Silicon or Intel), checks it against its published checksum,
  puts it in `~/.phnt-client/bin` and adds phnt to your apps, then says what it did.

Then open your apps again: the phnt tools are in a new chat. What it changes: one entry, `phnt-sem`, in each app's
settings file, nothing else; the file as it was before is kept next to it as `<name>.phnt-backup`. A file it cannot
read is left alone, with the reason (add the entry by hand, 1c). An app installed later: run the installer again,
which also updates the client.

The client itself can do the same from a terminal: `phnt-client status` (which apps have phnt),
`phnt-client install --apps codex,gemini` (only those; `--apps claude` adds it to Claude desktop's settings instead
of the extension: use one or the other, not both), `phnt-client uninstall` (removes the entries). On Windows it is
`%LOCALAPPDATA%\Programs\phnt-client\phnt-client.exe`, and *Settings > Apps* uninstalls it; on a Mac or Linux
`~/.phnt-client/bin/phnt-client`.

### 1c. By hand

Only if the installer does not cover your app, or you prefer to set it up yourself.

#### The client alone, no Node.js

The program the installer puts in place (1b) can also be added by hand to an app the installer does not cover.

- **If you ran the installer already**, it is there: on Windows
  `C:\Users\you\AppData\Local\Programs\phnt-client\phnt-client.exe`, on a Mac or Linux
  `/Users/you/.phnt-client/bin/phnt-client` (Linux: `/home/you/...`). Give that full path as the `command` of the
  entries below, with no `args`.
- **Without the installer**, download it from the release page,
  <https://github.com/feranick/phenom_translator/releases/latest> (under *Assets*): `phnt-client-windows-x64.exe`,
  `phnt-client-macos-arm64.gz` (Apple Silicon), `phnt-client-macos-x64.gz` (Intel) or `phnt-client-linux-x64.gz`.
  Keep it somewhere permanent and give its full path as above. On a Mac or Linux, unzip it and make it runnable
  (`gunzip phnt-client-macos-arm64.gz && chmod +x phnt-client-macos-arm64`); on a Mac, a file downloaded with a browser
  is also blocked by Gatekeeper until you run `xattr -d com.apple.quarantine phnt-client-macos-arm64` (the installer's
  one line avoids both steps).

#### With Node.js: the client script

These apps don't install `.mcpb` files; they run the same client as one script with Node.js.

1. **Node.js** (version 18 or newer). Gemini CLI and Codex CLI need it already; otherwise install the LTS version
   from <https://nodejs.org>. Its full path: on a Mac `which node` in Terminal (e.g. `/opt/homebrew/bin/node` or
   `/usr/local/bin/node`); on Windows `where.exe node` in PowerShell (e.g. `C:\Program Files\nodejs\node.exe`).
   Use the full path in the entries below: apps started from the Dock or Start menu may not find a bare `node`.
2. Download **<https://github.com/feranick/phenom_translator/releases/latest/download/phnt-client.js>** and keep it
   somewhere permanent, e.g. `~/Software/phnt-client.js` (Windows: `C:\Users\you\Software\phnt-client.js`). To
   update, download it again over the same file and restart the app.
3. Add it to your app. Quit the app before editing its file, and start it again after.

**ChatGPT desktop app (and Codex CLI / IDE)**: they share `~/.codex/config.toml` (Windows:
`%USERPROFILE%\.codex\config.toml`). Add:

```toml
[mcp_servers.phnt-sem]
command = "/opt/homebrew/bin/node"
args = ["/Users/you/Software/phnt-client.js"]
tool_timeout_sec = 120
```

On Windows use single quotes for paths, which keep backslashes as they are:
`command = 'C:\Program Files\nodejs\node.exe'`, `args = ['C:\Users\you\Software\phnt-client.js']`.

**Gemini CLI**: `~/.gemini/settings.json` (Windows: `%USERPROFILE%\.gemini\settings.json`), inside
`"mcpServers": { ... }`:

```json
"phnt-sem": {
  "command": "/opt/homebrew/bin/node",
  "args": ["/Users/you/Software/phnt-client.js"]
}
```

On Windows, double the backslashes in JSON: `"command": "C:\\Program Files\\nodejs\\node.exe"`,
`"args": ["C:\\Users\\you\\Software\\phnt-client.js"]`. Mind the commas between entries, and none after the last.

**LM Studio Bionic** (LM Studio's agent app; its own list, not LM Studio's `mcp.json`): quit Bionic, then edit
`~/.lmstudio/apps/bionic/.internal/ng-mcp.json` (Windows: `%USERPROFILE%\.lmstudio\apps\bionic\.internal\ng-mcp.json`),
adding to its `"servers": [ ... ]` list:

```json
{
  "id": "3f2b8c1e-7a4d-4e9b-9c55-2d6f1a0b7e42",
  "name": "phnt-sem",
  "enabled": true,
  "connection": {
    "type": "stdio",
    "command": "/opt/homebrew/bin/node",
    "args": ["/Users/you/Software/phnt-client.js"]
  }
}
```

The `id` must be unique in that list: any new UUID will do (`uuidgen` on a Mac, `[guid]::NewGuid()` in PowerShell).
If the file does not exist yet, start Bionic once, quit it, and look again. Check that `phnt-sem` is switched on in
Bionic's Settings > MCP.

#### With Python: the Python client

The same client as a small Python program that needs no extra packages: Python 3.8 or newer (macOS has
`/usr/bin/python3`; on Windows, install Python 3 from python.org).

1. Download phnt: **<https://github.com/feranick/phenom_translator/archive/refs/heads/main.zip>** and unzip it. It
   makes a folder named **`phenom_translator-main`** (note the `-main`), with a `phenom_translator` folder inside.
   Move it somewhere permanent, e.g. `~/Software/phenom_translator-main`.
2. In each entry above, replace the command and arguments: the command is your Python's full path (Mac
   `/usr/bin/python3`; Windows, in PowerShell, `py -3 -c "import sys; print(sys.executable)"`), the arguments
   `["-m", "phenom_translator.client"]`, and add an environment variable **`PYTHONPATH` set to the outer folder,
   `…/phenom_translator-main`** (not the inner `phenom_translator` folder). For Claude desktop, the entry goes in
   `claude_desktop_config.json` (Mac `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`):

   ```json
   "phnt-sem": {
     "command": "/usr/bin/python3",
     "args": ["-m", "phenom_translator.client"],
     "env": {"PYTHONPATH": "/Users/you/Software/phenom_translator-main"}
   }
   ```

   Codex: `args = ["-m", "phenom_translator.client"]` and a `[mcp_servers.phnt-sem.env]` table with `PYTHONPATH`;
   Bionic: `"env": {"PYTHONPATH": "..."}` inside `"connection"`.
3. To update, download and unzip again over the same folder, then restart your chat app.

### 1d. Check

Start the app, open a new chat: the `phnt-sem` tools (pair, check_connection and the Phenom's tools) are listed. If
they are not, the path is the usual cause: the full path of `node` (or Python) and of `phnt-client.js` (or
`PYTHONPATH`, the `phenom_translator-main` folder itself). From a terminal, `node ~/Software/phnt-client.js
--version` prints the client's version.

### 1e. More than one instrument

Each instrument has its own phnt on its own PC. In your chat app give each its own entry, with a different name
(two entries with the same name collide):

- **Over SSH:** two entries, e.g. `phnt-xl` and `phnt-pure`, each with its own PC's address.
- **With the client:** `phnt-client install` makes `phnt-sem`; for the second instrument
  `phnt-client install --name phnt-pure` (and `uninstall --name phnt-pure` to remove it). Each entry keeps its own
  session, so you can be paired with both at once. The Claude desktop extension (.mcpb) serves one instrument; use
  the client for the second.

Each question names its instrument ("phnt request ... on the Phenom Pure: ..."), and pairing says which instrument it
reached: check it before you answer Yes.

---

## 2. At the Phenom PC: start a session

1. **Log in to the Phenom PC with your own Windows account.**
2. **Load your sample** as the facility shows you (the holder in the Phenom, door closed) and let the Phenom reach
   SEM mode. phnt works with what is loaded; it never loads, unloads or opens the door.
3. **Start the session:** *Start > phnt > phnt session*. A window opens with a **line** like:

   ```
   sem-pc.example.edu:8773 K7QM-3XRA 9591-194B-40A5-66F9
   ```

   That is the PC's address, a **one-time code** (valid 5 minutes, usable once; *New code* gives another) and the
   PC's **fingerprint** (16 digits that prove you're talking to this PC). *Copy* puts the line on the clipboard; the
   QR code holds the same line.

   If it refuses, it says why: you're not allowed yet, someone else has the Phenom (who, and until when), another
   account's request is still running, or the network panel is running (tell the admin).
4. **Keep the session window open** (minimized is fine). When you step away, **lock the screen** (Windows + L); don't
   log off or switch user: that ends the session.

---

## 3. In your chat: connect and work

1. **Connect.** In a new chat, type: *Connect to the Phenom:* followed by the line from the session window, exactly
   as shown. The session window then says *Paired with a chat at ...*.
2. **Ask for what you want, in plain words.** For example:
   - *"What am I allowed to run?"* (your kinds and limits)
   - *"Show me the NavCam view and the instrument's state."*
   - *"Take an SED image at 10 kV, 50 µm field, at the centre of stub A1."*
   - *"Autofocus, then a 3 × 3 montage around this point."*
   - *"An EDS spectrum on the bright particle in that image."* (if EDS is among your kinds)
3. **The go-ahead.** Before a request moves the stage or the beam, phnt asks once what it is about to do (the stubs,
   the settings, the time). The chat shows it to you word for word. Answer *yes* or *no* yourself, in the chat or with
   the buttons in the session window. The chat only passes on your own answer.
4. **Read the results.** The chat reports what was taken and the checks on it (focus, exposure, whether a setting
   was refused or adjusted). Images and files are saved in your own `phnt_runs` folder on the Phenom PC; the chat can
   show you any image.

**Stop at any time:** ask the chat to *stop* (cancel), or press STOP in the session window.

---

## 4. Ending

- **When you're done:** press *End session* in the session window, then log off or lock the PC as your facility
  asks, and unload your sample as the facility shows you.
- **A request still running is not stopped** when the session ends. To read its results later, start a new session,
  connect again, and ask the chat for the result (*"show me the result of my last request"*).
- Your session lasts up to the time the admin set for you (4 hours unless they changed it). A request still running
  then keeps it open; afterwards you have 30 minutes to fetch its results.
- Unless the admin allows unsupervised runs for you, phnt refuses a request that would run past your session's end.

---

## 5. If something goes wrong

| The chat or the window says... | What to do |
|---|---|
| "this code was used already" / "the code has expired" | Press *New code* in the session window and give the chat the new line. |
| "too many wrong codes" | Press *New code*, and copy the line carefully. |
| "the certificate ... does not match the fingerprint ... the code was NOT sent" | Check the address and the line. If they're right, tell the admin: something else is answering at that address. |
| "cannot reach the Phenom PC ... on campus or VPN?" | Connect to the campus network or VPN. If you are, the session may not be running: check the window. |
| "cannot find the Phenom PC's name" | Your computer is not on the campus network or VPN, or its DNS fails. The session may still be running. |
| "the session has probably ended ... pair again" | The session was ended (by you, by time, or by the admin). Start a new one and connect again. |
| "this session token is not valid any more ... pair again" | The session ended, or another chat paired with it (only one at a time). Connect again with a new code. |
| "no phnt session runs on this PC" | The network panel is running instead of a session: tell the admin. |
| "... not allowed ... ask the instrument's admin" | That's beyond your limits (kV, kind of study, time). Ask for less, or ask the admin. |
| The tools don't appear in the chat | Quit the chat app completely and reopen it. Claude desktop: check that *phnt: Phenom XL SEM* is installed and switched on in *Settings > Extensions*. Other apps: run `phnt-client status` (1b) to see which apps have phnt and whether its program is still there; set up by hand, check the full paths of `node` and `phnt-client.js` (Python client: `PYTHONPATH` is the `phenom_translator-main` folder) and the commas. |
| After updating the client, nothing changed | Quit the chat app completely and reopen it: the client loads its code when the app starts. |

To check the connection without using a code: ask the chat to *"check the connection to sem-pc.example.edu:8773"*.
It shows the PC's fingerprint (compare it with the window) and confirms a wrong one would be refused.
