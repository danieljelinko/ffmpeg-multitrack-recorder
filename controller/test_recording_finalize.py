"""Unit tests for recording_finalize (bot-free finalize of a Jicofo-driven recording).

Real temp filesystem and a real 2-track MKA made by ffmpeg; no mocks.
"""
import json, subprocess
from pathlib import Path
from collections.abc import Callable

import pytest

from recording_finalize import RecordingFinalizer, build_rec_from_meeting_event, mka_has_audio, wait_for_settled_mkas

MEETING_ID = "6102444d-fdcc-40a3-a7b2-7179ab8fbf7b"


@pytest.fixture
def make_recording(tmp_path: Path) -> Callable[..., Path]:
    "Factory: recordings/<meeting_id>/recording.mka with one Opus track per title, as the recorder writes it."
    def _build(meeting_id: str, titles: list[str]) -> Path:
        root = tmp_path / "recordings"
        (root / meeting_id).mkdir(parents=True)
        cmd = ["ffmpeg", "-v", "error", "-y"]
        for i, _ in enumerate(titles): cmd += ["-f", "lavfi", "-t", "1", "-i", f"sine=frequency={440 * (i + 1)}"]
        for i, title in enumerate(titles): cmd += ["-map", str(i), f"-metadata:s:{i}", f"title={title}"]
        subprocess.run(cmd + ["-c:a", "libopus", str(root / meeting_id / "recording.mka")], check=True)
        return root
    return _build


def write_header_only_mka(path: Path, title: str) -> Path:
    "An MKA with a track header and no audio packet, as a recorder session that never got audio leaves it."
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1", "-frames:a", "0",
                    "-metadata:s:0", f"title={title}", "-c:a", "libopus", str(path)], check=True)
    return path


def make_event(participants: list[dict]) -> dict:
    return {"room": "weekly", "meeting_id": MEETING_ID, "started_at": "2026-12-09T16:14:40Z",
            "ended_at": "2026-12-09T16:15:19Z", "participants": participants}


def read_titles(mka: Path) -> list[str]:
    out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", str(mka)],
                         capture_output=True, text=True, check=True).stdout
    return [s["tags"]["title"] for s in json.loads(out)["streams"]]


def test_build_rec_keys_participants_by_endpoint_id_when_event_lists_them():
    # Given a meeting-ended event from Prosody with two participants
    event = make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice", "jid": "weekly@muc.meet.jitsi/fe0e0ec4",
                         "joined_at": "2026-12-09T16:14:40Z"},
                        {"endpoint_id": "63b70d61", "display_name": "Bob"}])

    # When it is turned into the controller's recording record
    rec = build_rec_from_meeting_event(event)

    # Then the record carries the meeting identity and a snapshot keyed by endpoint id
    assert (rec["meeting_id"], rec["room_short"], rec["started_at"]) == (MEETING_ID, "weekly", "2026-12-09T16:14:40Z")
    assert rec["participants_snapshot"]["fe0e0ec4"]["display_name"] == "Alice"
    assert set(rec["participants_snapshot"]) == {"fe0e0ec4", "63b70d61"}


def test_finalize_names_tracks_dir_and_metadata_when_recorder_left_a_bare_meeting_dir(make_recording):
    # Given the recorder's raw output: <meeting_id>/recording.mka with "<endpoint>-<ssrc>" track titles
    root = make_recording(MEETING_ID, ["fe0e0ec4-4192038930", "63b70d61-1072548204"])
    rec = build_rec_from_meeting_event(make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                                                   {"endpoint_id": "63b70d61", "display_name": "Bob"}]))
    finalizer = RecordingFinalizer(recordings_dir=str(root), record_video=False, host_uid=None, host_gid=None,
                                   logger=lambda msg: None)

    # When the recording is finalized
    finalizer.write_recording_metadata(rec)

    # Then the dir is named <ts>_<room>_<meeting_id>, tracks carry names, and metadata lists both participants
    final = root / f"261209_161440_weekly_{MEETING_ID}"
    assert final.is_dir() and not (root / MEETING_ID).exists()
    assert read_titles(final / "recording.mka") == ["fe0e0ec4 - Alice", "63b70d61 - Bob"]
    meta = json.loads((final / "metadata.json").read_text())
    assert set(meta["participants"]) == {"fe0e0ec4 - Alice", "63b70d61 - Bob"}
    assert (meta["room"], meta["meeting_id"]) == ("weekly", MEETING_ID)


