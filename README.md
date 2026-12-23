# alert-triage-postmortem

**One place for Prometheus and Datadog alerts: deduplicated, grouped into incidents, prioritized, summarized by a local model, and turned into a postmortem draft when the incident closes.**

Runs with one command, on your own machine, at zero cost: Prometheus, Alertmanager, a demo exporter, the triage service and a local model on Ollama. Datadog is optional; the demo sends Datadog-format webhooks from a simulator, so no account is needed.

![Incident with alerts from both sources, summary and postmortem draft](docs/img/incident.png)

## The problem

During an incident the on-call engineer gets a burst of alerts from two tools that do not talk to each other. Some are the same problem seen twice, one is noise that fires every few minutes, and the real origin is a dependency that only one tool watches. Afterwards somebody rebuilds the timeline by hand to write the postmortem.

## What it does

| Step | How |
|---|---|
| **Normalize** | Alertmanager and Datadog webhooks become one alert shape (`triage/normalize.py`). |
| **Deduplicate** | Same source + alert + service + scope = one alert; repeats only add timeline events when the state changes. |
| **Group** | An alert joins an open incident that has an alert on a related service in the last 15 minutes. Related means up or down the dependency chain in `services.yaml`, so `checkout-api → payments → payments-db` is one incident and `search` is not pulled in by `payments-db`. |
| **Flag noise** | An alert that fired 3 times in an hour is marked flapping. It stays visible but does not raise priority. |
| **Prioritize** | Critical on a tier-1 service = P1, critical elsewhere = P2, warning = P3. Seen by both tools moves it up one level. |
| **Owner** | Team and channel from `services.yaml`. |
| **Numbers** | Error rate, p95 and traffic from Prometheus: 30 min before vs the incident, plus failed requests and when the error rate crossed 5%. |
| **Summary** | A local model (`qwen2.5:3b`) writes summary, impact and probable cause, citing numbered evidence. |
| **Check** | The answer is kept only if it cites real evidence and the first service it names is the one the dependency graph points to. Otherwise rules write it, and the UI says why. |
| **Postmortem** | Markdown draft: start, detection, duration, time to detect, impact table, timeline, alerts, probable cause and action items. Facts come from data; open questions stay open. |

```mermaid
flowchart LR
  EX[demo exporter] --> PR[Prometheus]
  PR --> AM[Alertmanager]
  AM -- webhook --> TR[triage]
  DD[Datadog monitors<br/>or simulator] -- webhook --> TR
  TR -- PromQL --> PR
  TR -- JSON prompt --> OL[Ollama]
  TR --> UI[incidents UI]
  TR --> PM[postmortem.md]
```

## See it

![Incident, alerts, timeline and postmortem draft](docs/img/demo.gif)

| | |
|---|---|
| ![Deduplicated alerts and timeline](docs/img/alerts-timeline.png) | ![Postmortem draft](docs/img/postmortem.png) |

## Run it

Needs Docker with Compose v2 and about 4 GB of free RAM. The first start downloads the model (about 2 GB).

```bash
docker compose up -d
pip install -r triage/requirements.txt   # only for the scripts in tools/
python tools/incident.py                 # ~12 min rehearsed incident
```

- Triage UI: http://localhost:8095
- Prometheus: http://localhost:9090 · Alertmanager: http://localhost:9093

The rehearsal breaks `payments` (45% errors, `checkout-api` fails with it), sends a Datadog alert for `payments-db`, and makes an unrelated Datadog disk monitor flap. You should see one P1 incident with both sources, the flapping monitor marked as noise, the origin pointed at `payments-db`, and, after it resolves, a postmortem draft with real numbers.

## Plug in your own

- **Prometheus / Alertmanager**: add a webhook receiver pointing to `http://<triage>:8095/webhook/alertmanager`. Alerts need a `service` label (or `job`) and a `severity`.
- **Datadog**: create a Webhooks integration pointing to `http://<triage>:8095/webhook/datadog` with the payload in `samples/datadog-webhook-template.json`, and tag monitors with `service:<name>`. Or forward monitors already in Alert with `tools/datadog_pull.py` (needs `DD_API_KEY` and `DD_APP_KEY`; not exercised by the demo).
- **Your metrics**: set `PROM_ERROR_RATE`, `PROM_P95_MS` and `PROM_RPS` to your PromQL, with `{service}` where the service name goes.
- **Your services**: owners, tiers and dependencies in `services.yaml`.
- Set `WEBHOOK_TOKEN` to require `?token=...` on both webhooks.

## Tests

```bash
pip install -r triage/requirements.txt pytest && pytest -q
```

Covers both payload formats, deduplication, grouping by dependency, flapping, priority, resolution, origin detection, model answers kept or rejected, model down, and the postmortem draft. No Docker needed.

## What the demo run showed

The rehearsed incident (`tools/incident.py`, about 12 minutes) sends a payments-db pool alert from the Datadog simulator, lets Prometheus catch the errors on payments and checkout-api, and adds a flapping disk alert on search.

- 4 deduplicated alerts and 14 timeline events became one P1 incident owned by `platform`. The search alert fired 4 times and was marked as noise.
- `qwen2.5:3b` answered that high error rates in payments caused the cascade. That is the symptom, not the origin. A first version of the check let it through (see below); with the fix it was rejected on every rerun and the rules answer pointed at payments-db. The screenshot above shows that answer and the reason.
- An earlier, smaller incident (only the disk alert) was answered by the model and kept.

A string-contains check was not enough: "checkout-api is failing because payments-db is saturated" names payments-db too. The check now requires the origin to be the first service named.

## Limits

- The dependency graph is what you write in `services.yaml`; it is not discovered.
- A 3B model on CPU often names the loudest service instead of the origin. A larger model helps; the check stays either way.
- The postmortem is a draft for the review meeting, not a finished document: root cause and lessons stay as questions.
- The demo exporter simulates traffic; for real services with traces, see [signoz-intelligent-monitoring](https://github.com/JairoJr-github/signoz-intelligent-monitoring).

## License

MIT
