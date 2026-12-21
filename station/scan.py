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


def classify(entries, cfg):
    """Decide feature vs extra for [{path, info, extra_named}].

    Folder/suffix naming alone queued 2-minute fragments as features
    (923 DVD "features" for ~650 movies). Duration fixes that, with
    the sibling rule guarding the other direction: a lone short film
    keeps the feature profile, while a short file sitting next to a
    much longer feature in the same folder is an extra whatever its
    name says. Alternate cuts survive - both are feature-length.
    """
    cl = cfg.get("classification", {})
    extra_below = cl.get("extra_below_seconds", 600)
    short_below = cl.get("short_below_seconds", 1200)
    ratio = cl.get("sibling_ratio", 0.5)
    longest = {}
    for e in entries:
        if e["extra_named"] or not e["info"]:
            continue
        folder = os.path.dirname(e["path"])
        longest[folder] = max(longest.get(folder, 0), e["info"]["duration"])
    for e in entries:
        if e["extra_named"] or not e["info"]:
            e["kind"] = "extra"
            continue
        dur = e["info"]["duration"]
        sib = longest.get(os.path.dirname(e["path"]), 0)
        if dur < extra_below:
            e["kind"] = "extra"
        elif sib > dur and dur < ratio * sib and dur < 3600 \
                and (dur < short_below or sib >= 3600):
            e["kind"] = "extra"
        else:
            e["kind"] = "feature"
    return entries


def _stale_info(info):
    """Probe data from before audio title/default/bitrate were kept."""
    audio = (info or {}).get("audio") or []
    return bool(audio) and "title" not in audio[0]


def run(cfg, rescan=False):
    conn = db.connect(cfg)
    exts = tuple(e.lower() for e in cfg["video_extensions"])
    skip_roots = [os.path.abspath(cfg["paths"]["output_root"]),
                  os.path.abspath(cfg["paths"]["originals_root"])]
    entries, seen, failed = [], 0, 0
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
                row = conn.execute("SELECT * FROM jobs WHERE path=?",
                                   (path,)).fetchone()
                info, locked = None, False
                if row and row["info"]:
                    try:
                        info = json.loads(row["info"])
                    except ValueError:
                        info = None
                if row and (row["swapped"] or row["status"] == "running"):
                    locked = True
                elif row and row["status"] in ("done", "no_gain") \
                        and row["size_bytes"] == st.st_size:
                    locked = True
                unchanged = (row and not rescan and info
                             and not _stale_info(info)
                             and row["size_bytes"] == st.st_size
                             and abs((row["mtime"] or 0) - st.st_mtime) < 1)
                if not locked and not unchanged:
                    try:
                        info = probe.summarize(path, st.st_size)
                    except Exception as exc:  # unreadable: record, keep going
                        failed += 1
                        print(f"  cannot read {path}: {exc}", file=sys.stderr)
                        continue
                entries.append({"path": path, "st": st, "row": row,
                                "info": info, "locked": locked,
                                "unchanged": bool(unchanged),
                                "extra_named": probe.is_extra(path, cfg)})
    classify(entries, cfg)
    added = changed = skipped = reclassified = 0
    counts = {}
    for e in entries:
        if not e["info"]:
            continue
        kind = e["kind"]
        cls = "bluray" if e["info"]["height"] >= 720 else "dvd"
        counts[f"{kind}/{cls}"] = counts.get(f"{kind}/{cls}", 0) + 1
        if e["locked"]:
            continue
        row = e["row"]
        if row and row["kind"] != kind:
            reclassified += 1
            if reclassified <= 20:
                print(f"  reclassify {row['kind']}->{kind}: {e['path']}",
                      flush=True)
        priority = 2 if kind == "extra" else (0 if cls == "bluray" else 1)
        reason = _skip_reason(cfg, e["info"])
        status = "skipped" if reason else "queued"
        # A failed file keeps its status on a plain rescan; only its
        # classification and probe data refresh.
        if row and row["status"] == "failed" and not rescan:
            status = "failed"
            reason = row["error"]
            fields_error = reason
        else:
            fields_error = reason
        if row and e["unchanged"] and row["kind"] == kind \
                and row["cls"] == cls and row["status"] == status:
            continue  # nothing moved; leave the row alone
        fields = dict(kind=kind, cls=cls, priority=priority, status=status,
                      size_bytes=e["st"].st_size, mtime=e["st"].st_mtime,
                      duration=e["info"]["duration"],
                      info=json.dumps(e["info"]), error=fields_error,
                      progress=0)
        if row:
            db.update(conn, row["id"], **fields)
            changed += 1
        else:
            cols = ", ".join(["path", *fields])
            marks = ", ".join("?" * (len(fields) + 1))
            conn.execute(f"INSERT INTO jobs({cols}) VALUES({marks})",
                         (e["path"], *fields.values()))
            added += 1
        skipped += status == "skipped"
    print(f"Scan finished: {seen} files seen, {added} new, {changed} updated, "
          f"{skipped} skipped as already efficient, {failed} unreadable, "
          f"{reclassified} reclassified.")
    print("Queue composition: " + ", ".join(
        f"{k}={v}" for k, v in sorted(counts.items())))
    return 0
