#!/usr/bin/env bash
cd "${RIPPER_DIR:-$HOME/services/ripper}"
python3 - <<'PY'
import json, sqlite3
con=sqlite3.connect("file:data/canonical.db?mode=ro",uri=True)
for rid,status,raw in con.execute(
  "SELECT id,status,raw_json FROM rips WHERE title_id IS NULL ORDER BY id DESC LIMIT 15"):
    try:
        meta=json.loads(json.loads(raw or '{}').get('metadata_json') or '{}')
    except Exception:
        meta={}
    print(rid,status,repr(meta.get('disc_label')),repr(meta.get('run_dir')))
print("unlinked total",con.execute(
  "SELECT COUNT(*) FROM rips WHERE title_id IS NULL").fetchone()[0])
PY
