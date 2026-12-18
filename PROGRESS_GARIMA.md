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
- [ ] Record the demo, then ask Lavanya to run `sam delete`

## Contract changes
- Added optional `Trips.pendingAlert` and let `SCHEDULED_CHECK` resend it (Sections 3.2 and 6.5). Lavanya reviewed it and merged it into `main` on 2026-12-18.
- Note: Alert Lambda resets `AlertLog.createdAt` when it retries an old attempt.

## Integration Requirements (Requests for Lavanya / Shared Infra)
_Record any needed SAM permissions, environment variables, or shared dependency additions here before modifying shared files._

### Request 3 (open): subscribe the passenger's email automatically
Today the email typed in the form is saved but not used. Alerts reach only addresses someone subscribed by hand with `aws sns subscribe`. Proposal:

1. **`src/trip/handler.py`**: after `transact_write_items` succeeds, subscribe the email with a `tripId` filter. Best-effort: if it fails, log it and still return 201, the same as the `TRIP_CREATED` invoke.
   ```python
   def _subscribe_email(sns_client, topic_arn, email, trip_id):
       try:
           sns_client.subscribe(
               TopicArn=topic_arn,
               Protocol="email",
               Endpoint=email,
               Attributes={
                   "FilterPolicy": json.dumps({"tripId": [trip_id]}),
                   "FilterPolicyScope": "MessageAttributes",
               },
           )
       except ClientError:
           logger.exception("Email subscription failed for trip %s", trip_id)
   ```
2. **`template.yaml`**: allow `sns:Subscribe` on `!Ref AlertsTopic` for `TripFunction`. `SNS_TOPIC_ARN` is already a global variable.
3. **Docs**: one line in `docs/contracts.md` (POST /trips subscribes the email; the passenger must click AWS's confirmation link before alerts arrive).

Things to know:
- The passenger still has to click the AWS confirmation email. AWS requires this, and it also stops anyone subscribing someone else's address.
- SNS allows one subscription per email per topic. I expect a second trip with the same email to be refused with "already exists with different attributes". For the demo, use one trip per email. To support more, add the new `tripId` to the existing subscription's filter policy.
- Tests: mock `sns_client.subscribe` in `tests/test_trip.py` and check that a failure still returns 201.

### Earlier requests
No new environment variables, IAM permissions or dependencies are needed. Two requests about demo data, both fixed by Lavanya on `main` (`55ff152`: relative-to-now timetable, live timestamps, `--run-id` and `--clear`):
1. **Simulator times are fixed to the timetable.** T101 events are always stamped 08:30-08:45 UTC. Run later, they look old: the `delay` scenario gives P(miss) 0.68 instead of 0.99 when the update is 56 minutes old, so `LIKELY_MISSED` never fires. Replaying a scenario for the same date is rejected as duplicate. Please make timetable and event times relative to the current time.
2. **Train IDs repeat every day.** `TrainState` from yesterday's T101 would be applied to today's trip. Please use dated IDs (`T101-20261217`) or clear the tables before each demo.
