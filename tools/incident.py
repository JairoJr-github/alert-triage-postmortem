"""Rehearsed incident, about 12 minutes, using only the demo stack:

  00:00  payments starts failing 45% of requests (exporter chaos); checkout fails with it
  00:30  Datadog: payments-db connection pool above 90% (Triggered)
  01:00  Datadog: search disk at 85% starts flapping (unrelated noise)
  ~01:30 Prometheus: ServiceHighErrorRate fires for payments and checkout-api
  06:00  payments back to normal; Datadog payments-db Recovered; flapping stops
  ~08:00 Prometheus alerts resolve, the incident closes, the postmortem draft gets final numbers

  python tools/incident.py --exporter http://localhost:9200 --triage http://localhost:8095
"""
import argparse
import time
import urllib.request

from datadog_sim import send

ap = argparse.ArgumentParser()
ap.add_argument("--exporter", default="http://localhost:9200")
ap.add_argument("--triage", default="http://localhost:8095")
a = ap.parse_args()


def chaos(query):
    urllib.request.urlopen(f"{a.exporter}/chaos?{query}", timeout=10).read()


def step(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


step("payments: 45% errors")
chaos("service=payments&errors=0.45")
time.sleep(30)
step("datadog: payments-db Triggered")
send(a.triage, "payments-db", "Triggered")
time.sleep(30)
for i in range(4):
    step("datadog: search-disk Triggered (flap)")
    send(a.triage, "search-disk", "Triggered")
    time.sleep(40)
    step("datadog: search-disk Recovered (flap)")
    send(a.triage, "search-disk", "Recovered")
    time.sleep(35)
step("payments back to normal")
chaos("service=payments")
send(a.triage, "payments-db", "Recovered")
step("done: Prometheus alerts resolve in a few minutes and the incident closes")
