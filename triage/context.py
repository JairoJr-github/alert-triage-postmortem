"""Numbers for the incident window from Prometheus: error rate, p95 and traffic, before and during.

The PromQL lives in env vars with a {service} placeholder, so pointing this at your own metrics is a config change.
"""
import json
import os
import statistics
import urllib.parse
import urllib.request

PROM_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
QUERIES = {
    "error_rate": os.environ.get("PROM_ERROR_RATE", '100 * sum(rate(demo_requests_total{{service="{service}",status="error"}}[2m])) '
                                                    '/ sum(rate(demo_requests_total{{service="{service}"}}[2m]))'),
    "p95_ms": os.environ.get("PROM_P95_MS", 'histogram_quantile(0.95, sum by (le) (rate(demo_request_duration_seconds_bucket{{service="{service}"}}[2m]))) * 1000'),
    "rps": os.environ.get("PROM_RPS", 'sum(rate(demo_requests_total{{service="{service}"}}[2m]))'),
}
BASELINE_MIN = 30


def series(promql: str, start: float, end: float, step: int = 30) -> list[tuple[float, float]]:
    url = f"{PROM_URL}/api/v1/query_range?" + urllib.parse.urlencode({"query": promql, "start": start, "end": end, "step": step})
    with urllib.request.urlopen(url, timeout=15) as resp:
        result = json.loads(resp.read())["data"]["result"]
    if not result:
        return []
    return [(float(t), float(v)) for t, v in result[0]["values"] if v not in ("NaN", "+Inf", "-Inf")]


def window_stats(service: str, opened: float, closed: float, step: int = 30) -> dict:
    """Baseline = median of the 30 min before the incident; peak = worst value during it."""
    out = {"service": service}
    for key, tmpl in QUERIES.items():
        q = tmpl.format(service=service)
        before = [v for _, v in series(q, opened - BASELINE_MIN * 60, opened, step)]
        during = series(q, opened - 120, closed, step)  # 2 min early: the alert fires after the "for:" delay
        out[key] = {"baseline": round(statistics.median(before), 2) if before else None,
                    "peak": round(max(v for _, v in during), 2) if during else None}
        if key == "error_rate":
            out["first_breach"] = next((t for t, v in during if v >= 5), None)
        if key == "rps":
            out["_rps"] = during
    err = dict(series(QUERIES["error_rate"].format(service=service), opened - 120, closed, step))
    out["failed_requests"] = int(sum(rps * err.get(t, 0) / 100 * step for t, rps in out.pop("_rps")))
    return out


def collect(services: list[str], opened: float, closed: float) -> list[dict]:
    stats = []
    for s in services:
        try:
            st = window_stats(s, opened, closed)
        except (OSError, KeyError, ValueError):
            continue  # Prometheus down: the alerts still tell the story
        if st["error_rate"]["peak"] is not None:  # a service Prometheus does not measure (say, Datadog-only) adds nothing
            stats.append(st)
    return stats
