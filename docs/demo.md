# Fog Mode — Demo Video Script (under 3 minutes)

Rules that shape this script: the video must be **under 3 minutes**, on YouTube (public or unlisted), and judges score **only what the video shows**. So every feature we want credit for appears on screen, and AWS appears on screen.

One presenter (Garima). Record the screen with QuickTime (File → New Screen Recording) and talk over it. Practise once with a timer.

## The journey we show

| Train | Route | Arrives CENTRAL | Departs CENTRAL | Platform |
|---|---|---|---|---|
| T101 | WESTPORT → CENTRAL | now + 30 min | now + 35 min | 2 |
| T102 | CENTRAL → NORTHGATE | now + 45 min | now + 50 min | 4 |
| T104 (backup) | CENTRAL → NORTHGATE | now + 75 min | now + 80 min | 4 |

With a 5-minute transfer, the connection has **15 minutes of slack**. The `delay` scenario sends three updates for T101: +2 (OK), +15 (At risk, ~50%, email 1), +22 (Likely missed, ~99%, email 2 with T104).

## Setup (live version, about 15 minutes before recording)

Needs whoever has AWS access to the stack (Lavanya's `fogmode-dev`, or Garima's own project once it is active).

1. **Seed** a fresh timetable (no more than 20 minutes before recording; the scheduler stops checking a trip about 50 minutes after seeding):
   ```
   python scripts/seed_timetable.py --table <TimetableTableName> --train-state-table <TrainStateTableName> --relative --start-in 30 --clear --region <Region>
   ```
2. **Open the page** (CloudFront `FrontendUrl`, or local `frontend/index.html` with `apiBaseUrl` set). The header badge must say **LIVE API**.
3. **Register** T101 → T102, transfer 5 min, your email. Note the trip ID (Alerts panel).
4. **Email:** on a stack with auto-subscribe, AWS sends a confirmation email; click it. On an older stack, subscribe by hand (`docs/deployment.md` Section 5), then confirm. Wait 30 seconds.
5. Open in tabs: the page, your inbox, and (if possible) the AWS Console → DynamoDB → Trips table → Explore items.
6. Have the replay command ready in a terminal:
   ```
   python simulator/replay.py --scenario delay --train-id T101 --timetable-table <TimetableTableName> --bus <EventBusName> --live --interval 20 --region <Region>
   ```
   `--interval 20` spaces the three updates 20 seconds apart, so each state change is visible on camera.

**Mock version (no AWS needed):** open `frontend/index.html?mock=1` and use the Simulator buttons (+14, then +22) instead of the replay. Say on camera that the page is in mock mode, and show the evidence from the live run instead (emails, DynamoDB).

## Script

### 0:00–0:20 — The problem
*Screen: the registration page with the two departure boards.*

> "You're changing trains with fifteen minutes to spare, and your first train starts running late. Today you find out you've missed the connection when you reach the platform. Fog Mode watches both trains and tells you early whether you'll make it, and if not, which train to take instead."

### 0:20–0:40 — Register a journey
*Screen: select T101 and T102, transfer 5 min, email, Start monitoring. The status shows CONNECTION OK.*

> "I pick the train I arrive on and the one I change to. Fog Mode is now watching this connection on AWS. Right now there are 15 minutes of slack, so the chance of missing it is under 1%."

### 0:40–1:30 — A delay comes in (the core of the video)
*Screen: run the replay. Watch the banner go to CONNECTION AT RISK, then CONNECTION LIKELY MISSED. Point at P(miss), the margin, the Journey panel, the curve, the Status log, and the Alternative connection.*

> "The feed now reports T101 fifteen minutes late. The slack is gone, so it's a coin flip: about 50%. That's *at risk*, and an email goes out."
>
> "Now 22 minutes late. I'd reach the platform 7 minutes after T102 leaves, so it's 99%: *likely missed*. Fog Mode suggests T104, the next train to Northgate, with 23 minutes to spare."
>
> "The curve is the uncertainty. Every time is an estimate: 2 minutes of spread for a fresh update, growing while there's no news. The red part is the chance of missing."

### 1:30–1:50 — The emails
*Screen: the inbox, with the two alert emails. Open the second one.*

> "Two emails, one per status change, not one per update. The second one has the backup train."

### 1:50–2:25 — Where AWS fits
*Screen: the architecture diagram (`docs/architecture.md` Section 1), then the DynamoDB Trips item showing state and stateVersion.*

> "It's all serverless, in one SAM template. Train updates arrive on EventBridge. Lambda functions ingest them, recalculate risk, and send alerts through SNS, filtered so you only get your own trip. DynamoDB stores everything. And EventBridge Scheduler re-checks every trip each minute, because no news is news too."
>
> "DynamoDB's conditional writes keep it correct: duplicate or late updates are rejected, two Lambdas can't overwrite each other, and an email can't be sent twice. In a test with over a thousand duplicate and late events injected, every one was rejected and no email was duplicated."

### 2:25–2:50 — Honest results and close
*Screen: the results table in `docs/risk-engine.md`.*

> "We tested the model on 20,000 real connections from the Dutch railways. It caught 85% of missed connections. A simple 4-minute buffer did about as well, so the next step is fitting the model to real data. Fog Mode: know before the platform. Thanks for watching."

Stop before 2:55. Check the length before uploading.

## Upload and submit
1. YouTube → Create → Upload video. Visibility: **Unlisted** (or Public).
2. Open the link in a private/incognito window to check it plays when signed out.
3. Submit on the hackathon form: public repository link, video link, writeup (`docs/writeup.md`). One submission per team.

## After the hackathon
Delete the AWS stack to stop the every-minute scheduler: empty the frontend bucket (`scripts/deploy_frontend.py --empty`), then `sam delete --stack-name fogmode-dev --region <Region>`.
