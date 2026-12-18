#!/usr/bin/env python3
"""Generate preview clips and contact sheets for selected manifest titles."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def ffmpeg_exists() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], check=False, capture_output=True)
        return True
    except FileNotFoundError:
        return False


def ffprobe_duration(path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        return float((proc.stdout or "0").strip())
    except ValueError:
        return 0.0


def build_preview(src: Path, clip_out: Path, contact_out: Path) -> tuple[bool, bool]:
    duration = ffprobe_duration(src)
    start = max(0, int(duration * 0.2))
    clip_len = 15

    clip_cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(start),
        "-i",
        str(src),
        "-t",
        str(clip_len),
        "-vf",
        "scale=960:-2",
        "-an",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        str(clip_out),
    ]
    clip_ok = subprocess.run(clip_cmd, check=False, capture_output=True).returncode == 0

    contact_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        "fps=1/20,scale=400:-1,tile=4x3",
        "-frames:v",
        "1",
        str(contact_out),
    ]
    contact_ok = subprocess.run(contact_cmd, check=False, capture_output=True).returncode == 0

    return clip_ok, contact_ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate review preview assets from manifest")
    parser.add_argument("manifest_path")
    parser.add_argument("media_root")
    parser.add_argument("--suggestions", default="review,trailer,extra")
    args = parser.parse_args()

    manifest_path = Path(args.manifest_path)
    media_root = Path(args.media_root)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    titles = data.get("titles", [])
    wanted = {s.strip().lower() for s in args.suggestions.split(",") if s.strip()}

    if not ffmpeg_exists():
        result = {
            "status": "skipped",
            "reason": "ffmpeg not available",
            "generated": 0,
        }
        print(json.dumps(result, indent=2))
        return 0

    generated = 0
    for row in titles:
        suggested = str(row.get("suggested", "")).lower()
        if suggested not in wanted:
            continue

        out_name = row.get("output_filename")
        if not out_name:
            continue
        src = media_root / out_name
        if not src.exists():
            continue

        idx = row.get("index")
        clip_name = f"preview_title{idx}.mp4"
        contact_name = f"contact_title{idx}.jpg"
        clip_path = media_root / clip_name
        contact_path = media_root / contact_name

        clip_ok, contact_ok = build_preview(src, clip_path, contact_path)
        if clip_ok:
            row["preview_clip"] = clip_name
        if contact_ok:
            row["contact_sheet"] = contact_name
        if suggested == "review" and "final_name" not in row:
            row["final_name"] = None

        if clip_ok or contact_ok:
            generated += 1

    manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "ok", "generated": generated}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
