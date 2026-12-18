#!/bin/bash
# Movie Ripper worker status.
#
#   worker_status.sh                 live, auto-refreshing, interactive view
#   worker_status.sh --once          print a single static snapshot and exit
#   worker_status.sh -i 2            refresh every 2s instead of 5s
#   worker_status.sh --stale 900     mark a ripping worker "stalled" after 900s of silence
#   worker_status.sh --history 200   show up to 200 past rips (default 100)
#   worker_status.sh --debug         snapshot plus the evidence behind each worker's state
#   worker_status.sh worker-a ...    only show the given worker ids
#
# Sections:
#   LIVE                 workers that are ripping right now (start time comes from the log)
#   WORKERS NOT RIPPING  watchers that are waiting for a disc, idle, or stopped
#   HISTORY              every finished rip, rebuilt from each worker's rip-cycle.log
#                        (or rip-worker.stdout.log), plus status.json for the latest result
#
# Interactive keys:
#   Up/Down, j/k, PgUp/PgDn, Home/End   move / scroll the list
#   Enter                               open the log (history rows jump to that rip)
#   r                                   refresh now
#   q                                   quit
#   In the log view:
#     Up/Down, j/k, PgUp/PgDn           scroll (scrolling up pauses auto-refresh)
#     g / Home                          jump to top
#     G / End / f                       jump to bottom and follow new output
#     Tab                               cycle between the worker's log files
#     Esc / q / b / Left                back to the list
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$SCRIPT_DIR"
ENV_FILE="${MOVIE_RIPPER_ENV_FILE:-$ROOT_DIR/.env}"

if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck source=/dev/null
    . "$ENV_FILE"
    set +a
fi

DB_PATH="${MOVIE_RIPPER_QUEUE_DB:-$ROOT_DIR/system/database/media-ripper-queue.db}"
LOG_ROOT="${MOVIE_RIPPER_LOG_ROOT:-$ROOT_DIR/next/logs}"

mkdir -p "$(dirname "$DB_PATH")"
python3 "$SCRIPT_DIR/queue_manager.py" --db-path "$DB_PATH" init-db >/dev/null 2>&1 || true

# The Python is passed with -c (not via stdin) so stdin stays attached to the
# terminal, which the interactive curses UI needs for keyboard input.
read -r -d '' PYCODE <<'PY' || true
import argparse
import curses
import json
import locale
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

locale.setlocale(locale.LC_ALL, '')

db_path = sys.argv[1]
log_root = Path(sys.argv[2]).expanduser()

ap = argparse.ArgumentParser(prog='worker_status.sh')
ap.add_argument('workers', nargs='*', help='only show these worker ids')
ap.add_argument('--once', action='store_true', help='print one snapshot and exit')
ap.add_argument('-i', '--interval', type=float, default=5.0, help='refresh seconds (default 5)')
ap.add_argument('--stale', type=float, default=600.0,
                help='seconds of silence before a ripping worker is shown as stalled (default 600)')
ap.add_argument('--history', type=int, default=100, help='max past rips to show (default 100)')
ap.add_argument('--debug', action='store_true', help='print a snapshot plus why each worker was classified')
opts = ap.parse_args(sys.argv[3:])
worker_filter = set(opts.workers)

# states in which a worker is actually ripping a disc
LIVE = {'detected', 'inspecting', 'classifying', 'ripping', 'copying', 'routing', 'running', 'claimed'}
ALIASES = {'failed': 'error', 'completed': 'complete', 'done': 'complete', 'finished': 'complete'}
STATE_SHORT = {'pending_review': 'review', 'waiting-for-empty': 'eject'}
PHASE_NAMES = {'ripping': 'copying', 'pending_review': 'manual review', 'review': 'manual review',
               'waiting-for-empty': 'await eject', 'complete': 'finished', 'interrupted': 'cut short'}
LOG_NAMES = ('rip-cycle.log', 'rip.log', 'worker-state.txt', 'status.json')


# ----------------------------------------------------------------- helpers
def safe_json(path: Path):
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def iso_to_epoch(raw):
    """status.json timestamps (date -Iseconds, so they carry an offset)."""
    if raw is None or raw == '' or raw == '-':
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    try:
        raw = str(raw).strip()
        if raw.endswith('Z'):
            raw = raw[:-1] + '+00:00'
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def log_ts_to_epoch(text):
    """rip-cycle.log timestamps are naive local time ('%Y-%m-%d %H:%M:%S')."""
    try:
        return time.mktime(time.strptime(text, '%Y-%m-%d %H:%M:%S'))
    except Exception:
        return None


