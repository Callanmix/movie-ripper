"""Walk the source folders and queue every video file that needs encoding."""
import json
import os
import sys

from . import db, probe


def _skip_reason(cfg, info):
    sk = cfg["skip"]
    if info["vcodec"] in sk["codecs"]:
        limit = sk["below_kbps_hd"] if info["height"] >= 720 else sk["below_kbps_sd"]
        if info["kbps"] < limit:
            return f"already {info['vcodec']} at {info['kbps'] / 1000:.1f} Mbps"
    return None


def run(cfg, rescan=False):
    conn = db.connect(cfg)
    exts = tuple(e.lower() for e in cfg["video_extensions"])
    skip_roots = [os.path.abspath(cfg["paths"]["output_root"]),
                  os.path.abspath(cfg["paths"]["originals_root"])]
    seen = added = changed = skipped = failed = 0
    for root in cfg["paths"]["sources"]:
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            if any(os.path.abspath(dirpath).startswith(s) for s in skip_roots):
                dirs[:] = []
                continue
            for name in sorted(files):
                if not name.lower().endswith(exts):
                    continue
                path = os.path.join(dirpath, name)
                st = os.stat(path)
                seen += 1
                row = conn.execute("SELECT * FROM jobs WHERE path=?", (path,)).fetchone()
                if row and row["swapped"]:
                    continue
                if row and not rescan and row["size_bytes"] == st.st_size \
                        and abs((row["mtime"] or 0) - st.st_mtime) < 1:
                    continue
                if row and row["status"] in ("done", "no_gain") \
                        and row["size_bytes"] == st.st_size:
                    continue
                try:
                    info = probe.summarize(path, st.st_size)
                except Exception as exc:  # unreadable file: record it, keep going
                    failed += 1
                    print(f"  cannot read {path}: {exc}", file=sys.stderr)
                    continue
                kind = "extra" if probe.is_extra(path, cfg) else "feature"
                cls = "bluray" if info["height"] >= 720 else "dvd"
                priority = 2 if kind == "extra" else (0 if cls == "bluray" else 1)
                reason = _skip_reason(cfg, info)
                status = "skipped" if reason else "queued"
                fields = dict(kind=kind, cls=cls, priority=priority, status=status,
                              size_bytes=st.st_size, mtime=st.st_mtime,
                              duration=info["duration"], info=json.dumps(info),
                              error=reason, progress=0)
                if row:
                    db.update(conn, row["id"], **fields)
                    changed += 1
                else:
                    cols = ", ".join(["path", *fields])
                    marks = ", ".join("?" * (len(fields) + 1))
                    conn.execute(f"INSERT INTO jobs({cols}) VALUES({marks})",
                                 (path, *fields.values()))
                    added += 1
                skipped += status == "skipped"
                if (added + changed) % 50 == 0:
                    print(f"  scanned {seen} files, {added} new...", flush=True)
    print(f"Scan finished: {seen} files seen, {added} new, {changed} updated, "
          f"{skipped} skipped as already efficient, {failed} unreadable.")
    return 0
