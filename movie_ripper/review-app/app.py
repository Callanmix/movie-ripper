#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, abort, redirect, render_template, request, send_file, url_for

APP_DIR = Path(__file__).resolve().parent
V2_DIR = APP_DIR.parent
LOG_DIR = V2_DIR / "next" / "logs"
PENDING_REVIEW_BASE = V2_DIR / "output" / "pending_review"
LOG_FILE = LOG_DIR / "ripper-1" / "rip.log"
STATUS_FILE = LOG_DIR / "ripper-1" / "status.json"
RUNS_FILE = LOG_DIR / "runs.ndjson"
RUNS_DIR = LOG_DIR / "runs"
MOVIES_BASE = Path("/mnt/jellyfin/Media/Movies")
SHOWS_BASE = Path("/mnt/jellyfin/Media/Shows")
HISTORY_DIR = LOG_DIR / "ripper-1" / "rip-history"
CSV_FILE = LOG_DIR / "ripper-1" / "rip-log.csv"
AUDIT_LOG_PATH = LOG_DIR / "review-audit.jsonl"

sys.path.insert(0, str(V2_DIR / "runtime" / "lib"))
from finalize import finalize_manifest  # type: ignore

app = Flask(__name__)

MAX_FINAL_NAME_LEN = 120
_ALLOWED_SUBFOLDERS = {"Extras", "Trailers", ""}  # "" means the movie root folder


def _size_bytes(row: dict) -> int:
    raw = row.get("size_bytes")
    if isinstance(raw, int):
        return raw
    txt = str(row.get("size", "")).replace(",", "")
    digits = "".join(c for c in txt if c.isdigit())
    return int(digits) if digits else 0


def _status_sort_key(status: str) -> tuple[int, str]:
    order = {
        "pending_review": 0,
        "in_progress": 1,
        "finalized": 2,
        "partial": 3,
        "unknown": 4,
    }
    value = (status or "unknown").strip().lower()
    return order.get(value, 99), value


