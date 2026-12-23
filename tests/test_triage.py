import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "triage"))

import analysis  # noqa: E402
import core  # noqa: E402
import postmortem  # noqa: E402
from normalize import from_alertmanager, from_datadog  # noqa: E402

SERVICES = core.load_services(ROOT / "services.yaml")
T0 = 1_766_000_000.0


def am(name, service, status="firing", start=T0, end=None, severity="critical", summary=None):
    return {"status": status, "commonLabels": {}, "commonAnnotations": {},
            "alerts": [{"status": status, "labels": {"alertname": name, "service": service, "severity": severity, "instance": "exporter:9200"},
                        "annotations": {"summary": summary or f"{service} error rate is 41.0%"},
                        "startsAt": f"2025-12-17T19:{int((start - T0) // 60) + 33:02d}:20Z", "endsAt": "0001-01-01T00:00:00Z" if not end else "2025-12-17T19:50:00Z"}]}


def dd(monitor, transition, when):
    return {"title": f"[{transition}] {monitor} connection pool above 90%", "body": "Active connections reached 96 of 100.",
            "date": int(when * 1000), "alert_id": "90101", "alert_transition": transition, "alert_priority": "P1",
            "tags": f"service:{monitor},env:demo", "hostname": monitor}


def fresh():
    return core.connect(":memory:")


def test_alertmanager_payload_normalizes():
    a = from_alertmanager(am("ServiceHighErrorRate", "payments"))[0]
    assert (a["source"], a["name"], a["service"], a["severity"], a["status"]) == ("prometheus", "ServiceHighErrorRate", "payments", "critical", "firing")
    assert a["starts_at"] and a["ends_at"] is None


def test_datadog_payload_normalizes_ms_epoch_and_tags():
    a = from_datadog(dd("payments-db", "Triggered", T0))
    assert a["service"] == "payments-db" and a["starts_at"] == T0 and a["name"] == "payments-db connection pool above 90%"
    r = from_datadog(dd("payments-db", "Recovered", T0 + 600))
    assert r["status"] == "resolved" and r["ends_at"] == T0 + 600


def test_repeats_are_deduplicated_and_dependencies_grouped():
    db = fresh()
    i1 = core.ingest(db, from_datadog(dd("payments-db", "Triggered", T0)), SERVICES)
    i2 = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments", start=T0 + 60))[0], SERVICES)
    i3 = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments", start=T0 + 60))[0], SERVICES)  # repeat
    i4 = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "checkout-api", start=T0 + 60))[0], SERVICES)
    assert i1 == i2 == i3 == i4
    inc = core.incident(db, i1, SERVICES)
    assert len(inc["alerts"]) == 3 and inc["sources"] == ["datadog", "prometheus"]
    assert inc["priority"] == "P1"
    assert len(inc["events"]) == 3  # the repeat added no event


def test_unrelated_service_opens_its_own_incident():
    db = fresh()
    a = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments"))[0], SERVICES)
    b = core.ingest(db, from_alertmanager(am("ServiceSlow", "search", severity="warning"))[0], SERVICES)
    assert a != b
    assert core.incident(db, b, SERVICES)["priority"] == "P3"


def test_flapping_is_flagged_and_does_not_raise_priority():
    db = fresh()
    base = core.ingest(db, from_alertmanager(am("ServiceSlow", "search", severity="warning"))[0], SERVICES)
    for k in range(3):
        core.ingest(db, from_datadog(dd("search", "Triggered", T0 + 60 + k * 120)), SERVICES)
        core.ingest(db, from_datadog(dd("search", "Recovered", T0 + 120 + k * 120)), SERVICES)
    inc = core.incident(db, base, SERVICES)
    flap = [a for a in inc["alerts"] if a["source"] == "datadog"][0]
    assert flap["flapping"] == 1
    assert inc["priority"] == "P3"  # the flapping P1 monitor did not escalate it


def test_incident_resolves_when_all_alerts_resolve():
    db = fresh()
    i = core.ingest(db, from_datadog(dd("payments-db", "Triggered", T0)), SERVICES)
    core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments"))[0], SERVICES)
    core.ingest(db, from_datadog(dd("payments-db", "Recovered", T0 + 400)), SERVICES)
    assert core.incident(db, i, SERVICES)["status"] == "open"
    core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments", status="resolved", end=True))[0], SERVICES)
    assert core.incident(db, i, SERVICES)["status"] == "resolved"


