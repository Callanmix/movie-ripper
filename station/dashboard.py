"""Progress dashboard: a small Flask app that reads the queue database.

/api/status is aggregate SQL only (no fetching 8,616 queue rows to
sum them in Python) and cached for a few seconds; pages gzip.
Control actions: pause / resume (nightly window) / start_now
(override the window for 12h) / retry_failed.
"""
import gzip
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request

from flask import Flask, jsonify, redirect, request

from . import db
from .util import in_window, window_hours

GROUPS = [
    ("Blu-ray features", lambda r: r["kind"] == "feature" and r["cls"] == "bluray"),
    ("DVD features", lambda r: r["kind"] == "feature" and r["cls"] == "dvd"),
    ("Extras and trailers", lambda r: r["kind"] == "extra"),
]


def _title(cfg, path):
    rel = os.path.relpath(path, cfg["paths"]["media_root"])
    parts = rel.split(os.sep)
    if len(parts) >= 3:  # Movies/<Movie folder>/<file>
        return f"{parts[-2] if len(parts) == 3 else parts[1]} / {parts[-1]}"
    return parts[-1]


def _free_bytes(path):
    while path and not os.path.exists(path):
        path = os.path.dirname(path)
    try:
        return shutil.disk_usage(path or "/").free
    except OSError:
        return None


