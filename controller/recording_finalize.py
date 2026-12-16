"""Finalize a finished multitrack recording: participant names onto the MKA tracks,
`metadata.json`, the `<ts>_<room>_<id>` dir name, and host ownership.

Shared by the XMPP bot (controller-driven recording) and the `/api/events/meeting-ended`
endpoint (Jicofo-driven recording, names reported by Prosody). Kept free of the
controller's heavy deps (slixmpp/aiortc) so it stays unit-testable.
"""
import json, os, subprocess, time
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable
from typing import Any

from fs_ownership import chown_tree_to_host
from recording_dirs import consolidate_recording_dir, part_number


def build_rec_from_meeting_event(event: dict[str, Any]) -> dict[str, Any]:  # Prosody's meeting-ended payload
    "Turn Prosody's meeting-ended event into the recording record `RecordingFinalizer.write_recording_metadata` takes."
    snapshot = {p["endpoint_id"]: {"display_name": p.get("display_name"), "stats_id": p.get("stats_id", ""),
                                   "jid": p.get("jid", ""), "joined_at": p.get("joined_at", ""),
                                   "opt_out": bool(p.get("opt_out"))}  # typed /norecord: track and name are dropped
                for p in event.get("participants") or []}
    return {"meeting_id": event["meeting_id"], "room_short": event["room"], "started_at": event.get("started_at"),
            "participants_snapshot": snapshot}


def wait_for_settled_mkas(recordings_dir: Path,  # parent of the recorder's per-meeting dirs
                          dir_id: str,           # meeting id: dirs {dir_id} and restart segments {dir_id}-N
                          timeout: float,        # seconds before giving up
                          interval: float) -> bool:  # seconds between two looks at the sizes
    "True once this meeting's MKAs exist and their total size is the same on two looks `interval` apart; False after `timeout`."
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        size = sum(f.stat().st_size for f in recordings_dir.glob(f"{dir_id}*/*.mka"))
        if size and size == last: return True
        last = size
        time.sleep(interval)
    return False


def mka_has_audio(mka: Path) -> bool:
    "True if the MKA holds at least one audio packet (a recorder session that never got audio leaves only the header)."
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "packet=pts",
                            "-read_intervals", "%+#1", "-of", "csv=p=0", str(mka)], capture_output=True, text=True, timeout=10, check=False)
    return probe.returncode == 0 and bool(probe.stdout.strip())


def list_segments(rec_dir: Path) -> list[dict[str, Any]]:  # dir holding recording.mka, recording-2.mka…
    "Each segment's file, duration and end time, in recording order (read before any remux rewrites the files)."
    segments = []
    for mka in sorted(rec_dir.glob("recording*.mka"), key=part_number):
        out = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", str(mka)],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        segments.append({"file": mka.name, "duration_s": round(float(out), 3) if out else None,
                         "ended_at": datetime.fromtimestamp(mka.stat().st_mtime, timezone.utc).isoformat()})
    return segments


