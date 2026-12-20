# Fog Mode — Submission Writeup

- **Try it:** https://garima-kalra.github.io/FogMode/
- **Demo video:** https://youtu.be/ddsFk3jHBBc
- **Code:** https://github.com/Garima-Kalra/FogMode

## Who it's for, and why this winter
Every December and January, dense fog across North India delays trains, often by hours, right when people travel home for the holidays. Fog Mode is for anyone whose winter journey includes a change of trains: it tells them early whether the fog-delayed first train will still make the connection, and which train to take if not.

## The problem
When a journey needs a change of trains, a small delay on the first train can make you miss the second. You usually find out on the platform, when it's too late to plan anything else. Rail apps show each train's delay, but not the question you actually have: *will I still make my connection, and if not, what's next?*

## What we built
Fog Mode watches a two-train journey and answers that question continuously.

- A passenger picks the train they arrive on and the train they change to, and gives a transfer time and an email address.
- Every train update recalculates the **probability of missing the connection**. Each time is treated as an estimate with uncertainty, not a fact: 2 minutes of spread for a fresh update, growing by 0.25 minutes for every minute without news, up to 15. The transfer walk has 2 minutes of spread. P(miss) is the chance that arrival plus walk lands after departure (a normal-distribution calculation).
- The trip moves between **Connection OK → At risk → Likely missed**, with hysteresis (in above 30%, out below 20%; in above 80%, out below 70%), so a train hovering near a threshold doesn't send a stream of emails.
- On **Likely missed**, it suggests the next train to the same destination, with the new margin.
- The passenger gets **one email per status change**, not per update.

The page shows the live status, P(miss), transfer margin, the journey, the uncertainty curve, and a status log.

## Where AWS fits
Fog Mode is fully serverless, defined in one AWS SAM template:

- **Amazon EventBridge** receives train updates on a custom bus. **EventBridge Scheduler** re-checks every active trip every minute, because a silent feed is information too: uncertainty grows and the risk moves towards 50%.
- **AWS Lambda** (Python 3.12) runs four functions: Trip API, Ingest, Risk, and Alert.
- **Amazon API Gateway** serves the REST API for the web page.
- **Amazon DynamoDB** (5 tables) stores the timetable, the latest state per train, trips, a train-to-trips index, and an alert log. Conditional writes do the hard parts:
  - **Ingest** drops duplicate and out-of-order updates (write only if newer).
  - **Risk** uses optimistic concurrency (write only if the trip's revision hasn't changed), so a train update and a scheduled check can't overwrite each other.
  - **Alert** records each email under a key (trip, new state, version) before sending, so retries don't send it twice. This is best-effort deduplication, not exactly-once.
- **Amazon SNS** sends the emails. Each passenger's subscription has a filter on their trip ID, so they only receive their own alerts.
- **Amazon S3 + CloudFront** host the web page over HTTPS.

## Does it work?
- **Live on AWS (18 Dec 2026):** a simulated 22-minute delay moved a trip from Connection OK (0.04%) to At risk, then to Likely missed (99.2%, margin −7 min), suggested the next train (T104, +23 min margin), and delivered both alert emails.
- **Messy feed test:** 200 journeys, 5,233 events, 1,174 of them deliberately duplicated or late. All 1,174 were rejected, 38 repeated alert deliveries were blocked, and 190 emails were sent with no duplicates.
- **Real delay data:** on 20,000 real connections from the Dutch railways (2-8 Nov 2026, Rijden de Treinen, CC BY 4.0), 743 were missed. The model warned for 85% of them, with false alarms on 15% of made connections. An honest result: a simple "less than 4 minutes of slack" rule did about as well (86% / 16%), and the model over-predicts risk (about 28% predicted vs 10% actual). The next step is fitting the spreads on real data.
- **108 automated tests** (pytest with moto), including concurrency races and duplicate alerts.

## Limits
The demo network and feed are fictional. The API has no sign-in. Email needs the passenger to confirm the AWS subscription first. The model is not calibrated on real data yet.

Team: Garima Kalra (risk engine, alerts, evaluation, frontend) and Lavanya Gupta (AWS infrastructure, APIs, ingest, simulator).
