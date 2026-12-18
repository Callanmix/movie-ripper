#!/bin/bash
set -euo pipefail

if [[ $# -lt 6 ]]; then
  echo "usage: organize-series.sh <manifest.json> <media_dir> <shows_base> <history_dir> <disc_id> <disc_label>" >&2
  exit 1
fi

MANIFEST_PATH="$1"
MEDIA_DIR="$2"
SHOWS_BASE="$3"
HISTORY_DIR="$4"
DISC_ID="$5"
DISC_LABEL="$6"

python3 - "$MANIFEST_PATH" "$MEDIA_DIR" "$SHOWS_BASE" "$HISTORY_DIR" "$DISC_ID" "$DISC_LABEL" <<'PY'
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

manifest_path = Path(sys.argv[1])
media_dir = Path(sys.argv[2])
shows_base = Path(sys.argv[3])
history_dir = Path(sys.argv[4])
disc_id = sys.argv[5]
disc_label = sys.argv[6]
used_sources = set()


def resolve_source_file(fname: str, idx: int):
    exact = media_dir / fname
    if exact.exists() and exact not in used_sources:
        return exact

    direct_candidates = [
        media_dir / f"title_t{idx:02d}.mkv",
        media_dir / f"title_t{idx}.mkv",
    ]
    for cand in direct_candidates:
        if cand.exists() and cand not in used_sources:
            return cand

    glob_patterns = [f"*_t{idx:02d}.mkv", f"*_t{idx}.mkv"]
    for pattern in glob_patterns:
        for cand in sorted(media_dir.glob(pattern)):
            if cand not in used_sources:
                return cand

    return None

interactive_tty = Path('/dev/tty').exists() and os.isatty(0) and os.isatty(1)
tty_in = None
tty_out = None
if interactive_tty:
    try:
        tty_in = open('/dev/tty', 'r', encoding='utf-8', errors='replace')
        tty_out = open('/dev/tty', 'w', encoding='utf-8', errors='replace')
    except OSError:
        interactive_tty = False
        tty_in = None
        tty_out = None


def prompt(text: str, default: str = "") -> str:
    if not interactive_tty or tty_in is None or tty_out is None:
        return default
    suffix = f" [{default}]" if default else ""
    tty_out.write(f"{text}{suffix}: ")
    tty_out.flush()
    line = tty_in.readline()
    if not line:
        return default
    val = line.strip()
    return val if val else default


def clean_name(raw: str) -> str:
    text = (raw or "Unknown").replace('_', ' ').strip()
    text = ' '.join(w.capitalize() for w in text.split())
    for ch in '/:*?\"<>|':
        text = text.replace(ch, '-')
    return text


def unique_dest(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    i = 2
    while True:
        cand = path.with_name(f"{stem}_{i}{suffix}")
        if not cand.exists():
            return cand
        i += 1


def unique_dir(path: Path) -> Path:
    if not path.exists():
        return path
    i = 2
    while True:
        cand = path.with_name(f"{path.name}_{i}")
        if not cand.exists():
            return cand
        i += 1


def parse_int(value: str, fallback: int) -> int:
    try:
        return int(value)
    except Exception:
        return fallback


def next_disc_number(season_dir: Path) -> int:
    max_seen = 0
    for candidate in season_dir.glob('Disc *'):
        parts = candidate.name.split()
        if len(parts) >= 2 and parts[1].isdigit():
            max_seen = max(max_seen, int(parts[1]))
    return max_seen + 1


data = json.loads(manifest_path.read_text(encoding='utf-8'))
titles = data.get('titles', [])

if len(titles) < 2:
    print(json.dumps({"status": "not_series", "message": "Not enough titles to organize as a series disc"}))
    raise SystemExit(0)

default_show = clean_name(disc_label)
show_name = prompt("Show name", default_show)
season = parse_int(prompt("Season number", "1"), 1)
disc_in_season_raw = prompt("Disc number in season (optional)", "")
disc_in_season = parse_int(disc_in_season_raw, 0) if disc_in_season_raw else 0

if interactive_tty and tty_out is not None:
    tty_out.write("\nSeries disc detected. All titles will be kept together in one disc folder.\n")
    tty_out.write("\nTitles on this disc:\n")
    for row in sorted(titles, key=lambda x: int(x.get('index') or 0)):
        tty_out.write(f"  #{row.get('index')}  {row.get('duration')}  {row.get('output_filename')}\n")
    tty_out.flush()

show_root = shows_base / clean_name(show_name)
season_dir = show_root / f"Season {season:02d}"
season_dir.mkdir(parents=True, exist_ok=True)

if disc_in_season <= 0:
    disc_in_season = next_disc_number(season_dir)

disc_dir = unique_dir(season_dir / f"Disc {disc_in_season:02d}")
disc_dir.mkdir(parents=True, exist_ok=True)

route_rows = []
subtitle_count = 0

for row in sorted(titles, key=lambda x: int(x.get('index') or 0)):
    fname = row.get('output_filename')
    if not fname:
        continue

    idx = int(row.get('index') or 0)
    src = resolve_source_file(str(fname), idx)
    if src is None:
        continue

    source_title = row.get('final_name') or Path(fname).stem or f"Title {idx:02d}"
    safe_title = clean_name(str(source_title)).replace(' ', '_')
    dest = unique_dest(disc_dir / f"{safe_title}_t{idx:02d}{src.suffix}")
    shutil.move(str(src), str(dest))
    used_sources.add(src)
    row['final_path'] = str(dest)
    route_rows.append((row.get('index'), fname, str(dest)))

for ext in ('*.srt', '*.sub', '*.idx'):
    for sub in media_dir.glob(ext):
        dest = unique_dest(disc_dir / sub.name)
        shutil.move(str(sub), str(dest))
        subtitle_count += 1

ripped_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
data['disc_id'] = disc_id
data['ripped_at'] = ripped_at
data['series'] = {
    'show_name': clean_name(show_name),
    'season': season,
    'disc_in_season': disc_in_season,
    'disc_folder': disc_dir.name,
}

history_dir.mkdir(parents=True, exist_ok=True)
history_path = history_dir / f'{disc_id}.json'
history_path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
manifest_path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')

remaining_mkvs = sorted(media_dir.glob('*.mkv'))
if not route_rows and remaining_mkvs:
    result = {
        'status': 'fallback_required',
        'message': 'Series organizer could not map manifest titles to ripped files',
        'remaining_files': [str(p) for p in remaining_mkvs],
    }
else:
    result = {
        'status': 'ok',
        'show_name': clean_name(show_name),
        'season': season,
        'disc_in_season': disc_in_season,
        'disc_folder': str(disc_dir),
        'route_count': len(route_rows),
        'subtitle_count': subtitle_count,
        'history_path': str(history_path),
    }

print(json.dumps(result, indent=2))
PY