class RecordingFinalizer:
    def __init__(self, recordings_dir: str, record_video: bool,
                 host_uid: int | None,  # HOST_UID; None leaves ownership alone
                 host_gid: int | None,
                 logger: Callable[[str], None]):
        self.recordings_dir, self.record_video, self.logger = recordings_dir, record_video, logger
        self.host_uid, self.host_gid = host_uid, host_gid

    def rename_mka_tracks(self, rec_dir: Path, snapshot: dict[str, dict]):
        """Rename MKA track titles from 'endpoint_id-ssrc' to 'endpoint_id - display_name'.

        Uses ffprobe to read existing track titles, maps endpoint IDs to display
        names from the participant snapshot, then remuxes with ffmpeg.
        """
        mka_files = sorted(rec_dir.glob("recording*.mka"), key=part_number)
        if not mka_files:
            self.logger(f"[AUTO-REC] No MKA file found in {rec_dir}, skipping track rename")
            return
        for mka_path in mka_files: self.rename_tracks_in(mka_path, snapshot)

    def rename_tracks_in(self, mka_path: Path, snapshot: dict[str, dict]):
        "Rename one MKA's track titles (one segment of a recording)."
        try:
            # Probe streams to get current track titles
            probe = subprocess.run(
                ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", str(mka_path)],
                capture_output=True, text=True, timeout=10
            )
            if probe.returncode != 0:
                self.logger(f"[AUTO-REC] ffprobe failed: {probe.stderr}")
                return

            streams = json.loads(probe.stdout).get("streams", [])
            if not streams:
                self.logger("[AUTO-REC] No streams found in MKA")
                return

            # Build endpoint_id -> display_name map from snapshot
            ep_to_name: dict[str, str] = {}
            for endpoint_id, pdata in snapshot.items():
                display = pdata.get("display_name") or endpoint_id
                ep_to_name[endpoint_id] = display

            opted_out = {ep for ep, pdata in snapshot.items() if pdata.get("opt_out")}

            # Map each kept stream (explicit -map per stream: ffmpeg defaults to 1 stream per type)
            # and title it; a stream of someone who opted out is left out of the remux.
            map_args: list[str] = []
            metadata_args: list[str] = []
            for idx, stream in enumerate(streams):
                title = stream.get("tags", {}).get("title", "")
                # Title format from recorder: "endpoint_id-ssrc_number"
                ep_id = title.split("-")[0] if "-" in title else title
                if ep_id in opted_out: continue
                new_title = f"{ep_id} - {ep_to_name[ep_id]}" if ep_id in ep_to_name else title  # keep original if no match
                metadata_args += [f"-metadata:s:{len(map_args) // 2}", f"title={new_title}"]
                map_args += ["-map", f"0:{idx}"]

            if not map_args:
                mka_path.unlink()
                self.logger(f"[AUTO-REC] Removed {mka_path.name}: only opted-out participants were in it")
                return

            # Remux with new metadata (copy all codecs)
            tmp_path = mka_path.with_suffix(".tmp.mka")
            cmd = ["ffmpeg", "-y", "-i", str(mka_path)] + map_args + ["-c", "copy"] + metadata_args + [str(tmp_path)]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if result.returncode != 0:
                self.logger(f"[AUTO-REC] ffmpeg remux failed: {result.stderr[:300]}")
                if tmp_path.exists():
                    tmp_path.unlink()
                return

            # Replace original with remuxed file
            tmp_path.replace(mka_path)
            self.logger(f"[AUTO-REC] Renamed {len(map_args) // 2} MKA tracks with participant names"
                        + (f", dropped {len(streams) - len(map_args) // 2} opted-out" if len(map_args) // 2 < len(streams) else ""))

        except Exception as e:
            self.logger(f"[AUTO-REC] Track rename error: {e}")

    def write_recording_metadata(self, rec: dict[str, Any]):
        """Write metadata.json alongside the recording MKA file.

        MUC nick = JVB endpoint ID, so participants_snapshot keys are endpoint IDs
        that directly correspond to MKA track tags.
        """
        meeting_id = rec["meeting_id"]
        room_short = rec["room_short"]
        recorder_dir_id = rec.get("recorder_dir_id") or meeting_id  # dir identity (see recording_dirs)

        # Use accumulated snapshot (nick = endpoint_id -> participant data)
        snapshot = rec.get("participants_snapshot", {})

        # Build participants dict keyed by "endpoint_id - display_name" for readability
        participants = {}
        for endpoint_id, pdata in snapshot.items():
            if pdata.get("opt_out"): continue  # no name, no id: only counted below
            display_name = pdata.get("display_name") or endpoint_id
            channel_name = f"{endpoint_id} - {display_name}"
            participants[channel_name] = {
                "endpoint_id": endpoint_id,
                "display_name": display_name,
                "stats_id": pdata.get("stats_id", ""),
                "jid": pdata.get("jid", ""),
                "joined_at": pdata.get("joined_at", ""),
            }

        metadata = {
            "meeting_id": meeting_id,
            "room": room_short,
            "started_at": rec.get("started_at"),
            "ended_at": datetime.now(timezone.utc).isoformat(),
            "record_video": self.record_video,
            "video_recording": rec.get("video_recording", False),
            "video_started_at": rec.get("video_started_at"),
            "participants": participants,
            "opted_out_count": sum(1 for p in snapshot.values() if p.get("opt_out")),
        }

        # Consolidate the split audio/video dirs into one (the recorder diverts the
        # MKA to {id}-1 when the video recorder already created {id} — see recording_dirs).
        rec_dir = consolidate_recording_dir(Path(self.recordings_dir), recorder_dir_id, has_audio=mka_has_audio)
        segments = list_segments(rec_dir)  # >1 when the host stopped and restarted recording

        # Post-process MKA: rename tracks to "endpoint_id - display_name", drop opted-out tracks
        self.rename_mka_tracks(rec_dir, snapshot)
        metadata["segments"] = [seg for seg in segments if (rec_dir / seg["file"]).exists()]

        # Write metadata
        meta_path = rec_dir / "metadata.json"
        try:
            meta_path.write_text(json.dumps(metadata, indent=2))
            self.logger(f"[AUTO-REC] Wrote metadata to {meta_path}")
        except Exception as e:
            self.logger(f"[AUTO-REC] Failed to write metadata: {e}")

        # Rename directory to {yymmdd_hhmmss}_{room}_{meetingId}
        final_dir = rec_dir
        try:
            started = rec.get("started_at", "")
            if started:
                ts = datetime.fromisoformat(started).strftime("%y%m%d_%H%M%S")
            else:
                ts = datetime.now(timezone.utc).strftime("%y%m%d_%H%M%S")
            new_name = f"{ts}_{room_short}_{recorder_dir_id}"
            new_dir = rec_dir.parent / new_name
            if not new_dir.exists():
                rec_dir.rename(new_dir)
                final_dir = new_dir
                self.logger(f"[AUTO-REC] Renamed recording dir to {new_name}")
        except Exception as e:
            self.logger(f"[AUTO-REC] Failed to rename recording dir: {e}")

        # Hand the finished dir to the host user (recorder/controller write it as root)
        self.chown_recording_dir(final_dir)

    def chown_recording_dir(self, rec_dir: Path):
        "Recursively chown a finished recording dir to HOST_UID:HOST_GID. No-op unless running as root with both set."
        is_root = getattr(os, "geteuid", lambda: -1)() == 0
        try:
            n = chown_tree_to_host(rec_dir, self.host_uid, self.host_gid, is_root)
            if n: self.logger(f"[AUTO-REC] chowned {n} paths in {rec_dir} to {self.host_uid}:{self.host_gid}")
        except OSError as e:
            self.logger(f"[AUTO-REC] chown of {rec_dir} failed: {e}")
