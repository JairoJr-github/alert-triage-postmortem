"""Demo exporter: simulates traffic for three services and exposes Prometheus metrics.

It stands in for real services so the alert rules have something to watch. Break it on purpose:
  curl "localhost:9200/chaos?service=payments&errors=0.5&latency_ms=800"
  curl "localhost:9200/chaos?service=payments"          (back to normal)
"""
import random
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUESTS = Counter("demo_requests_total", "Requests handled", ["service", "status"])
LATENCY = Histogram("demo_request_duration_seconds", "Request latency", ["service"],
                    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5))
# requests per second, normal error share, normal latency (s)
SERVICES = {"checkout-api": (12, 0.004, 0.09), "payments": (8, 0.003, 0.06), "search": (20, 0.002, 0.03)}
chaos = {s: {"errors": 0.0, "latency_ms": 0} for s in SERVICES}


def traffic():
    while True:
        for name, (rps, err, lat) in SERVICES.items():
            c = chaos[name]
            # checkout calls payments: when payments fails, part of checkout fails with it
            extra = chaos["payments"]["errors"] * 0.7 if name == "checkout-api" else 0
            for _ in range(rps):
                failed = random.random() < err + c["errors"] + extra
                REQUESTS.labels(name, "error" if failed else "ok").inc()
                LATENCY.labels(name).observe(random.expovariate(1 / lat) + c["latency_ms"] / 1000 * random.uniform(0.7, 1.3))
        time.sleep(1)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/metrics":
            body, ctype = generate_latest(), CONTENT_TYPE_LATEST
        elif url.path == "/chaos":
            q = dict(urllib.parse.parse_qsl(url.query))
            if q.get("service") not in chaos:
                self.send_error(400, "service must be one of " + ", ".join(chaos))
                return
            chaos[q["service"]] = {"errors": min(float(q.get("errors", 0)), 1.0), "latency_ms": int(q.get("latency_ms", 0))}
            body, ctype = str(chaos).encode(), "text/plain"
        else:
            body, ctype = b"ok", "text/plain"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=traffic, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 9200), Handler).serve_forever()
