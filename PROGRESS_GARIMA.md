# Progress Log — Garima (Risk, Alerts, Evaluation & Frontend)

**Branch:** `feature/garima-intelligence` (branch from reviewed `main` commit)
**Owner:** Garima

## Phase 1 — Foundation Review
- [ ] Review `PROJECT_SPEC.md`, `TEAM_WORKFLOW.md`, and `docs/contracts.md`.
- [ ] Confirm Risk Lambda triggers (`TRAIN_UPDATE`, `SCHEDULED_CHECK`, optional `TRIP_CREATED`), `Trips` risk field ownership (`evaluationRevision`, `lastEventTime`, `rerouted`), and `4.0` min baseline arrival SD assumption.
- [ ] Confirm Alert Lambda payload (`Risk -> Alert`) and SNS `tripId` message attribute filtering contract.

## Phase 2 — Status
- [x] Risk model, state machine and tests
- [x] Risk Lambda: three triggers, optimistic concurrency, alternative trains, alert outbox
- [x] Alert Lambda: deduplication, retry after failure, email text
- [x] Evaluation: simulated journeys, real Dutch delays, messy-feed pipeline check
- [x] `docs/risk-engine.md`
- [x] Frontend: mock mode, and API mode checked against the real handlers on moto and on the deployed stack
- [x] `docs/demo.md`
- [x] Merged into `main` (`01273c1`); 100 tests pass on the combined code (Lavanya, 2026-12-18)
- [x] Live test on AWS (`fogmode-dev`, ap-southeast-2), run by Lavanya on 2026-12-18: trip registered from the frontend, `delay` replay gave ON_TRACK (0.04%) → AT_RISK → LIKELY_MISSED (99.2%, margin −7 min) with T104 suggested, and both alert emails arrived
- [x] Frontend redesigned in an operator style (departure boards, itinerary, key figures, status log); checked in headless Chrome, desktop and 390 px
- [ ] Lavanya reviews and deploys the email auto-subscribe
- [ ] Record the demo, then ask Lavanya to run `sam delete`

## Contract changes
- Added optional `Trips.pendingAlert` and let `SCHEDULED_CHECK` resend it (Sections 3.2 and 6.5). Lavanya reviewed it and merged it into `main` on 2026-12-18.
- Note: Alert Lambda resets `AlertLog.createdAt` when it retries an old attempt.

## Integration Requirements (Requests for Lavanya / Shared Infra)
_Record any needed SAM permissions, environment variables, or shared dependency additions here before modifying shared files._

### Request 3: subscribe the passenger's email automatically (written by Garima, needs Lavanya's review and a redeploy)
Garima chose to make this change in Lavanya's files herself on 2026-12-18. Lavanya should review it before deploying.
- `src/trip/handler.py`: after the trip is saved, `POST /trips` subscribes the email to the alerts topic with a `tripId` filter. If the email is already subscribed and confirmed (an earlier trip), it adds the new `tripId` to that subscription's filter instead, because SNS keeps one subscription per email per topic. A still-unconfirmed email is left alone (logged). Failures are logged and never fail the request.
- `template.yaml`: `TripFunction` gets `sns:Subscribe` and `sns:ListSubscriptionsByTopic` on `AlertsTopic`, and `sns:Get/SetSubscriptionAttributes` on `"*"` (AWS lists the topic only as an optional resource for those two actions).
- `docs/contracts.md`: Section 5.1 (new "Email Subscription Behavior") and Section 8.3.
- `tests/test_trip.py`: 5 new tests (new subscription, second trip with the same email, race with another request, unconfirmed email, SNS failure). Full suite: 105 passed.
- Not yet run on AWS. After deploy, check: register a trip, the AWS confirmation email arrives, and alerts arrive after confirming.

### Request 4: host the frontend on S3 + CloudFront (written by Garima, needs Lavanya's review and a redeploy)
- `template.yaml`: private `FrontendBucket`, `FrontendOriginAccessControl`, `FrontendDistribution` (HTTPS, managed CachingDisabled policy), `FrontendBucketPolicy` (CloudFront only); outputs `FrontendUrl`, `FrontendBucketName`.
- `scripts/deploy_frontend.py`: uploads `frontend/` with correct content types and a generated `config.js` holding `ApiUrl`; `--mock` for a mock-only site; `--empty` before `sam delete`. Tests: `tests/test_deploy_frontend.py` (3).
- `docs/deployment.md`: Section 3.1 (publish) and Section 7 (empty the bucket before `sam delete`).
- Not run on AWS; `sam validate` was not available locally (template only checked to parse).

### Earlier requests
No new environment variables, IAM permissions or dependencies are needed. Two requests about demo data, both fixed by Lavanya on `main` (`55ff152`: relative-to-now timetable, live timestamps, `--run-id` and `--clear`):
1. **Simulator times are fixed to the timetable.** T101 events are always stamped 08:30-08:45 UTC. Run later, they look old: the `delay` scenario gives P(miss) 0.68 instead of 0.99 when the update is 56 minutes old, so `LIKELY_MISSED` never fires. Replaying a scenario for the same date is rejected as duplicate. Please make timetable and event times relative to the current time.
2. **Train IDs repeat every day.** `TrainState` from yesterday's T101 would be applied to today's trip. Please use dated IDs (`T101-20261217`) or clear the tables before each demo.
