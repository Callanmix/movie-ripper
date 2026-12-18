#!/usr/bin/env python3
"""Shared finalization logic for review CLI and web UI."""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

CSV_HEADER = (
    "Movie Title,Year,Disc Label,Disc ID,Date Ripped,Rip Duration (s),"
    "Main Movie Size (MB),Extras Count,Extras Size (MB),Subtitle Count,"
    "Trailer Count,Trailer Size (MB),Classification Lane,Show Name,Season,"
    "Disc In Season,Episode Range"
)


def clean_name(raw: str) -> str:
    text = (raw or "Unknown").replace("_", " ").strip()
    text = " ".join(w.capitalize() for w in text.split())
    for ch in '/:*?\"<>|':
        text = text.replace(ch, "-")
    return text


def pick_movie_name(data: dict[str, Any], titles: list[dict[str, Any]]) -> str:
    main_rows = [t for t in titles if str(t.get("suggested", "")).lower() == "main_feature"]
    for row in main_rows:
        candidate = clean_name(str(row.get("final_name") or ""))
        if candidate and candidate.lower() != "unknown":
            return candidate

    for key in ("movie_title", "final_name", "disc_label"):
        candidate = clean_name(str(data.get(key, "") or ""))
        if candidate and candidate.lower() != "unknown":
            return candidate

    return clean_name(str(data.get("disc_id", "Unknown")))


def parse_size_bytes(row: dict[str, Any]) -> int:
    raw = row.get("size_bytes")
    if isinstance(raw, int):
        return raw
    txt = str(row.get("size", "")).replace(",", "")
    digits = "".join(ch for ch in txt if ch.isdigit())
    return int(digits) if digits else 0