def collect_history_records() -> list[dict]:
    records: list[dict] = []

    if HISTORY_DIR.exists():
        for p in sorted(HISTORY_DIR.glob("*.json"), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            titles = data.get("titles", [])
            main_title = next(
                (t for t in titles if str(t.get("suggested", "")).lower() == "main_feature"),
                None,
            )
            extras = [t for t in titles if str(t.get("suggested", "")).lower() in {"extra", "extras"}]
            trailers = [t for t in titles if str(t.get("suggested", "")).lower() == "trailer"]
            movie_title = str(
                data.get("movie_title")
                or (main_title or {}).get("final_name")
                or data.get("disc_label")
                or p.stem
            )

            records.append(
                {
                    "disc_id": str(data.get("disc_id", p.stem)),
                    "disc_label": str(data.get("disc_label", p.stem)),
                    "movie_title": movie_title,
                    "status": "finalized",
                    "ripped_at": str(data.get("ripped_at", "")),
                    "pending_review": 0,
                    "main_duration": str(main_title.get("duration", "?")) if main_title else "?",
                    "main_size_mb": _size_bytes(main_title or {}) // 1024 // 1024,
                    "extras_count": len(extras),
                    "extras_size_mb": sum(_size_bytes(t) for t in extras) // 1024 // 1024,
                    "trailer_count": len(trailers),
                    "titles_total": len(titles),
                    "source": "history",
                }
            )

    for mp in manifest_paths():
        try:
            data = load_manifest(mp)
        except Exception:
            continue

        titles = data.get("titles", [])
        main_title = next(
            (t for t in titles if str(t.get("suggested", "")).lower() == "main_feature"),
            None,
        )
        extras = [t for t in titles if str(t.get("suggested", "")).lower() in {"extra", "extras"}]
        trailers = [t for t in titles if str(t.get("suggested", "")).lower() == "trailer"]
        pending_count = pending_review_count(data)
        approved_count = sum(1 for t in titles if str(t.get("review_status", "")).lower() == "approved")
        status = "pending_review" if pending_count else "partial"

        records.append(
            {
                "disc_id": str(data.get("disc_id", mp.parent.name)),
                "disc_label": str(data.get("disc_label", mp.parent.name)),
                "movie_title": str(data.get("movie_title") or (main_title or {}).get("final_name") or data.get("disc_label") or mp.parent.name),
                "status": status,
                "ripped_at": str(data.get("ripped_at") or data.get("generated_at") or ""),
                "pending_review": pending_count,
                "approved_count": approved_count,
                "main_duration": str(main_title.get("duration", "?")) if main_title else "?",
                "main_size_mb": _size_bytes(main_title or {}) // 1024 // 1024,
                "extras_count": len(extras),
                "extras_size_mb": sum(_size_bytes(t) for t in extras) // 1024 // 1024,
                "trailer_count": len(trailers),
                "titles_total": len(titles),
                "source": "pending_review",
            }
        )

    records.sort(
        key=lambda r: (
            _status_sort_key(str(r.get("status", ""))),
            str(r.get("ripped_at", "")),
            str(r.get("disc_label", "")),
        ),
        reverse=True,
    )
    return records


def safe_relative_parts(value: str) -> list[str] | None:
    candidate = Path(value or "")
    parts = [part for part in candidate.parts if part not in {"", "."}]
    if not parts:
        return []
    if any(part in {".."} or "/" in part or "\\" in part for part in parts):
        return None
    if any(part.startswith(".") for part in parts):
        return None
    return parts


def _movie_root(folder_name: str) -> Path | None:
    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        return None
    return movie_dir


def _show_root(show_name: str) -> Path | None:
    show_dir = _safe_show_path(show_name)
    if show_dir is None:
        return None
    return show_dir


def _safe_movie_entry(folder_name: str, relative_path: str) -> Path | None:
    movie_dir = _movie_root(folder_name)
    if movie_dir is None:
        return None
    parts = safe_relative_parts(relative_path)
    if parts is None:
        return None
    candidate = (movie_dir.joinpath(*parts)).resolve()
    try:
        candidate.relative_to(movie_dir.resolve())
    except ValueError:
        return None
    return candidate


def _safe_show_entry(show_name: str, relative_path: str) -> Path | None:
    show_dir = _show_root(show_name)
    if show_dir is None:
        return None
    parts = safe_relative_parts(relative_path)
    if parts is None:
        return None
    candidate = (show_dir.joinpath(*parts)).resolve()
    try:
        candidate.relative_to(show_dir.resolve())
    except ValueError:
        return None
    return candidate


def _list_movie_tree(movie_dir: Path) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(movie_dir.rglob("*"), key=lambda p: (len(p.relative_to(movie_dir).parts), str(p.relative_to(movie_dir)).lower())):
        if path.name.startswith("."):
            continue
        rel_path = path.relative_to(movie_dir)
        parent = "" if rel_path.parent == Path(".") else rel_path.parent.as_posix()
        rows.append(
            {
                "path": rel_path.as_posix(),
                "name": path.name,
                "parent": parent,
                "kind": "folder" if path.is_dir() else "file",
                "size_mb": path.stat().st_size // 1024 // 1024 if path.is_file() else "",
            }
        )
    return rows


@app.route("/")
def index_redirect():
    return redirect(url_for("dashboard"))


@app.route("/healthz")
def healthz() -> tuple[str, int]:
    return "ok", 200


def manifest_paths() -> list[Path]:
    if not PENDING_REVIEW_BASE.exists():
        return []
    return sorted(PENDING_REVIEW_BASE.glob("*/manifest.json"))


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def find_manifest_by_disc_id(disc_id: str) -> Path | None:
    # Prefer folder prefix match first.
    for folder in PENDING_REVIEW_BASE.glob(f"{disc_id}_*"):
        p = folder / "manifest.json"
        if p.exists():
            return p

    for p in manifest_paths():
        try:
            if str(load_manifest(p).get("disc_id", "")) == disc_id:
                return p
        except Exception:
            continue
    return None


def title_by_index(data: dict, idx: int) -> dict | None:
    for row in data.get("titles", []):
        if int(row.get("index") or -1) == idx:
            return row
    return None


def pending_review_count(data: dict) -> int:
    return sum(
        1
        for t in data.get("titles", [])
        if str(t.get("suggested", "")).lower() == "review"
        and str(t.get("review_status", "")).lower() != "approved"
    )


def sanitize_final_name(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""

    # Strip control characters that can cause filesystem/logging issues.
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    text = " ".join(text.split())
    if len(text) > MAX_FINAL_NAME_LEN:
        text = text[:MAX_FINAL_NAME_LEN].rstrip()
    return text


def append_audit_entry(payload: dict) -> None:
    audit_log = app.config.get("AUDIT_LOG_PATH", AUDIT_LOG_PATH)
    audit_log.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **payload,
    }
    with audit_log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


@app.route("/review")
def queue() -> str:
    rows = []
    for mp in manifest_paths():
        try:
            data = load_manifest(mp)
        except Exception:
            continue
        rows.append(
            {
                "disc_id": str(data.get("disc_id", "unknown")),
                "disc_label": str(data.get("disc_label", "unknown")),
                "path": str(mp.parent),
                "pending_review": pending_review_count(data),
                "titles": len(data.get("titles", [])),
            }
        )
    return render_template(
        "queue.html",
        items=rows,
        notice=(request.args.get("notice") or "").strip(),
        error=(request.args.get("error") or "").strip(),
    )


@app.route("/review/<disc_id>")
def review_disc(disc_id: str) -> str:
    mp = find_manifest_by_disc_id(disc_id)
    if mp is None:
        abort(404)

    data = load_manifest(mp)
    titles = sorted(data.get("titles", []), key=lambda t: int(t.get("index") or 0))
    return render_template(
        "disc.html",
        disc_id=str(data.get("disc_id", disc_id)),
        disc_label=str(data.get("disc_label", "unknown")),
        manifest_path=str(mp),
        titles=titles,
        pending_review=pending_review_count(data),
        notice=(request.args.get("notice") or "").strip(),
        error=(request.args.get("error") or "").strip(),
    )


@app.route("/review/<disc_id>/<int:title_index>/video")
def stream_title_video(disc_id: str, title_index: int):
    mp = find_manifest_by_disc_id(disc_id)
    if mp is None:
        abort(404)

    data = load_manifest(mp)
    row = title_by_index(data, title_index)
    if row is None:
        abort(404)

    src = mp.parent / str(row.get("output_filename", ""))
    if not src.exists():
        abort(404)

    return send_file(src, conditional=True, mimetype="video/x-matroska")


@app.route("/review/<disc_id>/<int:title_index>/download")
def download_title_video(disc_id: str, title_index: int):
    mp = find_manifest_by_disc_id(disc_id)
    if mp is None:
        abort(404)

    data = load_manifest(mp)
    row = title_by_index(data, title_index)
    if row is None:
        abort(404)

    src = mp.parent / str(row.get("output_filename", ""))
    if not src.exists():
        abort(404)

    return send_file(src, as_attachment=True)


@app.route("/review/<disc_id>/<int:title_index>/asset/<asset_name>")
def title_asset(disc_id: str, title_index: int, asset_name: str):
    mp = find_manifest_by_disc_id(disc_id)
    if mp is None:
        abort(404)

    data = load_manifest(mp)
    row = title_by_index(data, title_index)
    if row is None:
        abort(404)

    allowed = {"preview_clip", "contact_sheet"}
    if asset_name not in allowed:
        abort(404)

    rel = row.get(asset_name)
    if not rel:
        abort(404)

    src = mp.parent / str(rel)
    if not src.exists():
        abort(404)

    return send_file(src, conditional=True)


@app.route("/review/<disc_id>/<int:title_index>", methods=["POST"])
def classify_title(disc_id: str, title_index: int):
    mp = find_manifest_by_disc_id(disc_id)
    if mp is None:
        abort(404)

    data = load_manifest(mp)
    row = title_by_index(data, title_index)
    if row is None:
        abort(404)

    action = (request.form.get("action") or "").strip().lower()
    final_name = sanitize_final_name(request.form.get("final_name") or "")

    if action in {"main_feature", "trailer", "extra"}:
        row["suggested"] = action
        row["confidence"] = "manual"
        row["review_status"] = "approved"
    elif action == "skip":
        row["review_status"] = "pending"
    else:
        abort(400)

    if final_name:
        row["final_name"] = final_name

    try:
        mp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        app.logger.exception("failed writing manifest for %s", disc_id)
        append_audit_entry(
            {
                "disc_id": disc_id,
                "title_index": title_index,
                "action": action,
                "final_name": final_name,
                "status": "error",
                "message": f"Could not save review changes: {exc}",
            }
        )
        return redirect(
            url_for(
                "queue",
                error=f"Could not save your review changes: {exc}",
            )
        )

    append_audit_entry(
        {
            "disc_id": disc_id,
            "title_index": title_index,
            "action": action,
            "final_name": final_name,
            "status": "saved",
            "message": "Review update saved.",
        }
    )

    # If no pending review remains, finalize immediately.
    if pending_review_count(data) == 0:
        try:
            result = finalize_manifest(mp, mp.parent, MOVIES_BASE, HISTORY_DIR, CSV_FILE)
            app.logger.info("finalize result for %s: %s", disc_id, result)
            append_audit_entry(
                {
                    "disc_id": disc_id,
                    "title_index": title_index,
                    "action": action,
                    "final_name": final_name,
                    "status": result.get("status", "unknown"),
                    "message": result.get("message") or "Review finalized.",
                }
            )
        except Exception as exc:
            app.logger.exception("finalize failed for %s", disc_id)
            append_audit_entry(
                {
                    "disc_id": disc_id,
                    "title_index": title_index,
                    "action": action,
                    "final_name": final_name,
                    "status": "finalization_error",
                    "message": f"Saved review but finalization failed: {exc}",
                }
            )
            return redirect(
                url_for(
                    "queue",
                    error=(
                        "Saved your classification, but finalization failed. "
                        f"Details: {exc}"
                    ),
                )
            )

        if result.get("status") == "pending":
            return redirect(
                url_for(
                    "queue",
                    notice=result.get("message", "Review updates saved."),
                )
            )

        return redirect(
            url_for(
                "queue",
                notice=(
                    "Review update saved and finalized successfully."
                    if result.get("status") == "finalized"
                    else "Review update saved."
                ),
            )
        )

    return redirect(
        url_for(
            "queue",
            notice="Review update saved. More review titles remain for this disc.",
        )
    )


    return redirect(
        url_for(
            "queue",
            notice="Review update saved. More review titles remain for this disc.",
        )
    )


# ---------------------------------------------------------------------------
# Dashboard / structured run history
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _read_ndjson(path: Path, limit: int = 500) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines[-limit:]:
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
        except json.JSONDecodeError:
            continue
    return rows


def _iso_epoch(value) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        if isinstance(value, (int, float)):
            return float(value)
        raw = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError):
        return None