def fmt_ts(ts):
    if ts is None:
        return '-'
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')


def fmt_dur(seconds):
    if seconds is None:
        return '-'
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f'{days}d {hours}h {minutes}m'
    if hours:
        return f'{hours}h {minutes}m {secs}s'
    if minutes:
        return f'{minutes}m {secs}s'
    return f'{secs}s'


def human_phase(value):
    if not value:
        return 'idle'
    value = str(value).strip().lower()
    return PHASE_NAMES.get(value, value)


def norm_state(value):
    value = (str(value or 'idle').strip().lower()) or 'idle'
    return ALIASES.get(value, value)


def read_tail(path: Path, nbytes=65536):
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            return f.read().decode('utf-8', 'replace')
    except Exception:
        return ''


def log_files(log_dir: Path):
    """Log-ish files for a worker: rip.log first, then other logs, status files last."""
    found = {}
    for name in ('status.json', 'worker-state.txt'):
        p = log_dir / name
        if p.exists():
            found[p] = p.stat().st_mtime
    try:
        for p in log_dir.glob('*.log'):
            found[p] = p.stat().st_mtime
    except Exception:
        pass
    rank = {'rip.log': 0, 'rip-cycle.log': 1, 'worker-state.txt': 8, 'status.json': 9}
    return sorted(found, key=lambda p: (rank.get(p.name, 2), -found[p], p.name))


def estimate_total_titles_from_log(text):
    nums = [int(m.group(1)) for m in re.finditer(r'Title #([0-9]+)(?:/\d+)? was added', text)]
    if nums:
        return max(nums)
    m = re.search(r'Saving (\d+) titles into directory', text)
    return int(m.group(1)) if m else 0


def count_output_mkv_files(log_dir: Path):
    try:
        return sum(1 for _ in log_dir.rglob('*.mkv'))
    except Exception:
        return 0


def to_int(value, default=0):
    try:
        return int(float(str(value).strip().rstrip('%')))
    except Exception:
        return default


def clean_line(line):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', line.expandtabs(4))


def normalize_title(value):
    text = str(value or '').strip()
    if not text:
        return '-'
    text = text.replace('_', ' ')
    text = re.sub(r'\s+', ' ', text)
    return text.strip() or '-'


# ------------------------------------------- history from rip-cycle.log
CYCLE_RE = re.compile(r'^\[RIP-CYCLE:([^\]]*)\] (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$')
READY_RE = re.compile(r'^Disc ready for rip: (.+?) on (\S+)(?: \(.*\))?$')
UNREAD_RE = re.compile(r'^Disc detected \((.*)\) but could not read first sector')
MAX_INITIAL_BYTES = 20_000_000
CYCLE_LOG_NAMES = ('rip-cycle.log', 'rip-worker.stdout.log')
ERROR_MARKERS = ('Permission denied', 'No such file or directory', 'Traceback', 'command not found',
                 'cannot create', 'cannot open')


def cycle_log_path(log_dir: Path):
    for name in CYCLE_LOG_NAMES:
        p = log_dir / name
        if p.exists():
            return p
    return log_dir / CYCLE_LOG_NAMES[0]
_scan_cache = {}


def _close(st, result, end):
    run = st['open']
    if run:
        run['end'] = end or run['start']
        run['result'] = result
        if run.get('note'):
            run['message'] = run['note']
        st['runs'].append(run)
        st['open'] = None


def _feed(st, line):
    if not line.startswith('[RIP-CYCLE:'):
        if st['open'] and any(m in line for m in ERROR_MARKERS):
            st['open']['note'] = clean_line(line.strip())[:150]  # e.g. mkdir ... Permission denied
        return
    m = CYCLE_RE.match(line.rstrip('\r'))
    if not m:
        return
    _, ts, msg = m.groups()
    prev, st['last'] = st['last'], ts
    if msg.startswith('Disc ready for rip:'):
        _close(st, 'interrupted', prev)  # previous run never logged an ending
        r = READY_RE.match(msg)
        title = normalize_title(r.group(1)) if r else '-'
        device = r.group(2) if r else '-'
        st['open'] = {'start': ts, 'title': title, 'device': device}
    elif msg.startswith('Rip complete for '):
        _close(st, 'complete', ts)
    elif msg.startswith('Rip step failed for '):
        _close(st, 'error', ts)
    elif msg.startswith('Worker shutdown requested'):
        _close(st, 'stopped', ts)
    elif msg.startswith('Watcher starting for worker='):
        _close(st, 'interrupted', prev)  # watcher restarted mid-rip (killed / crashed)
    else:
        u = UNREAD_RE.match(msg)
        if u:
            st['runs'].append({'start': ts, 'end': ts, 'result': 'unreadable',
                               'title': u.group(1), 'device': '-'})


