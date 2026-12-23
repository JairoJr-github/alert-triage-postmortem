"""Alert triage service: Alertmanager and Datadog webhooks in, incidents with summary and postmortem draft out."""
import json
import os
import threading
import time
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

import analysis
import context
import core
import postmortem
from normalize import from_alertmanager, from_datadog

DB = core.connect(os.environ.get("TRIAGE_DB", "/data/triage.db"))
SERVICES = core.load_services(os.environ.get("SERVICES_FILE", "/config/services.yaml"))
TOKEN = os.environ.get("WEBHOOK_TOKEN", "")  # optional shared secret: ?token=... on the webhook URLs
DB_LOCK = threading.Lock()  # short: SQLite likes one writer
MODEL_LOCK = threading.Lock()  # long: a CPU-only model answers one incident at a time
app = FastAPI(title="alert-triage-postmortem")


def check(request: Request):
    if TOKEN and request.query_params.get("token") != TOKEN:
        raise HTTPException(401, "bad token")


def run_analysis(incident_id: int):
    with MODEL_LOCK:  # webhooks keep flowing while the model thinks: only the reads and the final write take DB_LOCK
        with DB_LOCK:
            inc = core.incident(DB, incident_id, SERVICES)
        if not inc:
            return
        stats = context.collect(inc["services"], inc["opened_at"], inc["resolved_at"] or time.time())
        result = analysis.analyze(inc, stats, SERVICES)
        with DB_LOCK:
            DB.execute("UPDATE incidents SET analysis = ? WHERE id = ?", (json.dumps(result), incident_id))
            DB.commit()


def take(alerts: list[dict], background: BackgroundTasks) -> dict:
    touched = {}
    with DB_LOCK:
        for a in alerts:
            before = DB.execute("SELECT status FROM incidents WHERE id = (SELECT incident_id FROM alerts WHERE fp = ?)",
                                (core.fingerprint(a),)).fetchone()
            iid = core.ingest(DB, a, SERVICES)
            if iid:
                after = DB.execute("SELECT status, analysis FROM incidents WHERE id = ?", (iid,)).fetchone()
                # analyze when an incident is new, gets a new alert, or closes (final numbers for the postmortem)
                if not after["analysis"] or not before or before["status"] != after["status"]:
                    touched[iid] = True
    for iid in touched:
        background.add_task(run_analysis, iid)
    return {"incidents": sorted(touched)}


@app.post("/webhook/alertmanager")
async def alertmanager(request: Request, background: BackgroundTasks):
    check(request)
    return take(from_alertmanager(await request.json()), background)


@app.post("/webhook/datadog")
async def datadog(request: Request, background: BackgroundTasks):
    check(request)
    return take([from_datadog(await request.json())], background)


@app.get("/api/incidents")
def incidents(limit: int = 30):
    with DB_LOCK:
        rows = DB.execute("SELECT id FROM incidents ORDER BY opened_at DESC LIMIT ?", (limit,)).fetchall()
        return [core.incident(DB, r["id"], SERVICES) for r in rows]


@app.get("/api/incidents/{incident_id}")
def one(incident_id: int):
    with DB_LOCK:
        inc = core.incident(DB, incident_id, SERVICES)
    if not inc:
        raise HTTPException(404)
    return inc


@app.post("/api/incidents/{incident_id}/analyze")
def reanalyze(incident_id: int):
    run_analysis(incident_id)
    return one(incident_id)


@app.get("/incidents/{incident_id}/postmortem.md", response_class=PlainTextResponse)
def postmortem_md(incident_id: int):
    return postmortem.render(one(incident_id))


@app.get("/health")
def health():
    return {"ok": True, "services": len(SERVICES)}


@app.get("/")
def ui():
    return FileResponse(Path(__file__).with_name("index.html"))