def _duration_text(seconds) -> str:
    try:
        seconds = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return "-"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def _worker_dirs() -> list[Path]:
    if not LOG_DIR.exists():
        return []
    result = []
    for p in sorted(LOG_DIR.iterdir()):
        if not p.is_dir() or p.name in {"runs", "rip-history"}:
            continue
        if (p / "status.json").exists() or (p / "worker-state.txt").exists() or (p / "rip-cycle.log").exists():
            result.append(p)
    return result


def collect_worker_status() -> list[dict]:
    rows = []
    for worker_dir in _worker_dirs():
        status = _read_json(worker_dir / "status.json")
        state = str(status.get("status") or "idle").lower()
        updated = status.get("last_updated") or status.get("updated_at")
        age = None
        epoch = _iso_epoch(updated)
        if epoch is not None:
            age = max(0, int(time.time() - epoch))
        stale = bool(age is not None and age > 600 and state not in {"idle", "complete"})
        active_run_id = str(status.get("run_id") or "")
        current_run = worker_dir / "current-run"
        if not active_run_id and (current_run.is_symlink() or current_run.exists()):
            try:
                candidate = current_run.resolve().name[:15]
                if len(candidate) == 15 and candidate[:8].isdigit() and candidate[9:].isdigit():
                    active_run_id = candidate
            except OSError:
                pass
        worker_runs = _read_ndjson(worker_dir / "runs.ndjson", limit=50)
        matching_run = next((r for r in reversed(worker_runs) if r.get("run_id") == active_run_id), None)
        latest_run = worker_runs[-1] if worker_runs else {}
        rows.append({
            "worker_id": worker_dir.name,
            "device": status.get("device") or status.get("device_path") or (matching_run or latest_run).get("device") or "-",
            "state": "stalled" if stale else state,
            "phase": status.get("phase") or state,
            "title": status.get("title") or status.get("disc_label") or "",
            "message": status.get("message") or "",
            "progress": int(status.get("progress") or 0),
            "total_files": int(status.get("total_files") or 0),
            "ripped_files": int(status.get("ripped_files") or 0),
            "last_updated": updated or "",
            "last_updated_epoch": epoch,
            "age_seconds": age,
            "stale": stale,
            "run_id": active_run_id,
        })
    return rows


