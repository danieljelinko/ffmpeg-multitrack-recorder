"""Unit tests for recording_repair: fold restart segments into a recording finalized before the controller gathered them.

Real temp filesystem and real MKAs made by ffmpeg; no mocks. The layout mirrors the 2026-12-15 call on meet.ai4hu.org:
a finalized `<ts>_<room>_<id>/` (named tracks, metadata.json without `segments`), a header-only `{id}-1/` and a raw `{id}-2/`.
"""
import json, os, subprocess
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Callable

import pytest

from recording_finalize import RecordingFinalizer
from recording_repair import fold_restart_segments, plan_restart_fold

MEETING_ID = "87b074a4-fb38-49b2-bd6b-de7e5017b3ec"
FINAL_NAME = f"261215_141921_551382353569661_{MEETING_ID}"
SEG2_END = datetime(2026, 12, 15, 15, 13, 4, tzinfo=UTC)


def write_mka(path: Path, titles: list[str], seconds: float) -> Path:
    "An MKA with one Opus track per title; 0 seconds gives a header-only file (no audio packet)."
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for i, _ in enumerate(titles): cmd += ["-f", "lavfi", "-i", f"sine=frequency={440 * (i + 1)}:duration={max(seconds, 1)}"]
    for i, title in enumerate(titles): cmd += ["-map", str(i), f"-metadata:s:{i}", f"title={title}"]
    cmd += ["-frames:a", "0"] if seconds == 0 else ["-t", str(seconds)]
    subprocess.run(cmd + ["-c:a", "libopus", str(path)], check=True)
    return path


def read_titles(mka: Path) -> list[str]:
    out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", str(mka)],
                         capture_output=True, text=True, check=True).stdout
    return [s["tags"]["title"] for s in json.loads(out)["streams"]]


@pytest.fixture
def make_split_call(tmp_path: Path) -> Callable[..., Path]:
    "Factory: recordings/ holding a finalized first segment, a header-only {id}-1 and a raw {id}-2; returns the finalized dir."
    def _build(opted_out_count: int | None) -> Path:  # None: metadata written by a controller without opt-out
        final = tmp_path / "recordings" / FINAL_NAME
        write_mka(final / "recording.mka", ["344f6021 - Dani", "99fc07ab - Zolip"], 1)
        meta = {"meeting_id": MEETING_ID, "room": "551382353569661", "started_at": "2026-12-15T14:19:21Z",
                "participants": {"344f6021 - Dani": {"endpoint_id": "344f6021", "display_name": "Dani"},
                                 "99fc07ab - Zolip": {"endpoint_id": "99fc07ab", "display_name": "Zolip"}}}
        if opted_out_count is not None: meta["opted_out_count"] = opted_out_count
        (final / "metadata.json").write_text(json.dumps(meta))
        write_mka(final.parent / f"{MEETING_ID}-1" / "recording.mka", ["344f6021-2230383642"], 0)
        seg2 = write_mka(final.parent / f"{MEETING_ID}-2" / "recording.mka", ["344f6021-2230383642", "99fc07ab-3623344660"], 2)
        os.utime(seg2, (SEG2_END.timestamp(), SEG2_END.timestamp()))
        return final
    return _build


def make_finalizer(final: Path) -> RecordingFinalizer:
    return RecordingFinalizer(str(final.parent), record_video=False, host_uid=None, host_gid=None, logger=lambda msg: None)


def test_plan_restart_fold_lists_segment_and_header_only_without_touching_disk_when_siblings_exist(make_split_call):
    # Given a finalized call whose restart left {id}-1 (header-only) and {id}-2 (audio) beside it
    final = make_split_call(opted_out_count=None)
    before = sorted(str(p.relative_to(final.parent)) for p in final.parent.rglob("*"))

    # When the fold is planned
    plan = plan_restart_fold(final)

    # Then {id}-1 is to be deleted, {id}-2 becomes recording-2.mka, and nothing on disk changed
    assert plan == [(f"{MEETING_ID}-1/recording.mka", "delete: no audio"), (f"{MEETING_ID}-2/recording.mka", "recording-2.mka")]
    assert sorted(str(p.relative_to(final.parent)) for p in final.parent.rglob("*")) == before


def test_fold_restart_segments_names_tracks_and_lists_segments_when_siblings_exist(make_split_call):
    # Given a finalized call whose restart left {id}-1 (header-only) and {id}-2 (audio) beside it
    final = make_split_call(opted_out_count=None)

    # When the segments are folded in
    fold_restart_segments(final, make_finalizer(final))

    # Then the folder holds two segments with named tracks, and the stray dirs are gone
    assert sorted(f.name for f in final.glob("*.mka")) == ["recording-2.mka", "recording.mka"]
    assert read_titles(final / "recording-2.mka") == ["344f6021 - Dani", "99fc07ab - Zolip"]
    assert [d.name for d in final.parent.iterdir()] == [FINAL_NAME]


def test_fold_restart_segments_dates_each_segment_end_when_first_was_already_remuxed(make_split_call):
    # Given a finalized call (its recording.mka mtime is the remux time, not the segment end) and a raw {id}-2
    final = make_split_call(opted_out_count=None)

    # When the segments are folded in
    fold_restart_segments(final, make_finalizer(final))

    # Then segment 1 ends at started_at + its duration, segment 2 at its own file's mtime
    segments = json.loads((final / "metadata.json").read_text())["segments"]
    assert [s["file"] for s in segments] == ["recording.mka", "recording-2.mka"]
    assert datetime.fromisoformat(segments[0]["ended_at"]).timestamp() == pytest.approx(
        datetime(2026, 12, 15, 14, 19, 22, tzinfo=UTC).timestamp(), abs=0.1)
    assert datetime.fromisoformat(segments[1]["ended_at"]) == SEG2_END


def test_fold_restart_segments_refuses_when_someone_opted_out(make_split_call):
    # Given a finalized call where someone typed /norecord: their track in {id}-2 can't be told apart by name
    final = make_split_call(opted_out_count=1)

    # When a fold is attempted
    with pytest.raises(ValueError, match="opted out"):
        fold_restart_segments(final, make_finalizer(final))

    # Then nothing moved
    assert (final.parent / f"{MEETING_ID}-2" / "recording.mka").exists()