def unique_dest(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    idx = 2
    while True:
        candidate = path.with_name(f"{stem}_{idx}{suffix}")
        if not candidate.exists():
            return candidate
        idx += 1


def unique_dir(path: Path) -> Path:
    if not path.exists():
        return path
    idx = 2
    while True:
        candidate = path.with_name(f"{path.name}_{idx}")
        if not candidate.exists():
            return candidate
        idx += 1


def ensure_csv_header(csv_file: Path) -> None:
    if not csv_file.exists() or csv_file.stat().st_size == 0:
        csv_file.parent.mkdir(parents=True, exist_ok=True)
        csv_file.write_text(CSV_HEADER + "\n", encoding="utf-8")
        return

    head = csv_file.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
    if not head or head[0].strip() != CSV_HEADER:
        with csv_file.open("a", encoding="utf-8") as fh:
            fh.write(CSV_HEADER + "\n")


def finalize_manifest(
    manifest_path: Path,
    pending_dir: Path,
    movies_base: Path,
    history_dir: Path,
    csv_file: Path,
    *,
    allow_partial: bool = False,
) -> dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    titles: list[dict[str, Any]] = data.get("titles", [])

    pending_review = [
        t
        for t in titles
        if str(t.get("suggested", "")).lower() == "review"
        and str(t.get("review_status", "")).lower() != "approved"
    ]

    if pending_review and not allow_partial:
        return {
            "status": "pending",
            "pending_count": len(pending_review),
            "message": f"{len(pending_review)} title(s) still marked review/pending.",
        }

    disc_id = str(data.get("disc_id", "unknown"))
    disc_label = str(data.get("disc_label", "Unknown"))
    movie_name = pick_movie_name(data, titles)

    final_output = unique_dir(movies_base / movie_name)
    extras_output = final_output / "Extras"
    trailers_output = final_output / "Trailers"
    final_output.mkdir(parents=True, exist_ok=True)
    extras_output.mkdir(parents=True, exist_ok=True)
    trailers_output.mkdir(parents=True, exist_ok=True)

    main_rows = [t for t in titles if str(t.get("suggested", "")).lower() == "main_feature"]
    if not main_rows:
        fallback = max(
            titles,
            key=lambda t: (
                int(t.get("chapters") or 0),
                parse_size_bytes(t),
                -int(t.get("index") or 0),
            ),
            default=None,
        )
        if fallback is not None:
            fallback["suggested"] = "main_feature"
            fallback["confidence"] = fallback.get("confidence") or "manual"
            main_rows = [fallback]

    if len(main_rows) > 1:
        sorted_rows = sorted(
            main_rows,
            key=lambda t: (
                int(t.get("chapters") or 0),
                parse_size_bytes(t),
                -int(t.get("index") or 0),
            ),
            reverse=True,
        )
        keep = sorted_rows[0]
        for row in sorted_rows[1:]:
            row["suggested"] = "extra"
        main_rows = [keep]

    route_rows: list[tuple[Any, str, str, str]] = []
    extras_count = 0
    extras_size = 0
    trailer_count = 0
    trailer_size = 0
    subtitle_count = 0
    main_size_mb = 0

    for row in sorted(titles, key=lambda t: int(t.get("index") or 0)):
        name = row.get("output_filename")
        if not name:
            continue

        src = pending_dir / name
        if not src.exists():
            continue

        suggested = str(row.get("suggested", "extra")).lower()
        size = src.stat().st_size

        if suggested == "main_feature":
            label = row.get("final_name") or movie_name
            safe = clean_name(str(label)).replace(" ", "_")
            dest = unique_dest(final_output / f"{safe}.mkv")
            main_size_mb = int(size / 1024 / 1024)
        elif suggested == "trailer":
            trailer_count += 1
            trailer_size += size
            label = row.get("final_name") or f"trailer_{trailer_count}"
            safe = clean_name(str(label)).replace(" ", "_")
            dest = unique_dest(trailers_output / f"{safe}.mkv")
        else:
            extras_count += 1
            extras_size += size
            label = row.get("final_name") or f"extra_{extras_count}"
            safe = clean_name(str(label)).replace(" ", "_")
            dest = unique_dest(extras_output / f"{safe}.mkv")

        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        row["final_path"] = str(dest)
        route_rows.append((row.get("index"), name, suggested, str(dest)))

    for ext in ("*.srt", "*.sub", "*.idx"):
        for sub in pending_dir.glob(ext):
            dest = unique_dest(final_output / sub.name)
            shutil.move(str(sub), str(dest))
            subtitle_count += 1

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data["ripped_at"] = now
    data["movie_title"] = movie_name

    history_dir.mkdir(parents=True, exist_ok=True)
    history_path = history_dir / f"{disc_id}.json"
    history_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    ensure_csv_header(csv_file)
    extras_size_mb = int(extras_size / 1024 / 1024)
    trailer_size_mb = int(trailer_size / 1024 / 1024)
    classification_lane = "review"
    show_name = ""
    season = ""
    disc_in_season = ""
    episode_range = ""

    return {
        "status": "ok",
        "movie_name": movie_name,
        "final_output": str(final_output),
        "classification_lane": classification_lane,
        "show_name": show_name,
        "season": season,
        "disc_in_season": disc_in_season,
        "episode_range": episode_range,
        "subtitle_count": subtitle_count,
        "extras_count": extras_count,
        "extras_size_mb": extras_size_mb,
        "trailer_count": trailer_count,
        "trailer_size_mb": trailer_size_mb,
        "main_size_mb": main_size_mb,
        "history_path": str(history_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize a ripped disc manifest")
    parser.add_argument("manifest_path")
    parser.add_argument("pending_dir")
    parser.add_argument("movies_base")
    parser.add_argument("history_dir")
    parser.add_argument("csv_file")
    parser.add_argument("--allow-partial", action="store_true")
    args = parser.parse_args()

    result = finalize_manifest(
        Path(args.manifest_path),
        Path(args.pending_dir),
        Path(args.movies_base),
        Path(args.history_dir),
        Path(args.csv_file),
        allow_partial=args.allow_partial,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
