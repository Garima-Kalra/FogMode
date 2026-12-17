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
- [x] Frontend: mock mode, and API mode checked locally against the real Trip, Ingest and Risk handlers on moto (not yet against deployed AWS)
- [ ] `docs/demo.md`
- [ ] Test on the deployed stack (nothing here has run on real AWS yet)

## Contract changes
- Added optional `Trips.pendingAlert` and let `SCHEDULED_CHECK` resend it (Sections 3.2 and 6.5). Lavanya agreed on 2026-12-17.
- Note: Alert Lambda resets `AlertLog.createdAt` when it retries an old attempt.

## Integration Requirements (Requests for Lavanya / Shared Infra)
_Record any needed SAM permissions, environment variables, or shared dependency additions here before modifying shared files._

No new environment variables, IAM permissions or dependencies are needed. Two requests about demo data:
1. **Simulator times are fixed to the timetable.** T101 events are always stamped 08:30-08:45 UTC. Run later, they look old: the `delay` scenario gives P(miss) 0.68 instead of 0.99 when the update is 56 minutes old, so `LIKELY_MISSED` never fires. Replaying a scenario for the same date is rejected as duplicate. Please make timetable and event times relative to the current time.
2. **Train IDs repeat every day.** `TrainState` from yesterday's T101 would be applied to today's trip. Please use dated IDs (`T101-20261217`) or clear the tables before each demo.
