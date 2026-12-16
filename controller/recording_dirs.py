"""Consolidate the on-disk dir a recording landed in (audio MKA + composite video).

Audio and composite video are two independent pipelines. Both are told the same
meeting id, but the audio recorder's `selectDirectory` avoids collisions: if
`{id}/` already exists (the video recorder creates it to write `video.webm`), it
diverts the MKA to `{id}-1/`. So `recording.mka` and `video.webm` land in sibling
dirs. The same diversion numbers restart segments: when the host stops and restarts
recording, each new session for the meeting lands in the next `{id}-N/`. This resolves
them to ONE dir (the first holding an MKA), renames later segments `recording-2.mka`,
`recording-3.mka`… in recording order and moves them and the video in, so finalize
operates on a single dir. A restart can also open a session that never gets audio (a
header-only MKA): that is not a segment and is deleted. Kept dep-free (the audio check is
passed in) so it stays unit-testable without the controller stack.
"""
import os
from collections.abc import Callable
from pathlib import Path


def _has_mka(d: Path) -> bool: return bool(list(d.glob("*.mka")))


def part_number(mka: Path) -> int: return int(mka.stem.removeprefix("recording-")) if mka.stem.startswith("recording-") else 1


def consolidate_recording_dir(recordings_dir: Path,                 # parent holding per-recording subdirs
                              dir_id: str,                          # id the audio recorder used for its dir
                              has_audio: Callable[[Path], bool]) -> Path:  # True if an MKA holds audio packets
    "Return the single dir holding this recording; merge a split {id}/{id}-N set, else fall back to the newest MKA dir, else create {id}."
    subdirs = [d for d in recordings_dir.iterdir() if d.is_dir()] if recordings_dir.exists() else []
    related = sorted([d for d in subdirs if segment_suffix(d.name, dir_id) is not None], key=lambda d: segment_suffix(d.name, dir_id))

    with_audio = [d for d in related if any(has_audio(m) for m in d.glob("*.mka"))]
    canonical = with_audio[0] if with_audio else next((d for d in related if _has_mka(d)), None)  # the MKA dir among {dir_id}*
    if canonical is not None:
        fold_segment_dirs(canonical, [d for d in related if d != canonical], has_audio)
        return canonical

    newest_mka = sorted([d for d in subdirs if _has_mka(d)], key=lambda d: d.stat().st_mtime, reverse=True)
    if newest_mka: return newest_mka[0]  # audio-only Phase-1 fallback (no {dir_id}* MKA dir)
    if related:    return related[0]     # video-only (MKA not yet present)

    candidate = recordings_dir / dir_id
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def segment_suffix(name: str, dir_id: str) -> int | None:
    "0 for `{dir_id}`, N for the recorder's collision dir `{dir_id}-N`, None for any other dir."
    if name == dir_id: return 0
    rest = name.removeprefix(f"{dir_id}-")
    return int(rest) if rest != name and rest.isdigit() else None


def fold_segment_dirs(canonical: Path,                       # dir that keeps the recording
                      siblings: list[Path],                  # restart-segment dirs, in recording order
                      has_audio: Callable[[Path], bool]) -> list[Path]:  # True if an MKA holds audio packets
    "Move each sibling's `recording.mka` into `canonical` as the next `recording-N.mka`, delete header-only ones, merge other files in; return the moved segments."
    part, moved = max((part_number(m) for m in canonical.glob("recording*.mka")), default=0), []
    for sib in siblings:
        mka = sib / "recording.mka"
        if mka.exists() and not has_audio(mka): mka.unlink()  # a session that never got audio is not a segment
        elif mka.exists():
            part += 1
            moved.append(canonical / f"recording-{part}.mka")
            os.replace(mka, moved[-1])
        _merge_dir_into(sib, canonical)                        # video.webm (etc.) in; the emptied dir goes
    return moved


def _merge_dir_into(src: Path, dst: Path) -> None:
    "Move src's files into dst (skip name clashes), then remove src if it empties out."
    for f in src.iterdir():
        if f.is_file() and not (dst / f.name).exists():
            try: os.replace(f, dst / f.name)  # same filesystem; caller runs as root
            except OSError: pass
    try: src.rmdir()
    except OSError: pass
