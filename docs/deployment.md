# Fog Mode — Deployment & Operations Guide

> **Safety Rule:** Do not deploy or create AWS cloud resources without explicit team/owner authorization. Always run `sam delete` after demo/testing to avoid ongoing charges.

## 1. Prerequisites

- Python 3.12 (`python -m venv .venv`, `pip install -r requirements-dev.txt`)
- AWS CLI v2 (`aws --version`) configured with valid credentials (`aws sts get-caller-identity`)
- AWS SAM CLI (`sam --version`)

## 2. Local Testing (No AWS Account Required)

All unit and platform integration tests run offline using `moto` and `botocore.stub.Stubber`:

```powershell
.\.venv\Scripts\pytest.exe
```

Dry-run timetable generation and simulator output locally:

```powershell
.\.venv\Scripts\python.exe scripts\seed_timetable.py --dry-run
.\.venv\Scripts\python.exe simulator\replay.py --scenario mixed --dry-run
```

## 3. Validate, Build, and Deploy with SAM (Approved Only)

```powershell
sam validate --lint
sam build
sam deploy --guided
```

Record the stack outputs (`ApiUrl`, `FrontendUrl`, `EventBusName`, `SnsTopicArn`, `TimetableTableName`, `Region`).

### 3.1 Publish the Frontend (S3 + CloudFront)

The stack creates a private S3 bucket served over HTTPS by CloudFront. Upload the files after every deploy or frontend change. The script writes `config.js` with the stack's `ApiUrl`, so the committed `frontend/config.js` stays empty:

```powershell
.\.venv\Scripts\python.exe scripts\deploy_frontend.py --stack-name fogmode-dev --region <Region>
```

It prints the `FrontendUrl` (`https://<id>.cloudfront.net`). The first deploy of the distribution takes several minutes. Pass `--mock` to publish a mock-only site that never calls the API.

## 4. Seed Fictional Timetable (Relative to Now for Live Demos)

Use the `TimetableTableName` and `TrainStateTableName` outputs from the stack.
Pass `--relative --clear` so `T101` arrives 30 minutes from now (works at any time of day) and any stale `TrainState` / `Timetable` rows from earlier runs are cleared first:

```powershell
.\.venv\Scripts\python.exe scripts\seed_timetable.py `
  --table <TimetableTableName> `
  --train-state-table <TrainStateTableName> `
  --relative --start-in 30 --clear `
  --region <Region>
```

*(Alternatively, pass `--run-id demo2` to create isolated `T101-demo2`..`T118-demo2` services without clearing earlier runs.)*

Check seeded services via the deployed API:

```powershell
curl "<ApiUrl>/trains?station=CENTRAL"
```

## 5. Safe Trip-Specific SNS Email Subscription & Filtering

**Privacy rule:** Never attach an unfiltered email subscription to `AlertsTopic`, or that subscriber will receive alerts for every demo trip.

1. Register a trip via `POST <ApiUrl>/trips` (or via `frontend/` after pasting `<ApiUrl>` into `frontend/config.js`) and note the returned `tripId`.
2. Subscribe the passenger email with a `tripId` filter policy:

```powershell
aws sns subscribe `
  --topic-arn <SnsTopicArn> `
  --protocol email `
  --notification-endpoint passenger@example.com `
  --attributes '{"FilterPolicy":"{\"tripId\":[\"<tripId>\"]}","FilterPolicyScope":"MessageAttributes"}' `
  --region <Region>
```

3. Open the passenger's email inbox and **confirm the AWS SNS subscription** (`PendingConfirmation` -> confirmed).
4. Wait ~30 seconds for SNS filter policy propagation before starting the live replay.

*(Alternative if subscribed first without attributes: run `aws sns set-subscription-attributes --subscription-arn <SubArn> --attribute-name FilterPolicy --attribute-value '{"tripId":["<tripId>"]}'` and set `FilterPolicyScope` to `MessageAttributes`.)*

## 6. Run Synthetic Feed Replay

Pass `--live` and `--timetable-table` so `eventTime` is stamped fresh relative to `now` and delays match the seeded timetable:

```powershell
.\.venv\Scripts\python.exe simulator\replay.py `
  --scenario delay `
  --train-id T101 `
  --timetable-table <TimetableTableName> `
  --bus <EventBusName> `
  --live --interval 2 `
  --region <Region>
```

*(If you seeded with `--run-id demo2`, pass `--run-id demo2` here as well.)*

## 7. Cleanup

Empty the frontend bucket first (CloudFormation cannot delete a bucket that still holds files), then delete the CloudFormation stack and all provisioned DynamoDB tables, Lambdas, Scheduler, bus, SNS topic, S3 bucket and CloudFront distribution:

```powershell
.\.venv\Scripts\python.exe scripts\deploy_frontend.py --stack-name fogmode-dev --region <Region> --empty
sam delete --stack-name fogmode-dev --region <Region>
```
