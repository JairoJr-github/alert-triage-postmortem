"""Sends Datadog-style monitor webhooks to the triage service, with the payload the Datadog Webhooks
integration produces from samples/datadog-webhook-template.json. No Datadog account needed.

  python tools/datadog_sim.py --url http://localhost:8095 trigger payments-db
  python tools/datadog_sim.py --url http://localhost:8095 recover payments-db
"""
import argparse
import json
import time
import urllib.request

MONITORS = {
    "payments-db": (90101, "P1", "payments-db connection pool above 90%",
                    "Active connections on payments-db reached 96 of 100 for 3 minutes.", "service:payments-db,env:demo,team:platform"),
    "search-disk": (90102, "P3", "search-01 disk usage above 85%",
                    "Disk /var/lib/search at 86% on search-01.", "service:search,env:demo,host:search-01"),
}


def send(url: str, monitor: str, transition: str) -> dict:
    mid, prio, title, body, tags = MONITORS[monitor]
    payload = {"id": str(int(time.time() * 1000)), "title": f"[{transition}] {title}", "body": body,
               "date": int(time.time() * 1000), "last_updated": int(time.time() * 1000), "alert_id": str(mid),
               "alert_transition": transition, "alert_priority": prio, "alert_scope": tags.split(",")[0],
               "hostname": monitor, "tags": tags, "link": f"https://app.datadoghq.com/monitors/{mid}"}
    req = urllib.request.Request(f"{url}/webhook/datadog", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8095")
    ap.add_argument("action", choices=["trigger", "recover"])
    ap.add_argument("monitor", choices=list(MONITORS))
    a = ap.parse_args()
    print(send(a.url, a.monitor, "Triggered" if a.action == "trigger" else "Recovered"))
