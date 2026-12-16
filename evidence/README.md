# Evidence — multitrack recording on the latest Jitsi

Audience: a QA agent driving a real browser plus a shell, or the owner checking that the recorder works.

Each run writes files with its `YYMMDD_HHMM__` prefix; older runs are never overwritten.

## How to re-run

```bash
just up                                            # audio stack + controller
tests/.venv/bin/python evidence/drive_evidence.py > /tmp/evidence.log 2>&1; echo $?
```

Or `just evidence` (bot mode). For the Jicofo-driven stack (`just up-jicofo`), run `just evidence jicofo`. That mode checks that the controller runs without a bot (H2) and that only the participants are in the call (R1). It also waits for the finalized folder instead of reading `/health` (R3).

Rules:
- Run it alone. `just test` wipes `recordings/` between tests.
- Send the output to a file. Participant pages print a lot of console output, and a pipe blocks on it (see `04_learnings.md`).

What one run does:
- Starts one headless Chromium per participant. Alice plays a 440 Hz tone and Bob an 880 Hz tone (`tests/inject_audio.js`).
- Has both join `evidence-<ts>`, waits for auto-recording, keeps the call up for 15 s, then makes them leave.
- Checks the files on disk and runs `just mixdown`.

## Feature inventory

| Id | Feature | Where | Evidence |
|---|---|---|---|
| H1–H3 | Controller `/health`: status ok, XMPP connected, auto-recording enabled | `controller/app.py` `/health` | 📷 `take_H_1_health_idle.png` + JSON asserts |
| R1–R2 | Auto-recording starts when ≥2 participants are in a room, and `/health` lists the room | `xmpp_client._auto_recording_loop` | 📷 `take_R_1_in_call_{alice,bob}.png`, `take_R_2_health_recording.png` |
| R3 | Recording stops when participants leave | same loop | 📷 `take_R_3_health_after.png` |
| R4 | Finalized dir `recordings/<ts>_<room>_<uuid>/` | controller finalize, `recording_dirs.py` | ✅ |
| R5–R7 | `recording.mka`, one **Opus** track per participant | JVB Colibri2 `connects` → recorder | ✅ `take_R_ffprobe.txt` |
| R8 | Track titles `<endpoint_id> - <display_name>` | `_rename_mka_tracks` | ✅ |
| R9 | Every track carries audio, not silence (`volumedetect` mean > −60 dB) | — | ✅ |
| R10/R10b | `metadata.json` names participants, and each track's endpoint id is listed in it | controller finalize | ✅ `take_R_metadata.json` |
| R11 | Recording dir owned by the host user, so no sudo is needed downstream | `fs_ownership.py` | ✅ |
| M1–M2 | `just mixdown` produces a 1-stream `mixdown.opus` on the host | `scripts/mixdown.sh` | ✅ |

Not built or not tested here:
- Composite video (`feat/composite-video`, `RECORD_VIDEO=false`): needs `just up-video`.
- Zulip-started call: Phase 2.
- VPS or captiva deploy: Phase 3 / J1.

## Runs

| Run | Stack | Result | Recording |
|---|---|---|---|
| `261203_0918` | web/prosody/jvb `stable-11031` (latest stable on Docker Hub, 2026-12-03), custom jicofo on `stable-11031`, recorder `:latest` | **18/18 PASS** (`261203_0918__assertions.txt`) | `recordings/261203_081845_evidence-261203-0918_…`: 2 Opus tracks (`833cac86 - Bob`, `1d121a64 - Alice`), 18.7 s |
| `261209_2316` | same, **Jicofo-driven** (`just up-jicofo`, no bot) | **16/16 PASS** (`261209_2316__assertions.txt`) | `recordings/261209_231623_evidence-261209-2316_…`: 2 Opus tracks (`2db7c8e5 - Alice`, `a4e38630 - Bob`), `membersCount` 2 |

The full E2E audio suite (`just test`) ran the same morning: **34 passed in 630 s**.

## Host control and opt-out (Jicofo-driven stack, 2026-12-10)

| Id | Feature | Evidence |
|---|---|---|
| C1 | The moderator's menu shows **Stop recording** while the room records | 📷 `261210_1145__take_C_1_host_menu_stop_recording.png` |
| C2 | **Start recording** offers only our audio recording: "Record audio and video" off, no local recording, no Jibri error | 📷 `261210_1145__take_C_2_start_dialog_audio_only.png` |
| C3 | Stop then Start gives one folder with `recording.mka` + `recording-2.mka`, named tracks, and `segments` in `metadata.json` | ✅ `261210_1145__take_C_3_segments_metadata.json` (24.1 s + 18.1 s) |
| O1 | `/norecord` in the chat is rewritten so everyone sees "🔇 … asked not to be recorded…"; the notice tells people how | 📷 `261210_1145__take_O_1_norecord_seen_by_host.png` |
| O2 | The opted-out person's track and name are gone from the saved recording; only a count remains | ✅ `261210_1145__take_O_2_ffprobe.txt` (`Host` only), `261210_1145__take_O_3_metadata.json` (`opted_out_count: 1`) |

Unit tests: `controller/test_recording_dirs.py` (segment collection), `controller/test_recording_finalize.py` (segments, opt-out, a segment holding only opted-out tracks is removed).

## Findings

1. **The recorder bot appears to everyone as a muted "Fellow Jitster".** The controller joins the room with the MUC nickname `Recorder`, but it sends no `<nick>` display name in its presence, so Jitsi shows its default name. In a Zulip-started call, people should see plainly that the call is recorded, so this should read "Recorder" or similar. **Filed, not fixed** (`controller/xmpp_client.py`, the MUC join near l.166).
2. *(harness, fixed)* The first draft of R8 expected bare names. The real contract is `<endpoint_id> - <name>`, as `tests/test_metadata.py` asserts. The assertion was corrected; the product was right.
