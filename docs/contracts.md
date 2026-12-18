# Fog Mode — Shared Integration Contracts

> **Status:** REVIEWED & FROZEN (Committed to `main` before Phase 2 branching)
> **Rule:** This file is **frozen**. Neither developer may modify it independently; propose changes in `PROGRESS_LAVANYA.md` / `PROGRESS_GARIMA.md` and update only after mutual agreement.

---

## 1. Environment Variables

All Lambda functions and local tooling share these canonical environment variable names (`src/common/config.py`):

| Variable | Required By | Description |
|---|---|---|
| `TRAIN_STATE_TABLE` | Ingest, Risk, Trip | DynamoDB table name for latest train state |
| `TRIPS_TABLE` | Trip, Risk | DynamoDB table name for registered passenger trips |
| `TRIPS_BY_TRAIN_TABLE` | Trip, Risk | DynamoDB reverse-index table mapping `trainId -> tripId` |
| `ALERT_LOG_TABLE` | Alert | DynamoDB table name for alert idempotency/audit log |
| `TIMETABLE_TABLE` | Trip, Risk, Seed/Simulator | DynamoDB table name for scheduled station departures |
| `RISK_FUNCTION_NAME` | Ingest, Trip (optional initial eval) | Lambda function name/ARN for Risk Lambda |
| `ALERT_FUNCTION_NAME` | Risk | Lambda function name/ARN for Alert Lambda |
| `SNS_TOPIC_ARN` | Alert, Scripts | SNS topic ARN for passenger email notifications |
| `EVENT_BUS_NAME` | Simulator, Infra | Custom EventBridge bus name (`fogmode-bus` or stack-defined) |

Optional runtime defaults (non-contractual): `LOG_LEVEL` (default `INFO`), `AWS_REGION` (standard AWS SDK env).

---

## 2. Timestamp & Numeric Serialization Conventions

### 2.1 Timestamps
- **Format:** Fixed-format normalized UTC ISO 8601 string with second precision and `Z` suffix:
  - Pattern: `YYYY-MM-DDTHH:MM:SSZ` (e.g., `2026-12-14T04:00:00Z`)
- **Validation & Parsing:**
  - All external timestamps (API inputs, EventBridge `eventTime`, `expectedArrival`, `expectedDeparture`, timetable schedules) MUST be timezone-aware (contain `Z` or explicit UTC/offset). Naive timestamps are rejected with a validation error.
  - Parse using `datetime.fromisoformat(...)` (Python 3.12), convert to `datetime.timezone.utc`, and normalize via `.strftime("%Y-%m-%dT%H:%M:%SZ")`.
- **Arithmetic & Comparison:**
  - All time deltas (e.g., margin in minutes, `age_min`) MUST use timezone-aware UTC `datetime` arithmetic (`(dt_a - dt_b).total_seconds() / 60.0`), which naturally handles midnight rollovers.
  - Because every stored timestamp is normalized to `YYYY-MM-DDTHH:MM:SSZ`, string comparisons (`eventTime < :t`, `expiresAt > :now`, `departureTrainKey`) are lexicographically identical to chronological order.

### 2.2 Numeric Serialization
- **DynamoDB Writes:** Convert Python `int`/`float` values to `decimal.Decimal(str(value))` before writing to DynamoDB `N` attributes. Never pass raw Python `float` to boto3 DynamoDB calls, and avoid `Decimal(float_val)` binary precision artifacts.
- **API & Event JSON Serialization:** Convert `Decimal` values back to JSON numbers (`int` when integral for counters like `stateVersion` and `evaluationRevision`; `float` for continuous metrics like `pMiss`, `connectionMargin`, `walkingTime`, `walkingTimeStdDev`), and `None` to JSON `null`.

---

## 3. DynamoDB Table Schemas & Ownership

All 5 tables use `PAY_PER_REQUEST` (on-demand) billing.

### 3.1 `TrainState`
- **Owner:** Written by **Ingest Lambda**; read by **Risk Lambda** and **Trip Lambda** (`GET /trips/{tripId}`, `GET /trains`).
- **Keys:**
  - Partition Key: `trainId` (`S`)
  - Sort Key: None
- **Attributes:**

