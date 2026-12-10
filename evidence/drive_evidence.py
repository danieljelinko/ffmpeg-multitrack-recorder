"""Evidence driver: prove multitrack recording on the running localhost stack.

Re-runnable. Needs the audio stack up (`just up`) and nothing else driving it
(the E2E suite wipes recordings/ between tests). Run from the repo root:

    tests/.venv/bin/python evidence/drive_evidence.py

Every file this run writes carries the run's YYMMDD_HHMM prefix, so re-runs
never overwrite older proof. Exit code != 0 means an assertion failed.
"""

import asyncio, json, os, subprocess, sys, time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))

from playwright.async_api import async_playwright

from helpers import (
    create_participant, close_participant, wait_for_healthy,
    wait_for_recording_active, wait_for_recording_stopped,
    find_mka_file, count_audio_tracks, get_track_titles, read_metadata,
    ffprobe_streams,
)

JITSI_URL = os.environ.get("JITSI_URL", "https://localhost:8443")
CONTROLLER_URL = os.environ.get("CONTROLLER_URL", "http://localhost:8288")
RECORDINGS = REPO / "recordings"
OUT = REPO / "evidence"
TS = datetime.now().strftime("%y%m%d_%H%M")
PEOPLE = [("Alice", 440), ("Bob", 880)]
# bot: the controller's XMPP bot starts recording (default stack).
# jicofo: Jicofo starts it and Prosody reports names (docker-compose.jicofo-driven.yml, no bot in the call).
MODE = os.environ.get("EVIDENCE_MODE", "bot")

log_lines: list[str] = []
failures: list[str] = []


def log(msg: str) -> None:
    print(msg, flush=True)
    log_lines.append(msg)


def check(cond: bool, what: str) -> None:
    log(f"{'PASS' if cond else 'FAIL'}  {what}")
    if not cond:
        failures.append(what)


async def shot_json(browser, url: str, name: str) -> dict:
    """Open a JSON endpoint in the browser, screenshot it, return the body."""
    page = await browser.new_page()
    await page.goto(url)
    await page.screenshot(path=OUT / f"{TS}__{name}.png", full_page=True)
    body = json.loads(await page.inner_text("body"))
    await page.close()
    return body


async def wait_for_finalized_dir(room: str, before: set[str], timeout: float) -> bool:
    "True once a new recordings/<ts>_<room>_<id>/ holding metadata.json exists."
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any((p / "metadata.json").exists() for p in RECORDINGS.iterdir() if p.name not in before and room in p.name): return True
        await asyncio.sleep(2)
    return False