def collect_run_records(limit: int = 200) -> list[dict]:
    records = _read_ndjson(RUNS_FILE, limit=limit)
    # Older installs may have per-worker runs.ndjson instead of a root file.
    if not records:
        for worker_dir in _worker_dirs():
            records.extend(_read_ndjson(worker_dir / "runs.ndjson", limit=limit))
    normalized = []
    for row in records:
        run_id = str(row.get("run_id") or "")
        run_dir = str(row.get("run_dir") or "")
        start = row.get("start_epoch") or row.get("started_epoch") or row.get("started_at")
        end = row.get("end_epoch") or row.get("ended_epoch") or row.get("ended_at")
        duration = row.get("duration_seconds")
        if duration is None:
            duration = row.get("duration_s")
        if duration is None:
            a, b = _iso_epoch(start), _iso_epoch(end)
            if a is not None and b is not None:
                duration = b - a
        normalized.append({
            **row,
            "run_id": run_id,
            "worker": str(row.get("worker") or row.get("worker_id") or "-"),
            "disc_label": str(row.get("disc_label") or "-"),
            "device": str(row.get("device") or "-"),
            "outcome": str(row.get("outcome") or row.get("status") or "unknown"),
            "duration_text": _duration_text(duration),
            "start_epoch": _iso_epoch(start) or 0,
            "start_text": (datetime.fromtimestamp(_iso_epoch(start)).astimezone().strftime("%Y-%m-%d %H:%M:%S") if _iso_epoch(start) is not None else "-"),
            "end_epoch": _iso_epoch(end) if end is not None else None,
            "run_dir": run_dir,
        })
    normalized.sort(key=lambda r: (r.get("end_epoch") or r.get("start_epoch") or 0), reverse=True)
    return normalized[:limit]


def _find_run_dir(run_id: str) -> Path | None:
    if not run_id:
        return None
    candidates = []
    if RUNS_DIR.exists():
        candidates.extend(RUNS_DIR.glob(f"*{run_id}*"))
    for worker_dir in _worker_dirs():
        worker_runs = worker_dir / "runs"
        if worker_runs.exists():
            candidates.extend(worker_runs.glob(f"*{run_id}*"))
    for p in candidates:
        if p.is_dir():
            return p
    for row in collect_run_records(5000):
        if row.get("run_id") == run_id and row.get("run_dir"):
            p = Path(str(row["run_dir"]))
            if p.is_dir():
                return p
    return None


def _run_events(run_dir: Path) -> list[dict]:
    return _read_ndjson(run_dir / "run-events.ndjson", limit=2000)


@app.route("/dashboard")
def dashboard() -> str:
    workers = collect_worker_status()
    runs = collect_run_records(50)
    stats = {
        "workers": len(workers),
        "active_workers": sum(1 for w in workers if w["state"] not in {"idle", "complete"}),
        "completed": sum(1 for r in runs if r["outcome"] in {"complete", "completed", "success", "fully_ripped"}),
        "errors": sum(1 for r in runs if r["outcome"] in {"error", "failed", "failure"}),
        "review": sum(1 for r in runs if r["outcome"] in {"pending_review", "review"}),
    }
    return render_template("dashboard.html", workers=workers, runs=runs, stats=stats)


@app.route("/dashboard/data")
def dashboard_data() -> Response:
    return Response(json.dumps({"workers": collect_worker_status(), "runs": collect_run_records(50)}), mimetype="application/json")


@app.route("/runs")
def runs_list() -> str:
    return render_template("runs.html", runs=collect_run_records(500))