def test_wait_for_settled_mkas_true_when_file_size_stopped_changing(make_recording):
    # Given a finished recording file
    root = make_recording(MEETING_ID, ["fe0e0ec4-1"])

    # When we wait for it to settle
    settled = wait_for_settled_mkas(root, MEETING_ID, timeout=2, interval=0.01)

    # Then it is reported settled
    assert settled is True


def test_wait_for_settled_mkas_false_when_meeting_has_no_recording(tmp_path):
    # Given a meeting the recorder never wrote a dir for

    # When we wait for its recording
    settled = wait_for_settled_mkas(tmp_path, "no-such-meeting", timeout=0.05, interval=0.01)

    # Then the wait gives up
    assert settled is False


def test_finalize_names_tracks_in_every_segment_when_recording_was_restarted(make_recording):
    # Given a restart: segment 1 with Alice + Bob, segment 2 with Bob only
    root = make_recording(MEETING_ID, ["fe0e0ec4-1", "63b70d61-2"])
    seg2 = root / f"{MEETING_ID}-1"
    seg2.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-t", "2", "-i", "sine=frequency=880",
                    "-metadata:s:0", "title=63b70d61-3", "-c:a", "libopus", str(seg2 / "recording.mka")], check=True)
    rec = build_rec_from_meeting_event(make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                                                   {"endpoint_id": "63b70d61", "display_name": "Bob"}]))
    finalizer = RecordingFinalizer(recordings_dir=str(root), record_video=False, host_uid=None, host_gid=None,
                                   logger=lambda msg: None)

    # When the recording is finalized
    finalizer.write_recording_metadata(rec)

    # Then both segments sit in one dir with named tracks, and metadata lists them in order
    final = root / f"261209_161440_weekly_{MEETING_ID}"
    assert read_titles(final / "recording.mka") == ["fe0e0ec4 - Alice", "63b70d61 - Bob"]
    assert read_titles(final / "recording-2.mka") == ["63b70d61 - Bob"]
    segments = json.loads((final / "metadata.json").read_text())["segments"]
    assert [s["file"] for s in segments] == ["recording.mka", "recording-2.mka"]
    assert segments[1]["duration_s"] == pytest.approx(2, abs=0.1)


def test_wait_for_settled_mkas_covers_restart_segments(make_recording):
    # Given a finished first segment and a finished restart segment
    root = make_recording(MEETING_ID, ["fe0e0ec4-1"])
    (root / f"{MEETING_ID}-1").mkdir()
    (root / f"{MEETING_ID}-1" / "recording.mka").write_bytes(b"x" * 10)

    # When we wait for this meeting's recording to settle
    settled = wait_for_settled_mkas(root, MEETING_ID, timeout=2, interval=0.01)

    # Then it is reported settled
    assert settled is True


def test_build_rec_marks_opted_out_participant_when_event_flags_them():
    # Given Bob typed /norecord during the call
    event = make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                        {"endpoint_id": "63b70d61", "display_name": "Bob", "opt_out": True}])

    # When the event becomes a recording record
    rec = build_rec_from_meeting_event(event)

    # Then only Bob carries the opt-out
    assert [p.get("opt_out", False) for p in rec["participants_snapshot"].values()] == [False, True]


