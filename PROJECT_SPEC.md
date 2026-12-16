# Fog Mode — Project specification

## 1. Goal and scope
Build a four-day, two-person hackathon MVP that monitors a two-train journey and emails a passenger when the connection becomes risky, recommending the next suitable service when likely missed. The core is reliable event processing and heuristic probabilistic risk estimation, not live train tracking. Use fictional timetable data and explicitly label the simulation. No live railway API, login, ticket booking, SMS, maps, mobile app, Kubernetes or ML training. Frontend is optional until the backend works.

## 2. Stack
Python 3.12, boto3, AWS SAM/CloudFormation, API Gateway, Lambda, DynamoDB, EventBridge custom bus and Scheduler, SNS email, CloudWatch, pytest with Moto or botocore Stubber. Optional frontend: HTML/CSS/JavaScript and polling. Use on-demand DynamoDB and least-privilege IAM. Do not deploy without explicit approval.

## 3. Architecture
Passenger -> API Gateway -> Trip Lambda -> DynamoDB.
Simulator -> EventBridge -> Ingest Lambda -> TrainState -> asynchronous Risk Lambda.
EventBridge Scheduler (every minute) -> Risk Lambda -> conditional trip update -> asynchronous Alert Lambda -> SNS -> confirmed subscriber email.
Risk Lambda queries reverse train-to-trip mappings for event-driven checks and evaluates active trips on scheduled checks. Four Lambda handlers; no extra services unless a concrete issue requires them.

## 4. Data model
Freeze exact types and keys in docs/contracts.md during initialization. Use service IDs unique to a journey date and station-scoped train state (for MVP each service ID represents the relevant station stop). All event and schedule timestamps are normalized fixed-format UTC ISO 8601 strings; compare consistently; use timezone-aware arithmetic. Convert to minutes for risk calculation. DynamoDB numbers use Decimal where required; serialize API numbers safely.

| Table | Partition key | Sort key | Attributes |
|---|---|---|---|
| TrainState | trainId | — | expectedArrival, expectedDeparture, platform, eventTime, eventId |
| Trips | tripId | — | firstTrainId, secondTrainId, connectionStation, destination, email, walkingTime, walkingTimeStdDev, state, stateVersion, pMiss, connectionMargin, lifecycleStatus, suggestedAlternative, rerouted, createdAt, expiresAt, lastEvaluatedAt |
| TripsByTrain | trainId | tripId | mapping to affected trips |
| AlertLog | alertKey | — | tripId, stateVersion, status, createdAt, sentAt, snsMessageId |
| Timetable | station | departureTrainKey | trainId, scheduledArrival, scheduledDeparture, origin, destination, platform, serviceDate |

Use sortable departure timestamp#trainId for timetable keys. Store both train stops at the connection station; validate origin/destination and scheduled chronology. Register trip and two reverse mappings atomically with TransactWriteItems. Trip Lambda initializes risk fields; thereafter Risk Lambda owns risk fields and Trip Lambda owns lifecycle/registration fields. Update specific attributes rather than replacing items. Pagination required for queries/scans. Small scheduled scan is acceptable; document scalability limits. Expiration must stop monitoring even before optional cleanup.

## 5. API contract
- POST /trips: `{firstTrainId, secondTrainId, connectionStation, destination, email, walkingTime?}`; validate services, connection, email and walking time. Return 201 with `{tripId,state,lifecycleStatus}`. Initialize ON_TRACK and stateVersion=1, then arrange initial risk evaluation or explicitly mark pMiss pending until evaluation.
- GET /trips/{tripId}: return trip ID, train IDs and expected timings, walkingTime, connectionMargin, pMiss (0–1 or null if pending), state, lifecycleStatus, last update timestamps, suggestedAlternative (object or null). Do not expose email.
- GET /trains: return seeded services, optionally filtered by station; define exact response shape in contracts.
- PATCH /trips/{tripId}/status: optional stop/completion endpoint after core works.
Use appropriate 400/404/500 responses and minimal CORS for the demo. No real passenger data or unrestricted public production deployment. Use synthetic data and controlled demo access.

## 6. Event contracts
EventBridge event source `fogmode.feed`, detail-type `TrainUpdate`, detail `{eventId,trainId,eventTime,expectedArrival,expectedDeparture,platform}`. Use unique increasing timestamps for distinct updates to a train. Ingest validates, then conditionally writes `attribute_not_exists(eventTime) OR eventTime < :t`. Duplicate/stale conditional failures are normal and must not trigger risk processing. Accepted update invokes Risk asynchronously with `{ "trigger":"TRAIN_UPDATE", "trainId":"T101", "eventId":"evt101", "eventTime":"2026-12-14T04:00:00Z" }`. Scheduler invokes `{ "trigger":"SCHEDULED_CHECK" }`. Define risk-to-alert payload in shared contracts, including tripId, oldState, newState, stateVersion, pMiss, margin, timings, freshness and alternative snapshot.

Environment variable names: TRAIN_STATE_TABLE, TRIPS_TABLE, TRIPS_BY_TRAIN_TABLE, ALERT_LOG_TABLE, TIMETABLE_TABLE, RISK_FUNCTION_NAME, ALERT_FUNCTION_NAME, SNS_TOPIC_ARN, EVENT_BUS_NAME. Add new shared settings only with team approval.

## 7. Risk model
Let margin = expected departure - expected arrival - expected walking time, all in minutes. Assume independent normal distributions for arrival, departure and walk. Default walk mean 5 min, SD 2 min. Use this pure Python model:

