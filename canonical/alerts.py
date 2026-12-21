"""Step 3.6: Discord health alerts with cooldown + recovery.

Decisions come from integrations.alert_decisions (pure); this module
sends them and persists last-alerted timestamps in settings so a
restart does not re-alert everything. The webhook URL is a secret:
it is read from env and never logged or returned.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.request
from datetime import datetime, timezone

from .db import utcnow
from .integrations import alert_decisions
from .settings import get_bool, get_int, get_setting

LAST_ALERTED_KEY = "alert_last_sent_json"
ICONS = {"opened": "🔴", "still_failing": "🔴", "recovered": "🟢"}


def format_alert(decision: dict) -> str:
    icon = ICONS.get(decision.get("alert", ""), "⚠️")
    verb = {"opened": "problem opened",
            "still_failing": "still failing",
            "recovered": "recovered"}.get(decision.get("alert", ""), "update")
    return (f"{icon} Ripper health: {decision['system']}/"
            f"{decision['check']} {verb} — {decision.get('summary') or ''}")


def send_discord(webhook_url: str, content: str, opener=None,
                 timeout: float = 10) -> int:
    """POST one message; returns HTTP status. Raises on failure."""
    data = json.dumps({"content": content[:1900]}).encode("utf-8")
    req = urllib.request.Request(
        webhook_url, data=data, method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": "ripper-health/1.0"})
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        return int(getattr(resp, "status", 200) or 200)


def _load_last_alerted(con: sqlite3.Connection) -> dict:
    row = con.execute("SELECT value FROM settings WHERE key=?",
                      (LAST_ALERTED_KEY,)).fetchone()
    if not row:
        return {}
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _save_last_alerted(con: sqlite3.Connection, data: dict) -> None:
    con.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
        " updated_at=excluded.updated_at",
        (LAST_ALERTED_KEY, json.dumps(data), utcnow()))


def dispatch_alerts(con: sqlite3.Connection, cards: list[dict],
                    env: dict, sender=send_discord) -> dict:
    """Send alerts for health cards; returns a report dict.

    No webhook or alerts disabled -> nothing sent, said plainly.
    last_alerted only advances for messages Discord accepted.
    """
    webhook = (env.get("DISCORD_WEBHOOK_URL") or "").strip()
    if not get_bool(con, "alerts_enabled"):
        return {"enabled": False, "sent": 0, "skipped": "alerts disabled"}
    if not webhook:
        return {"enabled": True, "sent": 0,
                "skipped": "DISCORD_WEBHOOK_URL not set"}
    cooldown = get_int(con, "alert_cooldown_minutes")
    last_alerted = _load_last_alerted(con)
    muted = {m.strip() for m in
             get_setting(con, "alerts_muted").split(",") if m.strip()}
    if muted:
        cards = [c for c in cards
                 if f"{c['system']}:{c['check']}" not in muted
                 and f"{c['system']}:*" not in muted]
    decisions = alert_decisions(cards, last_alerted, cooldown)
    sent, errors = [], []
    for decision in decisions:
        try:
            sender(webhook, format_alert(decision))
        except Exception as exc:  # webhook down must not kill the cycle
            errors.append(f"{decision['system']}/{decision['check']}: "
                          f"{type(exc).__name__}")
            continue
        key = f"{decision['system']}:{decision['check']}"
        last_alerted[key] = datetime.now(timezone.utc).isoformat(
            timespec="seconds")
        sent.append(key)
    if sent:
        _save_last_alerted(con, last_alerted)
        con.commit()
    return {"enabled": True, "sent": len(sent), "alerts": sent,
            "errors": errors}