def scan_cycle_log(path: Path):
    """Incrementally parse a rip-cycle.log (only new bytes are read on each refresh)."""
    try:
        size = path.stat().st_size
    except OSError:
        return None
    st = _scan_cache.get(path)
    if st is None or size < st['pos']:
        st = {'pos': 0, 'carry': b'', 'runs': [], 'open': None, 'last': None, 'skip': False}
        if size > MAX_INITIAL_BYTES:
            st['pos'], st['skip'] = size - MAX_INITIAL_BYTES, True
        _scan_cache[path] = st
    if size > st['pos']:
        try:
            with open(path, 'rb') as f:
                f.seek(st['pos'])
                chunk = f.read(size - st['pos'])
        except OSError:
            return st
        st['pos'] += len(chunk)
        lines = (st['carry'] + chunk).split(b'\n')
        st['carry'] = lines.pop()
        if st['skip']:
            lines, st['skip'] = lines[1:], False
        for raw in lines:
            _feed(st, raw.decode('utf-8', 'replace'))
    return st


def worker_history(log_dir: Path, is_live):
    """-> (finished runs, the open run if the worker is live)."""
    st = scan_cycle_log(cycle_log_path(log_dir))
    if st is None:
        return [], None
    runs = list(st['runs'])
    open_run = st['open']
    live_run = None
    if open_run:
        if is_live:
            live_run = open_run
        else:  # worker is no longer ripping, so this run was cut short
            res = 'error' if open_run.get('note') else 'interrupted'
            runs.append({**open_run, 'end': st['last'] or open_run['start'], 'result': res,
                         'message': open_run.get('note')})
    return runs, live_run


def run_to_row(worker_id, log_dir, run):
    result = run['result']
    start = run['start_ep'] if 'start_ep' in run else log_ts_to_epoch(run['start'])
    end = run['end_ep'] if 'end_ep' in run else log_ts_to_epoch(run['end'])
    return {
        'worker_id': worker_id, 'device': run.get('device') or '-', 'state': result,
        'phase': human_phase(result), 'live': False, 'start': start, 'end': end,
        'progress': 100 if result == 'complete' else run.get('progress'), 'files_text': '-',
        'title': run.get('title') or '-', 'log_dir': log_dir, 'focus': run.get('start'),
        'message': run.get('message') or '-',
    }


# ------------------------------------------------------------- data model
# states in which the watcher is definitely not in the middle of a rip
NOT_RIPPING = {'waiting', 'waiting-for-empty', 'idle', 'starting', 'stopped', 'complete',
               'pending_review', 'review'}
FINAL_RESULT = {'error': 'error', 'complete': 'complete', 'pending_review': 'review', 'review': 'review'}


