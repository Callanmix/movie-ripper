"""Move finished encodes into the library, and the originals into an archive.

Dry run by default. Nothing is deleted: originals are moved, not removed, and
`--revert` puts everything back.
"""
import os
import shutil

from . import db
from .util import human_bytes, mirror


def _move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        raise FileExistsError(dst)
    shutil.move(src, dst)


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def run(cfg, apply=False, revert=False, kind=None, limit=0):
    conn = db.connect(cfg)
    if revert:
        sql = "SELECT * FROM jobs WHERE swapped=1"
    else:
        sql = "SELECT * FROM jobs WHERE status='done' AND swapped=0"
    args = []
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    sql += " ORDER BY path"
    rows = conn.execute(sql, args).fetchall()
    if limit:
        rows = rows[:limit]

    todo, problems = [], []
    for r in rows:
        src, out = r["path"], r["out_path"]
        orig = r["orig_path"] or mirror(cfg, src, cfg["paths"]["originals_root"])
        if revert:
            if _size(src) != r["out_size"]:
                problems.append((src, "the library copy is not the encoded file any more"))
            elif _size(orig) != r["size_bytes"]:
                problems.append((src, "the archived original is missing or changed"))
            elif os.path.exists(out):
                problems.append((src, "an encoded copy already exists in the output folder"))
            else:
                todo.append((r, src, orig, out))
        else:
            if _size(src) != r["size_bytes"]:
                problems.append((src, "the original changed since it was encoded"))
            elif _size(out) != r["out_size"]:
                problems.append((src, "the encoded file is missing or changed"))
            elif os.path.exists(orig):
                problems.append((src, "the archive already has a file with that name"))
            else:
                todo.append((r, src, orig, out))

    before = sum(t[0]["size_bytes"] for t in todo)
    after = sum(t[0]["out_size"] for t in todo)
    verb = "revert" if revert else "swap"
    print(f"{len(todo)} file(s) ready to {verb}, {len(problems)} skipped.")
    if not revert:
        print(f"Library size for these files: {human_bytes(before)} -> {human_bytes(after)}"
              f" (saves {human_bytes(before - after)} once the archive is removed).")
    for path, why in problems[:15]:
        print(f"  skipped {os.path.basename(path)}: {why}")
    if not apply:
        print("\nDry run only. Add --apply to do it.")
        return 0

    done = 0
    for r, src, orig, out in todo:
        try:
            if revert:
                _move(src, out)
                try:
                    _move(orig, src)
                except Exception:
                    _move(out, src)  # put the encoded file back
                    raise
                db.update(conn, r["id"], swapped=0)
            else:
                _move(src, orig)
                try:
                    _move(out, src)
                except Exception:
                    _move(orig, src)  # put the original back
                    raise
                db.update(conn, r["id"], swapped=1, orig_path=orig)
            done += 1
        except Exception as exc:
            print(f"  failed on {src}: {exc}")
    print(f"{done} file(s) {'reverted' if revert else 'swapped'}.")
    if done and not revert:
        print("Now run a library scan in Jellyfin. Originals are archived under "
              f"{cfg['paths']['originals_root']}; delete them when you are happy.")
    return 0