@app.route("/runs/<run_id>")
def run_detail(run_id: str) -> str:
    run_dir = _find_run_dir(run_id)
    if run_dir is None:
        abort(404)
    result = _read_json(run_dir / "result.json")
    summary = _read_json(run_dir / "rip-summary.json")
    events = _run_events(run_dir)
    logs = {}
    for name in ("rip.log", "inspect.log", "rip-once.stdout.log"):
        p = run_dir / name
        if p.exists():
            try:
                logs[name] = p.read_text(encoding="utf-8", errors="replace").splitlines()[-1000:]
            except OSError:
                logs[name] = []
    record = next((r for r in collect_run_records(5000) if r.get("run_id") == run_id), {})
    return render_template("run_detail.html", run=record, result=result, summary=summary, events=events, logs=logs, run_dir=str(run_dir))


@app.route("/runs/<run_id>/events")
def run_events(run_id: str) -> Response:
    run_dir = _find_run_dir(run_id)
    if run_dir is None:
        abort(404)
    return Response(json.dumps({"events": _run_events(run_dir)}), mimetype="application/json")


@app.route("/runs/<run_id>/log/<log_name>")
def run_log(run_id: str, log_name: str) -> Response:
    if log_name not in {"rip.log", "inspect.log", "rip-once.stdout.log"}:
        abort(404)
    run_dir = _find_run_dir(run_id)
    if run_dir is None:
        abort(404)
    p = run_dir / log_name
    if not p.exists():
        abort(404)
    return Response(p.read_text(encoding="utf-8", errors="replace"), mimetype="text/plain")


# ---------------------------------------------------------------------------
# Status & live log routes
# ---------------------------------------------------------------------------

@app.route("/status")
def current_status() -> Response:
    """Return the current ripper status.json as JSON."""
    if not STATUS_FILE.exists():
        return Response(json.dumps({"status": "idle", "title": "", "progress": 0}),
                        mimetype="application/json")
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {"status": "unknown", "title": "", "progress": 0}
    last_updated = str(data.get("last_updated", "") or "")
    if last_updated:
        try:
            updated_at = datetime.fromisoformat(last_updated.replace("Z", "+00:00"))
            age_seconds = (datetime.now(updated_at.tzinfo or timezone.utc) - updated_at).total_seconds()
            if age_seconds > 1800 and str(data.get("status", "")).lower() not in {"idle", "complete"}:
                data["status"] = "idle"
                data["title"] = ""
                data["progress"] = 0
                data["stale"] = True
        except ValueError:
            pass
    return Response(json.dumps(data), mimetype="application/json")


@app.route("/logs")
def log_view() -> str:
    """Render the last N lines of rip.log with auto-refresh."""
    lines: list[str] = []
    if LOG_FILE.exists():
        try:
            text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()[-500:]
        except Exception:
            lines = ["(could not read log file)"]
    return render_template("logs.html", lines=lines)


@app.route("/logs/data")
def log_data() -> Response:
    """Return the last 500 log lines as plain text (for AJAX polling)."""
    lines: list[str] = []
    if LOG_FILE.exists():
        try:
            text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()[-500:]
        except Exception:
            lines = ["(could not read log file)"]
    return Response("\n".join(lines), mimetype="text/plain")


@app.route("/logs/stream")
def log_stream() -> Response:
    """Server-Sent Events tail of rip.log."""

    def generate():
        offset = 0
        if LOG_FILE.exists():
            with LOG_FILE.open("rb") as fh:
                fh.seek(0, 2)
                offset = fh.tell()
                # Emit the last 200 lines as seed data
                fh.seek(max(0, offset - 50_000))
                seed = fh.read().decode("utf-8", errors="replace").splitlines()[-200:]
            for line in seed:
                yield f"data: {line}\n\n"

        while True:
            time.sleep(1)
            if not LOG_FILE.exists():
                continue
            try:
                size = LOG_FILE.stat().st_size
                if size < offset:
                    offset = 0
                if size > offset:
                    with LOG_FILE.open("rb") as fh:
                        fh.seek(offset)
                        chunk = fh.read().decode("utf-8", errors="replace")
                    offset = size
                    for line in chunk.splitlines():
                        yield f"data: {line}\n\n"
            except Exception:
                pass

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Rip history route
# ---------------------------------------------------------------------------

@app.route("/history")
def rip_history() -> str:
    """Show rip history including pending review discs."""
    return render_template("history.html", records=collect_history_records())


@app.route("/history/data")
def rip_history_data() -> Response:
    return Response(json.dumps({"records": collect_history_records()}), mimetype="application/json")


# ---------------------------------------------------------------------------
# File manager routes
# ---------------------------------------------------------------------------

