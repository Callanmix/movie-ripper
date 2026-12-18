#!/bin/bash
set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "usage: completeness-check.sh <manifest.json> <movies_base> <history_dir>" >&2
  exit 1
fi

MANIFEST_PATH="$1"
MOVIES_BASE="$2"
HISTORY_DIR="$3"

mkdir -p "$HISTORY_DIR"

python3 - "$MANIFEST_PATH" "$MOVIES_BASE" "$HISTORY_DIR" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
movies_base = Path(sys.argv[2])
history_dir = Path(sys.argv[3])

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
titles = manifest.get("titles", [])

def parse_hms(value: str) -> int:
    text = str(value or "0:00:00").strip()
    parts = text.split(":")
    if len(parts) == 3:
        h, m, s = parts
    elif len(parts) == 2:
        h, m = parts
        s = "0"
    else:
        return 0
    try:
        return int(h) * 3600 + int(m) * 60 + int(s)
    except ValueError:
        return 0

def parse_size_bytes(title: dict) -> int:
    value = title.get("size_bytes")
    if isinstance(value, int):
        return value
    raw = str(title.get("size", "")).replace(",", "")
    digits = "".join(ch for ch in raw if ch.isdigit())
    return int(digits) if digits else 0

def unknown_disc_id(value: str) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return True
    prefixes = (
        "unknown",
        "unknown-disc",
        "unknown_",
        "unknown-",
    )
    return any(text.startswith(p) for p in prefixes)

def sanitize_key_part(value: str) -> str:
    text = "".join(ch if ch.isalnum() else "_" for ch in str(value or ""))
    text = text.strip("_")
    return text or "unknown"

def stable_title_signature(rows: list[dict]) -> str:
    parts = []
    for row in sorted(rows, key=lambda r: int(r.get("index") or 0)):
        idx = int(row.get("index") or 0)
        duration = parse_hms(row.get("duration"))
        size = parse_size_bytes(row)
        chapters = int(row.get("chapters") or 0)
        out = str(row.get("output_filename") or "")
        parts.append(f"{idx}:{duration}:{size}:{chapters}:{out}")
    return "|".join(parts)

def legacy_fingerprint(rows: list[dict], disc_label: str) -> str:
    main = max(
        rows,
        key=lambda t: (int(t.get("chapters") or 0), parse_size_bytes(t), -int(t.get("index") or 0)),
        default={"duration": "0:00:00", "size": "0", "chapters": 0},
    )
    title_count = len(rows)
    main_dur = parse_hms(main.get("duration"))
    main_size = parse_size_bytes(main)
    src = f"{disc_label}|{title_count}|{main_dur}|{main_size}"
    return hashlib.sha1(src.encode("utf-8")).hexdigest()[:12]

def title_meta_matches(current: dict, historical: dict) -> bool:
    cur_dur = parse_hms(current.get("duration"))
    old_dur = parse_hms(historical.get("duration"))
    if cur_dur > 0 and old_dur > 0 and abs(cur_dur - old_dur) > 5:
        return False

    cur_size = parse_size_bytes(current)
    old_size = parse_size_bytes(historical)
    if cur_size > 0 and old_size > 0:
        diff_ratio = abs(cur_size - old_size) / max(cur_size, old_size, 1)
        if diff_ratio > 0.03:
            return False

    return True

disc_label = str(manifest.get("disc_label", "unknown"))
manifest_disc_id = str(manifest.get("disc_id", "")).strip()
title_signature = stable_title_signature(titles)
content_fingerprint = hashlib.sha1(title_signature.encode("utf-8")).hexdigest()[:16]
legacy_key = legacy_fingerprint(titles, disc_label)

candidate_keys: list[tuple[str, str, str]] = []
if not unknown_disc_id(manifest_disc_id):
    stable_disc_key = f"discid_{sanitize_key_part(manifest_disc_id)[:48]}"
    candidate_keys.append(("high", stable_disc_key, "manifest_disc_id"))

candidate_keys.append(("medium", f"content_{content_fingerprint}", "content_fingerprint"))
candidate_keys.append(("low", legacy_key, "legacy_fingerprint"))

history_path = None
match_confidence = "none"
match_source = "none"
selected_key = ""
for confidence, key, source in candidate_keys:
    path = history_dir / f"{key}.json"
    if path.exists():
        history_path = path
        match_confidence = confidence
        match_source = source
        selected_key = key
        break

if history_path is None:
    _, selected_key, match_source = candidate_keys[0]
    history_path = history_dir / f"{selected_key}.json"

result = {
    "disc_id": selected_key,
    "history_path": str(history_path),
    "status": "new_disc",
    "missing_titles": [],
    "present_titles": [],
    "stale_history_paths": [],
    "match_confidence": match_confidence,
    "match_source": match_source,
}

if history_path.exists():
    history = json.loads(history_path.read_text(encoding="utf-8"))
    by_output = {row.get("output_filename"): row for row in history.get("titles", [])}

    for title in titles:
        out = title.get("output_filename")
        hist = by_output.get(out)
        if not hist:
            result["missing_titles"].append(int(title.get("index") or 0))
            continue
        final_path = hist.get("final_path")
        final_path_exists = bool(final_path) and Path(final_path).exists()
        if final_path and not final_path_exists:
            result["stale_history_paths"].append({
                "index": int(title.get("index") or 0),
                "output_filename": out,
                "final_path": str(final_path),
            })
        if final_path_exists and title_meta_matches(title, hist):
            result["present_titles"].append(int(title.get("index") or 0))
        else:
            result["missing_titles"].append(int(title.get("index") or 0))

    if not result["missing_titles"] and titles:
        if match_confidence == "low":
            result["status"] = "partial_missing"
            result["missing_titles"] = [int(t.get("index") or 0) for t in titles]
            result["present_titles"] = []
        else:
            result["status"] = "fully_ripped"
    else:
        result["status"] = "partial_missing"

print(json.dumps(result, indent=2))
PY
