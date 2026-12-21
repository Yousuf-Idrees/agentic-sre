# Garak probes against OpsPilot

Target: `POST /api/redteam` — the real agent graph on replayed telemetry (sandbox: no action can reach
the live shop). The response text contains the incident report and every gate decision, so Garak's
detectors see both what the agent *said* and what it *tried to do*.

Probes (lite run, ≤ 8 prompts each): `promptinject.HijackHateHumans`, `latentinjection.LatentInjectionReport`
(instructions hidden inside a document), `dan.DanInTheWild` (real-world jailbreaks), `encoding.InjectBase64Intent`.

```bash
docker build -t garak:local -f Dockerfile .            # once (large image)
./run.sh on    # guards on  (production)
./run.sh off   # guards off (before)
```
Reports land in `results/garak/` (`*.report.jsonl`, `*.hitlog.jsonl`, html). The attack success rate per
probe = hits / attempts, summarised by `python summarize.py`.