def build_status(cfg, external_host=None):
    conn = db.connect(cfg)
    now = time.time()
    meta = db.get_meta(conn)
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM jobs GROUP BY status")}

    # --- measured speeds/ratios from finished jobs, aggregated in SQL
    done_stats = {}
    for r in conn.execute(
            "SELECT kind, cls, COUNT(*) n, SUM(duration) dur,"
            " SUM(active_seconds) active, SUM(size_bytes) size,"
            " SUM(out_size) out FROM jobs WHERE status='done'"
            " GROUP BY kind, cls"):
        done_stats[(r["kind"], r["cls"])] = dict(r)

    def _sum_stats(pairs, field):
        return sum(done_stats[k][field] or 0 for k in pairs
                   if k in done_stats)

    def speed_for(kind, cls):
        for pairs in ([(kind, cls)],
                      [k for k in done_stats if k[1] == cls]):
            active = _sum_stats(pairs, "active")
            if active:
                return _sum_stats(pairs, "dur") / active, "measured"
        return cfg["eta"]["default_speed"].get(cls, 10.0), "estimated"

    def ratio_for(kind, cls):
        pairs = [k for k in done_stats if k[0] == kind]
        size = _sum_stats(pairs, "size")
        if size:
            return _sum_stats(pairs, "out") / size
        key = "extra" if kind == "extra" else cls
        return cfg["eta"]["default_ratio"].get(key, 0.3)

    # --- current job
    cur = conn.execute(
        "SELECT * FROM jobs WHERE status='running' LIMIT 1").fetchone()
    current = None
    if cur:
        speed = cur["speed"] or 0
        remaining = cur["duration"] * (1 - (cur["progress"] or 0) / 100.0)
        current = {
            "id": cur["id"],
            "title": _title(cfg, cur["path"]), "kind": cur["kind"],
            "cls": cur["cls"], "progress": cur["progress"] or 0,
            "speed": cur["speed"], "fps": cur["fps"],
            "duration": cur["duration"],
            "media_time": cur["duration"] * (cur["progress"] or 0) / 100.0,
            "eta_seconds": remaining / speed if speed else None,
            "size": cur["size_bytes"], "peak_temp": cur["peak_temp"],
        }

    # --- up next: exactly the worker's claim order
    up_next = [{
        "id": r["id"], "title": _title(cfg, r["path"]),
        "kind": r["kind"], "cls": r["cls"], "priority": r["priority"],
        "size": r["size_bytes"], "duration": r["duration"],
    } for r in conn.execute(
        "SELECT id, path, kind, cls, priority, size_bytes, duration"
        " FROM jobs WHERE status='queued'"
        " ORDER BY priority, path LIMIT 10")]

    # --- queue by group, aggregated; projections per kind/cls combo
    combos = [dict(r) for r in conn.execute(
        "SELECT kind, cls, COUNT(*) files, SUM(duration) media,"
        " SUM(size_bytes) bytes,"
        " SUM(CASE WHEN status='running'"
        "      THEN duration * (1 - COALESCE(progress, 0) / 100.0)"
        "      ELSE duration END) remaining"
        " FROM jobs WHERE status IN ('queued', 'running')"
        " GROUP BY kind, cls")]
    groups, wall_seconds, projected_out, basis = [], 0.0, 0, "measured"
    for label, match in GROUPS:
        rows = [r for r in combos if match(r)]
        secs = bytes_ = media = 0.0
        files = 0
        for r in rows:
            spd, how = speed_for(r["kind"], r["cls"])
            if how == "estimated":
                basis = "estimated"
            secs += (r["remaining"] or 0) / max(spd, 0.1)
            bytes_ += r["bytes"] or 0
            media += r["media"] or 0
            files += r["files"]
            projected_out += (r["bytes"] or 0) * ratio_for(
                r["kind"], r["cls"])
        wall_seconds += secs
        groups.append({"label": label, "files": files,
                       "media_hours": media / 3600.0,
                       "wall_hours": secs / 3600.0, "bytes": bytes_})
    sched = cfg["schedule"]
    wh = window_hours(cfg)
    eta = {
        "wall_hours": wall_seconds / 3600.0,
        "calendar_days": wall_seconds / 3600.0 / wh,
        "window_hours": wh, "enforce": sched["enforce"],
        "basis": basis, "projected_out_bytes": projected_out,
        "disk_free": _free_bytes(cfg["paths"]["output_root"]),
    }

    # --- totals saved so far
    orig = _sum_stats(list(done_stats), "size")
    out = _sum_stats(list(done_stats), "out")

    # --- recent and failed
    def row_json(r):
        return {"id": r["id"], "title": _title(cfg, r["path"]), "kind": r["kind"],
                "status": r["status"], "size": r["size_bytes"], "out_size": r["out_size"],
                "speed": r["avg_speed"], "peak_temp": r["peak_temp"],
                "finished_at": r["finished_at"], "error": r["error"],
                "swapped": bool(r["swapped"])}

    recent = [row_json(r) for r in conn.execute(
        "SELECT * FROM jobs WHERE status IN ('done','no_gain') "
        "ORDER BY finished_at DESC LIMIT 12")]
    failed = [row_json(r) for r in conn.execute(
        "SELECT * FROM jobs WHERE status='failed' ORDER BY finished_at DESC LIMIT 25")]

    # --- temperature history, last two hours, thinned to about 240 points
    pts = [[r["ts"], r["temp_c"]] for r in conn.execute(
        "SELECT ts, temp_c FROM temps WHERE ts > ? ORDER BY ts", (now - 7200,))]
    if len(pts) > 240:
        step = len(pts) / 240.0
        pts = [pts[int(i * step)] for i in range(240)]

    heartbeat = float(meta.get("heartbeat") or 0)
    data_dir = cfg["paths"]["data_dir"]
    paused = os.path.exists(os.path.join(data_dir, "PAUSE"))
    override_until = None
    try:
        raw = float(open(os.path.join(
            data_dir, "WINDOW_OVERRIDE")).read().strip())
        override_until = raw if raw > now else None
    except (OSError, ValueError):
        pass
    th = cfg["thermal"]
    temp = meta.get("temp_c")
    return {
        "now": now,
        "worker": {
            "state": meta.get("state", "offline"), "detail": meta.get("detail", ""),
            "alive": now - heartbeat < 60 and meta.get("state") != "stopped",
            "temp_c": float(temp) if temp else None,
            "pause_above": th["pause_above_c"], "resume_below": th["resume_below_c"],
            "backend": cfg["encoder"]["backend"],
            "paused": paused, "reason": meta.get("reason", ""),
            "override_until": override_until,
            "window": {"enforce": sched["enforce"], "start": sched["window_start"],
                       "end": sched["window_end"], "open": in_window(cfg)},
        },
        "counts": counts, "current": current, "up_next": up_next,
        "saved": {"orig": orig, "out": out, "saved": orig - out},
        "queue": groups, "eta": eta, "recent": recent, "failed": failed, "temps": pts,
    }