def scenario():
    db = fresh()
    i = core.ingest(db, from_datadog(dd("payments-db", "Triggered", T0)), SERVICES)
    core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "payments", start=T0 + 60))[0], SERVICES)
    core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "checkout-api", start=T0 + 60))[0], SERVICES)
    return core.incident(db, i, SERVICES)


STATS = [{"service": "payments", "error_rate": {"baseline": 0.3, "peak": 45.2}, "p95_ms": {"baseline": 90, "peak": 110},
          "rps": {"baseline": 8, "peak": 8}, "first_breach": T0 - 30, "failed_requests": 1210}]


def test_origin_is_the_dependency_not_the_entry_point():
    assert analysis.suspect(scenario(), SERVICES) == "payments-db"


def test_model_answer_kept_only_when_it_cites_and_names_the_origin():
    inc = scenario()
    good = analysis.analyze(inc, STATS, SERVICES, model=lambda p: {"summary": "Checkout is failing.", "impact": "45% of payments fail.",
                            "probable_cause": "payments-db ran out of connections.", "evidence": ["E1", "E4", "E9"]})
    assert good["source"].startswith("model") and good["evidence"] == ["E1", "E4"]
    bad = analysis.analyze(inc, STATS, SERVICES, model=lambda p: {"probable_cause": "checkout-api is broken.", "evidence": ["E2"]})
    assert bad["source"] == "rules (model answer rejected: cause did not name payments-db)"


def test_model_down_still_gives_a_summary():
    def down(p):
        raise ConnectionError
    res = analysis.analyze(scenario(), STATS, SERVICES, model=down)
    assert "model unavailable" in res["source"] and res["probable_cause"].startswith("payments-db")


def test_postmortem_draft_has_facts_and_open_questions():
    inc = scenario()
    inc["analysis"] = analysis.analyze(inc, STATS, SERVICES, model=lambda p: (_ for _ in ()).throw(ConnectionError()))
    md = postmortem.render(inc)
    for part in ("# Postmortem draft", "**Status:** DRAFT", "## Timeline (UTC)", "error rate crosses 5%", "| payments | 0.3% | 45.2% |",
                 "## Action items", "Write a runbook", "Blameless"):
        assert part in md, part


def test_grouping_follows_the_whole_dependency_chain():
    # Seen live: checkout-api fired before payments, while only payments-db (two hops down) was in the incident.
    db = fresh()
    i1 = core.ingest(db, from_datadog(dd("payments-db", "Triggered", T0)), SERVICES)
    i2 = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "checkout-api", start=T0 + 60))[0], SERVICES)
    assert i1 == i2
    assert core.related("search", SERVICES) == {"search", "checkout-api"}


def test_cause_must_name_the_origin_first():
    inc = scenario()
    res = analysis.analyze(inc, STATS, SERVICES, model=lambda p: {"summary": "x", "impact": "y", "evidence": ["E1"],
                           "probable_cause": "checkout-api is failing because payments-db is saturated."})
    assert res["source"] == "rules (model answer rejected: cause did not name payments-db)"
    assert analysis.first_service("payments-db pool is full, payments fails", {"payments", "payments-db"}) == "payments-db"


def test_alert_that_moves_takes_its_history_and_leaves_no_empty_incident():
    # Seen live: a flapping monitor closed its own incident, fired again, joined the P1 and left an empty one behind.
    db = fresh()
    noise = core.ingest(db, from_datadog(dd("search", "Triggered", T0)), SERVICES)
    core.ingest(db, from_datadog(dd("search", "Recovered", T0 + 40)), SERVICES)
    big = core.ingest(db, from_alertmanager(am("ServiceHighErrorRate", "checkout-api", start=T0 + 60))[0], SERVICES)
    again = core.ingest(db, from_datadog(dd("search", "Triggered", T0 + 80)), SERVICES)
    assert again == big != noise
    assert core.incident(db, noise, SERVICES) is None
    assert len([e for e in core.incident(db, big, SERVICES)["events"] if e["service"] == "search"]) == 3


def test_rules_impact_uses_dependents_when_origin_has_no_metrics():
    # Seen live: the origin (payments-db) only exists in Datadog, so its own metrics are empty.
    res = analysis.analyze(scenario(), STATS, SERVICES, model=lambda p: {})
    assert res["impact"].startswith("payments: error rate 0.3% before -> peak 45.2%")
    assert "Most likely origin: payments-db, which payments depends on." in res["summary"]
