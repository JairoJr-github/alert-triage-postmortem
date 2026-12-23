"""Postmortem draft in Markdown. Facts (times, numbers, timeline) come from the data; prose from the analysis.

It is a draft for the review meeting: every section the data cannot answer is left as a question.
"""
import time


def ts(t: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "?"


def hm(t: float | None) -> str:
    return time.strftime("%H:%M:%S", time.gmtime(t)) if t else "?"


def minutes(a: float | None, b: float | None) -> str:
    return f"{(b - a) / 60:.0f} min" if a and b else "?"


def action_items(inc: dict, stats: list[dict]) -> list[str]:
    items = []
    for a in inc["alerts"]:
        if a["flapping"]:
            items.append(f"Tune or silence `{a['name']}` ({a['source']}): it flapped during the incident and added noise.")
    if len(inc["sources"]) == 1:
        items.append(f"Only {inc['sources'][0]} saw this. Check whether the other monitoring source should have caught it too.")
    for s in stats:
        if s.get("first_breach") and inc["opened_at"] and inc["opened_at"] - s["first_breach"] > 300:
            items.append(f"Detection on {s['service']} took {minutes(s['first_breach'], inc['opened_at'])} after the error rate "
                         f"crossed 5%. Review the alert threshold and `for:` duration.")
    if not inc["owner"]["runbook"]:
        items.append(f"Write a runbook for {inc['service']} and link it in services.yaml.")
    items.append("Confirm the root cause in the review and add the fix that prevents it from coming back.")
    return items


def render(inc: dict) -> str:
    an = inc.get("analysis") or {}
    stats = an.get("stats", [])
    first = min((a["starts_at"] for a in inc["alerts"] if a["starts_at"]), default=inc["opened_at"])
    breach = min((s["first_breach"] for s in stats if s.get("first_breach")), default=None)
    lines = [
        f"# Postmortem draft: {inc['title']}",
        "",
        f"**Status:** DRAFT, generated from alerts and metrics. Review before sharing.  ",
        f"**Incident:** #{inc['id']} · **Priority:** {inc['priority']} · **Owner:** {inc['owner']['team']}  ",
        f"**Start:** {ts(breach or first)} · **Detected:** {ts(first)} · **Resolved:** {ts(inc['resolved_at']) if inc['resolved_at'] else 'still open'}  ",
        f"**Duration:** {minutes(breach or first, inc['resolved_at'] or time.time())} · **Time to detect:** {minutes(breach, first) if breach else '?'}",
        "",
        "## Summary",
        "",
        an.get("summary", "_To write._"),
        "",
        "## Impact",
        "",
        an.get("impact", "_To write._"),
        "",
    ]
    if stats:
        lines += ["| Service | Error rate before | Peak error rate | p95 before | Peak p95 | Failed requests (est.) |",
                  "|---|---|---|---|---|---|"]
        for s in stats:
            lines.append(f"| {s['service']} | {s['error_rate']['baseline']}% | {s['error_rate']['peak']}% | "
                         f"{s['p95_ms']['baseline']} ms | {s['p95_ms']['peak']} ms | {s['failed_requests']} |")
        lines.append("")
    lines += ["## Timeline (UTC)", ""]
    if breach:
        lines.append(f"- **{hm(breach)}** error rate crosses 5% (from metrics)")
    for e in inc["events"]:
        verb = "fires" if e["status"] == "firing" else "resolves"
        lines.append(f"- **{hm(e['at'])}** {e['source']}: `{e['name']}` {verb} on {e['service']} ({e['severity']})")
    if inc["resolved_at"]:
        lines.append(f"- **{hm(inc['resolved_at'])}** all alerts resolved, incident closed")
    lines += ["", "## Root cause", "",
              f"Probable cause from the evidence: {an.get('probable_cause', '_unknown_')}",
              "", "_To confirm in the review: what changed, and why it was possible._", "",
              "## Alerts in this incident", "", "| Source | Alert | Service | Severity | Fired | Resolved | Note |", "|---|---|---|---|---|---|---|"]
    for a in inc["alerts"]:
        lines.append(f"| {a['source']} | {a['name']} | {a['service']} | {a['severity']} | {hm(a['starts_at'])} | "
                     f"{hm(a['ends_at']) if a['ends_at'] else '-'} | {'flapping' if a['flapping'] else ''} |")
    lines += ["", "## What went well", "", "- _To fill in the review._", "",
              "## What went wrong", "", "- _To fill in the review._", "",
              "## Action items", ""]
    lines += [f"- [ ] {i}" for i in action_items(inc, stats)]
    lines += ["", "---", "", "_Blameless: this document is about systems and decisions, not people._",
              f"_Analysis source: {an.get('source', 'none')}._", ""]
    return "\n".join(lines)
