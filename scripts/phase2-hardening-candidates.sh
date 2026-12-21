#!/usr/bin/env bash
# Pre-tranche hardening candidates: the paths the four class tests did
# NOT cover - interlaced DVD feature (CPU bwdif deinterlace, thermal),
# commentary track handling, and TrueHD/Atmos main. Report only.
set -uo pipefail
CONTAINER="${CONTAINER:-ripper-service}"

docker exec -i "$CONTAINER" python3 - <<'PY'
import json, sqlite3
conn = sqlite3.connect("/data/station.db"); conn.row_factory = sqlite3.Row
rows = conn.execute(
    "SELECT * FROM jobs WHERE status='queued'").fetchall()

def info(r):
    return json.loads(r["info"] or "{}")

def has_commentary(r):
    return any("commentary" in (a.get("title") or "").lower()
               for a in info(r).get("audio", []))

def main_codec(r):
    audio = [a for a in info(r).get("audio", [])
             if "commentary" not in (a.get("title") or "").lower()]
    return audio[0].get("codec") if audio else ""

def show(label, pool):
    print(f"{label}: {len(pool)} queued")
    if not pool:
        return
    # Prefer commentary + surround, duration near 90 min as tiebreak.
    def score(r):
        audio = info(r).get("audio", [])
        pts = (4 if has_commentary(r) else 0) + \
              (2 if any((a.get("channels") or 0) >= 6 for a in audio) else 0)
        return (pts, -abs((r["duration"] or 0) - 5400) / 3600)
    r = max(pool, key=score)
    audio = ", ".join(
        f"{a.get('codec')}/{a.get('channels')}ch/{a.get('lang') or '?'}"
        f"{' ['+a['title']+']' if a.get('title') else ''}"
        for a in info(r).get("audio", []))
    print(f"  best: id={r['id']} {r['kind']}/{r['cls']} "
          f"field_order={info(r).get('field_order')} "
          f"{r['duration']/60:.0f}min {r['size_bytes']/1e9:.2f}GB {r['path']}")
    print(f"  audio: {audio or 'none'}")

interlaced = [r for r in rows if r["kind"] == "feature" and r["cls"] == "dvd"
              and info(r).get("field_order") in ("tt", "bb", "tb", "bt")]
commentary = [r for r in rows if r["kind"] == "feature" and has_commentary(r)]
truehd = [r for r in rows if r["kind"] == "feature"
          and main_codec(r) == "truehd"]
show("interlaced feature/dvd", interlaced)
show("feature with commentary", commentary)
show("feature with TrueHD main", truehd)
PY
docker exec "$CONTAINER" sh -c 'test -f /data/PAUSE && echo QUEUE_STILL_PAUSED || echo QUEUE_NOT_PAUSED'
