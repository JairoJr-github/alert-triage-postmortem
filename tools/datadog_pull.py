"""Optional: if you have a Datadog account, forward monitors that are in Alert or Warn to the triage service.

  DD_API_KEY=... DD_APP_KEY=... python tools/datadog_pull.py --triage http://localhost:8095

Uses the public "Get all monitor details" API (GET /api/v1/monitor). Not exercised in this repo's demo,
which uses tools/datadog_sim.py instead; run it once by hand before relying on it.
"""
import argparse
import json
import os
import time
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--triage", default="http://localhost:8095")
ap.add_argument("--site", default=os.environ.get("DD_SITE", "datadoghq.com"))
a = ap.parse_args()

req = urllib.request.Request(f"https://api.{a.site}/api/v1/monitor?group_states=alert,warn",
                             headers={"DD-API-KEY": os.environ["DD_API_KEY"], "DD-APPLICATION-KEY": os.environ["DD_APP_KEY"]})
monitors = json.loads(urllib.request.urlopen(req, timeout=20).read())
for m in monitors:
    state = m.get("overall_state", "")
    if state not in ("Alert", "Warn"):
        continue
    tags = ",".join(m.get("tags", []))
    payload = {"title": m.get("name", ""), "body": m.get("message", "")[:500], "date": int(time.time() * 1000),
               "alert_id": str(m["id"]), "alert_transition": "Triggered" if state == "Alert" else "Warn",
               "alert_priority": f"P{m.get('priority') or 3}", "tags": tags, "hostname": "",
               "link": f"https://app.{a.site}/monitors/{m['id']}"}
    post = urllib.request.Request(f"{a.triage}/webhook/datadog", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    print(m["name"], "->", urllib.request.urlopen(post, timeout=10).read().decode())