| Attribute | Type | Required | Description |
|---|---|---|---|
| `trainId` | `S` | Yes | Service ID unique to journey date & station stop (e.g. `T101` or `T101-20261214`) |
| `expectedArrival` | `S` | Yes | Normalized UTC ISO 8601 string |
| `expectedDeparture` | `S` | Yes | Normalized UTC ISO 8601 string |
| `platform` | `S` | Yes | Current expected platform (e.g. `"3"`) |
| `eventTime` | `S` | Yes | Normalized UTC ISO 8601 timestamp of latest accepted event |
| `eventId` | `S` | Yes | Unique ID of latest accepted event |
| `updatedAt` | `S` | No | Server ingestion UTC timestamp (informational only; `eventTime` governs freshness) |

- **Conditional Write Rule (Ingest):**
  `ConditionExpression="attribute_not_exists(eventTime) OR eventTime < :eventTime"`
  Duplicate (`eventTime == existing`) or older (`eventTime < existing`) updates fail `ConditionalCheckFailedException`, are treated as normal no-ops, and MUST NOT invoke Risk Lambda.

---

### 3.2 `Trips`
- **Keys:**
  - Partition Key: `tripId` (`S`) — UUID v4 string (e.g. `"9f1c2a7e-..."`)
  - Sort Key: None
- **Attributes & Attribute-Level Ownership:**

#### Registration & Lifecycle Attributes (Owned by **Trip Lambda**)
Trip Lambda creates the item via `TransactWriteItems` and later updates ONLY lifecycle/registration fields using targeted `UpdateItem`.

| Attribute | Type | Initial Value | Description |
|---|---|---|---|
| `tripId` | `S` | Generated UUID | Primary key |
| `firstTrainId` | `S` | From request | Incoming train service ID |
| `secondTrainId` | `S` | From request | Outgoing connecting train service ID |
| `connectionStation` | `S` | From request | Connection station identifier |
| `destination` | `S` | From request | Final destination (matches `secondTrainId` destination) |
| `email` | `S` | From request | Passenger email (private; NEVER exposed by `GET /trips/{tripId}`) |
| `walkingTime` | `N` | Request or `Decimal("5")` | Mean walking time in minutes (`>= 0`) |
| `walkingTimeStdDev` | `N` | `Decimal("2")` | Walking time standard deviation in minutes (`>= 0`) |
| `lifecycleStatus` | `S` | `"ACTIVE"` | Enum: `ACTIVE`, `COMPLETED`, `STOPPED`, `EXPIRED` |
| `createdAt` | `S` | Current UTC ISO 8601 | Trip creation timestamp |
| `expiresAt` | `S` | Computed UTC ISO 8601 | Monitoring cutoff timestamp (e.g. `secondTrain.scheduledDeparture + 60 min`) |

#### Risk & Evaluation Attributes (Initialized by **Trip Lambda**, Exclusively Owned Thereafter by **Risk Lambda**)
Risk Lambda updates these ONLY via targeted `UpdateItem` (`SET ...`) with conditional checks on `lifecycleStatus == "ACTIVE"`, `expiresAt > :now`, `stateVersion`, and freshness/revision guard.

| Attribute | Type | Initial Value | Description |
|---|---|---|---|
| `state` | `S` | `"ON_TRACK"` | Risk state enum: `ON_TRACK`, `AT_RISK`, `LIKELY_MISSED` |
| `stateVersion` | `N` | `Decimal("1")` | Integer version; incremented (`+1`) ONLY on state transitions (`oldState != newState`) |
| `evaluationRevision` | `N` | `Decimal("0")` | Monotonic integer incremented on EVERY successful Risk update (including same-state `pMiss` refreshes) for optimistic concurrency/freshness |
| `pMiss` | `N` or `NULL` | `NULL` | Probability of missing connection (`0.0` to `1.0`), or `NULL` while pending initial evaluation |
| `connectionMargin` | `N` or `NULL` | `NULL` | Margin in minutes (`expectedDeparture - expectedArrival - walkingTime`), or `NULL` while pending |
| `suggestedAlternative` | `M` or `NULL` | `NULL` | Alternative service snapshot (`trainId`, `scheduledDeparture`, `platform`, `destination`, `marginMinutes`) or `NULL` |
| `rerouted` | `BOOL` | `False` | `True` when `state == "LIKELY_MISSED"` and an alternative recommendation is attached; does NOT replace `secondTrainId` |
| `lastEvaluatedAt` | `S` or `NULL` | `NULL` | Normalized UTC ISO 8601 timestamp of last completed Risk evaluation |
| `lastEventTime` | `S` or `NULL` | `NULL` | Normalized UTC ISO 8601 watermark of latest train event reflected in the evaluation (freshness guard for `TRAIN_UPDATE`) |
| `pendingAlert` | `M` (optional) | Absent | Outbox: the Section 6.5 payload, written atomically with a state transition and removed once Alert Lambda accepts it. Read and written ONLY by Risk Lambda; absent when nothing is pending |

