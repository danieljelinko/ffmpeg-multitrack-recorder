"""Fold restart segments into a recording that was finalized without them.

A controller older than restart-segment support finalized only `{id}/` and left the host's restarts as raw
`{id}-N/` dirs beside the renamed `<ts>_<room>_<id>/` (meet.ai4hu.org, 2026-12-15). This moves those segments
in as `recording-2.mka`…, names their tracks from the folder's own `metadata.json`, adds `segments` and hands
the folder to the host user, as finalize does today.

Run where finalize runs (root, ffmpeg, HOST_UID/HOST_GID set), e.g. inside the controller container:
    python recording_repair.py /recordings/<ts>_<room>_<id> --check   # read-only: print the planned fold
    python recording_repair.py /recordings/<ts>_<room>_<id> --apply
"""
import argparse, json, os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from recording_dirs import fold_segment_dirs, part_number, segment_suffix
from recording_finalize import RecordingFinalizer, list_segments, mka_has_audio


def find_restart_dirs(final_dir: Path) -> list[Path]:  # finalized <ts>_<room>_<id> dir
    "The recorder's `{id}`/`{id}-N` dirs left beside the finalized dir, in recording order."
    meeting_id = json.loads((final_dir / "metadata.json").read_text())["meeting_id"]
    dirs = [d for d in final_dir.parent.iterdir() if d.is_dir() and segment_suffix(d.name, meeting_id) is not None]
    return sorted(dirs, key=lambda d: segment_suffix(d.name, meeting_id))


def plan_restart_fold(final_dir: Path) -> list[tuple[str, str]]:
    "Read-only: (sibling MKA, what the fold does with it) for each restart dir beside `final_dir`."
    part, plan = max((part_number(m) for m in final_dir.glob("recording*.mka")), default=0), []
    for d in find_restart_dirs(final_dir):
        mka = d / "recording.mka"
        if not mka.exists(): plan.append((d.name, "merge other files")); continue
        if mka_has_audio(mka): part += 1; plan.append((f"{d.name}/{mka.name}", f"recording-{part}.mka"))
        else:                  plan.append((f"{d.name}/{mka.name}", "delete: no audio"))
    return plan


def fold_restart_segments(final_dir: Path, finalizer: RecordingFinalizer) -> dict[str, Any]:
    "Move the restart segments into `final_dir`, name their tracks, add `segments` to metadata.json, chown; return the metadata."
    meta_path = final_dir / "metadata.json"
    meta = json.loads(meta_path.read_text())
    if meta.get("opted_out_count"): raise ValueError(f"{final_dir.name}: someone opted out; their unnamed track can't be told apart, fold by hand")

    moved = fold_segment_dirs(final_dir, find_restart_dirs(final_dir), mka_has_audio)
    segments, known = list_segments(final_dir), {s["file"]: s for s in meta.get("segments", [])}
    for i, seg in enumerate(segments):
        if seg["file"] in known: segments[i] = known[seg["file"]]
        elif seg["file"] == "recording.mka" and seg["duration_s"]:  # remuxed at finalize: its mtime is not the segment end
            seg["ended_at"] = (datetime.fromisoformat(meta["started_at"]) + timedelta(seconds=seg["duration_s"])).isoformat()

    snapshot = {p["endpoint_id"]: {"display_name": p["display_name"]} for p in meta["participants"].values()}
    for mka in moved: finalizer.rename_tracks_in(mka, snapshot)
    meta["segments"] = segments
    meta_path.write_text(json.dumps(meta, indent=2))
    finalizer.chown_recording_dir(final_dir)
    return meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("final_dir", type=Path, help="finalized <ts>_<room>_<id> recording dir")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="print the planned fold, change nothing")
    mode.add_argument("--apply", action="store_true", help="fold the segments in")
    args = ap.parse_args()
    for src, action in plan_restart_fold(args.final_dir): print(f"{src} -> {action}")
    if args.check: return
    uid, gid = os.environ.get("HOST_UID"), os.environ.get("HOST_GID")
    finalizer = RecordingFinalizer(str(args.final_dir.parent), record_video=False, host_uid=int(uid) if uid else None,
                                   host_gid=int(gid) if gid else None, logger=print)
    print(json.dumps(fold_restart_segments(args.final_dir, finalizer)["segments"], indent=2))


if __name__ == "__main__": main()
