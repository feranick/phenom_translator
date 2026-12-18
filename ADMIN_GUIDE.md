# phnt on a shared facility PC: the admin's guide

From 2026.12.03.11 (phase 2c, step 1). phnt has three modes:

| Mode | When | What it means |
|---|---|---|
| single | no facility folder (a developer's or one lab's own PC) | everything as before |
| admin | facility folder, and the account is in the policy's `admins`, or the process runs elevated as an Administrator (an SSH login on Windows is elevated) | every tool, the instrument's own limits (the profile's), every study kind |
| user | facility folder, any other account, or `PHNT_ACCESS=user` (`phnt-mcp --access user`) | the policy's kinds and caps; only the account's own requests |

The limits are guardrails on what an LLM does through phnt. They are not a security boundary: anyone with a Windows
login at the PC can use the Phenom UI. Every refusal ends with "ask the instrument's admin".

Users reach phnt from their own computers through a session they start at the PC (section 6) and labt-client in
their chat app (USER_GUIDE.md). An admin can see exactly what a user sees with a second chat entry that starts
`phnt-mcp --access user`.

## 1. Setting up the facility folder (once)

**The installer does it** (from 2026.12.03.17): `phnt-setup` installs phnt for every account and sets up the facility
folder, with your account and the ones on its *Admins* page as admins (INSTALL.md). By hand, or again after
changing something, in a console run as Administrator on the PC:

```
phnt admin init
```

- It makes `C:\ProgramData\phnt` (`PHNT_FACILITY` elsewhere) with `facility.json`.
- It copies this account's `%USERPROFILE%\phnt` into it: the reviewed profile, the holder maps, the focus memory and
  everything else phnt has learned. Nothing already there is overwritten; the lock, the panel folder and the survey
  are skipped.
- It writes a first policy: the instrument's own limits, **nobody allowed**, and you as an admin.

From then on every account's phnt uses that folder for the instrument's state (one profile, one instrument lock, one
panel folder), and ignores `PHNT_HOME` and `PHNT_PROFILE` (`phnt status` lists them under
`ignored_on_this_facility_pc`). Each account's requests and images stay in its own `%USERPROFILE%\phnt_runs`.

It also moves what changes while the Phenom runs into `live\` and the network panel's certificate into `tls\`
(making one if there is none), and sets the permissions (on Windows; the installer runs it too). Run it again after
an update: nothing is overwritten.

**After the update to 2026.12.09.9 or later** (phnt on labt, the shared facility layer of ls6t, phnt and dsxt), once
on the PC, in a console run as Administrator:

1. `phnt admin init` again. It renames phnt's own certificate (`cert.pem` / `key.pem`, which labt would read as one
   you supplied and never renew) to `phnt-cert.pem` / `phnt-key.pem`, so labt keeps it up to date and **its
   fingerprint stays**: the clients that paired keep working. It also moves `session.json` and the learned files into
   `live\` and sets the permissions again. A session started before you run it does the renaming too.
2. Start a session and check that the fingerprint in its line is the one it showed before the update.

From then on labt makes the certificate again when it is near its end or when the PC's names or addresses are no
longer in it (a new address from DHCP, a new name): its fingerprint then changes, and every user pairs again with
the new line. A certificate of your own (`cert.pem` and `key.pem` in `tls\`) is used as it is and never remade.

| Where | Users | Why |
|---|---|---|
| `live\` | **change** | the session (`session.json`), the instrument lock, the panel's files (status, STOP, the panel's pairing), the active survey, the learned focus and the EDS calibration: a user's own runner writes them |
| `usage\` | add their own file, change only it | each account's usage log |
| everything else (`policy.json`, `policy_log.jsonl`, `facility.json`, `profile.json`, the holder maps, `tls\`, `session_end.json`) | read | only admins change the policy, the profile and the certificate, or end a session |

Administrators and SYSTEM have full control everywhere. The commands use well-known SIDs (any Windows language) and
are listed with their exit codes in what `phnt admin init` prints; check with
`icacls C:\ProgramData\phnt\live` (`BUILTIN\Users:(OI)(CI)(M)`) and `icacls C:\ProgramData\phnt\policy.json`
(`BUILTIN\Users:(R)`).

`live\` is shared by every account, so one user could disturb another's files there. The lock is held open by the
runner for its whole request, so on Windows no other account can delete or replace it to take the Phenom during a
run.

## 2. The admin page

The page is labt's (from 2026.12.09.9), the same for ls6t, phnt and dsxt, with phnt's limits, kinds and usage
columns.

- **On the PC:** *Start > phnt > phnt admin* (administrators only; it asks Windows for administrator rights), or
  `phnt admin` in a console run as Administrator. It opens a page on 127.0.0.1 with a random key in its address. An
  admin account that is not elevated sees it read-only.
- **From your own computer:** `phnt admin --ssh you@pc` (it runs `phnt admin-feed` on the PC's PATH; `--python
  PATH` for a phnt that is not on it, such as the per-user install of before 2026.12.03.17).
  The page runs on your computer, fed by `phnt admin-feed` on the PC over one SSH connection; nothing new listens on
  the PC. An SSH login on Windows is elevated, so it can change the policy.

| Section | Shows | Changes |
|---|---|---|
| Limits | the policy's caps, each next to the instrument's own (the profile's) | each cap, never above the instrument's |
| Defaults | for accounts without a row of their own | allowed, kinds, unsupervised, longest request and session |
| Users | every account the policy lists or that ran a request; "(defaults)" when it has no row; admins marked, with their own row if they have one (it applies to an admin only with `--access user`, or once it is no longer an admin); in Edit, *allowed* starts ticked for a row that never set it, and an unticked one is said beside it | add an account (`DOMAIN\user`), edit (allowed, kinds, unsupervised, hours, own caps, name, email, note), remove its own settings |
| Admins | one account per line | the list |
| Session | the session now (from step 2) | End this session, optionally stopping its request |
| Usage | a line per request and per session: who, when, minutes, acquisition seconds, beam-on seconds (`beam_on_s`), kinds, outcome | filter by dates and account; Download CSV |
| For users | this PC's session address and certificate fingerprint (the line's third part) to give users, and whether a firewall rule allows the port (else the command that adds it) | — |
| Changes | the policy log: who changed what, when | — |

Every change is validated (no cap above the instrument's own, known kinds, valid emails), written atomically,
logged in `policy_log.jsonl`, and the policy's permissions are set again (Users read). It applies at once: every
call reads the policy. A request that is already running keeps the caps it was validated with.

## 3. The policy

`C:\ProgramData\phnt\policy.json`:

```json
{
  "version": 1,
  "limits": {"kv_max": 15, "spot_max": 5.1, "frames_max": 64, "image_s_max": 120, "eds_live_s_max": 10,
             "eds_points_max": 4096, "montage_tiles_max": 400, "series_count_max": 500, "max_move_mm": 10,
             "study_minutes_max": 60, "request_hours_max": 2},
  "defaults": {"allowed": false, "kinds": ["navcam", "image", "move", "focus"], "unsupervised": false,
               "session_hours_max": 4},
  "users": {
    "WIN\\jdoe": {"allowed": true, "kinds": ["navcam", "image", "move", "focus", "montage", "eds_point"],
                  "request_hours_max": 1, "limits": {"kv_max": 10}, "email": "jdoe@example.edu", "name": "J. Doe"}
  },
  "admins": ["WIN\\ferralis"]
}
```

- **Kinds:** image, navcam, move, focus, montage, series, calibration, particles, eds_point, eds_grid, and `survey`
  (start_survey).
- **Caps:** each policy cap is a profile limit (`request_hours_max` is the profile's `request_minutes_max` in hours).
  An account's cap is the lowest of the instrument's, the policy's, the defaults' and its own. `kv_max` and `spot_max`
  also lower the beam-sensitive caps.
- **A user's request longer than the account's longest request is refused** (for an admin it is only a warning).
- **Unsupervised:** a user may only start an unsupervised survey when the policy allows it (sessions use it from
  step 2).
- **A missing or invalid policy refuses every user request**; the admin page shows why.

## 4. What a user sees

- `study_format` lists only the kinds the account may run, with its caps in the profile's limits, and
  `status.facility` says so. An account that is not allowed gets `kinds: []` and a sentence, with what would apply
  under `if_allowed`.
- Refusals are in the policy's words, one per cap: "setup.kv 15 kV is above the facility's cap for WIN\jdoe
  (10 kV): lower it, or ask the instrument's admin".
- `jobs`, `study_status`, `confirm`, `cancel`, `get_image` and `get_file` reach only the account's own requests. Another account's
  running request is named by its account ("another account's request (WIN\x)"), never by its folder. A survey
  belongs to the account that started it.
- Not for users: `instrument discover`, and any change to the profile or the holder maps.

## 5. The usage log

`C:\ProgramData\phnt\usage\<account>.jsonl`, a line per request:

```json
{"type": "request", "user": "WIN\\jdoe", "access": "user", "request": "run_20261203_144225_2dbaa0",
 "start": "2026-12-03 14:42:25", "end": "2026-12-03 14:43:23", "minutes": 0.97, "acquisition_s": 12.4,
 "beam_on_s": 41.5, "kinds": ["image"], "studies": 1, "outcome": "done"}
```

`acquisition_s` is the time spent taking images and spectra. `beam_on_s` (from 2026.12.07.12) is the time the sample
was under the SEM during the request, the beam on it: phnt cannot blank the XL's beam, so this is the beam time a
request costs, moves, focusing and waits included. The watchdog measures it (it reads the operating mode every 0.5 s);
empty when the watchdog had no connection of its own. A session adds a line of its own, with the beam-on time of its
requests:

```json
{"type": "session", "user": "WIN\\jdoe", "start": "2026-12-03 14:30:02", "end": "2026-12-03 16:10:40",
 "minutes": 100.6, "requests": 4, "beam_on_s": 1210.4, "outcome": "ended at the Phenom"}
```

## 6. Sessions

A user works at the XL from their own computer through a session they start at the PC, logged in with their own
Windows account: **Start > phnt > phnt session** (or `phnt session` in a console; `--no-window` keeps it in the
console). The window shows one line to type into the chat:

```
sem-pc.example.edu:8773 K7QM-3XRA 9591-194B-40A5-66F9
```

the PC's address, a one-time code (5 minutes, 5 tries; New code for another chat) and the first 16 hex digits of the
certificate's SHA-256, which the client checks before it sends anything. The session serves MCP at
`https://<pc>:8773/mcp` on the network panel's port and certificate: close the network panel before starting a
session (they share the port). The installer allows 8773 in the firewall (rule *phnt session*, on every network:
domain, private and public; for phnt's own `python\pythonw.exe`, which the shortcuts run, and `python\python.exe`,
which `phnt session` in phnt PowerShell runs; it first deletes earlier inbound rules for those two, such as the block
rule Windows adds when someone answers Cancel to its own question about them). The admin page's *For users* says what
stops users' chats (no rule, a network the rule leaves out, a block rule winning) and gives the commands that fix it,
the same as the installer's, for a Command Prompt run as administrator. Check with
`netsh advfirewall firewall show rule name="phnt session" verbose`.

- **One at a time.** A second session is refused naming who has the Phenom until when (and their contact, from the
  policy). A session cannot start while another account's request runs.
- **How long.** The account's `session_hours_max` (4 h by default; an admin at least 12 h). A request still running at
  the end holds the session open; once it ends, 30 minutes to fetch its results.
- **Unsupervised runs.** Without them, a request that would end after the session is refused when it starts.
- **Ending.** End session in the window, closing it, the longest time, or the admin page's **End this session**. The
  chat loses access at once (its next calls get the reason for a few seconds); **a running measurement keeps
  running** to its end and its results say the session ended during it (`session_ended_during_run`). The admin page's
  "Also stop the request that is running" stops it too.
- **Leaving the PC.** Lock the screen (Windows + L). Logging off or switching user ends the session's process; the
  next session or the admin page clears it, with "ended without closing" in usage.
- **The client.** Users connect with labt-client, the client of every instrument on labt: the entry for any
  instrument from labt's releases, the Phenom's own (`labt-client-phnt`) from phnt's (USER_GUIDE.md; installing
  it: [labt-client: the user's guide](https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md)). It checks the PC's certificate against the line's 16 digits before it
  sends the code, and remembers it (`~/.labt-client`; it took over what the phnt client had in `~/.phnt-client`): a
  certificate made again (`phnt admin init` on a new folder, or the PC's names or addresses changed) makes every
  client refuse the PC until its user pairs again with the new line. The phnt client (`phnt-client.mcpb`,
  `phnt-client-setup.exe`, the one-line installer) was removed in 2026.12.09.12; its users install labt-client.
- **Files.** `live\session.json`, the only file a session writes: the session now, or how the last one ended (never
  deleted; the next session keeps the last one's end under `previous`, for a request that outlived it).
  `session_end.json`, in the facility folder itself where only admins write: the admin page's request to end it, which
  only the session reads (a user cannot end another's session).

## 7. The sample exchange (admins only)

From 2026.12.17.1 an admin unloads and loads the sample without the Phenom UI. In an admin's session window
(2026.12.17.2) the button **Unload sample** shows while the sample is under the SEM or the NavCam, and **Load sample**
while it is at the loading position (none while a request runs, none in a user's session). A chat asks with
`sample_exchange` (`phnt sample unload`, `phnt sample load [--sem]` on the command line). Either way the question
waits in **the session window at the PC**, and only a Yes there runs it: not from the chat, the SSH panel or `phnt
request confirm`, whoever asked. So it needs a session open at the PC, and the person who answers is the one at the
instrument.

- **Unload:** the sample to the loading position (about 33 s from the SEM, the chamber venting; about 5 s from the
  NavCam), then, on the XL, the door opens (its motor: keep clear). Swap the sample. From Standby the Phenom is woken
  first, in the same request and by the same Yes (about 2 minutes more; 2026.12.17.3).
- **Load:** on the XL the door closes (its motor: hands clear), the XL loads by itself and the sample arrives under
  the NavCam (about 10 s); with `then="sem"` (`--sem`) on under the SEM (about a minute, pumping). Checked first: the
  sample at the loading position and a holder reading in.
- **Admins only:** an account in the policy's admins (or an elevated Administrator). It is not a kind on the admin
  page: no user row turns it on, a user's session does not offer it, and a user's request is refused. Users load and
  unload in the Phenom UI, as the facility shows them.
- **The door per instrument:** the profile's `instrument.door`: `"motor"` (the XL: phnt calls OpenDoor and CloseDoor),
  `"manual"` (the Pure: the person opens and closes it, phnt calls Load), or `null` (from the model: an XL's is a
  motor). Set it with `phnt profile set instrument.door manual` if needed.
- **Refused before the question:** a load with the Phenom in Standby (wake it first: a request with a wake study), a survey active
  (end it first), unloading what is at the loading position already, loading with nothing there or no holder in, a
  manual door left open.
- **STOP** ends phnt's wait, not the Phenom's own sequence (which cannot be interrupted); after an unload stopped
  before the door, the door stays shut.
- **After a load** phnt forgets what it had learned about that holder (its stage position under the SEM, the WD in
  focus): it may carry another sample.