---

### 3.3 `TripsByTrain`
- **Owner:** Written atomically by **Trip Lambda** (`TransactWriteItems` on `POST /trips`); read by **Risk Lambda** (`Query` by `trainId` with pagination).
- **Keys:**
  - Partition Key: `trainId` (`S`)
  - Sort Key: `tripId` (`S`)
- **Attributes:**

| Attribute | Type | Required | Description |
|---|---|---|---|
| `trainId` | `S` | Yes | Service ID (`firstTrainId` or `secondTrainId`) |
| `tripId` | `S` | Yes | Associated trip ID |
| `role` | `S` | Yes | `"FIRST"` or `"SECOND"` |
| `connectionStation` | `S` | Yes | Connection station |
| `createdAt` | `S` | Yes | Normalized UTC ISO 8601 timestamp |
| `expiresAt` | `S` | Yes | Normalized UTC ISO 8601 expiration timestamp |

---

### 3.4 `AlertLog`
- **Owner:** Written and read exclusively by **Alert Lambda**.
- **Keys:**
  - Partition Key: `alertKey` (`S`) — exact format: `f"{tripId}#{newState}#v{stateVersion}"` (e.g. `"9f1c2a7e#AT_RISK#v2"`)
  - Sort Key: None
- **Attributes:**

| Attribute | Type | Required | Description |
|---|---|---|---|
| `alertKey` | `S` | Yes | Deduplication key `tripId#newState#v{stateVersion}` |
| `tripId` | `S` | Yes | Trip identifier |
| `stateVersion` | `N` | Yes | Integer `stateVersion` associated with the transition |
| `newState` | `S` | Yes | Transition target state (`ON_TRACK`, `AT_RISK`, `LIKELY_MISSED`) |
| `status` | `S` | Yes | Enum: `SENDING`, `SENT`, `FAILED` |
| `createdAt` | `S` | Yes | Normalized UTC ISO 8601 timestamp |
| `sentAt` | `S` or `NULL` | No | Normalized UTC ISO 8601 timestamp when SNS publish succeeded |
| `snsMessageId` | `S` or `NULL` | No | SNS `MessageId` returned on publish |
| `errorMessage` | `S` or `NULL` | No | Diagnostic error detail on definite failure |

---

### 3.5 `Timetable`
- **Owner:** Seeded by **scripts/seed_timetable.py** (Lavanya); read by **Trip Lambda**, **Risk Lambda** (baseline schedules + alternative lookup), and **Simulator**.
- **Keys:**
  - Partition Key: `station` (`S`) — station code/name (for MVP, the connection station stop)
  - Sort Key: `departureTrainKey` (`S`) — exact format: `f"{scheduledDeparture}#{trainId}"` (e.g. `"2026-12-14T09:15:00Z#T102"`)
- **Attributes:**

| Attribute | Type | Required | Description |
|---|---|---|---|
| `station` | `S` | Yes | Station code (e.g. `"CENTRAL"`) |
| `departureTrainKey` | `S` | Yes | Sort key `scheduledDeparture#trainId` |
| `trainId` | `S` | Yes | Service ID unique to journey date & stop |
| `scheduledArrival` | `S` | Yes | Normalized UTC ISO 8601 timestamp |
| `scheduledDeparture` | `S` | Yes | Normalized UTC ISO 8601 timestamp |
| `origin` | `S` | Yes | Service origin station |
| `destination` | `S` | Yes | Service destination station |
| `platform` | `S` | Yes | Scheduled platform |
| `serviceDate` | `S` | Yes | `YYYY-MM-DD` UTC date string |

