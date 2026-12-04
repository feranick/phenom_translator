# phnt on a shared facility PC: the admin's guide

From 2026.12.03.11 (phase 2c, step 1). phnt has three modes:

| Mode | When | What it means |
|---|---|---|
| single | no facility folder (a developer's or one lab's own PC) | everything as before |
| admin | facility folder, and the account is in the policy's `admins`, or the process runs elevated as an Administrator (an SSH login on Windows is elevated) | every tool, the instrument's own limits (the profile's), every study kind |
| user | facility folder, any other account, or `PHNT_ACCESS=user` (`phnt-mcp --access user`) | the policy's kinds and caps; only the account's own requests |

The limits are guardrails on what an LLM does through phnt. They are not a security boundary: anyone with a Windows
login at the PC can use the Phenom UI. Every refusal ends with "ask the instrument's admin".

Users will reach phnt from their own computers through a session started at the PC (step 2, next). Until then a
facility user is any non-admin account that runs phnt on the PC, and an admin can see exactly what a user sees with
a second chat entry that starts `phnt-mcp --access user`.

## 1. Setting up the facility folder (once)

In a console run as Administrator on the PC:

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

The per-machine installer (step 4) will run this itself and set the folder's permissions. Until then, give users
write access to the folder (they write the lock, the panel files and the usage log) and keep `policy.json` and
`profile.json` writable by Administrators only.

## 2. The admin page

- **On the PC:** `phnt admin` in a console run as Administrator. It opens a page on 127.0.0.1 with a random key in its
  address. An admin account that is not elevated sees it read-only.
- **From your own computer:** `phnt admin --ssh you@pc` (add `--python PATH` if the PC's phnt is not the installer's).
  The page runs on your computer, fed by `phnt admin-feed` on the PC over one SSH connection; nothing new listens on
  the PC. An SSH login on Windows is elevated, so it can change the policy.

| Section | Shows | Changes |
|---|---|---|
| Limits | the policy's caps, each next to the instrument's own (the profile's) | each cap, never above the instrument's |
| Defaults | for accounts without a row of their own | allowed, kinds, unsupervised, longest request and session |
| Users | every account the policy lists or that ran a request; "(defaults)" when it has no row; admins marked | add an account (`DOMAIN\user`), edit (allowed, kinds, unsupervised, hours, own caps, name, email, note), remove its own settings |
| Admins | one account per line | the list |
| Session | the session now (from step 2) | End this session, optionally stopping its request |
| Usage | a line per request: who, when, minutes, acquisition seconds, kinds, outcome | filter by dates and account; Download CSV |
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
- `jobs`, `study_status`, `confirm`, `cancel` and `get_image` reach only the account's own requests. Another account's
  running request is named by its account ("another account's request (WIN\x)"), never by its folder. A survey
  belongs to the account that started it.
- Not for users: `instrument discover`, and any change to the profile or the holder maps.

## 5. The usage log

`C:\ProgramData\phnt\usage\<account>.jsonl`, a line per request:

```json
{"type": "request", "user": "WIN\\jdoe", "access": "user", "request": "run_20261203_144225_2dbaa0",
 "start": "2026-12-03 14:42:25", "end": "2026-12-03 14:43:23", "minutes": 0.97, "acquisition_s": 12.4,
 "kinds": ["image"], "studies": 1, "outcome": "done"}
```

`acquisition_s` is the time spent taking images and spectra. A session adds a line of its own:

```json
{"type": "session", "user": "WIN\\jdoe", "start": "2026-12-03 14:30:02", "end": "2026-12-03 16:10:40",
 "minutes": 100.6, "requests": 4, "outcome": "ended at the Phenom"}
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
session (they share the port), and allow 8773 in the firewall once.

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
- **Files.** `session.json` (the session now), `session_end.json` (the admin page's request to end it, read only by
  the session) and `session_last.json` (the last one's end) in the facility folder.
