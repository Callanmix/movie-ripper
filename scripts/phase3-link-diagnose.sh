#!/usr/bin/env bash
# Read-only diagnosis of linking gaps after first apply:
# Jellyfin path shapes, unmatched folders, rip metadata keys, Shrek.
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
python3 - <<'PY'
import json, sqlite3
from collections import Counter
from pathlib import Path

con = sqlite3.connect("file:data/canonical.db?mode=ro", uri=True)
con.row_factory = sqlite3.Row

paths = [r[0] for r in con.execute(
    "SELECT path_local FROM jellyfin_items WHERE missing_since IS NULL")]
parents = Counter(str(Path(p).parent) for p in paths if p)
print(f"jellyfin items {len(paths)} distinct parent folders {len(parents)}")
print("sample jellyfin paths:")
for p in paths[:5]:
    print(" ", p)
multi = [p for p, n in parents.items() if n > 1]
print(f"parent folders with >1 jellyfin item: {len(multi)}")
for p in multi[:5]:
    print(" ", p, parents[p])

movies = Path("/mnt/jellyfin/Media/Movies")
folders = {p.name for p in movies.iterdir() if p.is_dir()}
known = {Path(p).name for p in parents}
unknown = sorted(folders - known)
print(f"folders {len(folders)} known {len(known & folders)} unknown {len(unknown)}")
print("unknown folder sample with contents:")
for name in unknown[:10]:
    entries = sorted(e.name for e in (movies / name).iterdir())[:4]
    print(f"  {name}: {entries}")

print("station feature paths in unknown folders (sample):")
for name in unknown[:5]:
    rows = con.execute(
        "SELECT path FROM files WHERE role='feature' AND path LIKE ?",
        (f"%/{name}/%",)).fetchall()
    for r in rows[:2]:
        print(" ", r[0])

print("titles matching shrek:")
for r in con.execute(
        "SELECT title, year, tmdb_id FROM titles"
        " WHERE lower(title) LIKE '%shrek%'"):
    print(" ", dict(r))

print("rip metadata key census (names only):")
keys = Counter()
labels = []
for r in con.execute("SELECT raw_json FROM rips LIMIT 793"):
    try:
        meta = json.loads(json.loads(r[0]).get("metadata_json") or "{}")
        if isinstance(meta, dict):
            keys.update(meta.keys())
    except Exception:
        keys["<unparseable>"] += 1
print(" ", dict(keys.most_common(20)))
for r in con.execute(
        "SELECT label FROM discs WHERE label IS NOT NULL LIMIT 10"):
    labels.append(r[0])
print("disc label sample:", labels)
print("rip output_dir sample:")
for r in con.execute(
        "SELECT output_path FROM rips WHERE output_path IS NOT NULL LIMIT 5"):
    print(" ", r[0])
PY