def build_row(worker_id, device, status_hint, ws, log_dir, fallback_start, heartbeat):
    why = []
    files = log_files(log_dir)
    log_mtime = max((p.stat().st_mtime for p in files), default=None)
    updated_ts = iso_to_epoch(ws.get('last_updated')) or iso_to_epoch(heartbeat)
    acts = [t for t in (updated_ts, log_mtime) if t]
    last_activity = max(acts) if acts else None
    fresh = bool(last_activity and time.time() - last_activity <= opts.stale)

    ws_state = norm_state(ws.get('status') or status_hint)
    cyc = scan_cycle_log(cycle_log_path(log_dir))
    open_run = cyc['open'] if cyc else None
    why.append(f"status.json/db state = {ws_state!r}; last activity = {fmt_ts(last_activity)} "
               f"({'fresh' if fresh else 'STALE'}, window {opts.stale:g}s)")
    why.append(f'{cycle_log_path(log_dir).name}: ' + ('not found' if cyc is None else
               f"{len(cyc['runs'])} finished run(s), open run = "
               f"{open_run['title'] + ' since ' + open_run['start'] if open_run else 'none'}"))

    state, live, phase_src = ws_state, False, ws.get('phase') or ws_state
    if ws_state in LIVE:
        live = True
        if not fresh:
            state = 'stalled'
            why.append('state says ripping but nothing has been written recently -> stalled')
        else:
            why.append('state says ripping and logs are fresh -> LIVE')
    elif open_run and fresh and ws_state not in NOT_RIPPING and (
            iso_to_epoch(ws.get('last_updated')) or 0) < (log_ts_to_epoch(open_run['start']) or 0) - 2:
        live, state, phase_src = True, 'ripping', f'{ws_state}?'
        why.append(f'status {ws_state!r} is older than the unfinished rip in the log and output is fresh '
                   f'-> LIVE')
    elif open_run:
        why.append('log has an unfinished rip but the worker is not active -> counted as ended '
                   '(error if the log shows one, otherwise cut short)')

    runs, live_run = worker_history(log_dir, live)

    # status.json fallback so errored / stopped-mid-rip workers still show in HISTORY
    ws_msg = (str(ws.get('message') or '').strip()) or '-'
    ws_title = (str(ws.get('title') or '').strip()) or None
    ws_progress = to_int(ws.get('progress'))
    in_hist = False
    if not live:
        result = FINAL_RESULT.get(ws_state)
        if ws_state == 'stopped' and (ws_title or 0 < ws_progress < 100):
            result = 'stopped'
        if result:
            in_hist = True
            end = (iso_to_epoch(ws.get('ended_at')) or iso_to_epoch(ws.get('finished_at'))
                   or iso_to_epoch(ws.get('completed_at')) or updated_ts or log_mtime)
            if result in ('error', 'complete', 'review') and updated_ts and (end is None or updated_ts > end):
                end = updated_ts  # final status was written after the older ended_at
            start = iso_to_epoch(ws.get('started_at'))
            if start is not None and end is not None and start >= end:
                start = None  # not a trustworthy start time
            covered = any(end and r.get('end') and abs((log_ts_to_epoch(r['end']) or 0) - end) < 180
                          for r in runs)
            if covered:
                why.append('status.json final state is already covered by a run found in the log')
            else:
                runs.append({'start_ep': start, 'end_ep': end, 'result': result,
                             'title': ws_title or '-', 'device': device, 'progress': ws_progress or None,
                             'message': ws_msg})
                why.append(f'added a HISTORY entry from status.json ({result})')

    start_ts, title = None, ws_title or '-'
    if live:
        if live_run:
            start_ts = log_ts_to_epoch(live_run['start'])
            title = live_run['title'] or title  # the disc actually in the drive
            device = device or live_run.get('device')
        else:
            start_ts = iso_to_epoch(ws.get('started_at')) or iso_to_epoch(fallback_start)

    total_files = ripped_files = 0
    if live:
        total_files = to_int(ws.get('total_files'))
        ripped_files = to_int(ws.get('ripped_files'))
        if not total_files:
            text = ''.join(read_tail(log_dir / n, 262144) for n in ('rip.log', 'rip-cycle.log'))
            total_files = estimate_total_titles_from_log(text)
        if not ripped_files:
            ripped_files = count_output_mkv_files(log_dir)

    phase_src = state if state == 'stalled' else phase_src
    return {
        'worker_id': worker_id, 'device': device or '-', 'state': state,
        'phase': human_phase(phase_src), 'live': live,
        'start': start_ts, 'end': None,
        'progress': ws_progress if live else None,
        'total_files': total_files, 'ripped_files': ripped_files,
        'files_text': None if live else '-',
        'title': title if live else '-', 'log_dir': log_dir, 'runs': runs,
        'why': why, 'ws': ws, 'in_hist': in_hist, 'message': ws_msg,
    }


