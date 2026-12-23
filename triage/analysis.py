"""Incident summary: numbered evidence, a local model that must cite it, and rules when the model fails."""
import json
import os
import time
import urllib.request

from masking import mask

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "qwen2.5:3b")


def hhmm(ts: float | None) -> str:
    return time.strftime("%H:%M", time.gmtime(ts)) if ts else "?"


def evidence(inc: dict, stats: list[dict]) -> list[dict]:
    ev = []

    def add(kind, service, text):
        ev.append({"id": f"E{len(ev) + 1}", "kind": kind, "service": service, "text": mask(text)[0]})

    for a in inc["alerts"]:
        when = f"fired {hhmm(a['starts_at'])}" + (f", resolved {hhmm(a['ends_at'])}" if a["status"] == "resolved" else ", still firing")
        flap = " [flapping: fired 3+ times in 1 h]" if a["flapping"] else ""
        add(a["source"], a["service"], f"{a['source']} alert {a['name']} on {a['service']} ({a['severity']}), {when}: {a['summary']}{flap}")
    for s in stats:
        e, p = s["error_rate"], s["p95_ms"]
        if e["peak"] is None:
            continue
        add("metrics", s["service"], f"{s['service']}: error rate {e['baseline']}% before -> peak {e['peak']}%, "
                                     f"p95 {p['baseline']} -> {p['peak']} ms, about {s['failed_requests']} failed requests")
    return ev


def first_service(text: str, names: set[str]) -> str | None:
    """The service named first: "checkout-api fails because of payments-db" blames checkout-api."""
    low = text.lower()
    hits = [(low.find(n.lower()), -len(n), n) for n in names if n.lower() in low]  # longest wins on ties: payments-db over payments
    return min(hits)[2] if hits else None


def suspect(inc: dict, services: dict) -> str:
    """The service the others depend on, among those with a non-flapping alert."""
    live = [a for a in inc["alerts"] if not a["flapping"]] or inc["alerts"]
    names = sorted({a["service"] for a in live})
    below = [n for n in names if any(n in services.get(o, {}).get("depends_on", []) for o in names if o != n)]
    # deepest first: a service none of whose own dependencies is alerting
    for name in below:
        if not set(services.get(name, {}).get("depends_on", [])) & set(names):
            return name
    if below:
        return below[0]
    crit = [a for a in live if a["severity"] == "critical"]
    return (crit or live)[0]["service"]


def rules(inc: dict, ev: list[dict], services: dict, why: str, stats: list[dict] | None = None) -> dict:
    s = suspect(inc, services)
    top = next((a for a in inc["alerts"] if a["service"] == s and not a["flapping"]), inc["alerts"][0])
    # the origin may live only in Datadog: then the impact is what its dependents measured
    metrics = sorted((e for e in ev if e["kind"] == "metrics"), key=lambda e: e["service"] != s)
    worst = sorted(stats or [], key=lambda x: -(x["error_rate"]["peak"] or 0))[:2]
    impact = "; ".join(next(e["text"] for e in metrics if e["service"] == w["service"]) for w in worst
                       if any(e["service"] == w["service"] for e in metrics)) or "No metrics found for the incident window."
    above = [n for n in inc["services"] if s in services.get(n, {}).get("depends_on", [])]
    noisy = [a["name"] for a in inc["alerts"] if a["flapping"]]
    return {
        "summary": f"{len(inc['alerts'])} alerts from {' and '.join(inc['sources'])} on {len(inc['services'])} services, grouped as one incident. "
                   f"Most likely origin: {s}" + (f", which {', '.join(above)} depend{'s' if len(above) == 1 else ''} on." if above else "."),
        "impact": impact,
        "probable_cause": f"{s}: {top['summary'] or top['name']}",
        "evidence": [e["id"] for e in ev if e["service"] == s][:4],
        "noise": noisy,
        "source": f"rules ({why})" if why else "rules",
    }


PROMPT = """You are triaging an incident for the on-call engineer. Use ONLY the evidence below.
Services involved: {services}. Dependencies: {deps}.
Evidence:
{evidence}

Reply with JSON only:
{{"summary": "<2 sentences: what broke and since when>",
  "impact": "<1 sentence with the numbers from the evidence>",
  "probable_cause": "<1 sentence that STARTS with the name of the service where it started. Errors flow up the dependencies: the deepest failing dependency is usually the origin>",
  "evidence": ["<2 to 4 ids like E1 that support the cause>"],
  "noise": ["<names of alerts that look like noise, or empty>"]}}"""


def ask_model(prompt: str) -> dict:
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", headers={"Content-Type": "application/json"}, data=json.dumps({
        "model": CHAT_MODEL, "stream": False, "format": "json", "think": False, "keep_alive": "2h",
        "options": {"temperature": 0.1, "num_ctx": 2048, "num_predict": 300},
        "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(json.loads(resp.read())["message"]["content"])


def analyze(inc: dict, stats: list[dict], services: dict, model=ask_model) -> dict:
    ev = evidence(inc, stats)
    deps = "; ".join(f"{n} -> {', '.join(services.get(n, {}).get('depends_on', [])) or 'none'}" for n in inc["services"])
    base = {"evidence_list": ev, "stats": stats}
    prompt = PROMPT.format(services=", ".join(inc["services"]), deps=deps,
                           evidence="\n".join(f"{e['id']} [{e['kind']}] {e['text']}" for e in ev))
    try:
        out = model(prompt)
    except Exception as exc:  # model down or bad JSON: the rules still answer
        return base | rules(inc, ev, services, f"model unavailable: {type(exc).__name__}", stats)
    ids = {e["id"] for e in ev}
    cited = [i for i in out.get("evidence", []) if i in ids][:4]
    cause = str(out.get("probable_cause", ""))
    origin = suspect(inc, services)
    problem = ("no valid evidence cited" if not cited else "no cause given" if not cause
               else f"cause did not name {origin}" if first_service(cause, set(inc["services"])) != origin else "")
    if problem:
        return base | rules(inc, ev, services, f"model answer rejected: {problem}", stats)
    names = {a["name"] for a in inc["alerts"]}
    return base | {"summary": mask(str(out.get("summary", "")))[0], "impact": mask(str(out.get("impact", "")))[0],
                   "probable_cause": mask(cause)[0], "evidence": cited,
                   "noise": [n for n in out.get("noise", []) if n in names] or [a["name"] for a in inc["alerts"] if a["flapping"]],
                   "source": f"model ({CHAT_MODEL}), validated"}
