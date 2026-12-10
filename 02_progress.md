# Progress

## In flight
- **2026-12-09: bot-free recording spiked and proven (see Done); owner to choose the route for the VPS deploy** — C (Jicofo-driven, recommended) or B (hidden bot). Open on C: adapt the E2E suite (it watches the bot's `/health`), retry when the controller is down at room end, manual start/stop + composite-video trigger not carried over. Open on B: turn `SPIKE_READY_WITHOUT_BRIDGE` into a tested option.
- **2026-12-03: reactivated, re-proved on `stable-11031` (still latest); VPS feasibility measured read-only — see Done.** Phase 1B complete (latest `stable-11031`). Latest Jitsi passes the audio proof 34/34 → ADOPT `stable-11031`. Holding at checkpoint for go-ahead on **Phase 2**.

## Next
- Phase 2: Zulip → our Jitsi call-manager, record a Zulip-started call (run on `stable-11031`).
- Phase 3: ai4hu-vps deploy feasibility + design (gated). **Routing ruled 2026-09-09 (O204/O205, outside this repo — see
  `~/Work/common-ground/00-ground-living-docs/260909__s32_captiva_ops_inventory.md` §4b-bis and `03_decisions.md`):** the deploy
  recipe lives in `ai4hu-vps/10_setup/jitsi/` as a normal service (gate + compose + SERVICES.md/REBOOT_IMPACT.md rows +
  monitoring), with **both** the VPS and the LAN GPU box `captiva` as targets; this repo stays the source of the images, config
  and validation (`stable-11031`, 34/34). captiva currently runs an old `stable-9584` stack from the archived repo — the unit
  tears it down first. **The Phase 3 question narrows to a measurement:** does the VPS's hardware carry a call at all? If not,
  captiva is the target and the VPS entry drops out.

## Blocked
- (none)

## Done

| Date | Task | Verified by |
|---|---|---|
| 2026-12-10 | **Host stop/restart + opt-out (route A)** on the Jicofo-driven stack (branch `feat/host-control-and-optout`). Moderator's own *Stop/Start recording* flips `recording.isTranscribingEnabled` → Jicofo removes/adds the recorder connect; finalize gathers restart segments into one folder (`recording.mka`, `recording-2.mka`, `segments` in metadata). `/norecord` in chat → Prosody rewrites the message for all and reports `opt_out`; controller drops that track + name (`opted_out_count`). Fixed: bridge pings split recordings (now off); web overrides were mounted where jitsi/web never reads them (now `/config/custom-config.js`, also on the VPS) | Live calls: stop+restart → `recording.mka` 24.1 s + `recording-2.mka` 18.1 s, both `Host`/`Guest`; `/norecord` → `recording.mka` holds only `Host`, metadata has no Guest, `opted_out_count: 1`, host chat shows the rewritten line (evidence `261210_1145__take_C_*`, `take_O_*`). Unit tests **19 passed**; `just evidence jicofo` **16/16**; bot route `just test` **34 passed in 637s** |
| 2026-12-09 | **Spike: recording without a visible bot** (branch `feat/jicofo-driven-recording`, uncommitted). Three routes proven on `stable-11031`, one 2-participant call each: **B** hidden-domain bot (`XMPP_JID=recorder@hidden.meet.jitsi` + spike switch `SPIKE_READY_WITHOUT_BRIDGE=1`); **C** bot-free — Jicofo drives the recorder (`docker-compose.jicofo-driven.yml`, `prosody/mod_multitrack_autorecord.lua`), Prosody reports names (`mod_multitrack_participants.lua` → `POST /api/events/meeting-ended`), finalize moved to `controller/recording_finalize.py`; **D** names from `mod_muc_size`. Default design (A) unchanged | B: `recordings/261209_161913_spike-hidden-2_…` and C: `recordings/261209_162351_spike-botfree-1_…` — `ffprobe` 2 Opus tracks `<id> - Alice` / `<id> - Bob`, both −4.9 dB, `metadata.json` with both names, `helinko:helinko`, no third tile in the call screenshot. D: `GET :5280/room?room=…` returned both names mid-call. `controller/` unit tests **12 passed**. After the code move, default mode `just test` **34 passed in 627s** |
| 2026-12-03 | **Reactivated on localhost; re-proved on latest stable `stable-11031`** (still the newest `stable-*` tag on Docker Hub, pushed 2026-06-08; no newer to adopt). Added a feature-evidence driver `evidence/drive_evidence.py` + `evidence/README.md` | `just up` → `just health` xmpp connected + auto-recording enabled; `just test` **34 passed in 630s**; `tests/.venv/bin/python evidence/drive_evidence.py` **18/18 PASS**: `ffprobe recordings/261203_081845_evidence-261203-0918_…/recording.mka` = 2 Opus tracks (`833cac86 - Bob`, `1d121a64 - Alice`) == 2 participants, both non-silent (−5 dB), metadata matches, dir `helinko:helinko`, `just mixdown` 1 stream. Finding: the bot shows as a muted "Fellow Jitster" (no presence `<nick>`) — filed in `evidence/README.md` |
| 2026-07-21 | **Phase 1B: revalidated on latest `stable-11031`** (web/prosody/jvb=stable-11031 / JVB 2.3.295, jicofo rebuilt on stable-11031 base, recorder:latest, controller deps→latest). ADOPT recommendation | full audio E2E **34/34** (no flakes, 627s); `ffprobe` fresh `260721_113806_test-meta-dir_…` = 2 Opus tracks == 2 participants + metadata maps tracks→names; `/health` xmpp connected + auto-recording enabled |
| 2026-07-21 | **Recordings chowned to host user**: controller finalize `chown`s the finished dir tree to `HOST_UID:HOST_GID` (new `fs_ownership.py` + guard; env wired in `ffmpeg-recorder.yml`/`.env`/`.env.example`) | 4/4 unit tests; live 2-participant E2E → dir+MKA+metadata `helinko:helinko`; `just mixdown` `(mode: host)`; inter-test `clean_recordings` ran with **no sudo**; `ffprobe` 2 Opus tracks |
| 2026-07-21 | **Phase 1 live audio proof (pinned)**: fresh `260721_070601` MKA, 2 Opus tracks (Alice/Bob) + metadata | `ffprobe` track-count == participants; full E2E audio suite 33/34, the 1 fail re-verified green in isolation (self-interference) |
| 2026-07-21 | Added `just mixdown` (on-demand combined-audio track) + `scripts/mixdown.sh` | produced `mixdown.opus`, 1 stream, dur ≈ source |
| 2026-07-21 | Brought up pinned audio stack (web/prosody/jicofo/jvb/recorder + controller) | `/health` xmpp connected + auto-recording enabled |
| 2026-07-21 | De-archived repo → `~/Work/tools/ffmpeg-multitrack-recorder` | `git remote -v` + `git status` intact on `main` |
| 2026-07-21 | Applied dev-context: `.ruler` synced, `CLAUDE.md` regenerated, `.bak` removed | `ls .ruler/`, fresh `CLAUDE.md` mtime, `git check-ignore` |
| 2026-07-21 | Torn down stale 5-month-old crash-looping stack | `docker ps -a` shows no `ffmpeg-multitrack` containers |
| 2026-07-21 | Established L4 docs | files present at repo root |
