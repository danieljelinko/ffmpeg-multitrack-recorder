"""Unit tests for recording_dirs.consolidate_recording_dir.

Real temp filesystem; no mocks. Reproduces the audio/video dir-split bug: the
composite video recorder creates `{id}/` first, so the audio recorder's
collision-avoidance diverts the MKA to `{id}-1/`. Finalize must merge the pair
into one dir holding both `recording.mka` and `video.webm`.
"""
from pathlib import Path
from typing import Callable

import pytest

from recording_dirs import consolidate_recording_dir


def has_bytes(mka: Path) -> bool: return mka.stat().st_size > 0  # stand-in for the ffprobe check: an empty file is a header-only MKA


@pytest.fixture
def make_recordings(tmp_path: Path) -> Callable[..., Path]:
    "Factory: build a recordings/ parent with named subdirs holding given files."
    def _build(dirs: dict[str, list[str]]) -> Path:
        root = tmp_path / "recordings"
        root.mkdir()
        for name, files in dirs.items():
            d = root / name
            d.mkdir()
            for f in files:
                (d / f).write_bytes(b"x")
        return root
    return _build


def test_consolidate_merges_video_into_mka_dir_when_recorder_split_them(make_recordings):
    # Given the split the recorder produces: video in {id}, MKA diverted to {id}-1
    rec_id = "30fee4aa-a442-43ad-abc2-da2aad5485ab"
    recordings = make_recordings({
        rec_id: ["video.webm"],
        f"{rec_id}-1": ["recording.mka"],
    })

    # When finalize consolidates the dir for the recorder id
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then one dir holds BOTH artifacts and the emptied video-only sibling is gone
    assert (rec_dir / "recording.mka").exists()
    assert (rec_dir / "video.webm").exists()
    assert not (recordings / rec_id).exists()


def test_consolidate_returns_unified_dir_when_audio_won_the_race(make_recordings):
    # Given audio claimed {id} first, so video wrote into the same dir (no split)
    rec_id = "abc-unified"
    recordings = make_recordings({rec_id: ["recording.mka", "video.webm"]})

    # When we consolidate
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then it is that single dir, untouched
    assert rec_dir == recordings / rec_id
    assert (rec_dir / "recording.mka").exists()
    assert (rec_dir / "video.webm").exists()


def test_consolidate_falls_back_to_mka_dir_when_id_dir_absent(make_recordings):
    # Given no dir named for the id, but one MKA-bearing dir exists (audio-only Phase-1 path)
    mka_dir_name = "abca796b-2222-3333-4444-555555555555"
    recordings = make_recordings({mka_dir_name: ["recording.mka"]})

    # When we resolve with an id that has no matching dir
    rec_dir = consolidate_recording_dir(recordings, "no-such-id", has_audio=has_bytes)

    # Then the fallback picks the most-recent MKA-bearing dir
    assert rec_dir == recordings / mka_dir_name


def test_consolidate_creates_dir_when_nothing_matches(make_recordings):
    # Given an empty recordings/ parent
    recordings = make_recordings({})
    rec_id = "brand-new-id"

    # When we consolidate with an id that matches nothing
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then it creates and returns the id-named dir
    assert rec_dir == recordings / rec_id
    assert rec_dir.is_dir()


def test_consolidate_collects_restart_segments_in_order_when_host_restarted_recording(make_recordings):
    # Given a recording the host stopped and restarted: the recorder wrote {id}, {id}-1, {id}-2 … {id}-10
    rec_id = "seg-id"
    recordings = make_recordings({rec_id: ["recording.mka"], **{f"{rec_id}-{n}": ["recording.mka"] for n in (1, 2, 10)}})
    for n, d in [(0, recordings / rec_id), *[(n, recordings / f"{rec_id}-{n}") for n in (1, 2, 10)]]:
        (d / "recording.mka").write_text(f"segment {n}")

    # When finalize consolidates
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then one dir holds every segment, numbered in recording order, and the segment dirs are gone
    names = sorted(f.name for f in rec_dir.glob("*.mka"))
    assert rec_dir == recordings / rec_id
    assert names == ["recording-2.mka", "recording-3.mka", "recording-4.mka", "recording.mka"]
    assert [(rec_dir / n).read_text() for n in ("recording.mka", "recording-2.mka", "recording-3.mka", "recording-4.mka")] \
        == ["segment 0", "segment 1", "segment 2", "segment 10"]
    assert [d.name for d in recordings.iterdir()] == [rec_id]


def test_consolidate_keeps_video_and_segments_together_when_video_took_the_id_dir(make_recordings):
    # Given composite video in {id}, and two audio segments diverted to {id}-1 and {id}-2
    rec_id = "vid-seg"
    recordings = make_recordings({rec_id: ["video.webm"], f"{rec_id}-1": ["recording.mka"], f"{rec_id}-2": ["recording.mka"]})

    # When finalize consolidates
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then the first audio dir holds both segments and the video
    assert sorted(f.name for f in rec_dir.iterdir()) == ["recording-2.mka", "recording.mka", "video.webm"]


def test_consolidate_drops_header_only_mka_when_restart_left_an_empty_session(make_recordings):
    # Given the layout of the 2026-12-15 call: {id} with segment 1, {id}-1 with a header-only MKA (no audio packets),
    # {id}-2 with segment 2 (the restart opened two recorder sessions at the same second)
    rec_id = "87b074a4-fb38-49b2-bd6b-de7e5017b3ec"
    recordings = make_recordings({rec_id: ["recording.mka"], f"{rec_id}-1": ["recording.mka"], f"{rec_id}-2": ["recording.mka"]})
    (recordings / rec_id / "recording.mka").write_text("segment 1")
    (recordings / f"{rec_id}-1" / "recording.mka").write_bytes(b"")
    (recordings / f"{rec_id}-2" / "recording.mka").write_text("segment 2")

    # When finalize consolidates
    rec_dir = consolidate_recording_dir(recordings, rec_id, has_audio=has_bytes)

    # Then the header-only MKA is not a segment: segment 2 becomes recording-2.mka and both stray dirs are gone
    assert sorted(f.name for f in rec_dir.iterdir()) == ["recording-2.mka", "recording.mka"]
    assert (rec_dir / "recording-2.mka").read_text() == "segment 2"
    assert [d.name for d in recordings.iterdir()] == [rec_id]
