#!/usr/bin/env python3
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

DEFAULT_DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'system', 'database', 'media-ripper-queue.db')


def utc_now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def connect(db_path):
    os.makedirs(os.path.dirname(db_path) or '.', exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def _normalize_budget(raw):
    if not raw:
        return json.dumps({"max_concurrent_jobs": 1, "max_network_mbps": 0, "max_write_iops": 0})
    if isinstance(raw, str):
        try:
            return json.dumps(json.loads(raw))
        except Exception:
            return json.dumps({"max_concurrent_jobs": 1, "label": raw})
    return json.dumps(raw)


def _json_or_empty(value):
    if value is None:
        return json.dumps({})
    if isinstance(value, str):
        try:
            json.loads(value)
            return value
        except Exception:
            return json.dumps(value)
    return json.dumps(value)


def init_db(db_path):
    conn = connect(db_path)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS workers (
            id TEXT PRIMARY KEY,
            device_path TEXT,
            hostname TEXT,
            status TEXT NOT NULL DEFAULT 'idle',
            log_dir TEXT,
            last_heartbeat TEXT,
            resource_budget TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS drives (
            id TEXT PRIMARY KEY,
            worker_id TEXT,
            device_path TEXT,
            status TEXT NOT NULL DEFAULT 'available',
            last_seen TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(worker_id) REFERENCES workers(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS discs (
            id TEXT PRIMARY KEY,
            device_path TEXT,
            label TEXT,
            status TEXT NOT NULL DEFAULT 'discovered',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS rips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disc_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            output_dir TEXT,
            started_at TEXT,
            completed_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(disc_id) REFERENCES discs(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS titles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rip_id INTEGER NOT NULL,
            title_name TEXT,
            title_number INTEGER,
            source_title_id TEXT,
            is_main_feature INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(rip_id) REFERENCES rips(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS media_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rip_id INTEGER NOT NULL,
            title_id INTEGER,
            media_type TEXT NOT NULL,
            canonical_path TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(rip_id) REFERENCES rips(id),
            FOREIGN KEY(title_id) REFERENCES titles(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_item_id INTEGER,
            path TEXT,
            file_kind TEXT,
            size_bytes INTEGER,
            checksum TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            FOREIGN KEY(media_item_id) REFERENCES media_items(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS review_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disc_id TEXT,
            item_type TEXT,
            issue_type TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(disc_id) REFERENCES discs(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS transcode_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_item_id INTEGER,
            profile_name TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            output_path TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            FOREIGN KEY(media_item_id) REFERENCES media_items(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id TEXT,
            event_type TEXT NOT NULL,
            message TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disc_id TEXT,
            device_path TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            priority INTEGER NOT NULL DEFAULT 100,
            worker_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            created_at TEXT NOT NULL,
            claimed_at TEXT,
            completed_at TEXT,
            last_heartbeat TEXT,
            metadata_json TEXT,
            error_message TEXT,
            UNIQUE(disc_id)
        )
    ''')
    conn.commit()
    conn.close()


def register_worker(db_path, worker_id, device_path, hostname=None, log_dir=None, resource_budget=None):
    conn = connect(db_path)
    now = utc_now_iso()
    hostname = hostname or (os.uname().nodename if hasattr(os, 'uname') else 'localhost')
    resource_budget = _normalize_budget(resource_budget)
    conn.execute('''
        INSERT INTO workers (id, device_path, hostname, status, log_dir, last_heartbeat, resource_budget, created_at, updated_at)
        VALUES (?, ?, ?, 'idle', ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            device_path=excluded.device_path,
            hostname=excluded.hostname,
            log_dir=excluded.log_dir,
            resource_budget=excluded.resource_budget,
            updated_at=excluded.updated_at,
            last_heartbeat=excluded.last_heartbeat
    ''', (worker_id, device_path, hostname, log_dir, now, resource_budget, now, now))
    conn.execute('''
        INSERT INTO drives (id, worker_id, device_path, status, last_seen, created_at, updated_at)
        VALUES (?, ?, ?, 'available', ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            worker_id=excluded.worker_id,
            device_path=excluded.device_path,
            status='available',
            last_seen=excluded.last_seen,
            updated_at=excluded.updated_at
    ''', (device_path or worker_id, worker_id, device_path, now, now, now))
    conn.commit()
    conn.close()
    print(json.dumps({"worker_id": worker_id, "device_path": device_path, "status": "idle"}))


def upsert_disc(db_path, disc_id, label=None, device_path=None, status='discovered', metadata=None):
    conn = connect(db_path)
    now = utc_now_iso()
    metadata = _json_or_empty(metadata)
    conn.execute('''
        INSERT INTO discs (id, device_path, label, status, metadata_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            device_path=excluded.device_path,
            label=excluded.label,
            status=excluded.status,
            metadata_json=excluded.metadata_json,
            updated_at=excluded.updated_at
    ''', (disc_id, device_path, label, status, metadata, now, now))
    conn.commit()
    row = conn.execute('SELECT id, label, status FROM discs WHERE id = ?', (disc_id,)).fetchone()
    conn.close()
    print(json.dumps({"id": row['id'], "label": row['label'], "status": row['status']}))


def record_event(db_path, entity_type, entity_id, event_type, message=None, metadata=None):
    conn = connect(db_path)
    now = utc_now_iso()
    conn.execute('''
        INSERT INTO events (entity_type, entity_id, event_type, message, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (entity_type, str(entity_id) if entity_id is not None else None, event_type, message, _json_or_empty(metadata), now))
    conn.commit()
    conn.close()
    print(json.dumps({"entity_type": entity_type, "entity_id": entity_id, "event_type": event_type, "created_at": now}))


def create_rip(db_path, disc_id, status='queued', output_dir=None, metadata=None):
    conn = connect(db_path)
    now = utc_now_iso()
    cur = conn.execute('''
        INSERT INTO rips (disc_id, status, output_dir, started_at, completed_at, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (disc_id, status, output_dir, now if status in {'running', 'complete', 'failed'} else None, None, _json_or_empty(metadata), now))
    row_id = cur.lastrowid
    conn.commit()
    conn.close()
    print(json.dumps({"id": row_id, "disc_id": disc_id, "status": status}))


def enqueue_job(db_path, disc_id, device_path=None, priority=100, payload=None, max_attempts=3):
    conn = connect(db_path)
    now = utc_now_iso()
    payload = payload or {}
    conn.execute(
        '''
        INSERT INTO jobs (disc_id, device_path, status, priority, attempts, max_attempts, created_at, metadata_json)
        VALUES (?, ?, 'queued', ?, 0, ?, ?, ?)
        ON CONFLICT(disc_id) DO UPDATE SET
            device_path=excluded.device_path,
            priority=excluded.priority,
            max_attempts=excluded.max_attempts,
            metadata_json=excluded.metadata_json,
            status='queued',
            worker_id=NULL,
            claimed_at=NULL,
            completed_at=NULL,
            error_message=NULL,
            last_heartbeat=NULL
        ''',
        (disc_id, device_path, priority, max_attempts, now, json.dumps(payload)),
    )
    conn.commit()
    row = conn.execute('SELECT id, disc_id, status, priority FROM jobs WHERE disc_id = ?', (disc_id,)).fetchone()
    conn.close()
    print(json.dumps({"id": row['id'], "disc_id": row['disc_id'], "status": row['status'], "priority": row['priority']}))


def claim_job(db_path, worker_id, device_path=None):
    conn = connect(db_path)
    now = utc_now_iso()
    worker = conn.execute('SELECT * FROM workers WHERE id = ?', (worker_id,)).fetchone()
    if worker is None:
        conn.close()
        raise SystemExit(f"worker {worker_id} is not registered")

    if device_path:
        row = conn.execute('''
            SELECT * FROM jobs
            WHERE status = 'queued'
              AND (device_path IS NULL OR device_path = ?)
              AND (SELECT COUNT(*) FROM jobs j2 WHERE j2.worker_id = ? AND j2.status IN ('claimed','running')) = 0
            ORDER BY priority DESC, created_at ASC
            LIMIT 1
        ''', (device_path, worker_id)).fetchone()
    else:
        row = conn.execute('''
            SELECT * FROM jobs
            WHERE status = 'queued'
              AND (SELECT COUNT(*) FROM jobs j2 WHERE j2.worker_id = ? AND j2.status IN ('claimed','running')) = 0
            ORDER BY priority DESC, created_at ASC
            LIMIT 1
        ''', (worker_id,)).fetchone()

    if row is None:
        conn.close()
        print('')
        return

    conn.execute('''
        UPDATE jobs
        SET status = 'claimed', worker_id = ?, claimed_at = ?, last_heartbeat = ?, attempts = attempts + 1
        WHERE id = ?
    ''', (worker_id, now, now, row['id']))
    conn.execute('''
        UPDATE workers
        SET status = 'busy', last_heartbeat = ?, updated_at = ?
        WHERE id = ?
    ''', (now, now, worker_id))
    conn.commit()
    conn.close()
    print(row['id'])


def release_job(db_path, job_id, status='queued', error_message=None):
    conn = connect(db_path)
    now = utc_now_iso()
    worker_id = conn.execute('SELECT worker_id FROM jobs WHERE id = ?', (job_id,)).fetchone()
    worker_id = worker_id['worker_id'] if worker_id else None
    conn.execute('''
        UPDATE jobs
        SET status = ?, worker_id = NULL, claimed_at = NULL, last_heartbeat = ?, error_message = ?, completed_at = CASE WHEN ? = 'complete' THEN ? ELSE completed_at END
        WHERE id = ?
    ''', (status, now, error_message, status, now, job_id))
    if worker_id:
        conn.execute('''
            UPDATE workers
            SET status = 'idle', updated_at = ?
            WHERE id = ?
        ''', (now, worker_id))
    conn.commit()
    conn.close()
    print(json.dumps({"job_id": job_id, "status": status}))


def complete_job(db_path, job_id, error_message=None):
    conn = connect(db_path)
    now = utc_now_iso()
    worker_id = conn.execute('SELECT worker_id FROM jobs WHERE id = ?', (job_id,)).fetchone()
    worker_id = worker_id['worker_id'] if worker_id else None
    conn.execute('''
        UPDATE jobs
        SET status = CASE WHEN ? IS NULL THEN 'complete' ELSE 'failed' END,
            completed_at = ?,
            error_message = ?,
            last_heartbeat = ?,
            worker_id = NULL
        WHERE id = ?
    ''', (error_message, now, error_message, now, job_id))
    if worker_id:
        conn.execute('''
            UPDATE workers
            SET status = 'idle', updated_at = ?
            WHERE id = ?
        ''', (now, worker_id))
    conn.commit()
    conn.close()
    print(json.dumps({"job_id": job_id, "status": "complete" if error_message is None else "failed"}))


def list_jobs(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM jobs ORDER BY created_at DESC').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def list_workers(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM workers ORDER BY created_at DESC').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def list_drives(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM drives ORDER BY updated_at DESC').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def list_discs(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM discs ORDER BY updated_at DESC').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def list_rips(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM rips ORDER BY created_at DESC').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def list_events(db_path):
    conn = connect(db_path)
    rows = conn.execute('SELECT * FROM events ORDER BY created_at DESC LIMIT 50').fetchall()
    conn.close()
    print(json.dumps([dict(r) for r in rows], indent=2))


def heartbeat(db_path, worker_id):
    conn = connect(db_path)
    now = utc_now_iso()
    conn.execute('UPDATE workers SET last_heartbeat = ?, updated_at = ? WHERE id = ?', (now, now, worker_id))
    conn.execute('UPDATE jobs SET last_heartbeat = ? WHERE worker_id = ? AND status IN (\'claimed\', \'running\')', (now, worker_id))
    conn.commit()
    conn.close()
    print(json.dumps({"worker_id": worker_id, "heartbeat": now}))


def main():
    parser = argparse.ArgumentParser(description='Queue manager for the movie ripper')
    parser.add_argument('--db-path', default=os.environ.get('MOVIE_RIPPER_QUEUE_DB', DEFAULT_DB_PATH))
    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('init-db')

    reg = sub.add_parser('register-worker')
    reg.add_argument('--worker-id', required=True)
    reg.add_argument('--device', default='')
    reg.add_argument('--hostname', default=None)
    reg.add_argument('--log-dir', default='')
    reg.add_argument('--resource-budget', default='')

    disc = sub.add_parser('upsert-disc')
    disc.add_argument('--disc-id', required=True)
    disc.add_argument('--label', default='')
    disc.add_argument('--device', default='')
    disc.add_argument('--status', default='discovered')
    disc.add_argument('--metadata', default='{}')

    rip = sub.add_parser('create-rip')
    rip.add_argument('--disc-id', required=True)
    rip.add_argument('--status', default='queued')
    rip.add_argument('--output-dir', default='')
    rip.add_argument('--metadata', default='{}')

    ev = sub.add_parser('record-event')
    ev.add_argument('--entity-type', required=True)
    ev.add_argument('--entity-id', default='')
    ev.add_argument('--event-type', required=True)
    ev.add_argument('--message', default='')
    ev.add_argument('--metadata', default='{}')

    add = sub.add_parser('enqueue-job')
    add.add_argument('--disc-id', required=True)
    add.add_argument('--device', default='')
    add.add_argument('--priority', type=int, default=100)
    add.add_argument('--payload', default='{}')
    add.add_argument('--max-attempts', type=int, default=3)

    claim = sub.add_parser('claim-job')
    claim.add_argument('--worker-id', required=True)
    claim.add_argument('--device', default='')

    rel = sub.add_parser('release-job')
    rel.add_argument('--job-id', type=int, required=True)
    rel.add_argument('--status', default='queued')
    rel.add_argument('--error-message', default='')

    comp = sub.add_parser('complete-job')
    comp.add_argument('--job-id', type=int, required=True)
    comp.add_argument('--error-message', default='')

    sub.add_parser('list-jobs')
    sub.add_parser('list-workers')
    sub.add_parser('list-drives')
    sub.add_parser('list-discs')
    sub.add_parser('list-rips')
    sub.add_parser('list-events')

    hb = sub.add_parser('heartbeat')
    hb.add_argument('--worker-id', required=True)

    args = parser.parse_args()

    if args.command == 'init-db':
        init_db(args.db_path)
    elif args.command == 'register-worker':
        register_worker(args.db_path, args.worker_id, args.device, args.hostname, args.log_dir, args.resource_budget)
    elif args.command == 'upsert-disc':
        metadata = json.loads(args.metadata) if args.metadata else {}
        upsert_disc(args.db_path, args.disc_id, args.label or None, args.device or None, args.status, metadata)
    elif args.command == 'create-rip':
        metadata = json.loads(args.metadata) if args.metadata else {}
        create_rip(args.db_path, args.disc_id, args.status, args.output_dir or None, metadata)
    elif args.command == 'record-event':
        metadata = json.loads(args.metadata) if args.metadata else {}
        record_event(args.db_path, args.entity_type, args.entity_id or None, args.event_type, args.message or None, metadata)
    elif args.command == 'enqueue-job':
        payload = json.loads(args.payload) if args.payload else {}
        enqueue_job(args.db_path, args.disc_id, args.device or None, args.priority, payload, args.max_attempts)
    elif args.command == 'claim-job':
        claim_job(args.db_path, args.worker_id, args.device or None)
    elif args.command == 'release-job':
        release_job(args.db_path, args.job_id, args.status, args.error_message or None)
    elif args.command == 'complete-job':
        complete_job(args.db_path, args.job_id, args.error_message or None)
    elif args.command == 'list-jobs':
        list_jobs(args.db_path)
    elif args.command == 'list-workers':
        list_workers(args.db_path)
    elif args.command == 'list-drives':
        list_drives(args.db_path)
    elif args.command == 'list-discs':
        list_discs(args.db_path)
    elif args.command == 'list-rips':
        list_rips(args.db_path)
    elif args.command == 'list-events':
        list_events(args.db_path)
    elif args.command == 'heartbeat':
        heartbeat(args.db_path, args.worker_id)


if __name__ == '__main__':
    main()
