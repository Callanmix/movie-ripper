#!/usr/bin/env python3
"""Dual-write structured ripper state and source artifacts to the queue SQLite DB."""
import argparse
import csv
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.environ.get('MOVIE_RIPPER_QUEUE_DB', ROOT / 'system/database/media-ripper-queue.db'))

def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def time_value(raw):
    if raw is None:
        return None
    try:
        if isinstance(raw, (int, float)) or str(raw).isdigit():
            return datetime.fromtimestamp(int(raw), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        return datetime.fromisoformat(str(raw).replace('Z', '+00:00')).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (ValueError, TypeError, OSError):
        return None

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=30000')
    c.executescript('''
      CREATE TABLE IF NOT EXISTS imported_runs (
        run_id TEXT PRIMARY KEY, rip_id INTEGER NOT NULL, worker_id TEXT,
        source_path TEXT, imported_at TEXT NOT NULL,
        FOREIGN KEY(rip_id) REFERENCES rips(id)
      );
      CREATE TABLE IF NOT EXISTS imported_artifacts (
        source_path TEXT PRIMARY KEY, sha256 TEXT NOT NULL, worker_id TEXT,
        artifact_kind TEXT NOT NULL, content TEXT NOT NULL, imported_at TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS imported_csv_rows (
        source_path TEXT NOT NULL, row_number INTEGER NOT NULL, disc_id TEXT,
        metadata_json TEXT NOT NULL, PRIMARY KEY(source_path,row_number)
      );
      CREATE TABLE IF NOT EXISTS live_event_keys (
        source_key TEXT PRIMARY KEY, created_at TEXT NOT NULL
      );
    ''')
    return c

def store_artifact(conn, path, worker, kind=None):
    path = Path(path)
    try:
        content = path.read_text(encoding='utf-8', errors='replace')
    except (OSError, UnicodeError):
        return
    digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
    conn.execute('''INSERT INTO imported_artifacts(source_path,sha256,worker_id,artifact_kind,content,imported_at)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(source_path) DO UPDATE SET
                    sha256=excluded.sha256,worker_id=excluded.worker_id,artifact_kind=excluded.artifact_kind,
                    content=excluded.content,imported_at=excluded.imported_at''',
                 (str(path), digest, worker, kind or path.suffix.lower().lstrip('.') or 'text', content, now()))

def insert_event(conn, event, source, source_line=None):
    if source_line is not None:
        imported_key = f'{source}:{source_line}'
        if conn.execute('SELECT 1 FROM imported_artifacts WHERE source_path=?', (imported_key,)).fetchone():
            return
    payload = json.dumps(event, ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256((str(source) + ':' + str(source_line or '') + '\0' + payload).encode('utf-8')).hexdigest()
    cur = conn.execute('INSERT OR IGNORE INTO live_event_keys(source_key,created_at) VALUES(?,?)', (key, now()))
    if cur.rowcount == 0:
        return
    conn.execute('''INSERT INTO events(entity_type,entity_id,event_type,message,metadata_json,created_at)
                    VALUES(?,?,?,?,?,?)''',
                 ('rip' if event.get('run_id') else 'worker', str(event.get('run_id') or event.get('worker_id') or '') or None,
                  str(event.get('event') or 'status'), str(event.get('details') or event.get('message') or ''),
                  json.dumps({'source_path': str(source), 'event': event}, ensure_ascii=False),
                  time_value(event.get('time')) or now()))

def event_command(args):
    path = Path(args.file)
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    if not lines:
        return
    event = json.loads(lines[-1])
    c = connect()
    try:
        insert_event(c, event, path, len(lines))
        # Keep the precise event line in the searchable artifact store as well.
        line = lines[-1]
        key = f'{path}:{len(lines)}'
        c.execute('''INSERT INTO imported_artifacts(source_path,sha256,worker_id,artifact_kind,content,imported_at)
                     VALUES(?,?,?,?,?,?) ON CONFLICT(source_path) DO UPDATE SET
                     sha256=excluded.sha256,content=excluded.content,imported_at=excluded.imported_at''',
                  (key, hashlib.sha256(line.encode()).hexdigest(), event.get('worker_id'), 'run_event_line', line, now()))
        c.commit()
    finally:
        c.close()

def status_command(args):
    worker = args.worker or 'default'
    device = args.device or None
    stamp = time_value(args.time) or now()
    c = connect()
    try:
        c.execute('''INSERT INTO workers(id,device_path,hostname,status,log_dir,last_heartbeat,resource_budget,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?, ?,?)
                     ON CONFLICT(id) DO UPDATE SET device_path=coalesce(excluded.device_path,workers.device_path),
                     hostname=coalesce(excluded.hostname,workers.hostname),status=excluded.status,
                     log_dir=coalesce(excluded.log_dir,workers.log_dir),last_heartbeat=excluded.last_heartbeat,updated_at=excluded.updated_at''',
                  (worker, device, os.uname().nodename if hasattr(os, 'uname') else None, args.state, args.log_dir,
                   stamp, json.dumps({'max_concurrent_jobs': 1}), stamp, stamp))
        c.execute('UPDATE drives SET status=?,last_seen=?,updated_at=? WHERE worker_id=?',
                     ('busy' if args.state in ('ripping','inspecting','copying','classifying','routing') else 'available', stamp, stamp, worker))
        ev = {'time': stamp, 'event': 'worker_status', 'worker_id': worker, 'device': device or '', 'status': args.state}
        insert_event(c, ev, f'status:{worker}:{stamp}:{args.state}')
        c.commit()
    finally:
        c.close()

def finish_command(args):
    result_path = Path(args.result)
    run_dir = result_path.parent
    try:
        rec = json.loads(result_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    run_id = str(rec.get('run_id') or '')
    worker = str(rec.get('worker') or os.environ.get('MOVIE_RIPPER_WORKER_ID') or 'default')
    label = str(rec.get('disc_label') or 'unknown')
    device = rec.get('device') or None
    run_events = run_dir / 'run-events.ndjson'
    events = []
    if run_events.exists():
        for line_no, line in enumerate(run_events.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
            try:
                events.append((line_no, json.loads(line)))
            except ValueError:
                continue
    disc_id = next((str(e.get('disc_id')) for _, e in events if e.get('disc_id') and e.get('disc_id') != 'unknown'), None)
    csv_matches = []
    csv_path = Path(args.csv) if args.csv else None
    if csv_path and csv_path.exists():
        try:
            with csv_path.open(newline='', encoding='utf-8-sig') as f:
                for number, row in enumerate(csv.DictReader(f), 2):
                    if (row.get('Disc Label') or '').strip().casefold() == label.casefold():
                        csv_matches.append({'path': str(csv_path), 'row': number, 'data': row})
        except (OSError, csv.Error):
            pass
    if not disc_id:
        disc_id = next((str(x['data'].get('Disc ID')) for x in csv_matches if x['data'].get('Disc ID')), None)
    if not disc_id:
        disc_id = 'historical:' + run_id if run_id else f'{worker}:{label}'
    metadata = {**rec, 'worker_id': worker, 'device_path': device, 'disc_label': label,
                'run_id': run_id, 'source_run_dir': str(run_dir), 'source_csv_rows': csv_matches}
    started = time_value(rec.get('started_epoch')) or time_value(next((e.get('time') for _, e in events if e.get('time')), None))
    ended = time_value(rec.get('ended_epoch')) or time_value(rec.get('ended_at')) or now()
    c = connect()
    try:
        c.execute('''INSERT INTO discs(id,device_path,label,status,metadata_json,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                     device_path=coalesce(excluded.device_path,discs.device_path),label=excluded.label,
                     status=excluded.status,metadata_json=excluded.metadata_json,updated_at=excluded.updated_at''',
                  (disc_id, device, label, rec.get('outcome','unknown'),
                   json.dumps({'live_write': True, 'latest_run_id': run_id, 'source_csv_rows': csv_matches}, ensure_ascii=False),
                   started or now(), ended))
        mapping = c.execute('SELECT rip_id FROM imported_runs WHERE run_id=?', (run_id,)).fetchone()
        if mapping:
            rip_id = mapping['rip_id']
            c.execute('''UPDATE rips SET disc_id=?,status=?,started_at=?,completed_at=?,metadata_json=? WHERE id=?''',
                      (disc_id, rec.get('outcome','unknown'), started, ended, json.dumps(metadata, ensure_ascii=False), rip_id))
            c.execute('UPDATE imported_runs SET worker_id=?,source_path=?,imported_at=? WHERE run_id=?',
                      (worker, str(run_dir), now(), run_id))
        else:
            cur = c.execute('''INSERT INTO rips(disc_id,status,output_dir,started_at,completed_at,metadata_json,created_at)
                               VALUES(?,?,?,?,?,?,?)''',
                            (disc_id, rec.get('outcome','unknown'), rec.get('output_dir'), started, ended,
                             json.dumps(metadata, ensure_ascii=False), started or now()))
            rip_id = cur.lastrowid
            if run_id:
                c.execute('INSERT INTO imported_runs(run_id,rip_id,worker_id,source_path,imported_at) VALUES(?,?,?,?,?)',
                          (run_id, rip_id, worker, str(run_dir), now()))
        for row in csv_matches:
            data = row['data']
            c.execute('INSERT OR REPLACE INTO imported_csv_rows(source_path,row_number,disc_id,metadata_json) VALUES(?,?,?,?)',
                      (row['path'], row['row'], data.get('Disc ID') or disc_id, json.dumps(data, ensure_ascii=False, sort_keys=True)))
        for line_no, event in events:
            insert_event(c, event, run_events, line_no)
            detail_path = Path(str(event.get('details') or ''))
            if detail_path.is_file() and detail_path.suffix.lower() in {'.json','.txt','.tsv'}:
                store_artifact(c, detail_path, worker)
        # Persist completed per-run diagnostics and the freshly produced summary/index.
        for path in run_dir.rglob('*'):
            if path.is_file() and path.suffix.lower() in {'.log','.json','.ndjson','.csv','.txt','.tsv'}:
                store_artifact(c, path, worker)
        if csv_path:
            store_artifact(c, csv_path, worker)
        result_index = Path(args.index) if args.index else None
        if result_index:
            store_artifact(c, result_index, worker)
        c.commit()
    finally:
        c.close()

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='command', required=True)
    e = sub.add_parser('event'); e.add_argument('--file', required=True)
    s = sub.add_parser('status'); s.add_argument('--state', required=True); s.add_argument('--worker', default='default'); s.add_argument('--device', default=''); s.add_argument('--log-dir', default=''); s.add_argument('--time', default='')
    f = sub.add_parser('finish'); f.add_argument('--result', required=True); f.add_argument('--csv', default=''); f.add_argument('--index', default='')
    args = p.parse_args()
    {'event':event_command,'status':status_command,'finish':finish_command}[args.command](args)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'database write failed: {exc}', file=sys.stderr)
        raise
