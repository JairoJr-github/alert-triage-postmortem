"""Triage: dedupe alerts, group them into incidents, flag flapping, set priority and owner.

Rules, in order:
- Same fingerprint (source + name + service + scope) = same alert; repeats only add events.
- An alert joins an open incident that has an alert on its service or anywhere on its dependency chain, if that incident
  saw activity in the last GROUP_MINUTES. Otherwise it opens a new incident.
- An alert that fired FLAP_COUNT times in the last hour is flapping: kept, but it does not raise priority.
- Priority: critical on a tier-1 service = P1, critical elsewhere = P2, warning = P3, info = P4.
  Confirmed by a second source (Prometheus and Datadog agree) moves it up one level.
- The incident resolves when every alert in it has resolved.
"""
import json
import sqlite3
import time
from pathlib import Path

import yaml

GROUP_MINUTES = 15
FLAP_COUNT = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, service TEXT, title TEXT, priority TEXT, status TEXT,
  opened_at REAL, resolved_at REAL, last_activity REAL, analysis TEXT);
CREATE TABLE IF NOT EXISTS alerts (fp TEXT PRIMARY KEY, incident_id INTEGER, source TEXT, name TEXT, service TEXT,
  severity TEXT, status TEXT, starts_at REAL, ends_at REAL, summary TEXT, labels TEXT, link TEXT, flapping INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, incident_id INTEGER, fp TEXT, at REAL, status TEXT,
  source TEXT, name TEXT, service TEXT, severity TEXT);
"""


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def load_services(path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return data.get("services", {})


def fingerprint(a: dict) -> str:
    return "|".join([a["source"], a["name"], a["service"], a.get("scope") or ""])


def related(service: str, services: dict) -> set[str]:
    """The service, everything below it in the dependency chain and everything above it."""
    def walk(start, step):
        seen, todo = set(), [start]
        while todo:
            for nxt in step(todo.pop()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen
    down = walk(service, lambda n: services.get(n, {}).get("depends_on", []))
    up = walk(service, lambda n: [m for m, s in services.items() if n in s.get("depends_on", [])])
    return {service} | down | up


def priority(alerts: list[dict], services: dict) -> str:
    live = [a for a in alerts if not a["flapping"]] or alerts
    tier1 = any(services.get(a["service"], {}).get("tier") == 1 for a in live)
    sev = {a["severity"] for a in live}
    level = (1 if tier1 else 2) if "critical" in sev else 3 if "warning" in sev else 4
    if len({a["source"] for a in live}) > 1:
        level = max(1, level - 1)
    return f"P{level}"


def ingest(db: sqlite3.Connection, alert: dict, services: dict, now: float | None = None) -> int:
    """Store one normalized alert and return the incident id it belongs to."""
    now = now or time.time()
    fp = fingerprint(alert)
    at = alert["ends_at"] if alert["status"] == "resolved" else (alert["starts_at"] or now)
    at = at or now
    row = db.execute("SELECT * FROM alerts WHERE fp = ?", (fp,)).fetchone()

    incident_id = row["incident_id"] if row else None
    if incident_id:
        inc = db.execute("SELECT status FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if inc["status"] == "resolved" and alert["status"] == "firing":
            incident_id = None  # same alert firing again after the incident closed: look for an open one
    if not incident_id and alert["status"] == "firing":
        near = related(alert["service"], services)
        cand = db.execute(f"""SELECT DISTINCT i.id FROM incidents i JOIN alerts a ON a.incident_id = i.id
                              WHERE i.status = 'open' AND i.last_activity >= ? AND a.service IN ({",".join("?" * len(near))})
                              ORDER BY i.opened_at LIMIT 1""", (at - GROUP_MINUTES * 60, *near)).fetchone()
        if cand:
            incident_id = cand["id"]
        else:
            incident_id = db.execute("INSERT INTO incidents (service, title, status, opened_at, last_activity) VALUES (?, ?, 'open', ?, ?)",
                                     (alert["service"], alert["summary"] or alert["name"], at, at)).lastrowid
    if not incident_id:
        return 0  # a resolve for something we never saw firing

    flaps = db.execute("SELECT count(*) FROM events WHERE fp = ? AND status = 'firing' AND at >= ?", (fp, at - 3600)).fetchone()[0]
    flapping = int(alert["status"] == "firing" and flaps + 1 >= FLAP_COUNT)
    db.execute("""INSERT INTO alerts (fp, incident_id, source, name, service, severity, status, starts_at, ends_at, summary, labels, link, flapping)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(fp) DO UPDATE SET incident_id=excluded.incident_id, status=excluded.status, severity=excluded.severity,
                    starts_at=COALESCE(alerts.starts_at, excluded.starts_at), ends_at=excluded.ends_at,
                    summary=excluded.summary, flapping=MAX(alerts.flapping, excluded.flapping)""",
               (fp, incident_id, alert["source"], alert["name"], alert["service"], alert["severity"], alert["status"],
                alert["starts_at"] or at, alert["ends_at"], alert["summary"], json.dumps(alert.get("labels", {})), alert.get("link", ""), flapping))
    if row and row["incident_id"] != incident_id:  # the alert moved: take its history along, drop the incident if empty
        db.execute("UPDATE events SET incident_id = ? WHERE fp = ?", (incident_id, fp))
        db.execute("DELETE FROM incidents WHERE id = ? AND NOT EXISTS (SELECT 1 FROM alerts WHERE incident_id = ? AND fp != ?)",
                   (row["incident_id"], row["incident_id"], fp))
    last = db.execute("SELECT status FROM events WHERE fp = ? ORDER BY at DESC, id DESC LIMIT 1", (fp,)).fetchone()
    if not last or last["status"] != alert["status"]:  # Alertmanager repeats the same state; keep transitions only
        db.execute("INSERT INTO events (incident_id, fp, at, status, source, name, service, severity) VALUES (?,?,?,?,?,?,?,?)",
                   (incident_id, fp, at, alert["status"], alert["source"], alert["name"], alert["service"], alert["severity"]))

    alerts = [dict(r) for r in db.execute("SELECT * FROM alerts WHERE incident_id = ?", (incident_id,))]
    open_alerts = [a for a in alerts if a["status"] == "firing"]
    status = "open" if open_alerts else "resolved"
    resolved_at = None if open_alerts else max(a["ends_at"] or at for a in alerts)
    db.execute("UPDATE incidents SET priority = ?, status = ?, resolved_at = ?, last_activity = MAX(last_activity, ?) WHERE id = ?",
               (priority(alerts, services), status, resolved_at, at, incident_id))
    db.commit()
    return incident_id


def incident(db: sqlite3.Connection, incident_id: int, services: dict) -> dict | None:
    row = db.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        return None
    inc = dict(row)
    inc["alerts"] = [dict(r) | {"labels": json.loads(r["labels"] or "{}")} for r in
                     db.execute("SELECT * FROM alerts WHERE incident_id = ? ORDER BY starts_at", (incident_id,))]
    inc["events"] = [dict(r) for r in db.execute("SELECT * FROM events WHERE incident_id = ? ORDER BY at, id", (incident_id,))]
    inc["services"] = sorted({a["service"] for a in inc["alerts"]})
    inc["sources"] = sorted({a["source"] for a in inc["alerts"]})
    owner = services.get(inc["service"], {})
    inc["owner"] = {"team": owner.get("team", "unassigned"), "channel": owner.get("channel", ""), "runbook": owner.get("runbook", "")}
    inc["analysis"] = json.loads(inc["analysis"]) if inc["analysis"] else None
    return inc