```python
from math import erfc, sqrt

def spread(age_min):
    return min(15.0, 2.0 + 0.25 * max(0.0, age_min))

def p_miss(arr, arr_sd, dep, dep_sd=0, walk=5, walk_sd=2):
    margin = dep - arr - walk
    sd = sqrt(arr_sd**2 + dep_sd**2 + walk_sd**2)
    if sd == 0:
        return float(margin < 0)
    return 0.5 * erfc(margin / (sd * sqrt(2)))

def next_state(current, p):
    if p > 0.8 or (current == 'LIKELY_MISSED' and p >= 0.7):
        return 'LIKELY_MISSED'
    if p > 0.3 or (current != 'ON_TRACK' and p >= 0.2):
        return 'AT_RISK'
    return 'ON_TRACK'
```

Use age of last event to compute spread. If second train has no updates, use scheduled departure and zero SD for baseline; first train missing update uses scheduled arrival and a documented conservative SD. If second train has updates, model its uncertainty too. Validate inputs and document assumptions, including independence and uncalibrated coefficients. Increasing uncertainty can decrease risk for a negative margin; it tends toward 50% for fixed margin. Do not call this a validated real-world forecast. Optional platform-based walking estimates after core works.

With 8-minute-old arrival update (SD 4), departure SD 0, walk SD 2: margins 10, 3, 2, -5 minutes yield ~1.3%, 25.1%, 32.7%, 86.8%. From ON_TRACK these map to ON_TRACK, ON_TRACK, AT_RISK, LIKELY_MISSED.

## 8. Risk evaluation and concurrency
Risk handler handles both invocation types. Read current train states, compute risk, update probability even if state unchanged. Use optimistic concurrency via stateVersion conditional transition and increment only on transition; use additional freshness/revision guard to prevent stale evaluations including same-state updates from overwriting newer results. Check lifecycle ACTIVE and expiry on updates. On conditional failure reread/recompute with bounded retries. Only successful state transitions invoke alerts. Notify recovery too. Document failure window between state update and alert invocation. Stop evaluating expired/completed trips.

## 9. Notifications and alternatives
Alert key `tripId#newState#v{stateVersion}`. Conditional insert SENDING; if exists skip duplicate; publish SNS with tripId message attribute; mark SENT and store message ID. On definite publish failure allow retry; distinguish ambiguous outcomes. A crash before publish or after state update can lose a notification; ambiguous publish can duplicate. No exactly-once claim. Optional recoverable outbox only after MVP.
Email includes state, probability, arrival/departure, walking time, last update, reason and alternative if relevant. Use confirmed SNS email subscription with tripId filter; MVP manual subscription/filter setup for a generated demo trip is acceptable. Never broadcast private alerts to unrelated passengers. Confirm subscription before demo and account for filter propagation.
Alternative: earliest timetable departure from same connection station serving destination after expected arrival+walk; exclude original train, handle no candidates. Store recommendation, do not replace booked service. Not a seat or boarding guarantee.

## 10. Simulator and timetable
Create 10–15 fictional services; seed script; replayer with scenarios normal, delay, recovery, duplicate, out-of-order, dropped updates, outage, platform change, mixed. Configurable journey dates, seed, replay interval and dry-run. Check PutEvents failed entries. Use current/configurable dates, not fixed stale dates. Provide reproducible demo sequence.

## 11. Infrastructure and packaging
SAM template provisions four handlers, five tables, API, bus/rule, Scheduler with exact payload, SNS, IAM, environment variables, logs with reasonable retention and useful outputs (API URL, bus name, topic ARN, table names, region). Make shared modules actually available in deployment packages. Avoid credentials/account IDs in code. Provide `sam validate --lint`, `sam build`, `sam deploy --guided`, seeding/subscription commands and `sam delete` cleanup instructions. No AWS changes without permission. Mock locally if credentials absent.

## 12. Frontend (secondary)
Simple responsive HTML/CSS/JS registration and dashboard with train selection, email, walking time, risk, state, timings, freshness, alternative. Configurable API base URL, polling, clearly separate mock and actual modes; label simulation. Do not create duplicate backend. Drop frontend first if schedule slips.

## 13. Tests
Risk math including zero SD, stale events, invalid input and midnight; hysteresis boundary tests at 20/30/70/80%; valid/invalid API and transaction mappings; accepted/duplicate/older/newer event handling; exact risk invocation; concurrent and stale evaluations; alert dedup, success and definite failure; alternatives including no match; lifecycle and scheduled checks. Run pytest regularly. Mock AWS using fixtures; after integration test the real stack only with approval. Do not claim unexecuted tests succeeded.

## 14. Evaluation
Compare against deterministic baseline `expectedArrival + 5 > expectedDeparture` over a few hundred seeded simulated journeys. Generate actual outcomes independently of model predictions; apply identical scenarios to both approaches. Define recall of actual missed connections warned in advance, false alarm rate among successful connections, median warning lead time (define reference), duplicate notifications and rejected stale events. Export CSV/JSON; clearly distinguish simulation metrics from real AWS integration results. No fabricated improvements.

## 15. Schedule and acceptance
Day 1: contracts, infrastructure, trip API and pure risk math/tests. Day 2: ingestion, simulator, risk handler, concurrency; integrate data flow. Day 3: scheduler, notifications, alternatives, approved deployment and end-to-end demo. Day 4: testing, evaluation, docs, optional frontend/video. See TEAM_WORKFLOW.md for exact ownership.
Done: register safe trip, publish delay -> AT_RISK email, repeat duplicate and old event -> no overwrite or duplicate transition, pause feed -> scheduler reevaluates, larger delay -> LIKELY_MISSED with alternative, recover if appropriate; show tests and measured evaluation. Core backend takes priority over extras. Document architecture, deployment, demo and known limitations. Maintain separate progress logs. Never fabricate implementation or deployment status.