def test_finalize_drops_opted_out_track_and_name_when_participant_opted_out(make_recording):
    # Given a 2-person recording where Bob opted out
    root = make_recording(MEETING_ID, ["fe0e0ec4-1", "63b70d61-2"])
    rec = build_rec_from_meeting_event(make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                                                   {"endpoint_id": "63b70d61", "display_name": "Bob", "opt_out": True}]))
    finalizer = RecordingFinalizer(recordings_dir=str(root), record_video=False, host_uid=None, host_gid=None,
                                   logger=lambda msg: None)

    # When the recording is finalized
    finalizer.write_recording_metadata(rec)

    # Then only Alice's track remains, Bob's name is nowhere in metadata, and the opt-out is counted
    final = root / f"261209_161440_weekly_{MEETING_ID}"
    assert read_titles(final / "recording.mka") == ["fe0e0ec4 - Alice"]
    meta_text = (final / "metadata.json").read_text()
    assert "Bob" not in meta_text and "63b70d61" not in meta_text
    assert json.loads(meta_text)["opted_out_count"] == 1


def test_finalize_removes_segment_when_only_opted_out_people_spoke_in_it(make_recording):
    # Given a restart segment that holds only Bob's track, and Bob opted out
    root = make_recording(MEETING_ID, ["fe0e0ec4-1", "63b70d61-2"])
    seg2 = root / f"{MEETING_ID}-1"
    seg2.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-t", "1", "-i", "sine=frequency=880",
                    "-metadata:s:0", "title=63b70d61-3", "-c:a", "libopus", str(seg2 / "recording.mka")], check=True)
    rec = build_rec_from_meeting_event(make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                                                   {"endpoint_id": "63b70d61", "display_name": "Bob", "opt_out": True}]))
    finalizer = RecordingFinalizer(recordings_dir=str(root), record_video=False, host_uid=None, host_gid=None,
                                   logger=lambda msg: None)

    # When the recording is finalized
    finalizer.write_recording_metadata(rec)

    # Then the Bob-only segment is gone from disk and from metadata
    final = root / f"261209_161440_weekly_{MEETING_ID}"
    assert sorted(f.name for f in final.glob("*.mka")) == ["recording.mka"]
    assert [s["file"] for s in json.loads((final / "metadata.json").read_text())["segments"]] == ["recording.mka"]


def test_mka_has_audio_false_when_mka_is_header_only(tmp_path):
    # Given an MKA with a track header and no audio packet
    mka = write_header_only_mka(tmp_path / "recording.mka", "fe0e0ec4-1")

    # When we check it for audio
    found = mka_has_audio(mka)

    # Then it holds none
    assert found is False


def test_mka_has_audio_true_when_mka_holds_packets(make_recording):
    # Given a 1 s recording
    root = make_recording(MEETING_ID, ["fe0e0ec4-1"])

    # When we check it for audio
    found = mka_has_audio(root / MEETING_ID / "recording.mka")

    # Then it holds some
    assert found is True


def test_finalize_lists_two_segments_when_restart_left_a_header_only_session(make_recording):
    # Given the 2026-12-15 layout: segment 1 in {id}, a header-only MKA in {id}-1, segment 2 in {id}-2
    root = make_recording(MEETING_ID, ["fe0e0ec4-1", "63b70d61-2"])
    write_header_only_mka(root / f"{MEETING_ID}-1" / "recording.mka", "fe0e0ec4-3")
    make_recording(f"{MEETING_ID}-2", ["fe0e0ec4-4", "63b70d61-5"])
    rec = build_rec_from_meeting_event(make_event([{"endpoint_id": "fe0e0ec4", "display_name": "Alice"},
                                                   {"endpoint_id": "63b70d61", "display_name": "Bob"}]))
    finalizer = RecordingFinalizer(recordings_dir=str(root), record_video=False, host_uid=None, host_gid=None,
                                   logger=lambda msg: None)

    # When the recording is finalized
    finalizer.write_recording_metadata(rec)

    # Then one dir holds two named segments, metadata lists exactly those, and no stray dir is left
    final = root / f"261209_161440_weekly_{MEETING_ID}"
    assert read_titles(final / "recording-2.mka") == ["fe0e0ec4 - Alice", "63b70d61 - Bob"]
    assert [s["file"] for s in json.loads((final / "metadata.json").read_text())["segments"]] == ["recording.mka", "recording-2.mka"]
    assert [d.name for d in root.iterdir()] == [final.name]
