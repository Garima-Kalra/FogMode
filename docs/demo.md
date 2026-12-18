# Fog Mode — Demo Script

About 6 minutes. **Garima** drives the browser and explains the risk engine. **Lavanya** runs the terminal (seed and replay) and explains the platform.

Stack: `fogmode-dev` in `ap-southeast-2`. Get the outputs (`ApiUrl`, `EventBusName`, `SnsTopicArn`, `TimetableTableName`, `TrainStateTableName`) with:

```powershell
aws cloudformation describe-stacks --stack-name fogmode-dev --region ap-southeast-2 --query "Stacks[0].Outputs"
```

## The journey we show

| Train | Route | Arrives CENTRAL | Departs CENTRAL | Platform |
|---|---|---|---|---|
| T101 | WESTPORT → CENTRAL | now + 30 min | now + 35 min | 2 |
| T102 | CENTRAL → NORTHGATE | now + 45 min | now + 50 min | 4 |
| T104 (backup) | CENTRAL → NORTHGATE | now + 75 min | now + 80 min | 4 |

Times are relative to when the timetable is seeded. With a 5-minute walk, the connection has **15 minutes of slack**.

The `delay` scenario sends three updates for T101:

| T101 late by | Slack left | P(miss) | State |
|---|---|---|---|
| 2 min | 13 min | about 0% | ON_TRACK |
| 15 min | 0 min | about 50% | AT_RISK, email 1 |
| 22 min | −7 min | about 99% | LIKELY_MISSED, email 2 with T104 |

These are the values from Lavanya's live test on 2026-12-18 (trip `cccf6ea6…`): ON_TRACK at 0.04%, then AT_RISK, then LIKELY_MISSED at 99.2%, with T104 suggested at a 23-minute margin.

## Before the demo (15-20 minutes ahead)

The timetable is relative to the moment you seed it, and the scheduler stops checking a trip once T102 has left (about 50 minutes after seeding). **Seed no more than 20 minutes before you present.**

1. **Seed a fresh timetable** (Lavanya). `--clear` removes rows from earlier runs.
   ```powershell
   .\.venv\Scripts\python.exe scripts\seed_timetable.py `
     --table <TimetableTableName> --train-state-table <TrainStateTableName> `
     --relative --start-in 30 --clear --region ap-southeast-2
   ```
2. **Open the frontend** (Garima) at the `FrontendUrl` stack output (`https://<id>.cloudfront.net`). Check that the header badge says LIVE API, not MOCK DATA.
3. **Register the trip**: interchange Central, arriving T101, connecting T102, transfer time 5 min, the demo email address. The trip ID is shown in the Alerts panel.
4. **Confirm the email.** Registering the trip subscribes the email automatically, and AWS sends a confirmation email. Click the link, then wait 30 seconds. If no email arrives, Lavanya subscribes it by hand as in `docs/deployment.md` Section 5.
5. **Check the page** shows CONNECTION OK.
6. Have the inbox open in a second window.

**Backup if AWS fails:** open the FrontendUrl with `?mock=1` (or the local `frontend/index.html?mock=1`) and use the Simulator panel (On time, +12, +14, +22, No updates for 5 min). Keep screenshots of the two emails from the live test ready.

## Script

### 1. The problem (30 s) — Garima
*Show: the registered trip, CONNECTION OK.*

> "You're changing trains at CENTRAL with fifteen minutes to spare. Your first train starts running late. Today you find out you've missed the connection when you get to the platform. Fog Mode watches both trains and tells you early, with a backup train."

### 2. How it works (45 s) — Lavanya
*Show: the flow diagram in `docs/architecture.md` Section 1.*

> "It's all serverless on AWS. The feed sends train updates to EventBridge. The Ingest Lambda drops duplicates and stale updates and stores the latest state per train in DynamoDB. The Risk Lambda recalculates every affected trip, and also runs every minute, because no news is also news. If the risk level changes, the Alert Lambda emails the passenger through SNS."

### 3. A delay comes in (90 s) — Lavanya runs, Garima explains
```powershell
.\.venv\Scripts\python.exe simulator\replay.py `
  --scenario delay --train-id T101 `
  --timetable-table <TimetableTableName> --bus <EventBusName> `
  --live --interval 2 --region ap-southeast-2
```
*Show: the status banner moving to CONNECTION AT RISK, then CONNECTION LIKELY MISSED, the P(miss) and margin figures, the Journey panel, the Status log and the Alternative connection. Then the inbox.*

> "T101 is now 15 minutes late. The slack is gone, so it's a coin flip: about 50%. We email at that point. At 22 minutes late you'd arrive 7 minutes after T102 leaves, so we're 99% sure you'll miss it. The second email suggests T104, the next train to NORTHGATE, with 23 minutes to spare."

### 4. How the risk is worked out (45 s) — Garima
*Show: the chart (the spread around each time).*

> "We don't treat times as exact. Each one is a guess with some spread: 2 minutes for a fresh update, growing a quarter of a minute for every minute without news, up to 15. The walk has a spread of 2 minutes. The chance of missing is the chance that arrival plus walk lands after departure, which is a normal-distribution calculation."
>
> "We don't flip states on tiny changes. You go to AT_RISK above 30%, but come back only below 20%. That gap is hysteresis, so nobody gets five emails while a train hovers at 30%."

### 5. Why it doesn't double-send (45 s) — Garima
> "Updates can arrive twice, out of order, or at the same moment from the feed and the scheduler. Each trip has a revision number, and a write only succeeds if nobody else updated the trip since we read it. If it fails, we re-read and try again."
>
> "Each email has a key: trip, new state, state version. We record it before sending, so a retry can't send it twice. We call this best-effort deduplication, not exactly-once."
>
> "To test it, we replayed 200 journeys with 5,233 updates and injected 1,174 duplicate or late ones. All 1,174 were rejected, 38 repeated alert deliveries were blocked, and 190 emails went out with no duplicates."

### 6. Does the maths work? (45 s) — Garima
> "We tested the model on 20,000 real connections from the Dutch railways, from the week of 2 November 2026. 743 of them were missed. The model warned for 85% of those, with a false alarm on 15% of the connections that were made. A simple rule — warn if there's less than 4 minutes of slack — does about as well: 86% and 16%. So the model isn't better yet. It's also too cautious: it predicts about 28% risk where 10% actually missed. The next step is to fit the spreads on real data."

### 7. Wrap-up (20 s) — Lavanya
> "Everything is in one SAM template, deployed with one command, and torn down with `sam delete`. Thanks — questions?"

## Likely questions

**Why a normal distribution?** It's simple, fast and easy to explain. Real delays have a longer tail, which is one reason the model is off on real data.

**Why not just use a fixed buffer?** On real data, a 4-minute buffer did as well. The model's advantage is that it becomes less sure when updates stop coming, and gives a probability rather than yes/no. We haven't shown that this leads to better decisions.

**Is it exactly-once?** No. If SNS accepts the email but every retry of the Alert Lambda fails after that, the passenger can still get it twice or not at all. We prevent the common duplicates.

**What happens if updates stop?** The scheduler re-checks every minute. The spread grows with the age of the last update, so the risk moves toward 50% instead of staying falsely confident.

**Is this real train data?** The demo is a fictional network. The evaluation uses real Dutch delay data (Rijden de Treinen, CC BY 4.0).

## After the demo

Tell Lavanya you're done. She empties the frontend bucket (`scripts/deploy_frontend.py --empty`), then runs `sam delete --stack-name fogmode-dev --region ap-southeast-2`.