async def main() -> int:
    OUT.mkdir(exist_ok=True)
    await wait_for_healthy(f"{CONTROLLER_URL}/health", timeout=60)
    before = {p.name for p in RECORDINGS.iterdir()} if RECORDINGS.exists() else set()
    room = f"evidence-{TS.replace('_', '-')}"

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--ignore-certificate-errors"])

        # --- Take H: controller health -------------------------------------------------
        log("## Take H — controller health")
        h = await shot_json(browser, f"{CONTROLLER_URL}/health", "take_H_1_health_idle")
        check(h.get("status") == "ok", "H1 /health status == ok")
        if MODE == "bot":
            check(h.get("xmpp", {}).get("connected") is True, "H2 /health xmpp.connected == true")
            check(h.get("auto_recording", {}).get("enabled") is True, "H3 /health auto_recording.enabled == true")
        else:
            check(h.get("xmpp", {}).get("enabled") is False, "H2 controller runs without an XMPP bot")

        # --- Take R: 2-participant call -> multitrack MKA ------------------------------
        log(f"## Take R — 2-participant call in room {room}")
        pages = []
        t0 = time.time()
        try:
            for i, (name, freq) in enumerate(PEOPLE):
                pages.append(await create_participant(browser, JITSI_URL, room, name, freq=freq))
                if i < len(PEOPLE) - 1:
                    await asyncio.sleep(3)
            await asyncio.sleep(5)
            if MODE == "bot":
                await wait_for_recording_active(CONTROLLER_URL, timeout=60)
                log(f"auto-recording active after {time.time() - t0:.0f}s")
            for (name, _), p in zip(PEOPLE, pages):
                await p.screenshot(path=OUT / f"{TS}__take_R_1_in_call_{name.lower()}.png")
            if MODE == "bot":
                h2 = await shot_json(browser, f"{CONTROLLER_URL}/health", "take_R_2_health_recording")
                check(h2["auto_recording"]["active_recordings"] >= 1, "R1 /health shows an active recording during the call")
                check(room in h2["auto_recording"]["rooms"], f"R2 /health lists room {room}")
            else:
                n = await pages[0].evaluate("() => APP.conference.membersCount")
                check(n == len(PEOPLE), f"R1 only the {len(PEOPLE)} participants are in the call, no bot (membersCount {n})")
            await asyncio.sleep(15)
        finally:
            for p in pages:
                await close_participant(p)

        if MODE == "bot":
            await wait_for_recording_stopped(CONTROLLER_URL, timeout=60)
            await asyncio.sleep(5)
            h3 = await shot_json(browser, f"{CONTROLLER_URL}/health", "take_R_3_health_after")
            check(h3["auto_recording"]["active_recordings"] == 0, "R3 recording stops when participants leave")
        else:
            done = await wait_for_finalized_dir(room, before, timeout=120)
            check(done, "R3 the recording is finalized after the meeting ends")
        await browser.close()

    # --- Disk assertions --------------------------------------------------------------
    new = sorted(p for p in RECORDINGS.iterdir() if p.is_dir() and p.name not in before and room in p.name)
    check(len(new) == 1, f"R4 exactly one new finalized dir named after the room (got {[p.name for p in new]})")
    if not new:
        return finish()
    rec = new[0]
    log(f"recording dir: recordings/{rec.name}")
    mka = find_mka_file(rec)
    check(mka is not None and mka.stat().st_size > 0, "R5 recording.mka exists and is non-empty")
    streams = ffprobe_streams(mka)
    check(all(s.get("codec_name") == "opus" for s in streams), "R6 every audio stream is Opus")
    n = count_audio_tracks(mka)
    check(n == len(PEOPLE), f"R7 audio tracks == participants ({n} == {len(PEOPLE)})")
    titles = get_track_titles(mka)
    # Track title contract (tests/test_metadata.py): "<endpoint_id> - <display_name>"
    check(sorted(t.split(" - ", 1)[-1] for t in titles) == sorted(n for n, _ in PEOPLE),
          f"R8 track titles '<endpoint> - <name>' name the participants {titles}")
    for i in range(n):
        vd = subprocess.run(["ffmpeg", "-nostats", "-i", str(mka), "-map", f"0:a:{i}", "-af", "volumedetect",
                             "-f", "null", "-"], capture_output=True, text=True).stderr
        mean = next((float(l.split("mean_volume:")[1].split()[0]) for l in vd.splitlines() if "mean_volume:" in l), -999.0)
        check(mean > -60, f"R9.{i} track {i} carries audio, not silence (mean_volume {mean} dB)")
    meta = read_metadata(rec)
    names = json.dumps(meta)
    check(all(n in names for n, _ in PEOPLE), "R10 metadata.json names both participants")
    eids = {k.split(" - ", 1)[0] for k in meta.get("participants", {})}
    check({t.split(" - ", 1)[0] for t in titles} <= eids, "R10b every track's endpoint id is in metadata.json participants")
    st = rec.stat()
    check((st.st_uid, st.st_gid) == (os.getuid(), os.getgid()), f"R11 dir owned by host user ({st.st_uid}:{st.st_gid})")

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=index,codec_name,sample_rate,channels:stream_tags=title",
         "-of", "default=noprint_wrappers=1", str(mka)],
        capture_output=True, text=True, check=True).stdout
    (OUT / f"{TS}__take_R_ffprobe.txt").write_text(f"$ ffprobe recordings/{rec.name}/{mka.name}\n{probe}")
    (OUT / f"{TS}__take_R_metadata.json").write_text(json.dumps(meta, indent=2))

    # --- Take M: mixdown (host-side post-processing, no sudo) --------------------------
    log("## Take M — mixdown to one combined track")
    r = subprocess.run(["just", "mixdown", f"recordings/{rec.name}"], cwd=REPO, capture_output=True, text=True)
    mix = rec / "mixdown.opus"
    ok = r.returncode == 0 and mix.exists()
    check(ok, "M1 just mixdown succeeds on host without sudo")
    if ok:
        check(count_audio_tracks(mix) == 1, "M2 mixdown.opus has exactly 1 audio stream")
    return finish()


def finish() -> int:
    log(f"\n{len(failures)} failure(s)")
    (OUT / f"{TS}__assertions.txt").write_text("\n".join(log_lines) + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