def collect():
    workers, jobs = [], []
    try:
        conn = sqlite3.connect(db_path, timeout=3)
        conn.row_factory = sqlite3.Row
        try:
            workers = [dict(r) for r in conn.execute('SELECT * FROM workers ORDER BY created_at DESC')]
            jobs = [dict(r) for r in conn.execute('SELECT * FROM jobs ORDER BY created_at DESC LIMIT 50')]
        finally:
            conn.close()
    except sqlite3.Error:
        pass

    job_by_worker = {}
    for j in jobs:
        job_by_worker.setdefault(j.get('worker_id'), j)

    rows, seen = [], set()
    for w in workers:
        wid = w.get('id')
        if worker_filter and wid not in worker_filter:
            continue
        seen.add(wid)
        log_dir = Path(w['log_dir']) if w.get('log_dir') else (log_root / str(wid))
        ws = safe_json(log_dir / 'status.json')
        job = job_by_worker.get(wid) or {}
        rows.append(build_row(
            wid, w.get('device_path'),
            job.get('status') or w.get('status') or 'idle',
            ws, log_dir,
            job.get('started_at') or job.get('claimed_at') or w.get('started_at') or w.get('created_at'),
            w.get('last_heartbeat') or job.get('last_heartbeat') or w.get('updated_at'),
        ))

    if log_root.exists():
        for child in sorted(log_root.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name in seen:
                continue
            if worker_filter and child.name not in worker_filter:
                continue
            sf, wsf, cyc = child / 'status.json', child / 'worker-state.txt', child / 'rip-cycle.log'
            if not (sf.exists() or wsf.exists() or cyc.exists()):
                continue
            ws = safe_json(sf)
            if not ws and wsf.exists():
                try:
                    ws = {'status': wsf.read_text(encoding='utf-8').strip() or 'idle'}
                except Exception:
                    ws = {}
            rows.append(build_row(child.name, None, 'idle', ws, child, None, None))

    hist = []
    for r in rows:
        for run in r.pop('runs'):
            hist.append(run_to_row(r['worker_id'], r['log_dir'], run))
    hist.sort(key=lambda h: (h['end'] or 0, h['start'] or 0), reverse=True)
    rows.sort(key=lambda r: str(r['worker_id']))
    return rows, hist[:opts.history], jobs


# --------------------------------------------------------------- rendering
HEADER = (f"{'WORKER':<14} {'STATE':<9} {'PHASE':<12} {'STARTED':<19} {'ENDED':<19} "
          f"{'TOTAL':>10} {'FILES':>7} {'PROG':>5}  {'TITLE':<28} DEVICE")
STATE_COL, STATE_W = 15, 9
JOB_HEADER = f"{'JOB_ID':>6} {'DISC_ID':<18} {'STATUS':<12} {'WORKER':<16} {'DEVICE':<18} LAST_HEARTBEAT"


def row_line(r, now):
    if r['start'] is None:
        total = '-'
    elif r['live']:
        total = fmt_dur(now - r['start'])
    elif r['end'] is not None:
        total = fmt_dur(r['end'] - r['start'])
    else:
        total = '-'
    ended = '-' if (r['live'] or r['end'] is None) else fmt_ts(r['end'])
    files = r.get('files_text')
    if files is None:
        files = f"{r['ripped_files']}/{r['total_files']}" if r['total_files'] else str(r['ripped_files'])
    prog = '-' if r['progress'] is None else f"{r['progress']}%"
    state = STATE_SHORT.get(r['state'], r['state'])
    return (f"{str(r['worker_id'])[:14]:<14} {state[:9]:<9} {r['phase'][:12]:<12} "
            f"{fmt_ts(r['start']):<19} {ended:<19} {total:>10} {files:>7} "
            f"{prog:>5}  {r['title'][:28]:<28} {r['device']:<10} {str(r.get('message') or '-')[:60]}")


def job_line(j):
    return (f"{j.get('id', ''):>6} {str(j.get('disc_id'))[:18]:<18} {str(j.get('status') or '-'):<12} "
            f"{str(j.get('worker_id') or '-'):<16} {str(j.get('device_path') or '-'):<18} "
            f"{j.get('last_heartbeat') or '-'}")


def is_done_job(j):
    status = str(j.get('status') or '').strip().lower()
    return norm_state(status) in {'error', 'complete', 'pending_review', 'review'} or \
        status in ('cancelled', 'canceled', 'skipped', 'stopped')


def layout(rows, hist, jobs):
    live = [r for r in rows if r['live']]
    idle = [r for r in rows if not r['live'] and not r.get('in_hist')]
    active_jobs = [j for j in jobs if not is_done_job(j)]
    done_jobs = [j for j in jobs if is_done_job(j)]
    out = [('title', f'LIVE ({len(live)})  - ripping now')]
    out.append(('rows', live) if live else ('note', '  Nothing is ripping right now.'))
    if active_jobs:
        out.append(('jobs', 'Queued / claimed jobs', active_jobs))
    if idle:
        out += [('note', ''), ('title', f'WORKERS NOT RIPPING ({len(idle)})  - waiting for a disc, idle or stopped'),
                ('rows', idle)]
    out += [('note', ''), ('title', f'HISTORY ({len(hist)})  - finished rips from the logs, newest first')]
    out.append(('rows', hist) if hist else ('note', '  No finished rips found in the logs yet.'))
    if done_jobs:
        out.append(('jobs', 'Finished jobs', done_jobs))
    return out


def clean_line(line):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', line.expandtabs(4))


def tail_lines(path: Path, nbytes=524288, keep=5000):
    text = read_tail(path, nbytes)
    return [clean_line(p) for p in re.split(r'[\r\n]+', text)][-keep:]


def print_static(rows, hist, jobs):
    now = time.time()
    print('Movie Ripper Worker Status')
    print('=' * 150)
    print(HEADER)
    for block in layout(rows, hist, jobs):
        kind = block[0]
        if kind == 'title':
            print('-' * 150)
            print(block[1])
        elif kind == 'note':
            print(block[1])
        elif kind == 'rows':
            for r in block[1]:
                print(row_line(r, now))
        else:
            print(f'  {block[1]}')
            print(JOB_HEADER)
            for j in block[2]:
                print(job_line(j))
    if worker_filter:
        print('\n')
        print('Detailed log tail')
        print('-' * 150)
        for wid in sorted(worker_filter):
            files = log_files(log_root / wid)
            if not files:
                print(f'{wid}: no log file found')
                continue
            print(f'[{wid}] {files[0]}')
            for line in tail_lines(files[0])[-20:]:
                print(f'  {line}')


def find_worker_processes(worker_id):
    """Best effort: processes whose environment or command line names this worker."""
    skip = {'tail', 'less', 'grep', 'cat', 'vim', 'nano', 'ssh', 'head', 'watch', 'bash', 'sh'}
    me = {os.getpid(), os.getppid()}
    hits = []
    needles = {f'MOVIE_RIPPER_WORKER_ID={worker_id}'.encode(), f'MOVIE_RIPPER_WORKER_NAME={worker_id}'.encode()}
    try:
        pids = [p for p in os.listdir('/proc') if p.isdigit()]
    except OSError:
        return hits
    for pid in pids:
        if int(pid) in me:
            continue
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                argv = [a for a in f.read().split(b'\0') if a]
        except OSError:
            continue
        if not argv:
            continue
        cmd = b' '.join(argv).decode('utf-8', 'replace')
        if 'worker-status' in cmd or 'worker_status' in cmd:
            continue
        env_hit = False
        try:
            with open(f'/proc/{pid}/environ', 'rb') as f:
                env_hit = any(e in needles for e in f.read().split(b'\0'))
        except OSError:
            pass
        name = os.path.basename(argv[0].decode('utf-8', 'replace'))
        cmd_hit = worker_id in cmd and 'rip' in cmd and name not in skip
        if env_hit or cmd_hit:
            hits.append((pid, cmd[:110]))
    return hits[:5]


def print_debug(rows):
    print('\n')
    print('DEBUG')
    print('=' * 150)
    print(f'queue db : {db_path}')
    print(f'log root : {log_root}  (exists: {log_root.exists()})')
    for r in rows:
        print('-' * 150)
        print(f"{r['worker_id']}: shown as {r['state']!r}, live={r['live']}")
        print(f"  log dir: {r['log_dir']}")
        for p in log_files(r['log_dir']):
            stt = p.stat()
            print(f"  file   : {p.name:<18} {stt.st_size:>10} bytes  modified {fmt_ts(stt.st_mtime)}")
        for line in r['why']:
            print(f'  why    : {line}')
        print(f"  status.json: {json.dumps(r['ws'])[:400]}")
        procs = find_worker_processes(str(r['worker_id']))
        if procs:
            for pid, cmd in procs:
                print(f'  process: pid {pid}  {cmd}')
        else:
            print('  process: none found for this worker id (checked env vars and command lines)')
        for p in log_files(r['log_dir']):
            if p.suffix != '.log':
                continue
            lines = [l for l in read_tail(p, 65536).splitlines() if l.strip()]
            print(f'  last lines of {p.name}:')
            for l in lines[-6:]:
                print(f'    {clean_line(l)[:150]}')
    print('=' * 150)


# --------------------------------------------------------------- curses UI
def ui(stdscr):
    curses.curs_set(0)
    curses.use_default_colors()
    stdscr.keypad(True)
    stdscr.timeout(250)
    for i, color in enumerate((curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_RED,
                               curses.COLOR_YELLOW), start=1):
        curses.init_pair(i, color, -1)

    def state_attr(state):
        if state == 'complete':
            return curses.color_pair(2)
        if state == 'error':
            return curses.color_pair(3) | curses.A_BOLD
        if state in ('stalled', 'pending_review', 'review', 'stopped', 'interrupted', 'unreadable'):
            return curses.color_pair(4) | curses.A_BOLD
        if state in LIVE:
            return curses.color_pair(1) | curses.A_BOLD
        return curses.A_DIM

    def put(y, x, text, attr=0):
        h, w = stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        try:
            stdscr.addnstr(y, x, text, max(0, w - x - 1), attr)
        except curses.error:
            pass

    def hline(y):
        h, w = stdscr.getmaxyx()
        put(y, 0, '-' * (w - 1), curses.A_DIM)

    rows, hist, jobs = collect()
    last_refresh = time.time()
    last_refresh_str = datetime.now().strftime('%H:%M:%S')

    mode = 'list'
    sel_key = None
    top = 0
    log = {'row': None, 'dir': None, 'files': [], 'fi': 0, 'lines': [], 'off': 0, 'focus': None}

    def reload_log():
        log['lines'] = tail_lines(log['files'][log['fi']]) if log['files'] else ['(no log files found)']

    def open_log(wid, log_dir, focus=None):
        log.update(row=wid, dir=log_dir, off=0, focus=None, fi=0, files=log_files(log_dir))
        if focus:
            for i, p in enumerate(log['files']):
                if p == cycle_log_path(log_dir):
                    log['fi'] = i
        reload_log()
        if focus:
            for i, line in enumerate(log['lines']):
                if line.startswith('[RIP-CYCLE') and focus in line:
                    log['focus'] = i
                    break

    def build_items(now):
        items = []  # (key, text, kind, obj)
        for block in layout(rows, hist, jobs):
            kind = block[0]
            if kind in ('title', 'note'):
                items.append((None, block[1], kind, None))
            elif kind == 'rows':
                for r in block[1]:
                    key = f"h:{r['worker_id']}:{r['focus']}" if 'focus' in r else f"w:{r['worker_id']}"
                    items.append((key, row_line(r, now), 'row', r))
            else:
                items.append((None, '', 'note', None))
                items.append((None, f'  {block[1]}', 'head', None))
                items.append((None, JOB_HEADER, 'head', None))
                for j in block[2]:
                    items.append((f"j:{j.get('id')}", job_line(j), 'job', j))
        return items

    while True:
        h, w = stdscr.getmaxyx()
        now = time.time()
        if now - last_refresh >= opts.interval:
            rows, hist, jobs = collect()
            last_refresh = now
            last_refresh_str = datetime.now().strftime('%H:%M:%S')
            if mode == 'log' and log['off'] == 0:
                reload_log()

        stdscr.erase()

        if mode == 'list':
            items = build_items(now)
            selectable = [i for i, it in enumerate(items) if it[2] in ('row', 'job')]
            keys = [items[i][0] for i in selectable]
            if sel_key not in keys:
                sel_key = keys[0] if keys else None
            sel_pos = keys.index(sel_key) if sel_key in keys else 0
            sel_idx = selectable[sel_pos] if selectable else -1

            body_top, body_h = 3, max(1, h - 5)
            if sel_idx >= 0:
                if sel_idx < top:
                    top = sel_idx
                if sel_idx >= top + body_h:
                    top = sel_idx - body_h + 1
                if sel_pos == 0:
                    top = 0
            top = max(0, min(top, max(0, len(items) - body_h)))

            put(0, 0, 'Movie Ripper Worker Status', curses.A_BOLD)
            put(0, 30, f"{sum(1 for r in rows if r['live'])} ripping, {len(rows)} workers, "
                       f"{len(hist)} past rips | refresh {opts.interval:g}s | updated {last_refresh_str}",
                curses.A_DIM)
            put(1, 0, HEADER, curses.A_BOLD)
            hline(2)
            for n, idx in enumerate(range(top, min(len(items), top + body_h))):
                key, text, kind, obj = items[idx]
                y = body_top + n
                selected = (idx == sel_idx)
                base = curses.A_REVERSE if selected else 0
                if kind == 'title':
                    colour = (curses.color_pair(1) if text.startswith('LIVE')
                              else curses.color_pair(2) if text.startswith('HISTORY') else 0)
                    put(y, 0, text, colour | curses.A_BOLD | curses.A_UNDERLINE)
                elif kind == 'head':
                    put(y, 0, text, curses.A_BOLD | curses.A_DIM)
                elif kind == 'note':
                    put(y, 0, text, curses.A_DIM)
                elif kind == 'row':
                    put(y, 0, text.ljust(max(0, w - 1)) if selected else text, base)
                    put(y, STATE_COL, text[STATE_COL:STATE_COL + STATE_W].ljust(STATE_W),
                        state_attr(obj['state']) | base)
                else:
                    put(y, 0, text.ljust(max(0, w - 1)) if selected else text, base)
            hline(h - 2)
            more = ''
            if top > 0:
                more += '  ^ more above'
            if top + body_h < len(items):
                more += '  v more below'
            put(h - 1, 0, 'Up/Down/PgUp/PgDn scroll | Enter: logs | r: refresh | q: quit' + more,
                curses.A_DIM)

            ch = stdscr.getch()
            if ch in (ord('q'), ord('Q')):
                return
            if ch in (ord('r'), ord('R')):
                last_refresh = 0
            elif ch in (curses.KEY_UP, ord('k')) and selectable:
                sel_key = keys[max(0, sel_pos - 1)]
            elif ch in (curses.KEY_DOWN, ord('j')) and selectable:
                sel_key = keys[min(len(keys) - 1, sel_pos + 1)]
            elif ch == curses.KEY_PPAGE and selectable:
                sel_key = keys[max(0, sel_pos - body_h)]
            elif ch == curses.KEY_NPAGE and selectable:
                sel_key = keys[min(len(keys) - 1, sel_pos + body_h)]
            elif ch == curses.KEY_HOME and selectable:
                sel_key = keys[0]
            elif ch == curses.KEY_END and selectable:
                sel_key = keys[-1]
            elif ch in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT) and sel_idx >= 0:
                obj = items[sel_idx][3]
                wid = obj.get('worker_id')
                if wid is not None:
                    log_dir = obj.get('log_dir') or next(
                        (r['log_dir'] for r in rows if r['worker_id'] == wid), log_root / str(wid))
                    open_log(wid, log_dir, obj.get('focus'))
                    mode = 'log'
            continue

        # ---- log view
        row = next((r for r in rows if r['worker_id'] == log['row']), None)
        body_h = max(1, h - 5)
        wrap_w = max(10, w - 2)
        wrapped, focus_wrapped_idx = [], None
        for i, line in enumerate(log['lines']):
            if i == log['focus']:
                focus_wrapped_idx = len(wrapped)
            if len(line) <= wrap_w:
                wrapped.append(line)
            else:
                wrapped.extend(line[k:k + wrap_w] for k in range(0, len(line), wrap_w))
        if focus_wrapped_idx is not None:  # jump so the chosen rip starts at the top of the view
            log['off'] = max(0, len(wrapped) - body_h - focus_wrapped_idx)
            log['focus'] = None
        max_off = max(0, len(wrapped) - body_h)
        log['off'] = max(0, min(log['off'], max_off))
        start = max(0, len(wrapped) - body_h - log['off'])
        shown = wrapped[start:start + body_h]

        put(0, 0, f"Logs: {log['row']}", curses.A_BOLD)
        put(0, 30, f"refresh {opts.interval:g}s | updated {last_refresh_str}", curses.A_DIM)
        if row:
            put(1, 0, row_line(row, now))
            put(1, STATE_COL, STATE_SHORT.get(row['state'], row['state'])[:STATE_W].ljust(STATE_W),
                state_attr(row['state']))
        else:
            put(1, 0, '(worker no longer listed)', curses.A_DIM)
        cur_file = str(log['files'][log['fi']]) if log['files'] else '-'
        put(2, 0, f"{cur_file}  [{log['fi'] + 1 if log['files'] else 0}/{len(log['files'])}]",
            curses.A_DIM)
        hline(3)
        for n, line in enumerate(shown):
            put(4 + n, 0, line)
        hline(h - 2)
        follow = 'FOLLOWING' if log['off'] == 0 else f"PAUSED ({log['off']} lines up; G to follow)"
        put(h - 1, 0, f"{follow} | Up/Down/PgUp/PgDn scroll | g top | G follow | "
                      f"Tab: next file | Esc/q: back", curses.A_DIM)

        ch = stdscr.getch()
        if ch in (27, ord('q'), ord('Q'), ord('b'), curses.KEY_LEFT, curses.KEY_BACKSPACE, 127):
            mode = 'list'
        elif ch in (curses.KEY_UP, ord('k')):
            log['off'] += 1
        elif ch in (curses.KEY_DOWN, ord('j')):
            log['off'] -= 1
        elif ch == curses.KEY_PPAGE:
            log['off'] += body_h
        elif ch == curses.KEY_NPAGE:
            log['off'] -= body_h
        elif ch in (ord('g'), curses.KEY_HOME):
            log['off'] = 10 ** 9
        elif ch in (ord('G'), ord('f'), curses.KEY_END):
            log['off'] = 0
            reload_log()
        elif ch == 9 and log['files']:
            log['fi'] = (log['fi'] + 1) % len(log['files'])
            log['off'] = 0
            reload_log()
        elif ch in (ord('r'), ord('R')):
            reload_log()
            last_refresh = 0


def main():
    if opts.once or opts.debug or not (sys.stdout.isatty() and sys.stdin.isatty()):
        rows, hist, jobs = collect()
        print_static(rows, hist, jobs)
        if opts.debug:
            print_debug(rows)
        return
    os.environ.setdefault('ESCDELAY', '25')
    try:
        curses.wrapper(ui)
    except KeyboardInterrupt:
        pass


main()
PY

exec python3 -c "$PYCODE" "$DB_PATH" "$LOG_ROOT" "$@"