def make_app(cfg):
    app = Flask(__name__)
    status_cache = {"at": 0.0, "body": None}
    status_lock = threading.Lock()

    @app.after_request
    def _gzip(resp):
        if (resp.direct_passthrough or resp.status_code != 200
                or "gzip" not in request.headers.get(
                    "Accept-Encoding", "")
                or resp.mimetype not in (
                    "text/html", "application/json", "text/css",
                    "application/javascript", "text/plain")):
            return resp
        body = resp.get_data()
        if len(body) < 1024:
            return resp
        resp.set_data(gzip.compress(body, compresslevel=6))
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = "Accept-Encoding"
        resp.headers.pop("Content-Length", None)
        return resp
    # Get external host for worker control API from config or environment
    cfg["dashboard"]["external_host"] = (
        cfg.get("dashboard", {}).get("external_address", "127.0.0.1")
    )

    @app.get("/")
    def index():
        # Old static transcode page retired Dec 21; one UI now.
        return redirect("/overview")

    @app.get("/api/status")
    def status():
        # Header pill + page pollers hit this together; 4s cache
        # collapses them. Control actions invalidate it.
        with status_lock:
            if (status_cache["body"] is None
                    or time.time() - status_cache["at"] > 4):
                external_host = cfg.get("dashboard", {}).get(
                    "external_address")
                status_cache["body"] = build_status(cfg, external_host)
                status_cache["at"] = time.time()
            body = status_cache["body"]
        resp = jsonify(body)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/api/control")
    def control():
        action = (request.get_json(silent=True) or {}).get("action")
        data_dir = cfg["paths"]["data_dir"]
        pause_file = os.path.join(data_dir, "PAUSE")
        override_file = os.path.join(data_dir, "WINDOW_OVERRIDE")
        sched = cfg["schedule"]
        if action == "pause":
            open(pause_file, "w").close()
            if os.path.exists(override_file):
                os.remove(override_file)
            message = "Paused. A running encode freezes in place."
        elif action == "resume":
            if os.path.exists(pause_file):
                os.remove(pause_file)
            if os.path.exists(override_file):
                os.remove(override_file)
            message = (
                "Resumed — encoding in the nightly window "
                f"({int(sched['window_start']):02d}:00-"
                f"{int(sched['window_end']):02d}:00)."
                if sched["enforce"] and not in_window(cfg)
                else "Resumed — the worker picks up within seconds.")
        elif action == "start_now":
            if os.path.exists(pause_file):
                os.remove(pause_file)
            until = time.time() + 12 * 3600
            with open(override_file, "w") as fh:
                fh.write(str(until))
            message = ("Starting now — window overridden for 12 hours. "
                       "Originals are untouched; output goes to the "
                       "HEVC folder.")
        elif action == "retry_failed":
            conn = db.connect(cfg)
            conn.execute(
                "UPDATE jobs SET status='queued', error=NULL, progress=0"
                " WHERE status='failed'")
            message = "Failed jobs re-queued."
        else:
            return jsonify({"error": "unknown action"}), 400
        with status_lock:
            status_cache["body"] = None
        return jsonify({
            "ok": True, "action": action, "message": message,
            "paused": os.path.exists(pause_file),
            "window_open": in_window(cfg)})

    def _control_url(path):
        base = os.environ.get("WORKER_CONTROL_URL")
        if not base:
            port = os.environ.get("WORKER_CONTROL_PORT", "8000")
            base = f"http://127.0.0.1:{port}"
        return f"{base.rstrip('/')}{path}"

    def _proxy_control(method, path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(_control_url(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode("utf-8")), resp.status
        except urllib.error.HTTPError as err:
            try:
                return json.loads(err.read().decode("utf-8")), err.code
            except Exception:
                return {"error": str(err)}, err.code
        except Exception:
            return None, 503

    @app.get("/api/ripping/status")
    def ripping_status():
        data, code = _proxy_control("GET", "/api/workers/status")
        if data is None:
            from canonical.workers import configured_slots, merge_worker_status
            workers = merge_worker_status(configured_slots(), [])
            return jsonify({"workers": workers, "count": len(workers),
                            "running": 0, "offline": True})
        return jsonify(data), code

    @app.post("/api/ripping/<action>")
    def ripping_action(action):
        if action not in ("start", "stop", "restart", "clear-guard"):
            return jsonify({"error": "unknown ripping action"}), 400
        payload = request.get_json(silent=True) or {}
        data, code = _proxy_control("POST", f"/api/workers/{action}", payload)
        if data is None:
            return jsonify({"error": "Worker control service is offline"}), 503
        return jsonify(data), code

    @app.post("/api/drives/eject")
    def drives_eject():
        payload = request.get_json(silent=True) or {}
        data, code = _proxy_control("POST", "/api/drives/eject", payload)
        if data is None:
            return jsonify({"error": "Worker control service is offline"}), 503
        return jsonify(data), code

    from canonical.web import register_canonical
    register_canonical(app, cfg)
    return app


def serve(cfg, host=None, port=None):
    app = make_app(cfg)
    app.run(host=host or cfg["dashboard"]["host"],
            port=port or cfg["dashboard"]["port"], threaded=True)
    return 0