def _safe_movie_path(folder_name: str) -> Path | None:
    """Resolve a movie folder name to an absolute path inside MOVIES_BASE."""
    if not folder_name or "/" in folder_name or "\\" in folder_name or folder_name.startswith("."):
        return None
    candidate = (MOVIES_BASE / folder_name).resolve()
    try:
        candidate.relative_to(MOVIES_BASE.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_dir() else None


def _safe_show_path(show_name: str) -> Path | None:
    if not show_name or "/" in show_name or "\\" in show_name or show_name.startswith("."):
        return None
    candidate = (SHOWS_BASE / show_name).resolve()
    try:
        candidate.relative_to(SHOWS_BASE.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_dir() else None


def _safe_file_path(folder_name: str, subfolder: str, filename: str) -> Path | None:
    """Resolve a specific file inside a movie folder's allowed subfolders."""
    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        return None
    if subfolder not in _ALLOWED_SUBFOLDERS:
        return None
    if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
        return None
    base = movie_dir / subfolder if subfolder else movie_dir
    candidate = (base / filename).resolve()
    try:
        candidate.relative_to(MOVIES_BASE.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _list_movie_files(movie_dir: Path) -> dict[str, list[dict]]:
    """List .mkv files grouped by section (main, Extras, Trailers)."""
    sections: dict[str, list[dict]] = {"main": [], "Extras": [], "Trailers": []}
    video_exts = {".mkv", ".mp4", ".avi", ".m4v"}

    for subfolder, key in [("", "main"), ("Extras", "Extras"), ("Trailers", "Trailers")]:
        target = movie_dir / subfolder if subfolder else movie_dir
        if not target.is_dir():
            continue
        for f in sorted(target.iterdir()):
            if f.is_file() and f.suffix.lower() in video_exts:
                sections[key].append({
                    "name": f.name,
                    "size_mb": f.stat().st_size // 1024 // 1024,
                    "subfolder": subfolder,
                })
    return sections


@app.route("/files")
def files_index() -> str:
    """List all movie folders in MOVIES_BASE."""
    movies: list[dict] = []
    if MOVIES_BASE.exists():
        for d in sorted(MOVIES_BASE.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                movies.append({"name": d.name})
    return render_template("files.html", movies=movies)


@app.route("/files/<folder_name>")
def files_detail(folder_name: str) -> str:
    """Show files inside a single movie folder."""
    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        abort(404)
    sections = _list_movie_files(movie_dir)
    return render_template(
        "file_detail.html",
        folder_name=folder_name,
        sections=sections,
        tree_rows=_list_movie_tree(movie_dir),
        allowed_targets=["main", "Extras", "Trailers"],
        notice=(request.args.get("notice") or "").strip(),
        error=(request.args.get("error") or "").strip(),
    )


@app.route("/files/data")
def files_index_data() -> Response:
    movies: list[dict] = []
    if MOVIES_BASE.exists():
        for d in sorted(MOVIES_BASE.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                file_count = sum(1 for p in d.rglob("*") if p.is_file() and not p.name.startswith("."))
                folder_count = sum(1 for p in d.rglob("*") if p.is_dir() and not p.name.startswith("."))
                movies.append({"name": d.name, "file_count": file_count, "folder_count": folder_count})
    return Response(json.dumps({"movies": movies}), mimetype="application/json")


@app.route("/files/<folder_name>/data")
def files_detail_data(folder_name: str) -> Response:
    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        abort(404)
    payload = {
        "folder_name": folder_name,
        "rows": _list_movie_tree(movie_dir),
    }
    return Response(json.dumps(payload), mimetype="application/json")


@app.route("/files/<folder_name>/rename-folder", methods=["POST"])
def folder_rename(folder_name: str):
    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        abort(404)

    new_name = (request.form.get("new_name") or "").strip()
    if not new_name or "/" in new_name or "\\" in new_name or new_name.startswith("."):
        return redirect(url_for("files_detail", folder_name=folder_name, error="Invalid movie folder name."))

    dest = movie_dir.parent / new_name
    try:
        dest.resolve().relative_to(MOVIES_BASE.resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("files_detail", folder_name=folder_name, error=f"A movie folder named '{new_name}' already exists."))

    try:
        movie_dir.rename(dest)
    except OSError as exc:
        return redirect(url_for("files_detail", folder_name=folder_name, error=str(exc)))

    return redirect(url_for("files_detail", folder_name=new_name, notice=f"Renamed movie folder to '{new_name}'."))


@app.route("/files/<folder_name>/rename-entry", methods=["POST"])
def entry_rename(folder_name: str):
    relative_path = (request.form.get("relative_path") or "").strip()
    new_name = (request.form.get("new_name") or "").strip()
    if not relative_path or not new_name or "/" in new_name or "\\" in new_name or new_name.startswith("."):
        return redirect(url_for("files_detail", folder_name=folder_name, error="Invalid rename request."))

    src = _safe_movie_entry(folder_name, relative_path)
    if src is None or not src.exists():
        abort(404)

    dest = src.parent / new_name
    try:
        dest.resolve().relative_to(_movie_root(folder_name).resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("files_detail", folder_name=folder_name, error=f"'{new_name}' already exists."))

    try:
        src.rename(dest)
    except OSError as exc:
        return redirect(url_for("files_detail", folder_name=folder_name, error=str(exc)))

    return redirect(url_for("files_detail", folder_name=folder_name, notice=f"Renamed '{src.name}' to '{new_name}'."))


@app.route("/files/<folder_name>/move-entry", methods=["POST"])
def entry_move(folder_name: str):
    relative_path = (request.form.get("relative_path") or "").strip()
    target_parent = (request.form.get("target_parent") or "").strip()

    src = _safe_movie_entry(folder_name, relative_path)
    movie_dir = _movie_root(folder_name)
    if src is None or movie_dir is None or not src.exists():
        abort(404)

    target_parts = safe_relative_parts(target_parent)
    if target_parts is None:
        return redirect(url_for("files_detail", folder_name=folder_name, error="Invalid destination folder."))

    dest_dir = movie_dir.joinpath(*target_parts) if target_parts else movie_dir
    try:
        dest_dir.resolve().relative_to(movie_dir.resolve())
    except ValueError:
        abort(400)

    if not dest_dir.exists() or not dest_dir.is_dir():
        return redirect(url_for("files_detail", folder_name=folder_name, error="Destination folder does not exist."))

    try:
        dest_dir.relative_to(src.resolve())
        return redirect(url_for("files_detail", folder_name=folder_name, error="Cannot move a folder inside itself."))
    except ValueError:
        pass

    dest = dest_dir / src.name
    if dest.exists():
        return redirect(url_for("files_detail", folder_name=folder_name, error=f"'{src.name}' already exists in the destination folder."))

    try:
        shutil.move(str(src), str(dest))
    except OSError as exc:
        return redirect(url_for("files_detail", folder_name=folder_name, error=str(exc)))

    target_label = target_parent or "movie root"
    return redirect(url_for("files_detail", folder_name=folder_name, notice=f"Moved '{src.name}' to '{target_label}'."))


@app.route("/files/<folder_name>/rename", methods=["POST"])
def file_rename(folder_name: str):
    """Rename a video file within its current subfolder."""
    subfolder = (request.form.get("subfolder") or "").strip()
    old_name = (request.form.get("old_name") or "").strip()
    new_name = (request.form.get("new_name") or "").strip()

    if not old_name or not new_name:
        return redirect(url_for("files_detail", folder_name=folder_name, error="Name cannot be empty."))

    # Keep original extension if user omitted it
    old_ext = Path(old_name).suffix
    if not Path(new_name).suffix:
        new_name = new_name + old_ext

    src = _safe_file_path(folder_name, subfolder, old_name)
    if src is None:
        abort(404)

    dest = src.parent / new_name
    if "/" in new_name or "\\" in new_name or new_name.startswith("."):
        return redirect(url_for("files_detail", folder_name=folder_name, error="Invalid new filename."))

    try:
        dest_resolved = dest.resolve()
        dest_resolved.relative_to(MOVIES_BASE.resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("files_detail", folder_name=folder_name,
                                error=f"A file named '{new_name}' already exists."))
    try:
        src.rename(dest)
    except OSError as exc:
        return redirect(url_for("files_detail", folder_name=folder_name, error=str(exc)))

    return redirect(url_for("files_detail", folder_name=folder_name,
                            notice=f"Renamed '{old_name}' → '{new_name}'."))


@app.route("/files/<folder_name>/move", methods=["POST"])
def file_move(folder_name: str):
    """Move a video file between Extras, Trailers, and the movie root."""
    subfolder = (request.form.get("subfolder") or "").strip()
    filename = (request.form.get("filename") or "").strip()
    target_subfolder = (request.form.get("target_subfolder") or "").strip()

    if target_subfolder not in _ALLOWED_SUBFOLDERS:
        abort(400)

    src = _safe_file_path(folder_name, subfolder, filename)
    if src is None:
        abort(404)

    movie_dir = _safe_movie_path(folder_name)
    if movie_dir is None:
        abort(404)

    dest_dir = movie_dir / target_subfolder if target_subfolder else movie_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    # Prevent escaping MOVIES_BASE
    try:
        dest.resolve().relative_to(MOVIES_BASE.resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("files_detail", folder_name=folder_name,
                                error=f"'{filename}' already exists in '{target_subfolder or 'main folder'}'."))
    try:
        src.rename(dest)
    except OSError as exc:
        return redirect(url_for("files_detail", folder_name=folder_name, error=str(exc)))

    target_label = target_subfolder if target_subfolder else "main folder"
    return redirect(url_for("files_detail", folder_name=folder_name,
                            notice=f"Moved '{filename}' to {target_label}."))


@app.route("/shows")
def shows_index() -> str:
    shows: list[dict] = []
    if SHOWS_BASE.exists():
        for d in sorted(SHOWS_BASE.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                shows.append({"name": d.name})
    return render_template("shows.html", shows=shows)


@app.route("/shows/data")
def shows_index_data() -> Response:
    shows: list[dict] = []
    if SHOWS_BASE.exists():
        for d in sorted(SHOWS_BASE.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                file_count = sum(1 for p in d.rglob("*") if p.is_file() and not p.name.startswith("."))
                folder_count = sum(1 for p in d.rglob("*") if p.is_dir() and not p.name.startswith("."))
                shows.append({"name": d.name, "file_count": file_count, "folder_count": folder_count})
    return Response(json.dumps({"shows": shows}), mimetype="application/json")


@app.route("/shows/<show_name>")
def shows_detail(show_name: str) -> str:
    show_dir = _safe_show_path(show_name)
    if show_dir is None:
        abort(404)
    return render_template(
        "show_detail.html",
        show_name=show_name,
        tree_rows=_list_movie_tree(show_dir),
        notice=(request.args.get("notice") or "").strip(),
        error=(request.args.get("error") or "").strip(),
    )


@app.route("/shows/<show_name>/data")
def shows_detail_data(show_name: str) -> Response:
    show_dir = _safe_show_path(show_name)
    if show_dir is None:
        abort(404)
    payload = {
        "show_name": show_name,
        "rows": _list_movie_tree(show_dir),
    }
    return Response(json.dumps(payload), mimetype="application/json")


@app.route("/shows/<show_name>/rename-folder", methods=["POST"])
def show_folder_rename(show_name: str):
    show_dir = _safe_show_path(show_name)
    if show_dir is None:
        abort(404)

    new_name = (request.form.get("new_name") or "").strip()
    if not new_name or "/" in new_name or "\\" in new_name or new_name.startswith("."):
        return redirect(url_for("shows_detail", show_name=show_name, error="Invalid show folder name."))

    dest = show_dir.parent / new_name
    try:
        dest.resolve().relative_to(SHOWS_BASE.resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("shows_detail", show_name=show_name, error=f"A show folder named '{new_name}' already exists."))

    try:
        show_dir.rename(dest)
    except OSError as exc:
        return redirect(url_for("shows_detail", show_name=show_name, error=str(exc)))

    return redirect(url_for("shows_detail", show_name=new_name, notice=f"Renamed show folder to '{new_name}'."))


@app.route("/shows/<show_name>/create-folder", methods=["POST"])
def show_create_folder(show_name: str):
    show_dir = _safe_show_path(show_name)
    if show_dir is None:
        abort(404)

    target_parent = (request.form.get("target_parent") or "").strip()
    new_folder_name = (request.form.get("new_folder_name") or "").strip()

    if not new_folder_name or "/" in new_folder_name or "\\" in new_folder_name or new_folder_name.startswith("."):
        return redirect(url_for("shows_detail", show_name=show_name, error="Invalid folder name."))

    parent_parts = safe_relative_parts(target_parent)
    if parent_parts is None:
        return redirect(url_for("shows_detail", show_name=show_name, error="Invalid parent folder."))

    parent_dir = show_dir.joinpath(*parent_parts) if parent_parts else show_dir
    if not parent_dir.exists() or not parent_dir.is_dir():
        return redirect(url_for("shows_detail", show_name=show_name, error="Parent folder does not exist."))

    new_dir = parent_dir / new_folder_name
    try:
        new_dir.resolve().relative_to(show_dir.resolve())
    except ValueError:
        abort(400)

    if new_dir.exists():
        return redirect(url_for("shows_detail", show_name=show_name, error=f"'{new_folder_name}' already exists."))

    try:
        new_dir.mkdir(parents=False, exist_ok=False)
    except OSError as exc:
        return redirect(url_for("shows_detail", show_name=show_name, error=str(exc)))

    target_label = target_parent or "show root"
    return redirect(url_for("shows_detail", show_name=show_name, notice=f"Created folder '{new_folder_name}' in '{target_label}'."))


@app.route("/shows/<show_name>/rename-entry", methods=["POST"])
def show_entry_rename(show_name: str):
    relative_path = (request.form.get("relative_path") or "").strip()
    new_name = (request.form.get("new_name") or "").strip()
    if not relative_path or not new_name or "/" in new_name or "\\" in new_name or new_name.startswith("."):
        return redirect(url_for("shows_detail", show_name=show_name, error="Invalid rename request."))

    src = _safe_show_entry(show_name, relative_path)
    if src is None or not src.exists():
        abort(404)

    root = _show_root(show_name)
    if root is None:
        abort(404)

    dest = src.parent / new_name
    try:
        dest.resolve().relative_to(root.resolve())
    except ValueError:
        abort(400)

    if dest.exists():
        return redirect(url_for("shows_detail", show_name=show_name, error=f"'{new_name}' already exists."))

    try:
        src.rename(dest)
    except OSError as exc:
        return redirect(url_for("shows_detail", show_name=show_name, error=str(exc)))

    return redirect(url_for("shows_detail", show_name=show_name, notice=f"Renamed '{src.name}' to '{new_name}'."))


@app.route("/shows/<show_name>/move-entry", methods=["POST"])
def show_entry_move(show_name: str):
    relative_path = (request.form.get("relative_path") or "").strip()
    target_parent = (request.form.get("target_parent") or "").strip()

    src = _safe_show_entry(show_name, relative_path)
    show_dir = _show_root(show_name)
    if src is None or show_dir is None or not src.exists():
        abort(404)

    target_parts = safe_relative_parts(target_parent)
    if target_parts is None:
        return redirect(url_for("shows_detail", show_name=show_name, error="Invalid destination folder."))

    dest_dir = show_dir.joinpath(*target_parts) if target_parts else show_dir
    try:
        dest_dir.resolve().relative_to(show_dir.resolve())
    except ValueError:
        abort(400)

    if not dest_dir.exists() or not dest_dir.is_dir():
        return redirect(url_for("shows_detail", show_name=show_name, error="Destination folder does not exist."))

    try:
        dest_dir.relative_to(src.resolve())
        return redirect(url_for("shows_detail", show_name=show_name, error="Cannot move a folder inside itself."))
    except ValueError:
        pass

    dest = dest_dir / src.name
    if dest.exists():
        return redirect(url_for("shows_detail", show_name=show_name, error=f"'{src.name}' already exists in the destination folder."))

    try:
        shutil.move(str(src), str(dest))
    except OSError as exc:
        return redirect(url_for("shows_detail", show_name=show_name, error=str(exc)))

    target_label = target_parent or "show root"
    return redirect(url_for("shows_detail", show_name=show_name, notice=f"Moved '{src.name}' to '{target_label}'."))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5005)