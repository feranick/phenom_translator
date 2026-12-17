# Using the shared Phenom XL from your chat: the user's guide

This guide is for people who use the shared SEM (the Thermo Phenom XL) through phnt. You start a **session** at the
Phenom PC, connect your chat to it with a one-line code, and then ask for images and analyses in plain words from
your own computer. The admin's guide is [ADMIN_GUIDE.md](ADMIN_GUIDE.md).

**Before you start:** ask the instrument's admin to add your Windows account (as it appears on the Phenom PC, e.g.
`WIN\jdoe`) and tell you what you are allowed to run. Your limits (kV, kinds of study, EDS time, how long) come from
the admin; phnt refuses anything beyond them and says why.

---

## 1. One-time set-up on your own computer: labt-client

Your chat connects to the Phenom through **labt-client**, the same small program for every facility instrument that
works this way (the Raman, the Phenom, the digital microscope). Install it once per computer as
**[labt-client: the user's guide](https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md)** says (its section 1); it covers every chat app, which entry to choose,
updating and removing it, and what to do when something goes wrong.

What matters for the Phenom:

- **One instrument at a time** (most people): the entry for *any instrument*, from
  [labt's releases](https://github.com/feranick/lab_translator/releases/latest) (`labt-client.mcpb` in Claude
  desktop, `labt-client-setup.exe` on Windows, `install-labt-client.sh` on macOS and Linux). The first time you pair
  it with the Phenom, restart the chat app once when it says so: the app then lists the Phenom's tools.
- **The Phenom beside another instrument at the same time:** the Phenom's own entry, from
  [phnt's releases](https://github.com/feranick/phenom_translator/releases/latest): `labt-client-phnt.mcpb` in
  Claude desktop, `labt-client-phnt-setup.exe` on Windows, `install-labt-client-phnt.sh` on macOS and Linux. It
  carries the Phenom's tools (no restart) and refuses another instrument's session before sending the code. It is
  self-contained: installing or removing it never touches another instrument's entry or labt's.
- **A second Phenom at the same time** (another PC with its own phnt, e.g. the Pure): a second entry of the Phenom's
  program under its own name, `labt-client-phnt install --name phnt-pure` (or the one-line installer with
  `--name phnt-pure`); it pairs only with phnt sessions.
- **Used the phnt client before?** It is gone from 2026.12.09.12: install labt-client, which keeps the PCs you
  paired with (it reads `~/.phnt-client` once), and remove `phnt-sem` from your apps (`phnt-client uninstall`, or
  *Settings > Extensions* in Claude desktop), so that a chat does not see the Phenom twice.

**More than one Phenom** (each has its own PC and phnt): each question and the pairing name the instrument ("phnt
request ... on the Phenom Pure: ..."): check it before you answer Yes. labt's guide, section 6, has the entries for
several instruments at once.

---

## 2. At the Phenom PC: start a session

1. **Log in to the Phenom PC with your own Windows account.**
2. **Load your sample** as the facility shows you (the holder in the Phenom, door closed) and let the Phenom reach
   SEM mode. phnt works with what is loaded; for a user it never loads, unloads or opens the door (the sample
   exchange from phnt is for the instrument's admins: ADMIN_GUIDE.md section 7).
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
   as shown. The session window then says *Paired with a chat at ...*. With the entry for any instrument, the first
   pairing with the Phenom asks you to restart the chat app once ([labt's guide](https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md), section 4).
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
   show you any image. Each EDS spectrum also has an **interactive plot page**: ask the chat to *show the spectrum*
   and it shows the page as phnt wrote it (hover for a point's energy and counts, drag to zoom, click two points to
   compare them, list the peaks above a threshold, download the CSV).
5. **At the PC, the newest spectrum:** Start > phnt > *phnt view* draws the newest EDS spectrum of your requests
   beside the session window, with the same tools.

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
| "... not allowed ... ask the instrument's admin" | That's beyond your limits (kV, kind of study, time). Ask for less, or ask the admin. |
| "no phnt session runs on this PC" | The network panel is running instead of a session: tell the admin. |
| A refusal naming who has the Phenom until when | Someone else's session or request: wait, or contact them as the message says. |

For the connection itself (a used or expired code, a fingerprint that does not match, a PC that cannot be reached,
"pair again", tools that do not appear in the chat), see [labt's guide](https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md), section 8.

To check the connection without using a code: ask the chat to *"check the connection to sem-pc.example.edu:8773"*.
It shows the PC's fingerprint (compare it with the window) and confirms a wrong one would be refused.