---

## 4. State Machines & Risk Constants

### 4.1 Risk States (`state`)
- `ON_TRACK`
- `AT_RISK`
- `LIKELY_MISSED`

Hysteresis rules (`src/common/contracts.py` / Garima's state machine):
- `pMiss > 0.8` OR (`current == "LIKELY_MISSED"` and `pMiss >= 0.7`) -> `LIKELY_MISSED`
- `pMiss > 0.3` OR (`current != "ON_TRACK"` and `pMiss >= 0.2`) -> `AT_RISK`
- Otherwise -> `ON_TRACK`

### 4.2 Trip Lifecycle Statuses (`lifecycleStatus`)
- `ACTIVE`: Eligible for event-driven and scheduled risk evaluation.
- `COMPLETED`: Journey finished normally; monitoring stopped.
- `STOPPED`: Manually stopped by user (`PATCH /trips/{tripId}/status`); monitoring stopped.
- `EXPIRED`: Current UTC time >= `expiresAt`; monitoring must stop even if DynamoDB still stores `ACTIVE`.

### 4.3 Baseline Uncertainty Defaults (when `TrainState` has no updates yet)
- **Second train missing from `TrainState`:** use `Timetable.scheduledDeparture` with `dep_sd = 0.0` minutes.
- **First train missing from `TrainState`:** use `Timetable.scheduledArrival` with conservative baseline `arr_sd = 4.0` minutes (equivalent to a mild baseline uncertainty; subject to team confirmation during Phase 1 review).
- **Walking time defaults:** `walkingTime = 5.0` min, `walkingTimeStdDev = 2.0` min.

---

## 5. REST API Contract (API Gateway -> Trip Lambda)

All responses include JSON `Content-Type: application/json` and minimal demo CORS headers:
- `Access-Control-Allow-Origin: *`
- `Access-Control-Allow-Headers: Content-Type`
- `Access-Control-Allow-Methods: GET,POST,PATCH,OPTIONS`

Standard error response body (`400`, `404`, `500`):
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human-readable description of the error"
  }
}
```

### 5.1 `POST /trips`
- **Request Body:**
```json
{
  "firstTrainId": "T101",
  "secondTrainId": "T102",
  "connectionStation": "CENTRAL",
  "destination": "NORTHGATE",
  "email": "passenger@example.com",
  "walkingTime": 5
}
```
  - `walkingTime` is optional (defaults to `5`, numeric `>= 0`).
  - Validations:
    - Required non-empty strings: `firstTrainId`, `secondTrainId`, `connectionStation`, `destination`, `email`.
    - `firstTrainId != secondTrainId`.
    - Basic email format validation.
    - Both services exist in `Timetable` for `connectionStation` (return `404` if either service is missing).
    - `secondTrain.destination == destination` (return `400` on mismatch).
    - Scheduled chronology: `firstTrain.scheduledArrival <= secondTrain.scheduledDeparture` (return `400` if invalid).
- **Response (`201 Created`):**
```json
{
  "tripId": "9f1c2a7e-5c11-4d2e-9b2a-1234567890ab",
  "state": "ON_TRACK",
  "lifecycleStatus": "ACTIVE"
}
```
- **Initial Evaluation Behavior:**
  Trip Lambda writes `Trips` (`state="ON_TRACK"`, `stateVersion=1`, `evaluationRevision=0`, `pMiss=None`, `connectionMargin=None`, `lifecycleStatus="ACTIVE"`) and two `TripsByTrain` rows atomically via `TransactWriteItems`, then best-effort asynchronously invokes Risk Lambda with `{"trigger": "TRIP_CREATED", "tripId": "<tripId>"}` (if `RISK_FUNCTION_NAME` is configured; failure to invoke does not fail `POST /trips`, leaving `pMiss` as `null` until scheduled/event evaluation).
- **Email Subscription Behavior:**
  Before the Risk invoke, Trip Lambda best-effort subscribes `email` to `SNS_TOPIC_ARN` (`Protocol="email"`) with filter `{"tripId": ["<tripId>"]}` and `FilterPolicyScope="MessageAttributes"`. SNS keeps one subscription per email per topic, so if the email already has a confirmed subscription, Trip Lambda adds the new `tripId` to its filter instead of subscribing again; if that subscription is still `PendingConfirmation`, the new trip is not added (logged). A subscription failure does not fail `POST /trips`. AWS emails a confirmation link; alerts are delivered only after the passenger clicks it.

### 5.2 `GET /trips/{tripId}`
- **Response (`200 OK`):**
  Note: `email` MUST NEVER be included in the response.
```json
{
  "tripId": "9f1c2a7e-5c11-4d2e-9b2a-1234567890ab",
  "firstTrainId": "T101",
  "secondTrainId": "T102",
  "connectionStation": "CENTRAL",
  "destination": "NORTHGATE",
  "firstTrainExpectedArrival": "2026-12-14T08:55:00Z",
  "secondTrainExpectedDeparture": "2026-12-14T09:10:00Z",
  "walkingTime": 5.0,
  "walkingTimeStdDev": 2.0,
  "connectionMargin": 10.0,
  "pMiss": 0.013,
  "state": "ON_TRACK",
  "stateVersion": 1,
  "lifecycleStatus": "ACTIVE",
  "rerouted": false,
  "suggestedAlternative": null,
  "createdAt": "2026-12-14T08:00:00Z",
  "expiresAt": "2026-12-14T10:10:00Z",
  "lastEvaluatedAt": "2026-12-14T08:50:00Z",
  "lastUpdatedAt": "2026-12-14T08:50:00Z"
}
```
  - `firstTrainExpectedArrival` / `secondTrainExpectedDeparture` fall back to `Timetable.scheduledArrival` / `Timetable.scheduledDeparture` when `TrainState` has no record yet.
  - `pMiss`, `connectionMargin`, `suggestedAlternative`, `lastEvaluatedAt` are `null` while pending.
  - `suggestedAlternative`, when populated, has shape:
    ```json
    {
      "trainId": "T104",
      "scheduledDeparture": "2026-12-14T09:40:00Z",
      "platform": "4",
      "destination": "NORTHGATE",
      "marginMinutes": 35.0
    }
    ```
  - `404 Not Found` if `tripId` does not exist.

### 5.3 `GET /trains`
- **Query Parameters:** optional `station` (e.g. `GET /trains?station=CENTRAL`).
- **Response (`200 OK`):**
```json
{
  "trains": [
    {
      "trainId": "T101",
      "station": "CENTRAL",
      "origin": "WESTPORT",
      "destination": "CENTRAL",
      "scheduledArrival": "2026-12-14T08:50:00Z",
      "scheduledDeparture": "2026-12-14T08:55:00Z",
      "platform": "2",
      "serviceDate": "2026-12-14",
      "expectedArrival": "2026-12-14T08:50:00Z",
      "expectedDeparture": "2026-12-14T08:55:00Z",
      "lastEventTime": null
    }
  ],
  "count": 1
}
```
  - Sorted chronologically by `scheduledDeparture`, then `trainId`.
  - If `TrainState` has an entry for `trainId`, `expectedArrival`, `expectedDeparture`, `platform`, and `lastEventTime` reflect `TrainState`; otherwise they fall back to `Timetable` values with `lastEventTime: null`.

### 5.4 `PATCH /trips/{tripId}/status` (Optional MVP+)
- **Request Body:**
```json
{
  "lifecycleStatus": "STOPPED"
}
```
  Allowed target values: `"STOPPED"` or `"COMPLETED"`.
- **Response (`200 OK`):**
```json
{
  "tripId": "9f1c2a7e-5c11-4d2e-9b2a-1234567890ab",
  "lifecycleStatus": "STOPPED"
}
```

---

## 6. Event & Lambda Invocation Payloads

### 6.1 EventBridge -> Ingest Lambda (`TrainUpdate`)
- `source`: `"fogmode.feed"`
- `detail-type`: `"TrainUpdate"`
- `detail`:
```json
{
  "eventId": "evt101",
  "trainId": "T101",
  "eventTime": "2026-12-14T04:00:00Z",
  "expectedArrival": "2026-12-14T08:55:00Z",
  "expectedDeparture": "2026-12-14T09:00:00Z",
  "platform": "2"
}
```

### 6.2 Ingest Lambda -> Risk Lambda (Asynchronous `InvocationType="Event"`)
```json
{
  "trigger": "TRAIN_UPDATE",
  "trainId": "T101",
  "eventId": "evt101",
  "eventTime": "2026-12-14T04:00:00Z"
}
```

### 6.3 EventBridge Scheduler -> Risk Lambda (Every 1 Minute)
```json
{
  "trigger": "SCHEDULED_CHECK"
}
```

### 6.4 Trip Lambda -> Risk Lambda (Optional Initial Evaluation, `InvocationType="Event"`)
```json
{
  "trigger": "TRIP_CREATED",
  "tripId": "9f1c2a7e-5c11-4d2e-9b2a-1234567890ab"
}
```

### 6.5 Risk Lambda -> Alert Lambda (Asynchronous `InvocationType="Event"`)
Invoked ONLY when a conditional `UpdateItem` transitions `state` (`oldState != newState`), or when `SCHEDULED_CHECK` resends an unconfirmed `pendingAlert` (same payload and `stateVersion`, so Alert Lambda deduplicates it):
```json
{
  "tripId": "9f1c2a7e-5c11-4d2e-9b2a-1234567890ab",
  "oldState": "ON_TRACK",
  "newState": "AT_RISK",
  "stateVersion": 2,
  "pMiss": 0.42,
  "connectionMargin": 1.5,
  "firstTrainId": "T101",
  "secondTrainId": "T102",
  "connectionStation": "CENTRAL",
  "destination": "NORTHGATE",
  "expectedArrival": "2026-12-14T09:03:30Z",
  "expectedDeparture": "2026-12-14T09:10:00Z",
  "walkingTime": 5.0,
  "eventTime": "2026-12-14T08:55:00Z",
  "evaluatedAt": "2026-12-14T08:55:02Z",
  "reason": "TRAIN_UPDATE",
  "suggestedAlternative": null
}
```
- `eventTime` may be `null` for `SCHEDULED_CHECK` when no train update exists yet; `evaluatedAt` is always present.
- `suggestedAlternative` is populated when `newState == "LIKELY_MISSED"` and an eligible alternative exists; otherwise `null`.

---

## 7. Lambda Handler Paths & Shared Packaging

- **Runtime:** Python 3.12 (`python3.12`)
- **SAM Packaging Layout:** All four Lambda functions use `CodeUri: src/` in `template.yaml` with `src/requirements.txt`. This packages `common/` alongside `trip/`, `ingest/`, `risk/`, and `alert/` in every deployment artifact with zero custom layer ARNs.
- **Import Convention:** Because `src/` is the SAM `CodeUri` root (and `pythonpath = src` in `pytest.ini`), all runtime code imports shared modules via:
  ```python
  from common.config import Config
  from common.contracts import RiskState, LifecycleStatus
  ```
- **Handler Paths:**

| Lambda Function | File Path | SAM Handler | Owner |
|---|---|---|---|
| Trip Lambda | `src/trip/handler.py` | `trip.handler.lambda_handler` | Lavanya |
| Ingest Lambda | `src/ingest/handler.py` | `ingest.handler.lambda_handler` | Lavanya |
| Risk Lambda | `src/risk/handler.py` | `risk.handler.lambda_handler` | Garima |
| Alert Lambda | `src/alert/handler.py` | `alert.handler.lambda_handler` | Garima |

---

## 8. SNS Subscription & Message-Filtering Workflow

1. **Topic:** `template.yaml` provisions a standard SNS topic (`FogModeAlertsTopic`) and exposes its ARN via `SNS_TOPIC_ARN`.
2. **Publish Attributes:** Alert Lambda publishes to `SNS_TOPIC_ARN` with:
   ```python
   MessageAttributes={
       "tripId": {"DataType": "String", "StringValue": trip_id}
   }
   ```
3. **Passenger Subscription & Filter Policy:**
   - Trip Lambda subscribes each passenger email on `POST /trips` (Section 5.1), with `Protocol="email"` and an attribute filter policy scoped strictly to their `tripId` (one email registered for several trips gets one subscription listing all of them):
     ```json
     {"tripId": ["<tripId>"]}
     ```
     with `FilterPolicyScope="MessageAttributes"`.
   - **Privacy Rule:** Never create an unfiltered email subscription on `FogModeAlertsTopic` in shared demos; doing so would broadcast all passengers' alerts to that subscriber.
4. **Operational Timing:**
   - The passenger must click the AWS SNS confirmation link in their inbox (`PendingConfirmation` -> confirmed) before alerts can be delivered.
   - Allow ~10–30 seconds after applying/confirming the `FilterPolicy` before running the live alert demo so SNS filter policy propagation completes.

---

## 9. Directory & File Ownership

Per `TEAM_WORKFLOW.md`:
- **Lavanya:** `template.yaml`, `samconfig.toml`, `README.md`, `.gitignore`, `requirements-dev.txt`, `src/requirements.txt`, `pytest.ini`, `src/trip/**`, `src/ingest/**`, `src/common/config.py`, `simulator/**`, `scripts/**`, `tests/test_trip.py`, `tests/test_ingest.py`, `tests/test_integration.py`, `docs/architecture.md`, `docs/deployment.md`, `PROGRESS_LAVANYA.md`.
- **Garima:** `src/risk/**`, `src/alert/**`, `frontend/**`, `evaluation/**`, `tests/test_risk_model.py`, `tests/test_state_machine.py`, `tests/test_concurrency.py`, `tests/test_alert.py`, `tests/test_alternatives.py`, `docs/risk-engine.md`, `docs/demo.md`, `PROGRESS_GARIMA.md`.
- **Shared Frozen Files:** `PROJECT_SPEC.md`, `TEAM_WORKFLOW.md`, `docs/contracts.md`, `src/common/contracts.py`.

---

## 10. Test Fixture & Mocking Conventions

- **Test Runner:** `pytest` configured via `pytest.ini` (`testpaths = tests`, `pythonpath = src`).
- **AWS Mocking:** Use `moto` (`@mock_aws`) for DynamoDB/SNS/EventBridge tests and `unittest.mock` or `botocore.stub.Stubber` for asynchronous Lambda-to-Lambda `invoke` assertions (do not invoke Dockerized Lambda containers in unit tests).
- **No Live AWS Calls in Unit Tests:** All unit tests run completely offline without AWS credentials (set dummy `AWS_DEFAULT_REGION=us-east-1`, `AWS_ACCESS_KEY_ID=testing`, `AWS_SECRET_ACCESS_KEY=testing` in test fixtures).
- **Fixture Isolation:** Do not edit the other developer's test files; put reusable local test helpers inside your own test module or agree on changes to `tests/conftest.py` before modifying it.

---

## 11. Known Assumptions & Spec Notes for Team Review

1. **Initial Risk Evaluation Trigger (`TRIP_CREATED`):** `PROJECT_SPEC.md` Section 5 allows either arranging initial risk evaluation on `POST /trips` or leaving `pMiss` pending (`null`). We include `{"trigger": "TRIP_CREATED", "tripId": "..."}` as a third optional trigger on Risk Lambda, while keeping `pMiss: null` valid in `GET /trips/{tripId}`. Confirm both Risk Lambda and Trip Lambda agree on this.
2. **Missing First Train Baseline SD:** `PROJECT_SPEC.md` Section 7 requires a "documented conservative SD" when the first train has no `TrainState` update yet. This contract proposes `4.0` minutes; confirm before implementing Risk Lambda.
3. **`evaluationRevision` Field:** Added `evaluationRevision` (`N`, initialized to `0`) alongside `lastEventTime` and `lastEvaluatedAt` to satisfy Section 8's requirement for an additional freshness/revision guard on same-state `pMiss` updates.
4. **`rerouted` Semantics:** `rerouted` (`BOOL`) indicates an alternative recommendation is active for a `LIKELY_MISSED` trip; `secondTrainId` remains the passenger's originally registered train (matching Section 9: "do not replace booked service").
5. **`TEAM_WORKFLOW.md` Location:** Kept canonically at repository root (`TEAM_WORKFLOW.md`) as listed in `TEAM_WORKFLOW.md` ("Shared frozen files") rather than duplicating under `docs/`.
