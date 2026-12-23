"""Turns Alertmanager and Datadog webhook payloads into one alert shape.

Alert = {source, name, service, severity, status, starts_at, ends_at, summary, scope, labels, link}
Times are epoch seconds (float). status is "firing" or "resolved".
"""
from datetime import datetime, timezone

SEVERITIES = ("critical", "warning", "info")


def _epoch(value) -> float | None:
    """Accepts ISO-8601 (Alertmanager), epoch seconds or epoch milliseconds (Datadog)."""
    if value in (None, "", "0001-01-01T00:00:00Z"):
        return None
    if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
        v = float(value)
        return v / 1000 if v > 1e11 else v
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()


def _severity(value: str) -> str:
    v = (value or "").lower()
    if v in ("p1", "p2", "critical", "error", "alert"):
        return "critical"
    if v in ("p3", "warning", "warn"):
        return "warning"
    return "info" if v else "warning"


def from_alertmanager(payload: dict) -> list[dict]:
    out = []
    for a in payload.get("alerts", []):
        labels = {**payload.get("commonLabels", {}), **a.get("labels", {})}
        ann = {**payload.get("commonAnnotations", {}), **a.get("annotations", {})}
        out.append({
            "source": "prometheus",
            "name": labels.get("alertname", "unknown"),
            "service": labels.get("service") or labels.get("job") or "unknown",
            "severity": _severity(labels.get("severity", "")),
            "status": "resolved" if a.get("status") == "resolved" else "firing",
            "starts_at": _epoch(a.get("startsAt")),
            "ends_at": _epoch(a.get("endsAt")) if a.get("status") == "resolved" else None,
            "summary": ann.get("summary") or ann.get("description") or labels.get("alertname", ""),
            "scope": labels.get("instance", ""),
            "labels": labels,
            "link": a.get("generatorURL", ""),
        })
    return out


def _tags(raw) -> dict:
    """Datadog sends $TAGS as "key:value,key2:value2"."""
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    tags = {}
    for t in items:
        k, _, v = t.strip().partition(":")
        if k:
            tags[k] = v
    return tags


def from_datadog(payload: dict) -> dict:
    """Payload built by the Datadog Webhooks integration with the template in samples/datadog-webhook-template.json."""
    tags = _tags(payload.get("tags"))
    transition = str(payload.get("alert_transition", "")).lower()
    when = _epoch(payload.get("date") or payload.get("last_updated"))
    resolved = transition in ("recovered", "resolved")
    title = str(payload.get("title", "")).strip()
    for prefix in ("[Triggered] ", "[Recovered] ", "[Warn] ", "[Re-Triggered] ", "[P1] ", "[P2] ", "[P3] "):
        title = title.replace(prefix, "")
    return {
        "source": "datadog",
        "name": title or f"monitor {payload.get('alert_id', '')}",
        "service": tags.get("service") or payload.get("hostname") or "unknown",
        "severity": "warning" if transition == "warn" else _severity(payload.get("alert_priority") or "critical"),
        "status": "resolved" if resolved else "firing",
        "starts_at": None if resolved else when,
        "ends_at": when if resolved else None,
        "summary": str(payload.get("body", ""))[:500],
        "scope": payload.get("alert_scope", ""),
        "labels": tags,
        "link": payload.get("link", ""),
        "monitor_id": str(payload.get("alert_id", "")),
    }
