# Fog Mode — Platform Architecture

> **Simulation Notice:** Fog Mode uses fictional timetable data and synthetic `TrainUpdate` event feeds. It is not connected to a live railway API and is not a validated real-world forecast.

## 1. High-Level Flow

```text
Passenger / Client
  │
  ▼ (REST: POST /trips, GET /trips/{tripId}, GET /trains, PATCH /trips/{tripId}/status)
API Gateway ──► Trip Lambda ──► DynamoDB (Timetable, Trips, TripsByTrain, TrainState)
                     │
                     └── (best-effort async TRIP_CREATED) ──► Risk Lambda

Simulator (simulator/replay.py)
  │
  ▼ (PutEvents: source=fogmode.feed, detail-type=TrainUpdate)
EventBridge Custom Bus ──► Ingest Lambda
                                │
                                ├── Conditional PutItem (attribute_not_exists(eventTime) OR eventTime < :t) ──► TrainState
                                └── (accepted only, async TRAIN_UPDATE) ──► Risk Lambda

EventBridge Scheduler (rate(1 minute), {"trigger":"SCHEDULED_CHECK"})
  └──► Risk Lambda ──► Conditional UpdateItem (Trips) ──► (state transition only, async) ──► Alert Lambda ──► SNS (tripId FilterPolicy) ──► Passenger Email
```

## 2. Core Platform Components (Lavanya)

- **Infrastructure (`template.yaml`):**
  - 5 on-demand DynamoDB tables (`TrainState`, `Trips`, `TripsByTrain`, `AlertLog`, `Timetable`).
  - 4 Python 3.12 Lambda functions sharing `CodeUri: src/` so `common/` is packaged uniformly without custom Lambda Layers.
  - REST API Gateway (`FogModeApi`) with demo CORS headers.
  - Custom EventBridge bus (`FogModeEventBus`) + rule routing `fogmode.feed` / `TrainUpdate` to `IngestFunction`.
  - 1-minute EventBridge Scheduler (`RiskPeriodicSchedule`) invoking `RiskFunction` with `{"trigger":"SCHEDULED_CHECK"}`.
  - SNS topic (`AlertsTopic`) and 14-day retention CloudWatch LogGroups.
- **Trip Lambda (`src/trip/handler.py`):**
  - Validates train existence at `connectionStation`, destination match, scheduled chronology, email format, and non-negative walking time.
  - Atomically writes `Trips` and two `TripsByTrain` reverse mappings (`FIRST`, `SECOND`) using `TransactWriteItems`.
  - Serves `GET /trips/{tripId}` without exposing passenger `email`, merging live `TrainState` timings and reporting `EXPIRED` when past `expiresAt`.
  - Serves `GET /trains` (optional `?station=`) merging `Timetable` and `TrainState`, and `PATCH /trips/{tripId}/status` (`STOPPED` / `COMPLETED`) via targeted `UpdateItem`.
- **Ingest Lambda (`src/ingest/handler.py`):**
  - Validates EventBridge envelope and UTC ISO 8601 timestamps (`expectedArrival <= expectedDeparture`).
  - Conditionally updates `TrainState` only when `eventTime` is strictly newer than stored `eventTime`. Duplicate and out-of-order events fail the conditional write gracefully and never trigger `RiskFunction`.
- **Simulator & Timetable (`simulator/`, `scripts/seed_timetable.py`):**
  - 12 fictional services stopping at `CENTRAL` (`T101`–`T118`) with configurable UTC service date.
  - Deterministic replayer supporting `normal`, `delay`, `recovery`, `duplicate`, `out-of-order`, `dropped`, `outage`, `platform-change`, and `mixed` scenarios.

## 3. Reliability Notes & Known MVP Limits

1. **`Ingest -> Risk` Failure Window:** If `TrainState` conditional `PutItem` succeeds and the subsequent asynchronous `lambda:InvokeFunction` call fails, retrying the same `Ingest` event hits `ConditionalCheckFailedException`. The 1-minute EventBridge Scheduler provides eventual catch-up evaluation for active trips.
2. **Scheduled Scan Scale Limit:** Scheduled checks scan `Trips` in MVP. This is bounded for hackathon demos; production scale would add a GSI on `(lifecycleStatus, expiresAt)` or sharded time buckets.
3. **Expiration Enforcement:** `expiresAt` is checked logically (`now < expiresAt`) on evaluation and `GET /trips/{tripId}` so monitoring stops immediately without waiting for DynamoDB TTL cleanup.
4. **Shared Contracts:** All schemas, payload shapes, and table ownership rules are frozen in [docs/contracts.md](contracts.md).
