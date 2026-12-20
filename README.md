# Fog Mode

**Will you make your train connection?** Fog Mode watches a two-train journey, works out the probability of missing the change, alerts you by email when the risk changes, and suggests the next train if you're likely to miss it. It's fully serverless on AWS.

> Hackathon project (16-20 December 2026). The demo uses a fictional timetable and a simulated train feed (`simulator/replay.py`). The risk model was also evaluated on real Dutch railway delay data.

- **Try it:** https://garima-kalra.github.io/FogMode/ (demo with a simulated train feed: use the "Train feed simulator" buttons to delay the first train)
- **Demo video:** https://youtu.be/ddsFk3jHBBc
- **Writeup:** [docs/writeup.md](docs/writeup.md)

## How it works

1. A passenger registers the train they arrive on, the train they change to, a transfer time and an email.
2. Train updates arrive on **Amazon EventBridge**. The **Ingest** Lambda stores the latest state per train in **DynamoDB**, rejecting duplicates and out-of-order updates.
3. The **Risk** Lambda recalculates every affected trip. Each time is an estimate with a spread that grows while there's no news, and P(miss) is the chance that arrival plus transfer lands after departure. States change with hysteresis: Connection OK → At risk (P > 30%) → Likely missed (P > 80%). **EventBridge Scheduler** re-checks every trip each minute.
4. On a state change, the **Alert** Lambda emails the passenger through **Amazon SNS** (filtered to their trip), at most once per change. On *Likely missed* it includes the next train to the same destination.
5. The web page (S3 + CloudFront) shows the live status, P(miss), the margin, the journey, the uncertainty curve and a status log.

```text
Simulator ─► EventBridge bus ─► Ingest λ ─► DynamoDB (TrainState)
                                    └──► Risk λ ◄── EventBridge Scheduler (1 min)
Web page ─► API Gateway ─► Trip λ ─► DynamoDB (Trips, TripsByTrain)
                                    Risk λ ─► Alert λ ─► SNS ─► email
```

More: [architecture](docs/architecture.md), [risk engine and evaluation](docs/risk-engine.md), [API and data contracts](docs/contracts.md).

## Results

| Test | Result |
|---|---|
| Live run on AWS (18 Dec) | OK (0.04%) → At risk → Likely missed (99.2%, margin −7 min), next train suggested, both emails delivered |
| Messy feed (200 journeys, 5,233 events, 1,174 duplicate or late) | All 1,174 rejected, 0 duplicate emails |
| 20,000 real Dutch connections (743 missed) | Model warned for 85% of misses with 15% false alarms; a 4-minute-buffer rule did about as well (86% / 16%) |
| Automated tests | 108 passing (pytest + moto) |

## Run it

**Frontend only (no AWS):** open `frontend/index.html?mock=1` in a browser and use the Simulator panel.

**Tests (Python 3.12):**
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q tests evaluation/test_evaluation.py
```

**Deploy to your AWS account:** see [docs/deployment.md](docs/deployment.md) (`sam build`, `sam deploy`, `scripts/deploy_frontend.py`, seed the timetable, replay a delay). Delete it afterwards with `scripts/deploy_frontend.py --empty` and `sam delete`, because the scheduler runs every minute.

## Team

- **Garima Kalra:** risk model and state machine, Risk and Alert Lambdas (optimistic concurrency, deduplication, alternative trains), evaluation on simulated and real data, frontend, email auto-subscribe, frontend hosting.
- **Lavanya Gupta:** AWS SAM infrastructure, Trip API and Ingest Lambdas, DynamoDB design, simulator and timetable, first live deployment.

Real delay data: [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data) (CC BY 4.0).
